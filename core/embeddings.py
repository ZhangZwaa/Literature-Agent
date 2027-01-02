import hashlib
import json
import math
from pathlib import Path
from .local_store import conn

MODEL_NAME = 'sentence-transformers/all-MiniLM-L6-v2'
_BASE_DIR = Path(__file__).resolve().parent.parent
_LOCAL_LLM_FILE = _BASE_DIR / 'user' / 'local_llm.json'
_model = None
_st_unavailable = False


def _get_model():
    global _model, _st_unavailable
    if _st_unavailable:
        return None
    if _model is None:
        try:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer(MODEL_NAME)
        except Exception:
            _st_unavailable = True
            return None
    return _model


def _load_local_llm_cfg(local_llm_cfg=None):
    if isinstance(local_llm_cfg, dict):
        return dict(local_llm_cfg)
    try:
        from .local_llm import LocalLLM
        return LocalLLM(_LOCAL_LLM_FILE).public_config()
    except Exception:
        return {}


def _resolve_embedder(local_llm_cfg=None):
    """Select local embedding backend: Ollama embedding_model -> sentence-transformers -> None."""
    cfg = _load_local_llm_cfg(local_llm_cfg)
    emb_model = str(cfg.get('embedding_model') or '').strip()
    if emb_model:
        try:
            from .local_llm import LocalLLM
            client = LocalLLM(_LOCAL_LLM_FILE)
            merged = dict(client.config)
            merged.update({k: v for k, v in cfg.items() if v is not None})
            client.config = merged
            model_id = f"{cfg.get('provider') or 'ollama'}:{emb_model}"

            def _ollama_embed(text):
                return client.embed_text(text, model=emb_model)

            return model_id, _ollama_embed
        except Exception:
            pass
    st = _get_model()
    if st is not None:
        return MODEL_NAME, (lambda text: st.encode([str(text or '')], normalize_embeddings=True)[0].tolist())
    return None, None


def _cosine_dot(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(float(x) * float(y) for x, y in zip(a, b)))


def build_paper_index_text(item_row):
    """Build enriched embedding text from metadata, tags, Research Card sections, and My Notes."""
    d = item_row if isinstance(item_row, dict) else {}
    parts = []
    title = str(d.get('title') or '').strip()
    if title:
        parts.append(title)
    authors = ' '.join(
        (a.get('name', '') if isinstance(a, dict) else str(a))
        for a in (d.get('authors') or [])
    ).strip()
    if authors:
        parts.append(authors)
    abstract = str(d.get('abstract') or '').strip()
    if abstract:
        parts.append(abstract)
    tags = ' '.join(
        (x.get('tag', '') if isinstance(x, dict) else str(x))
        for x in (d.get('tags') or [])
    ).strip()
    if tags:
        parts.append('Tags: ' + tags)

    card = d.get('card') if isinstance(d.get('card'), dict) else {}
    for field, label in (
        ('keywords', 'Keywords'),
        ('problem', 'Problem'),
        ('approach', 'Approach'),
        ('results', 'Results'),
        ('limitations', 'Limitations'),
    ):
        val = str(card.get(field) or '').strip()
        if val:
            parts.append(f'{label}: {val}')

    notes = str(d.get('user_notes') or '').strip()
    if notes:
        parts.append('Notes: ' + notes)

    return '\n'.join(parts).strip()


def embed_text(text, local_llm_cfg=None):
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    if fn is None:
        raise RuntimeError('No local embedding backend is configured or installed.')
    return fn(text), model_id


def index_paper(item_key, text, local_llm_cfg=None, db_path=None):
    vec, model_id = embed_text(str(text or '')[:12000], local_llm_cfg=local_llm_cfg)
    with conn(db_path) as c:
        c.execute(
            'UPDATE papers SET embedding_model=?, embedding_json=? WHERE item_key=?',
            (model_id, json.dumps(vec), item_key),
        )
    return len(vec)


def related_local(item_key, limit=20, db_path=None):
    with conn(db_path) as c:
        target = c.execute(
            'SELECT embedding_model, embedding_json FROM papers WHERE item_key=?',
            (item_key,),
        ).fetchone()
        if not target or not target['embedding_json']:
            return []
        tmodel = target['embedding_model'] or ''
        tv = json.loads(target['embedding_json'])
        rows = c.execute(
            'SELECT item_key, title, embedding_model, embedding_json FROM papers WHERE item_key<>? AND embedding_json IS NOT NULL',
            (item_key,),
        ).fetchall()
    out = []
    for r in rows:
        if tmodel and (r['embedding_model'] or '') != tmodel:
            continue
        try:
            v = json.loads(r['embedding_json'])
        except Exception:
            continue
        if len(v) != len(tv):
            continue
        score = _cosine_dot(tv, v)
        out.append({'key': r['item_key'], 'title': r['title'], 'similarity': score})
    return sorted(out, key=lambda x: x['similarity'], reverse=True)[:limit]


