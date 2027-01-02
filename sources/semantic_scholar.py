import json, os, urllib.parse, urllib.request, urllib.error, re, time

UA = 'Literature-Agent/2.5.0 (personal scholarly search)'
_COOLDOWN_UNTIL = 0.0


def cooldown_remaining():
    return max(0, int(_COOLDOWN_UNTIL - time.time()))


def search(query, max_results=25, policy=None, since=None, category='mixed', sort_mode='latest'):
    global _COOLDOWN_UNTIL
    if time.time() < _COOLDOWN_UNTIL:
        return []
    q = re.sub(r'\b(?:author|institution|affiliation|orcid|grant|pmid|pmcid|doi|year)\s*:\s*(?:"[^"]+"|[^\s()]+)', ' ', str(query or ''), flags=re.I)
    q = re.sub(r'\b(?:AND|OR|NOT)\b', ' ', q, flags=re.I)
    q = re.sub(r'\s+', ' ', q).strip(' ()"')
    if not q:
        return []
    params = urllib.parse.urlencode({
        'query': q,
        'limit': max(1, min(int(max_results), 40)),
        'fields': 'paperId,title,abstract,year,publicationDate,authors,venue,url,externalIds,citationCount',
    })
    hdrs = {'User-Agent': UA, 'Accept': 'application/json'}
    s2_val = os.getenv('SEMANTIC_SCHOLAR_API_KEY', '').strip()
    if s2_val:
        hdrs['x-api-key'] = s2_val
    req = urllib.request.Request('https://api.semanticscholar.org/graph/v1/paper/search?' + params, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            retry = exc.headers.get('Retry-After') if exc.headers else None
            try:
                seconds = max(60, min(3600, int(retry)))
            except Exception:
                seconds = 600
            _COOLDOWN_UNTIL = time.time() + seconds
            if not s2_val:
                return []
        raise
    out = []
    for x in data.get('data') or []:
        ids = x.get('externalIds') or {}
        ids = ids if isinstance(ids, dict) else {}
        doi = str(ids.get('DOI') or '')
        out.append({
            'source': 'semantic_scholar',
            'external_id': str(x.get('paperId') or ''),
            'title': str(x.get('title') or ''),
            'abstract': str(x.get('abstract') or ''),
            'year': str(x.get('year') or ''),
            'published': str(x.get('publicationDate') or ''),
            'doi': doi,
            'authors': [str(a.get('name') or '') for a in x.get('authors') or [] if a.get('name')],
            'journal': str(x.get('venue') or ''),
            'url': str(x.get('url') or ''),
            'cited_by_count': int(x.get('citationCount') or 0),
        })
    if str(sort_mode or 'latest').strip().lower() == 'foundational':
        out.sort(key=lambda r: int(r.get('cited_by_count') or 0), reverse=True)
    return out
