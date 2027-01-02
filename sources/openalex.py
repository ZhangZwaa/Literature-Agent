import json, urllib.parse
from .common import http_text, split_structured_query, institution_aliases

BASE='https://api.openalex.org'

def _get(path, params):
    params={k:v for k,v in params.items() if v not in (None,'',[])}
    return json.loads(http_text(BASE+path+'?'+urllib.parse.urlencode(params),headers={'Accept':'application/json'},timeout=25))

def _abstract(inv):
    if not isinstance(inv,dict): return ''
    words=[]
    for w,poses in inv.items():
        for p in poses or []: words.append((int(p),w))
    words.sort()
    return ' '.join(w for _,w in words)

def _norm_orcid(x):
    x=str(x or '').strip().lower().replace('https://orcid.org/','')
    return x

def _resolve_author(spec):
    orcids=spec.get('orcids') or []
    if orcids:
        oid=_norm_orcid(orcids[0])
        try:
            d=_get('/authors',{'filter':'orcid:https://orcid.org/'+oid,'per-page':5})
            if d.get('results'): return d['results'][0]
        except Exception: pass
    names=spec.get('authors') or []
    if not names:return None
    d=_get('/authors',{'search':names[0],'per-page':10})
    rows=d.get('results') or []
    if not rows:return None
    inst_terms=[]
    for x in spec.get('institutions') or []: inst_terms += institution_aliases(x)
    def score(a):
        s=0; dn=str(a.get('display_name') or '').lower(); want=names[0].lower()
        if dn==want:s+=20
        elif want in dn or dn in want:s+=8
        ao=_norm_orcid(a.get('orcid'))
        if orcids and ao==_norm_orcid(orcids[0]):s+=100
        blob=' '.join(str(i.get('display_name') or '') for i in (a.get('last_known_institutions') or [])).lower()
        if any(t.lower() in blob for t in inst_terms):s+=30
        return s
    rows.sort(key=score,reverse=True)
    return rows[0]


def resolve_author_identity(query):
    """Resolve a target author without degrading an explicit ORCID to a name search."""
    spec=split_structured_query(query)
    author=_resolve_author(spec)
    if not author:
        return {'resolved':False,'spec':spec,'author':None,'work_keys':set()}
    aid=str(author.get('id') or '').rsplit('/',1)[-1]
    work_keys=set()
    if aid:
        try:
            cursor='*'
            for _ in range(5):
                data=_get('/works',{'filter':'authorships.author.id:'+aid,'per-page':100,'cursor':cursor,'select':'id,doi,display_name,publication_year'})
                for w in data.get('results') or []:
                    doi=str(w.get('doi') or '').lower().replace('https://doi.org/','').strip()
                    if doi: work_keys.add(('doi',doi))
                    title=' '.join(str(w.get('display_name') or '').lower().split())
                    year=str(w.get('publication_year') or '')
                    if title: work_keys.add(('title-year',title,year))
                nxt=(data.get('meta') or {}).get('next_cursor')
                if not nxt or nxt==cursor: break
                cursor=nxt
        except Exception:
            pass
    return {'resolved':True,'spec':spec,'author':author,'openalex_author_id':aid,'work_keys':work_keys}

def candidate_matches_identity(row, identity):
    """Confirm a cross-source paper against a resolved OpenAlex author work set.

    A work returned directly from the resolved OpenAlex author-id filter carries
    authoritative provenance and must not be rejected just because a secondary
    DOI/title matcher is incomplete.
    """
    if not identity or not identity.get('resolved'): return True
    aid=str(identity.get('openalex_author_id') or '')
    if row.get('identity_confirmed_by')=='openalex_author_id' and str(row.get('resolved_author_id') or '')==aid:
        return True
    keys=identity.get('work_keys') or set()
    doi=str(row.get('doi') or '').lower().replace('https://doi.org/','').strip()
    if doi and ('doi',doi) in keys: return True
    title=' '.join(str(row.get('title') or '').lower().split())
    year=str(row.get('year') or '')
    return bool(title and ('title-year',title,year) in keys)

def _format_work(w):
    doi = str(w.get('doi') or '').replace('https://doi.org/', '').strip()
    ids = w.get('ids') or {}
    pmid_raw = str(ids.get('pmid') or '')
    pmid = pmid_raw.rstrip('/').rsplit('/', 1)[-1] if pmid_raw else ''
    if pmid and not pmid.isdigit():
        pmid = ''
    pmcid_raw = str(ids.get('pmcid') or '')
    pmcid = pmcid_raw.rstrip('/').rsplit('/', 1)[-1].upper() if pmcid_raw else ''
    authors = []
    aff = []
    for au in w.get('authorships') or []:
        nm = ((au.get('author') or {}).get('display_name') or '').strip()
        if nm:
            authors.append(nm)
        for ins in au.get('institutions') or []:
            nm2 = str(ins.get('display_name') or '').strip()
            if nm2 and nm2 not in aff:
                aff.append(nm2)
    loc = w.get('primary_location') or {}
    src = loc.get('source') or {}
    wid = str(w.get('id') or '').rsplit('/', 1)[-1]
    return {
        'source': 'openalex',
        'external_id': wid,
        'title': w.get('display_name') or w.get('title') or '',
        'abstract': _abstract(w.get('abstract_inverted_index')),
        'year': str(w.get('publication_year') or ''),
        'doi': doi,
        'pmid': pmid,
        'pmcid': pmcid,
        'authors': authors[:20],
        'affiliations': aff[:20],
        'journal': src.get('display_name') or '',
        'url': (f'https://doi.org/{doi}' if doi else str(w.get('id') or '')),
        'openalex_id': str(w.get('id') or ''),
        'cited_by_count': int(w.get('cited_by_count') or 0),
        'referenced_works': [str(r) for r in (w.get('referenced_works') or []) if r],
    }


