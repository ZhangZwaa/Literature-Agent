import json,time,urllib.parse,xml.etree.ElementTree as ET
from .common import http_text,effective_since,split_structured_query,institution_aliases

def search(query,max_results=25,policy=None,since=None,category='research'):
    policy=policy or {}; pp=policy.get('pubmed') or {}; spec=split_structured_query(query); topic=spec['topic']; parts=[]
    if topic: parts.append(f'({topic})[Title/Abstract]' if pp.get('use_title_abstract',True) else f'({topic})')
    parts += [f'"{a}"[Author]' for a in spec['authors']]
    parts += [f'"{t}"[Title]' for t in spec['titles']]
    
    for x in spec['institutions']:
        aliases=institution_aliases(x)
        if aliases: parts.append('('+' OR '.join(f'\"{a}\"[Affiliation]' for a in aliases)+')')
    if spec['year_from']:
        parts.append(f'("{spec["year_from"]}/01/01"[Date - Publication] : "{spec["year_to"]}/12/31"[Date - Publication])')
    term=' AND '.join(parts)
    pts=list(pp.get('publication_types') or [])
    if category=='review' and not pts:pts=['Review','Systematic Review','Meta-Analysis']
    if pts:term+=((' AND ' if term else '')+'('+' OR '.join(f'"{x}"[Publication Type]' for x in pts)+')')
    dt=effective_since(since,pp.get('date_window_days',0))
    if dt:term+=((' AND ' if term else '')+f'("{dt.strftime("%Y/%m/%d")}"[Date - Publication] : "3000"[Date - Publication])')
    if not term:return []
    base='https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'; q=urllib.parse.urlencode({'db':'pubmed','term':term,'retmode':'json','retmax':max_results,'sort':'pub date'})
    ids=json.loads(http_text(base+'esearch.fcgi?'+q)).get('esearchresult',{}).get('idlist',[])
    if not ids:return []
    time.sleep(.36); root=ET.fromstring(http_text(base+'efetch.fcgi?'+urllib.parse.urlencode({'db':'pubmed','id':','.join(ids),'retmode':'xml'}))); out=[]
    for art in root.findall('.//PubmedArticle'):
        pmid=art.findtext('.//PMID','') or ''; node=art.find('.//ArticleTitle'); title=''.join(node.itertext()) if node is not None else ''; abstract=' '.join(''.join(x.itertext()) for x in art.findall('.//Abstract/AbstractText')); year=art.findtext('.//PubDate/Year') or art.findtext('.//ArticleDate/Year') or ''; doi=''
        for x in art.findall('.//ArticleId'):
            if x.attrib.get('IdType')=='doi':doi=x.text or ''
        authors=[]
        for a in art.findall('.//Author')[:12]:
            nm=' '.join(filter(None,[a.findtext('ForeName'),a.findtext('LastName')])).strip()
            if nm:authors.append(nm)
        affiliations=[' '.join((x.text or '').split()) for x in art.findall('.//AffiliationInfo/Affiliation') if (x.text or '').strip()]
        out.append({'source':'pubmed','external_id':pmid,'title':title,'abstract':abstract,'year':year,'doi':doi,'authors':authors,'affiliations':affiliations,'journal':art.findtext('.//Journal/Title') or '','url':f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/'})
    return out
