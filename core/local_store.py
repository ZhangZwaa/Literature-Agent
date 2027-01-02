import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DB = BASE / 'data' / 'literature.db'
DB.parent.mkdir(parents=True, exist_ok=True)


def _resolve_db_path(db_path=None):
    """Resolve the active SQLite path, supporting env and call-site overrides."""
    if db_path is not None:
        p = Path(db_path)
    else:
        env_path = os.getenv('LITERATURE_AGENT_DB_PATH', '').strip()
        p = Path(env_path) if env_path else DB
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _init_schema(c):
    """Ensure legacy tables and local-first library tables exist."""
    c.executescript('''
    CREATE TABLE IF NOT EXISTS papers(
        item_key TEXT PRIMARY KEY,
        doi TEXT,
        title TEXT,
        abstract TEXT,
        record_text TEXT,
        analyzed_at TEXT,
        analysis_version TEXT,
        embedding_model TEXT,
        embedding_json TEXT
    );
    CREATE TABLE IF NOT EXISTS usage(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT,
        operation TEXT,
        model TEXT,
        item_key TEXT,
        input_tokens INTEGER,
        output_tokens INTEGER,
        estimated_cost REAL
    );
    CREATE TABLE IF NOT EXISTS kv(
        key TEXT PRIMARY KEY,
        value TEXT
    );

    CREATE TABLE IF NOT EXISTS items(
        item_key TEXT PRIMARY KEY,
        paper_id TEXT UNIQUE NOT NULL,
        title TEXT NOT NULL DEFAULT 'Untitled',
        authors_json TEXT NOT NULL DEFAULT '[]',
        year TEXT NOT NULL DEFAULT '',
        published TEXT NOT NULL DEFAULT '',
        journal TEXT NOT NULL DEFAULT '',
        doi TEXT NOT NULL DEFAULT '',
        pmid TEXT NOT NULL DEFAULT '',
        pmcid TEXT NOT NULL DEFAULT '',
        arxiv_id TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '',
        abstract TEXT NOT NULL DEFAULT '',
        item_type TEXT NOT NULL DEFAULT 'journalArticle',
        doc_type TEXT NOT NULL DEFAULT 'published',
        date_added TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT '',
        source_origin TEXT NOT NULL DEFAULT 'manual',
        user_notes TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS collections(
        collection_key TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        parent_key TEXT REFERENCES collections(collection_key) ON DELETE SET NULL,
        role TEXT NOT NULL DEFAULT '',
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS item_collections(
        item_key TEXT NOT NULL REFERENCES items(item_key) ON DELETE CASCADE,
        collection_key TEXT NOT NULL REFERENCES collections(collection_key) ON DELETE CASCADE,
        PRIMARY KEY (item_key, collection_key)
    );
    CREATE TABLE IF NOT EXISTS item_tags(
        item_key TEXT NOT NULL REFERENCES items(item_key) ON DELETE CASCADE,
        tag TEXT NOT NULL,
        PRIMARY KEY (item_key, tag)
    );
    CREATE TABLE IF NOT EXISTS attachments(
        attachment_key TEXT PRIMARY KEY,
        item_key TEXT NOT NULL REFERENCES items(item_key) ON DELETE CASCADE,
        file_path TEXT NOT NULL,
        filename TEXT NOT NULL,
        sha256 TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'local',
        page_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS research_cards(
        item_key TEXT PRIMARY KEY REFERENCES items(item_key) ON DELETE CASCADE,
        evidence_level TEXT NOT NULL DEFAULT 'full_text',
        card_json TEXT NOT NULL DEFAULT '{}',
        raw_text TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS roadmaps(
        roadmap_id TEXT PRIMARY KEY,
        scope_key TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT 'Research Roadmap',
        paper_keys_json TEXT NOT NULL DEFAULT '[]',
        versions_json TEXT NOT NULL DEFAULT '[]',
        milestones_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS project_briefs(
        collection_key TEXT PRIMARY KEY REFERENCES collections(collection_key) ON DELETE CASCADE,
        research_question TEXT NOT NULL DEFAULT '',
        core_hypothesis TEXT NOT NULL DEFAULT '',
        target_venue TEXT NOT NULL DEFAULT '',
        deadline TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS project_paper_roles(
        collection_key TEXT NOT NULL REFERENCES collections(collection_key) ON DELETE CASCADE,
        item_key TEXT NOT NULL REFERENCES items(item_key) ON DELETE CASCADE,
        role TEXT NOT NULL DEFAULT 'background',
        note TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (collection_key, item_key)
    );
    CREATE TABLE IF NOT EXISTS project_artifacts(
        id TEXT PRIMARY KEY,
        collection_key TEXT NOT NULL REFERENCES collections(collection_key) ON DELETE CASCADE,
        artifact_type TEXT NOT NULL,
        version INTEGER NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        manuscript_key TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        input_summary_json TEXT NOT NULL DEFAULT '{}',
        content_json TEXT NOT NULL DEFAULT '{}',
        markdown TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT ''
    );

    CREATE INDEX IF NOT EXISTS idx_items_doi ON items(doi);
    CREATE INDEX IF NOT EXISTS idx_items_arxiv ON items(arxiv_id);
    CREATE INDEX IF NOT EXISTS idx_items_pmid ON items(pmid);
    CREATE INDEX IF NOT EXISTS idx_ic_collection ON item_collections(collection_key);
    CREATE INDEX IF NOT EXISTS idx_tags_tag ON item_tags(tag);
    CREATE INDEX IF NOT EXISTS idx_att_item ON attachments(item_key);
    CREATE INDEX IF NOT EXISTS idx_roadmaps_updated ON roadmaps(updated_at);
    CREATE INDEX IF NOT EXISTS idx_project_roles_item ON project_paper_roles(item_key);
    CREATE INDEX IF NOT EXISTS idx_project_artifacts_lookup ON project_artifacts(collection_key, artifact_type, version);
    ''')
    cols = {r['name'] for r in c.execute("PRAGMA table_info(items)").fetchall()}
    if 'pmcid' not in cols:
        c.execute("ALTER TABLE items ADD COLUMN pmcid TEXT NOT NULL DEFAULT ''")
    if 'doc_type' not in cols:
        c.execute("ALTER TABLE items ADD COLUMN doc_type TEXT NOT NULL DEFAULT 'published'")
    c.execute('CREATE INDEX IF NOT EXISTS idx_items_pmcid ON items(pmcid)')


