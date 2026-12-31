import json, math
from .local_store import conn
MODEL_NAME='sentence-transformers/all-MiniLM-L6-v2'
_model=None

def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model=SentenceTransformer(MODEL_NAME)
    return _model

def embed_text(text):
    return _get_model().encode([text], normalize_embeddings=True)[0].tolist()

def index_paper(item_key, text):
    vec=embed_text(text[:12000])
    with conn() as c:
        c.execute('UPDATE papers SET embedding_model=?, embedding_json=? WHERE item_key=?',(MODEL_NAME,json.dumps(vec),item_key))
    return len(vec)

def related_local(item_key, limit=20):
    with conn() as c:
        target=c.execute('SELECT embedding_json FROM papers WHERE item_key=?',(item_key,)).fetchone()
        if not target or not target['embedding_json']: return []
        tv=json.loads(target['embedding_json'])
        rows=c.execute('SELECT item_key,title,embedding_json FROM papers WHERE item_key<>? AND embedding_json IS NOT NULL',(item_key,)).fetchall()
    out=[]
    for r in rows:
        v=json.loads(r['embedding_json'])
        score=sum(a*b for a,b in zip(tv,v))
        out.append({'key':r['item_key'],'title':r['title'],'similarity':score})
    return sorted(out,key=lambda x:x['similarity'],reverse=True)[:limit]

def sync_cache_index(cache):
    """Incrementally keep the local semantic index aligned with dashboard cache. Zero LLM calls."""
    import hashlib
    items=(cache.get('items') or {}) if isinstance(cache,dict) else {}
    indexed=0; unchanged=0; removed=0; skipped=0
    live=set()
    with conn() as c:
        for key,d in items.items():
            title=str(d.get('title') or ''); abstract=str(d.get('abstract') or '')
            tags=d.get('tags') or []; tagtext=' '.join((x.get('tag','') if isinstance(x,dict) else str(x)) for x in tags)
            authortext=' '.join((a.get('name','') if isinstance(a,dict) else str(a)) for a in (d.get('authors') or []))
            text=(title+'\n'+authortext+'\n'+abstract+'\n'+tagtext).strip(); live.add(str(key))
            if not key or not text: skipped+=1; continue
            h=hashlib.sha256(text.encode('utf-8','ignore')).hexdigest()
            kv='embedding_hash:'+str(key); old=c.execute('SELECT value FROM kv WHERE key=?',(kv,)).fetchone()
            if old and old['value']==h:
                unchanged+=1; continue
            # index_paper uses its own short transaction; do it after this connection releases the row state.
            c.execute('INSERT INTO papers(item_key,doi,title,abstract,record_text,analyzed_at,analysis_version) VALUES(?,?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET doi=excluded.doi,title=excluded.title,abstract=excluded.abstract,analysis_version=excluded.analysis_version',(str(key),d.get('doi',''),title,abstract,'','', '1.8.7-local'))
            vec=embed_text(text[:12000])
            c.execute('UPDATE papers SET embedding_model=?, embedding_json=? WHERE item_key=?',(MODEL_NAME,json.dumps(vec),str(key)))
            c.execute('INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(kv,h)); indexed+=1
        rows=c.execute("SELECT key FROM kv WHERE key LIKE 'embedding_hash:%'").fetchall()
        for r in rows:
            item_key=r['key'].split(':',1)[1]
            if item_key not in live:
                c.execute('DELETE FROM kv WHERE key=?',(r['key'],)); c.execute('DELETE FROM papers WHERE item_key=?',(item_key,)); removed+=1
    return {'indexed':indexed,'unchanged':unchanged,'removed':removed,'skipped':skipped}
