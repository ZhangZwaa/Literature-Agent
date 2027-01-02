import hashlib
import json
import math
import threading
import urllib.error
from datetime import datetime
from pathlib import Path

from .local_store import conn

MODEL_NAME = 'sentence-transformers/all-MiniLM-L6-v2'
_BASE_DIR = Path(__file__).resolve().parent.parent
_LOCAL_LLM_FILE = _BASE_DIR / 'user' / 'local_llm.json'
_LOG_FILE = _BASE_DIR / 'agent.log'
_model = None
_st_unavailable = False
_embed_write_lock = threading.Lock()


def _log_embed_error(message):
    try:
        with _LOG_FILE.open('a', encoding='utf-8') as f:
            f.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] EMBEDDING ERROR: {message}\n")
    except Exception:
        pass


def normalize_embedding_model_id(provider, emb_model):
    """Build a canonical model identifier matching e.g. 'bge-m3' and 'bge-m3:latest'."""
    prov = str(provider or 'ollama').strip().lower()
    raw = str(emb_model or '').strip()
    if not raw:
        return ''
    if prov == 'ollama':
        from .local_llm import normalize_ollama_model_name
        raw = normalize_ollama_model_name(raw, prov)
    return f"{prov}:{raw}"


def _canonicalize_stored_model_id(model_id):
    s = str(model_id or '').strip()
    if ':' not in s:
        return s
    prov, rest = s.split(':', 1)
    if prov.lower() == 'ollama':
        return normalize_embedding_model_id(prov, rest)
    return s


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
            prov = str(merged.get('provider') or 'ollama').strip().lower()
            model_id = normalize_embedding_model_id(prov, emb_model)

            def _ollama_embed(text):
                return client.embed_text(text, model=emb_model)

            return model_id, _ollama_embed
        except Exception as exc:
            _log_embed_error(f"Could not initialize embedding client for {emb_model}: {type(exc).__name__}: {exc}")
    st = _get_model()
    if st is not None:
        return MODEL_NAME, (lambda text: st.encode([str(text or '')], normalize_embeddings=True)[0].tolist())
    return None, None


def _is_fatal_backend_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (401, 403, 404, 502, 503, 504)
    if isinstance(exc, (urllib.error.URLError, ConnectionError, TimeoutError, OSError)):
        return True
    cause = getattr(exc, '__cause__', None)
    if isinstance(cause, urllib.error.HTTPError):
        return cause.code in (401, 403, 404, 502, 503, 504)
    if isinstance(cause, (urllib.error.URLError, ConnectionError, TimeoutError, OSError)):
        return True
    return False


def _embed_with_truncation(fn, text):
    """Embed text with progressive truncation fallback on context-length/400 errors."""
    raw = str(text or '')
    last_exc = None
    for cap in (12000, 4000, 1500):
        chunk = raw[:cap]
        if not chunk:
            break
        try:
            vec = fn(chunk)
            if vec:
                return vec
            last_exc = RuntimeError('Empty embedding vector returned')
        except Exception as exc:
            last_exc = exc
            if _is_fatal_backend_error(exc):
                raise
            # Retry shorter chunk for likely context-length / HTTP 400 rejections.
            if cap > 1500 and (
                '400' in str(exc)
                or 'context' in str(exc).lower()
                or 'length' in str(exc).lower()
                or isinstance(exc, urllib.error.HTTPError)
            ):
                continue
            raise
    if last_exc is not None:
        raise last_exc
    return []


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
    return _embed_with_truncation(fn, str(text or '')[:12000]), model_id


def index_paper(item_key, text, local_llm_cfg=None, db_path=None):
    vec, model_id = embed_text(str(text or '')[:12000], local_llm_cfg=local_llm_cfg)
    with _embed_write_lock:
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
        tmodel = _canonicalize_stored_model_id(target['embedding_model'] or '')
        tv = json.loads(target['embedding_json'])
        rows = c.execute(
            'SELECT item_key, title, embedding_model, embedding_json FROM papers WHERE item_key<>? AND embedding_json IS NOT NULL',
            (item_key,),
        ).fetchall()
    out = []
    for r in rows:
        if tmodel and _canonicalize_stored_model_id(r['embedding_model'] or '') != tmodel:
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