def search_local_embeddings(query, candidate_keys=None, limit=40, local_llm_cfg=None, db_path=None):
    """Compute cosine similarity against stored vectors of the active local embedding model."""
    q = str(query or '').strip()
    if not q:
        return {}
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    if fn is None or not model_id:
        return {}
    try:
        qv = fn(q[:4000])
    except Exception:
        return {}
    if not qv:
        return {}

    allowed = set(str(k) for k in candidate_keys) if candidate_keys is not None else None
    with conn(db_path) as c:
        rows = c.execute(
            'SELECT item_key, embedding_json FROM papers WHERE embedding_model=? AND embedding_json IS NOT NULL',
            (model_id,),
        ).fetchall()
    scored = []
    for r in rows:
        ik = str(r['item_key'])
        if allowed is not None and ik not in allowed:
            continue
        try:
            v = json.loads(r['embedding_json'])
        except Exception:
            continue
        if len(v) != len(qv):
            continue
        scored.append((ik, _cosine_dot(qv, v)))
    scored.sort(key=lambda x: x[1], reverse=True)
    return {ik: round(sc, 6) for ik, sc in scored[: max(1, int(limit))]}


def score_texts_with_embeddings(query, texts, local_llm_cfg=None):
    """Embed query and candidate texts locally (0 cloud LLM calls); returns list of cosine scores or None."""
    q = str(query or '').strip()
    if not q or not texts:
        return None
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    if fn is None or not model_id:
        return None
    try:
        qv = fn(q[:4000])
    except Exception:
        return None
    if not qv:
        return None
    scores = []
    for t in texts:
        try:
            tv = fn(str(t or '')[:4000])
            scores.append(_cosine_dot(qv, tv) if tv and len(tv) == len(qv) else 0.0)
        except Exception:
            scores.append(0.0)
    return scores


def sync_cache_index(cache, local_llm_cfg=None, db_path=None):
    """Incrementally keep the local semantic index aligned with cache, Research Cards, and My Notes."""
    items = (cache.get('items') or {}) if isinstance(cache, dict) else {}
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    backend = model_id or 'bm25_only'
    indexed = 0
    unchanged = 0
    removed = 0
    skipped = 0
    embed_failed = False
    live = set()

    with conn(db_path) as c:
        for key, d in items.items():
            skey = str(key or '').strip()
            if not skey:
                skipped += 1
                continue
            live.add(skey)
            title = str(d.get('title') or '')
            abstract = str(d.get('abstract') or '')
            text = build_paper_index_text(d)
            if not text:
                skipped += 1
                continue

            c.execute(
                'INSERT INTO papers(item_key,doi,title,abstract,record_text,analyzed_at,analysis_version) '
                'VALUES(?,?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET '
                'doi=excluded.doi,title=excluded.title,abstract=excluded.abstract,'
                'record_text=excluded.record_text,analysis_version=excluded.analysis_version',
                (skey, d.get('doi', ''), title, abstract, text[:12000], '', '2.3.3-local'),
            )

            if fn is None or embed_failed:
                continue

            h = hashlib.sha256((model_id + '\n' + text).encode('utf-8', 'ignore')).hexdigest()
            kv = 'embedding_hash:' + skey
            old = c.execute('SELECT value FROM kv WHERE key=?', (kv,)).fetchone()
            if old and old['value'] == h:
                unchanged += 1
                continue
            try:
                vec = fn(text[:12000])
                if not vec:
                    embed_failed = True
                    backend = 'bm25_only'
                    continue
                c.execute(
                    'UPDATE papers SET embedding_model=?, embedding_json=? WHERE item_key=?',
                    (model_id, json.dumps(vec), skey),
                )
                c.execute(
                    'INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                    (kv, h),
                )
                indexed += 1
            except Exception:
                embed_failed = True
                backend = 'bm25_only'

        rows = c.execute("SELECT key FROM kv WHERE key LIKE 'embedding_hash:%'").fetchall()
        for r in rows:
            item_key = r['key'].split(':', 1)[1]
            if item_key not in live:
                c.execute('DELETE FROM kv WHERE key=?', (r['key'],))
                c.execute('DELETE FROM papers WHERE item_key=?', (item_key,))
                removed += 1

    return {
        'indexed': indexed,
        'unchanged': unchanged,
        'removed': removed,
        'skipped': skipped,
        'backend': backend,
    }