def search(query, max_results=25, policy=None, since=None, category='research', sort_mode='latest'):
    spec = split_structured_query(query)
    filters = []
    author = _resolve_author(spec)
    if author and author.get('id'):
        filters.append('authorships.author.id:' + author['id'].rsplit('/', 1)[-1])
    if spec.get('year_from'):
        filters.append('from_publication_date:' + spec['year_from'] + '-01-01')
        filters.append('to_publication_date:' + spec['year_to'] + '-12-31')
    sm = str(sort_mode or 'latest').strip().lower()
    if sm == 'reviews' or str(category or '').lower() == 'review':
        filters.append('type:review')
    sort_expr = 'cited_by_count:desc' if sm == 'foundational' else 'publication_date:desc'
    params = {'per-page': min(int(max_results), 100), 'sort': sort_expr}
    if filters:
        params['filter'] = ','.join(filters)
    search_bits = []
    search_bits += spec.get('titles') or []
    if spec.get('topic'):
        search_bits.append(spec['topic'])
    # If author could not be resolved, retain the name in broad search rather than returning nothing.
    if not author:
        search_bits += spec.get('authors') or []
    if spec.get('institutions') and not author:
        search_bits += spec.get('institutions') or []
    if search_bits:
        params['search'] = ' '.join(search_bits)
    if not params.get('filter') and not params.get('search'):
        return []
    data = _get('/works', params)
    out = []
    for w in data.get('results') or []:
        row = _format_work(w)
        if author and author.get('id'):
            row['identity_confirmed_by'] = 'openalex_author_id'
            row['resolved_author_id'] = str(author.get('id') or '').rsplit('/', 1)[-1]
        out.append(row)
    return out


def fetch_work_by_identifiers(doi='', pmid='', arxiv_id='', title='', http_get=None):
    """Resolve one OpenAlex work record by DOI, PMID, or title."""
    getter = http_get if callable(http_get) else _get
    doi_clean = str(doi or '').strip().lower().replace('https://doi.org/', '').replace('http://doi.org/', '')
    if doi_clean:
        try:
            d = getter('/works/https://doi.org/' + urllib.parse.quote(doi_clean, safe=''), {})
            if isinstance(d, dict) and d.get('id'):
                return d
        except Exception:
            pass
    pmid_clean = str(pmid or '').strip()
    if pmid_clean.isdigit():
        try:
            d = getter('/works/pmid:' + pmid_clean, {})
            if isinstance(d, dict) and d.get('id'):
                return d
        except Exception:
            pass
    arxiv_clean = str(arxiv_id or '').strip()
    if arxiv_clean and not doi_clean:
        try:
            d = getter('/works/https://doi.org/' + urllib.parse.quote('10.48550/arXiv.' + arxiv_clean, safe=''), {})
            if isinstance(d, dict) and d.get('id'):
                return d
        except Exception:
            pass
    title_clean = str(title or '').strip()
    if title_clean:
        try:
            d = getter('/works', {'search': title_clean, 'per-page': 3})
            want = ' '.join(title_clean.lower().split())
            for w in (d.get('results') or []):
                got = ' '.join(str(w.get('display_name') or '').lower().split())
                if got == want or (len(want) >= 16 and (want in got or got in want)):
                    return w
        except Exception:
            pass
    return None