def compute_pairwise_cohesion(item_keys, db_path=None):
    """Compute pairwise cosine cohesion among selected items using stored local embeddings."""
    keys = [str(k).strip() for k in (item_keys or []) if str(k or '').strip()]
    if len(keys) < 3:
        return {'available': False, 'model': '', 'paper_count': 0, 'mean_pairwise': 0.0, 'per_paper': {}, 'low_overlap_keys': []}
    placeholders = ','.join('?' for _ in keys)
    with conn(db_path) as c:
        rows = c.execute(
            f'SELECT item_key, embedding_model, embedding_json FROM papers '
            f'WHERE item_key IN ({placeholders}) AND embedding_json IS NOT NULL',
            keys,
        ).fetchall()
    by_model = {}
    for r in rows:
        m = _canonicalize_stored_model_id(r['embedding_model'] or '')
        try:
            v = json.loads(r['embedding_json'])
        except Exception:
            continue
        if not isinstance(v, list) or not v:
            continue
        norm = math.sqrt(sum(float(x) * float(x) for x in v))
        if norm <= 0:
            continue
        unit = [float(x) / norm for x in v]
        by_model.setdefault((m, len(unit)), []).append((str(r['item_key']), unit))
    if not by_model:
        return {'available': False, 'model': '', 'paper_count': 0, 'mean_pairwise': 0.0, 'per_paper': {}, 'low_overlap_keys': []}
    (dom_model, _dim), vecs = max(by_model.items(), key=lambda kv: len(kv[1]))
    if len(vecs) < 3:
        return {'available': False, 'model': dom_model, 'paper_count': len(vecs), 'mean_pairwise': 0.0, 'per_paper': {}, 'low_overlap_keys': []}

    n = len(vecs)
    pair_scores = []
    per_paper = {}
    means = []
    for i in range(n):
        ki, vi = vecs[i]
        sims = []
        for j in range(n):
            if i == j:
                continue
            _kj, vj = vecs[j]
            sc = _cosine_dot(vi, vj)
            sims.append(sc)
            if i < j:
                pair_scores.append(sc)
        mean_s = sum(sims) / len(sims) if sims else 0.0
        max_s = max(sims) if sims else 0.0
        means.append(mean_s)
        per_paper[ki] = {'mean': round(mean_s, 4), 'max': round(max_s, 4)}

    sorted_means = sorted(means)
    median_mean = sorted_means[len(sorted_means) // 2]
    low_overlap = []
    for k, st in per_paper.items():
        if (st['mean'] < 0.42 and st['max'] < 0.50) or (n >= 4 and st['max'] < median_mean - 0.14):
            low_overlap.append(k)

    overall_mean = sum(pair_scores) / len(pair_scores) if pair_scores else 0.0
    return {
        'available': True,
        'model': dom_model,
        'paper_count': n,
        'mean_pairwise': round(overall_mean, 4),
        'min_pairwise': round(min(pair_scores), 4) if pair_scores else 0.0,
        'max_pairwise': round(max(pair_scores), 4) if pair_scores else 0.0,
        'per_paper': per_paper,
        'low_overlap_keys': low_overlap,
    }


def search_local_embeddings(query, candidate_keys=None, limit=40, local_llm_cfg=None, db_path=None):
    """Compute cosine similarity against stored vectors of the active local embedding model."""
    q = str(query or '').strip()
    if not q:
        return {}
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    if fn is None or not model_id:
        return {}
    try:
        qv = _embed_with_truncation(fn, q[:4000])
    except Exception as exc:
        _log_embed_error(f"Query embedding failed ({model_id}): {type(exc).__name__}: {exc}")
        return {}
    if not qv:
        return {}

    allowed = set(str(k) for k in candidate_keys) if candidate_keys is not None else None
    with conn(db_path) as c:
        rows = c.execute(
            'SELECT item_key, embedding_model, embedding_json FROM papers WHERE embedding_json IS NOT NULL'
        ).fetchall()
    scored = []
    for r in rows:
        ik = str(r['item_key'])
        if allowed is not None and ik not in allowed:
            continue
        if _canonicalize_stored_model_id(r['embedding_model'] or '') != model_id:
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
        qv = _embed_with_truncation(fn, q[:4000])
    except Exception as exc:
        _log_embed_error(f"Rerank query embedding failed ({model_id}): {type(exc).__name__}: {exc}")
        return None
    if not qv:
        return None
    scores = []
    for t in texts:
        try:
            tv = _embed_with_truncation(fn, str(t or '')[:4000])
            scores.append(_cosine_dot(qv, tv) if tv and len(tv) == len(qv) else 0.0)
        except Exception as exc:
            _log_embed_error(f"Rerank text embedding failed ({model_id}): {type(exc).__name__}: {exc}")
            scores.append(0.0)
    return scores


def ensure_scope_embeddings(cache, candidate_keys=None, local_llm_cfg=None, db_path=None, max_backfill=60):
    """Lazily backfill missing or stale-model embeddings for papers in scope before retrieval."""
    items = (cache.get('items') or {}) if isinstance(cache, dict) else {}
    if not items:
        return {'backfilled': 0, 'backend': 'bm25_only'}
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    if fn is None or not model_id:
        return {'backfilled': 0, 'backend': 'bm25_only'}

    scope = [str(k) for k in candidate_keys if str(k) in items] if candidate_keys is not None else list(items.keys())
    if not scope:
        return {'backfilled': 0, 'backend': model_id}

    with conn(db_path) as c:
        existing = {
            str(r['item_key']): (_canonicalize_stored_model_id(r['embedding_model'] or ''), bool(r['embedding_json']))
            for r in c.execute('SELECT item_key, embedding_model, embedding_json FROM papers').fetchall()
        }
    stale = []
    for k in scope:
        m_id, has_vec = existing.get(k, ('', False))
        if not has_vec or m_id != model_id:
            stale.append(k)
    if not stale:
        return {'backfilled': 0, 'backend': model_id}

    stats = sync_cache_index(
        cache,
        local_llm_cfg=local_llm_cfg,
        db_path=db_path,
        only_keys=stale[: max(1, int(max_backfill))],
    )
    return {'backfilled': stats.get('indexed', 0), 'backend': stats.get('backend', model_id), 'errors': stats.get('errors', 0)}


def sync_cache_index(cache, local_llm_cfg=None, db_path=None, only_keys=None):
    """Incrementally keep the local semantic index aligned with cache, Research Cards, and My Notes."""
    items = (cache.get('items') or {}) if isinstance(cache, dict) else {}
    subset = {str(k) for k in only_keys} if only_keys is not None else None
    model_id, fn = _resolve_embedder(local_llm_cfg=local_llm_cfg)
    backend = model_id or 'bm25_only'
    indexed = 0
    unchanged = 0
    removed = 0
    skipped = 0
    errors = 0
    last_error = ''
    embed_failed = False
    live = set()

    with _embed_write_lock:
        with conn(db_path) as c:
            paper_states = {
                str(r['item_key']): (_canonicalize_stored_model_id(r['embedding_model'] or ''), bool(r['embedding_json']))
                for r in c.execute('SELECT item_key, embedding_model, embedding_json FROM papers').fetchall()
            }
            for key, d in items.items():
                skey = str(key or '').strip()
                if not skey:
                    skipped += 1
                    continue
                live.add(skey)
                if subset is not None and skey not in subset:
                    continue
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
                    (skey, d.get('doi', ''), title, abstract, text[:12000], '', '2.4.3-local'),
                )

                if fn is None or embed_failed:
                    continue

                h = hashlib.sha256((model_id + '\n' + text).encode('utf-8', 'ignore')).hexdigest()
                kv = 'embedding_hash:' + skey
                old = c.execute('SELECT value FROM kv WHERE key=?', (kv,)).fetchone()
                stored_model, has_vec = paper_states.get(skey, ('', False))
                if old and old['value'] == h and has_vec and stored_model == model_id:
                    unchanged += 1
                    continue
                try:
                    vec = _embed_with_truncation(fn, text)
                    if not vec:
                        errors += 1
                        last_error = f'Empty embedding vector for {skey}'
                        _log_embed_error(last_error)
                        continue
                    c.execute(
                        'UPDATE papers SET embedding_model=?, embedding_json=? WHERE item_key=?',
                        (model_id, json.dumps(vec), skey),
                    )
                    c.execute(
                        'INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                        (kv, h),
                    )
                    paper_states[skey] = (model_id, True)
                    indexed += 1
                except Exception as exc:
                    errors += 1
                    last_error = f'{type(exc).__name__}: {exc}'
                    _log_embed_error(f"Item {skey} ({model_id}): {last_error}")
                    if _is_fatal_backend_error(exc):
                        embed_failed = True
                        backend = 'bm25_only'

            if subset is None:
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
        'errors': errors,
        'last_error': last_error,
        'backend': backend,
    }
