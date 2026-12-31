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

def search(query,max_results=25,policy=None,since=None,category='research'):
    spec=split_structured_query(query); filters=[]; author=_resolve_author(spec)
    if author and author.get('id'): filters.append('authorships.author.id:'+author['id'].rsplit('/',1)[-1])
    if spec.get('year_from'):
        filters.append('from_publication_date:'+spec['year_from']+'-01-01'); filters.append('to_publication_date:'+spec['year_to']+'-12-31')
    params={'per-page':min(int(max_results),100),'sort':'publication_date:desc'}
    if filters:params['filter']=','.join(filters)
    search_bits=[]
    search_bits += spec.get('titles') or []
    if spec.get('topic'):search_bits.append(spec['topic'])
    # If author could not be resolved, retain the name in broad search rather than returning nothing.
    if not author: search_bits += spec.get('authors') or []
    if spec.get('institutions') and not author: search_bits += spec.get('institutions') or []
    if search_bits:params['search']=' '.join(search_bits)
    if not params.get('filter') and not params.get('search'):return []
    data=_get('/works',params); out=[]
    for w in data.get('results') or []:
        doi=str(w.get('doi') or '').replace('https://doi.org/','')
        authors=[]; aff=[]
        for au in w.get('authorships') or []:
            nm=((au.get('author') or {}).get('display_name') or '').strip()
            if nm:authors.append(nm)
            for ins in au.get('institutions') or []:
                nm2=str(ins.get('display_name') or '').strip()
                if nm2 and nm2 not in aff:aff.append(nm2)
        loc=w.get('primary_location') or {}; src=loc.get('source') or {}
        row={'source':'openalex','external_id':str(w.get('id') or '').rsplit('/',1)[-1], 'title':w.get('display_name') or w.get('title') or '', 'abstract':_abstract(w.get('abstract_inverted_index')), 'year':str(w.get('publication_year') or ''), 'doi':doi, 'authors':authors[:20], 'affiliations':aff[:20], 'journal':src.get('display_name') or '', 'url':w.get('id') or '', 'openalex_id':w.get('id') or '', 'cited_by_count':w.get('cited_by_count',0)}
        if author and author.get('id'):
            row['identity_confirmed_by']='openalex_author_id'
            row['resolved_author_id']=str(author.get('id') or '').rsplit('/',1)[-1]
        out.append(row)
    return out