def fetch_citations(meta, sort='citations', limit=30, http_get=None):
    """Fetch OpenAlex References and Cited-by papers for one work. Zero LLM calls."""
    getter = http_get if callable(http_get) else _get
    lim = max(1, min(50, int(limit or 30)))
    sort_key = 'cited_by_count:desc' if str(sort or 'citations').lower() != 'year' else 'publication_date:desc'
    work = fetch_work_by_identifiers(
        doi=meta.get('doi', ''),
        pmid=meta.get('pmid', ''),
        arxiv_id=meta.get('arxiv_id', ''),
        title=meta.get('title', ''),
        http_get=getter,
    )
    if not work:
        return {'resolved': False, 'work': None, 'references': [], 'cited_by': []}

    wid = str(work.get('id') or '').rstrip('/').rsplit('/', 1)[-1]
    ref_ids = []
    for ref_url in work.get('referenced_works') or []:
        rid = str(ref_url or '').rstrip('/').rsplit('/', 1)[-1]
        if rid.startswith('W'):
            ref_ids.append(rid)

    references = []
    if ref_ids:
        try:
            batch = ref_ids[: min(50, max(lim, 25))]
            d = getter('/works', {'filter': 'openalex:' + '|'.join(batch), 'per-page': len(batch)})
            references = [_format_work(w) for w in (d.get('results') or [])]
            if str(sort or 'citations').lower() == 'year':
                references.sort(key=lambda r: (int(r.get('year') or 0) if str(r.get('year') or '').isdigit() else 0, int(r.get('cited_by_count') or 0)), reverse=True)
            else:
                references.sort(key=lambda r: (int(r.get('cited_by_count') or 0), int(r.get('year') or 0) if str(r.get('year') or '').isdigit() else 0), reverse=True)
            references = references[:lim]
        except Exception:
            references = []

    cited_by = []
    if wid:
        try:
            d = getter('/works', {'filter': f'cites:{wid}', 'sort': sort_key, 'per-page': lim})
            cited_by = [_format_work(w) for w in (d.get('results') or [])]
        except Exception:
            cited_by = []

    return {
        'resolved': True,
        'work': {
            'openalex_id': str(work.get('id') or ''),
            'title': work.get('display_name') or meta.get('title') or '',
            'year': str(work.get('publication_year') or ''),
            'cited_by_count': int(work.get('cited_by_count') or 0),
        },
        'references': references,
        'cited_by': cited_by,
    }


def find_missing_milestones(items_meta, library_dois=None, library_titles=None, min_overlap=2, limit=12, http_get=None):
    """Deterministic co-citation scan returning deduplicated foundational papers missing from the library."""
    import re

    def _nt(t):
        return re.sub(r'[^a-z0-9]+', ' ', str(t or '').lower()).strip()

    getter = http_get if callable(http_get) else _get
    known_dois = {str(d).lower().replace('https://doi.org/', '').strip() for d in (library_dois or set()) if d}
    known_titles = {_nt(t) for t in (library_titles or set()) if t}
    for m in items_meta or []:
        if m.get('doi'):
            known_dois.add(str(m['doi']).lower().replace('https://doi.org/', '').strip())
        if m.get('title'):
            known_titles.add(_nt(m['title']))

    wid_seeds = {}
    for seed_idx, m in enumerate(items_meta or []):
        w = fetch_work_by_identifiers(
            doi=m.get('doi', ''),
            pmid=m.get('pmid', ''),
            arxiv_id=m.get('arxiv_id', ''),
            title=m.get('title', ''),
            http_get=getter,
        )
        if not w:
            continue
        for ref_url in w.get('referenced_works') or []:
            rid = str(ref_url or '').rstrip('/').rsplit('/', 1)[-1]
            if rid.startswith('W'):
                wid_seeds.setdefault(rid, set()).add(seed_idx)

    min_ov = max(1, int(min_overlap or 2))
    # Fetch candidates meeting min_overlap plus top singletons when deduplication may push overlap >= min_overlap.
    ranked_wids = sorted(wid_seeds.items(), key=lambda kv: len(kv[1]), reverse=True)
    top_ids = [wid for wid, seeds in ranked_wids if len(seeds) >= min_ov][:60]
    if not top_ids:
        return []
    # Include extra referenced works if needed so duplicate editions cited by distinct seeds can merge cleanly.
    fetch_ids = list(top_ids)
    for wid, seeds in ranked_wids:
        if wid in fetch_ids or len(fetch_ids) >= 45:
            continue
        fetch_ids.append(wid)

    try:
        d = getter('/works', {'filter': 'openalex:' + '|'.join(fetch_ids[:45]), 'per-page': min(50, len(fetch_ids))})
        works = d.get('results') or []
    except Exception:
        return []

    def _canon_rank(row):
        yr_str = str(row.get('year') or '')
        yr_num = int(yr_str[:4]) if yr_str[:4].isdigit() else 9999
        return (int(row.get('cited_by_count') or 0), -yr_num, 1 if row.get('doi') else 0)

    merged = {}
    for w in works:
        row = _format_work(w)
        wid = row['external_id']
        doi = str(row.get('doi') or '').lower().strip()
        nt = _nt(row.get('title'))
        if (doi and doi in known_dois) or (nt and nt in known_titles):
            continue
        group_key = nt or wid
        seeds = set(wid_seeds.get(wid) or ())
        if group_key not in merged:
            merged[group_key] = {'row': row, 'seeds': seeds}
        else:
            merged[group_key]['seeds'].update(seeds)
            if _canon_rank(row) > _canon_rank(merged[group_key]['row']):
                merged[group_key]['row'] = row

    out = []
    for entry in merged.values():
        ov = len(entry['seeds'])
        if ov < min_ov:
            continue
        row = entry['row']
        row['overlap_count'] = ov
        out.append(row)
    out.sort(key=lambda r: (r['overlap_count'], r['cited_by_count']), reverse=True)
    return out[: max(1, int(limit or 12))]
