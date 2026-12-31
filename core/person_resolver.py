"""Person resolution for ENTITY_PUBLICATIONS searches.

OpenAlex is used as an entity index, not as ground truth.  Resolution is evidence based:
name + affiliation + research profile + ORCID.  Ambiguous identities are returned as
unresolved instead of silently degrading to a broad paper search.
"""
import json, re, urllib.parse, urllib.request
from difflib import SequenceMatcher

UA='Literature-Agent/1.11 (person resolver)'

def _get(url, timeout=15):
    req=urllib.request.Request(url,headers={'User-Agent':UA,'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))

def _norm(s): return re.sub(r'[^a-z0-9]+',' ',str(s or '').lower()).strip()
def _sim(a,b): return SequenceMatcher(None,_norm(a),_norm(b)).ratio() if a and b else 0.0

def _evidence(plan):
    out={'names':[],'institutions':[],'profiles':[],'orcids':[]}
    for x in (plan or {}).get('items') or []:
        if str(x.get('scope') or '').upper()!='PERSON': continue
        v=str(x.get('value') or '').strip(); role=str(x.get('role') or '').lower(); typ=str(x.get('type') or '').lower()
        if not v: continue
        row={'value':v,'certainty':str(x.get('certainty') or 'LIKELY').upper(),'constraint':str(x.get('constraint') or 'CONTEXT').upper()}
        if typ=='orcid' or re.fullmatch(r'\d{4}-\d{4}-\d{4}-\d{3}[\dXx]',v): out['orcids'].append(row)
        elif role=='identity' or typ in ('name','author','person'): out['names'].append(row)
        elif role=='identity_support' or typ in ('institution','affiliation'): out['institutions'].append(row)
        elif role=='research_profile': out['profiles'].append(row)
    return out

def _author_text(a):
    inst=[]
    for x in (a.get('last_known_institutions') or []): inst += [str(x.get('display_name') or ''),str(x.get('ror') or '')]
    topics=[]
    for x in (a.get('topics') or []): topics.append(str(x.get('display_name') or ''))
    for x in (a.get('x_concepts') or []): topics.append(str(x.get('display_name') or ''))
    return ' '.join(inst), ' '.join(topics)

def _score_author(a, ev):
    score=0.0; detail=[]
    name=str(a.get('display_name') or '')
    if ev['names']:
        best=max(_sim(name,x['value']) for x in ev['names']); certain=any(x['certainty']=='CERTAIN' for x in ev['names'])
        score += best*(48 if certain else 30); detail.append(('name',round(best,3)))
    ids=a.get('ids') or {}; oid=str(ids.get('orcid') or a.get('orcid') or '')
    if ev['orcids']:
        wanted={x['value'].lower() for x in ev['orcids']}; ok=any(v in oid.lower() for v in wanted)
        score += 70 if ok else -80; detail.append(('orcid',ok))
    inst_text,topic_text=_author_text(a)
    if ev['institutions']:
        best=max(max(_sim(x['value'],z) for z in [inst_text]+[q.get('display_name','') for q in (a.get('last_known_institutions') or [])]) for x in ev['institutions'])
        score += best*34; detail.append(('institution',round(best,3)))
    if ev['profiles']:
        vals=[]
        for x in ev['profiles']:
            n=_norm(x['value']); t=_norm(topic_text); vals.append(1.0 if n and n in t else _sim(n,t[:300]))
        best=max(vals or [0]); score += best*18; detail.append(('profile',round(best,3)))
    return score,detail

def resolve_person(plan, timeout=15):
    ev=_evidence(plan)
    # ORCID is the cleanest candidate generator.
    candidates=[]; errors=[]
    try:
        if ev['orcids']:
            oid=ev['orcids'][0]['value']; url='https://api.openalex.org/authors?filter=orcid:'+urllib.parse.quote(oid)+'&per-page=10'
            candidates=(_get(url,timeout).get('results') or [])
        else:
            name=(ev['names'][0]['value'] if ev['names'] else '')
            if not name: return {'resolved':False,'reason':'No person name or ORCID was available','candidates':[],'evidence':ev}
            url='https://api.openalex.org/authors?search='+urllib.parse.quote(name)+'&per-page=15'
            candidates=(_get(url,timeout).get('results') or [])
    except Exception as exc: errors.append(type(exc).__name__+': '+str(exc))
    ranked=[]
    for a in candidates:
        s,d=_score_author(a,ev); ranked.append({'score':round(s,1),'detail':d,'author':a})
    ranked.sort(key=lambda x:x['score'],reverse=True)
    # Require a meaningful lead over the runner-up.  Better to be unresolved than confidently wrong.
    top=ranked[0] if ranked else None; second=ranked[1] if len(ranked)>1 else None
    threshold=58 if ev['orcids'] else (48 if ev['institutions'] else 38)
    margin=7
    resolved=bool(top and top['score']>=threshold and (not second or top['score']-second['score']>=margin))
    return {'resolved':resolved,'reason':('Resolved from multiple identity signals' if resolved else 'Researcher identity is ambiguous or insufficiently supported'),'openalex_author_id':str((top or {}).get('author',{}).get('id') or '').split('/')[-1] if top else '', 'author':(top or {}).get('author') or {},'score':(top or {}).get('score',0),'candidates':[{'id':str(r['author'].get('id') or '').split('/')[-1],'name':r['author'].get('display_name'),'score':r['score'],'institutions':[x.get('display_name') for x in (r['author'].get('last_known_institutions') or [])[:3]]} for r in ranked[:5]],'evidence':ev,'errors':errors}

def _abstract(inv):
    if not isinstance(inv,dict): return ''
    pos=[]
    for word,idxs in inv.items():
        for i in idxs or []: pos.append((int(i),word))
    return ' '.join(w for _,w in sorted(pos))

def fetch_author_works(author_id, limit=50, timeout=20):
    aid=str(author_id or '').split('/')[-1]
    if not aid: return []
    params=urllib.parse.urlencode({'filter':'author.id:'+aid,'sort':'publication_date:desc','per-page':min(max(int(limit),1),100)})
    data=_get('https://api.openalex.org/works?'+params,timeout)
    out=[]
    for w in data.get('results') or []:
        doi=str(w.get('doi') or '').replace('https://doi.org/','')
        authors=[]
        for a in w.get('authorships') or []:
            n=str((a.get('author') or {}).get('display_name') or '')
            if n: authors.append(n)
        loc=w.get('primary_location') or {}; src=loc.get('source') or {}
        out.append({'source':'openalex','external_id':str(w.get('id') or '').split('/')[-1],'openalex_id':str(w.get('id') or ''),'title':w.get('display_name') or w.get('title') or 'Untitled','abstract':_abstract(w.get('abstract_inverted_index')),'year':str(w.get('publication_year') or ''),'published':str(w.get('publication_date') or ''),'doi':doi,'url':str(w.get('doi') or w.get('id') or ''),'journal':str(src.get('display_name') or ''),'authors':authors,'identity_provenance':{'kind':'openalex_author_id','author_id':aid,'confirmed':True}})
    return out
