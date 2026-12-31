import json, urllib.parse, urllib.request, re
UA='Literature-Agent/1.12 (personal scholarly search)'
def search(query,max_results=25,policy=None,since=None,category='mixed'):
    q=re.sub(r'\b(?:author|institution|affiliation|orcid|grant|pmid|pmcid|doi|year)\s*:\s*(?:"[^"]+"|[^\s()]+)',' ',str(query or ''),flags=re.I)
    q=re.sub(r'\b(?:AND|OR|NOT)\b',' ',q,flags=re.I); q=re.sub(r'\s+',' ',q).strip(' ()"')
    if not q:return []
    params=urllib.parse.urlencode({'query.bibliographic':q,'rows':max(1,min(int(max_results),50)),'sort':'published','order':'desc','select':'DOI,title,author,published-online,published-print,container-title,URL,abstract,type'})
    req=urllib.request.Request('https://api.crossref.org/works?'+params,headers={'User-Agent':UA,'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=20) as r:data=json.loads(r.read().decode('utf-8'))
    out=[]
    for x in (data.get('message') or {}).get('items') or []:
        title=' '.join(x.get('title') or [])
        authors=[' '.join(z for z in (a.get('given',''),a.get('family','')) if z).strip() for a in x.get('author') or []]
        date=x.get('published-online') or x.get('published-print') or {}; parts=((date.get('date-parts') or [[]])[0]); published='-'.join(str(v).zfill(2) for v in parts) if parts else ''
        out.append({'source':'crossref','external_id':str(x.get('DOI') or ''),'title':title,'abstract':re.sub(r'<[^>]+>',' ',str(x.get('abstract') or '')),'year':str(parts[0]) if parts else '','published':published,'doi':str(x.get('DOI') or ''),'authors':[a for a in authors if a],'journal':' '.join(x.get('container-title') or []),'url':str(x.get('URL') or '')})
    return out
