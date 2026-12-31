import json,urllib.parse
from .common import http_text,effective_since,split_structured_query,institution_aliases

def search(query,max_results=25,policy=None,since=None,category='research'):
    policy=policy or {}; ep=policy.get('europe_pmc') or {}; spec=split_structured_query(query); parts=[]
    if spec['topic']:parts.append('('+spec['topic']+')')
    parts += ['AUTH:"'+a.replace('"','')+'"' for a in spec['authors']]
    parts += ['TITLE:"'+t.replace('"','')+'"' for t in spec['titles']]
    
    for x in spec['institutions']:
        aliases=institution_aliases(x)
        if aliases: parts.append('('+' OR '.join('AFFILIATION:"'+a.replace('\"','')+'"' for a in aliases)+')')
    if spec['year_from']:parts.append(f'FIRST_PDATE:[{spec["year_from"]}-01-01 TO {spec["year_to"]}-12-31]')
    q=' AND '.join(parts)
    dt=effective_since(since,ep.get('date_window_days',0))
    if dt:q+=((' AND ' if q else '')+f'FIRST_PDATE:[{dt.strftime("%Y-%m-%d")} TO 3000-12-31]')
    if policy.get('require_open_access'):q+=((' AND ' if q else '')+'OPEN_ACCESS:Y')
    if category=='review':q+=((' AND ' if q else '')+'(PUB_TYPE:"review" OR PUB_TYPE:"systematic review" OR PUB_TYPE:"meta-analysis")')
    if not q:return []
    data=json.loads(http_text('https://www.ebi.ac.uk/europepmc/webservices/rest/search?'+urllib.parse.urlencode({'query':q,'format':'json','pageSize':max_results,'sort':'FIRST_PDATE_D desc'}))); out=[]
    for r in data.get('resultList',{}).get('result',[]):
        eid=r.get('pmid') or r.get('pmcid') or r.get('id') or ''; out.append({'source':'europe_pmc','external_id':eid,'title':r.get('title',''),'abstract':r.get('abstractText','') or '','year':str(r.get('pubYear','') or ''),'doi':r.get('doi','') or '','authors':[x.strip() for x in (r.get('authorString','') or '').split(',') if x.strip()][:12],'journal':r.get('journalTitle','') or '','is_open_access':str(r.get('isOpenAccess','')).lower()=='y','url':('https://europepmc.org/article/MED/'+eid if eid else '')})
    return out