class _ClosingConnection(sqlite3.Connection):
    """SQLite connection that commits/rolls back and closes cleanly on context exit."""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def conn(db_path=None):
    c = sqlite3.connect(_resolve_db_path(db_path), timeout=30, factory=_ClosingConnection)
    try:
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA foreign_keys=ON')
        _init_schema(c)
        return c
    except Exception:
        c.close()
        raise


def upsert_paper(item_key, title='', doi='', abstract='', record_text='', analysis_version='2.0', db_path=None):
    with conn(db_path) as c:
        c.execute('''INSERT INTO papers(item_key,doi,title,abstract,record_text,analyzed_at,analysis_version) VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(item_key) DO UPDATE SET doi=excluded.doi,title=excluded.title,abstract=excluded.abstract,record_text=excluded.record_text,analyzed_at=excluded.analyzed_at,analysis_version=excluded.analysis_version''',
        (item_key, doi, title, abstract, record_text, datetime.now(timezone.utc).isoformat(), analysis_version))


def record_usage(operation, model, item_key='', input_tokens=0, output_tokens=0, estimated_cost=0.0, db_path=None):
    with conn(db_path) as c:
        c.execute('INSERT INTO usage(ts,operation,model,item_key,input_tokens,output_tokens,estimated_cost) VALUES(?,?,?,?,?,?,?)',
                  (datetime.now(timezone.utc).isoformat(), operation, model, item_key, int(input_tokens), int(output_tokens), float(estimated_cost)))


def usage_summary(db_path=None):
    with conn(db_path) as c:
        today = c.execute("SELECT COUNT(*) calls,COALESCE(SUM(input_tokens),0) i,COALESCE(SUM(output_tokens),0) o FROM usage WHERE date(ts)=date('now')").fetchone()
        month = c.execute("SELECT COUNT(*) calls,COALESCE(SUM(input_tokens),0) i,COALESCE(SUM(output_tokens),0) o FROM usage WHERE strftime('%Y-%m',ts)=strftime('%Y-%m','now')").fetchone()
        papers = c.execute('SELECT COUNT(*) n FROM papers').fetchone()['n']
    def d(r):
        return {'calls': r['calls'], 'input_tokens': r['i'], 'output_tokens': r['o'], 'total_tokens': r['i'] + r['o']}
    return {'today': d(today), 'month': d(month), 'indexed_papers': papers}


def usage_history(db_path=None):
    with conn(db_path) as c:
        months = c.execute("""
            SELECT substr(ts,1,7) month, COUNT(*) calls,
                   COALESCE(SUM(input_tokens),0) input_tokens,
                   COALESCE(SUM(output_tokens),0) output_tokens
            FROM usage GROUP BY substr(ts,1,7) ORDER BY month DESC
        """).fetchall()
        result = []
        for m in months:
            rows = c.execute("""
                SELECT id,ts,operation,model,item_key,input_tokens,output_tokens
                FROM usage WHERE substr(ts,1,7)=? ORDER BY ts DESC,id DESC
            """, (m['month'],)).fetchall()
            result.append({
                'month': m['month'],
                'calls': m['calls'],
                'input_tokens': m['input_tokens'],
                'output_tokens': m['output_tokens'],
                'total_tokens': m['input_tokens'] + m['output_tokens'],
                'records': [dict(r) for r in rows],
            })
    return result


def clear_usage_history(db_path=None):
    with conn(db_path) as c:
        n = c.execute('SELECT COUNT(*) n FROM usage').fetchone()['n']
        c.execute('DELETE FROM usage')
    return n


def estimate_tokens(text):
    # Provider-independent fallback. Actual billing may differ.
    return max(1, round(len(text or '') / 4))
