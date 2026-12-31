import json, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import re

def http_text(url, headers=None, timeout=25):
    h={'User-Agent':'Literature-Agent/1.8.7 (personal research tool)'}; h.update(headers or {})
    req=urllib.request.Request(url,headers=h)
    with urllib.request.urlopen(req,timeout=timeout) as r:return r.read().decode('utf-8','replace')

def parse_iso(s):
    try:return datetime.fromisoformat(str(s))
    except Exception:return None

def effective_since(last_checked,days=0):
    dt=parse_iso(last_checked) if last_checked else None
    if days:
        floor=datetime.now()-timedelta(days=int(days))
        if not dt or floor>dt:dt=floor
    return dt

def split_structured_query(query):
    """Parse Literature-Agent's small cross-source query language.

    Structured fields are removed from the free-text topic and returned separately.
    Supported: author, title, institution, year. Unknown fields remain ordinary text.
    """
    q=str(query or '')
    out={'authors':[],'titles':[],'institutions':[],'orcids':[],'year_from':'','year_to':''}
    def take_list(field):
        pat=rf'{field}\s*:\s*(?:"([^"]+)"|([^\s()]+))'
        def repl(m):
            v=(m.group(1) or m.group(2) or '').strip()
            if v: out[field+'s' if field!='institution' else 'institutions'].append(v)
            return ' '
        return re.sub(pat,repl,q,flags=re.I)
    # Do this explicitly so replacements compose.
    for field,key in [('author','authors'),('title','titles'),('institution','institutions'),('orcid','orcids')]:
        pat=rf'{field}\s*:\s*(?:"([^"]+)"|([^\s()]+))'
        def repl(m,key=key):
            v=(m.group(1) or m.group(2) or '').strip()
            if v: out[key].append(v)
            return ' '
        q=re.sub(pat,repl,q,flags=re.I)
    def year_repl(m):
        a=m.group(1); b=m.group(2) or a
        out['year_from']=a; out['year_to']=b
        return ' '
    q=re.sub(r'year\s*:\s*(\d{4})(?:\s*-\s*(\d{4}))?',year_repl,q,flags=re.I)
    # Clean Boolean operators left dangling by removed structured clauses.
    q=re.sub(r'\s+(AND|OR)\s+(?=(?:AND|OR)?\s*$)',' ',q,flags=re.I)
    q=re.sub(r'^\s*(AND|OR)\s+|\s+(AND|OR)\s*$',' ',q,flags=re.I)
    q=re.sub(r'\(\s*\)',' ',q)
    out['topic']=re.sub(r'\s+',' ',q).strip(' ()')
    return out

def split_author_query(query):
    spec=split_structured_query(query)
    return spec['topic'],spec['authors']

# Common institution aliases used by source-specific planners.  These are search
# expansions, not identity claims: every returned paper still comes from the
# bibliographic source metadata.
def institution_aliases(name):
    raw=' '.join(str(name or '').split()).strip()
    if not raw:return []
    low=raw.lower().replace('.', '')
    aliases=[raw]
    groups={
        'ucsf': ['UCSF','University of California San Francisco','University of California, San Francisco'],
        'ucsf medical school': ['UCSF','University of California San Francisco','University of California, San Francisco','UCSF School of Medicine'],
        'ucsf school of medicine': ['UCSF','University of California San Francisco','University of California, San Francisco','UCSF School of Medicine'],
        'university of california san francisco': ['UCSF','University of California San Francisco','University of California, San Francisco'],
        'university of california, san francisco': ['UCSF','University of California San Francisco','University of California, San Francisco'],
    }
    for key,vals in groups.items():
        if key in low or low in key:
            aliases.extend(vals)
    out=[]; seen=set()
    for x in aliases:
        k=x.lower()
        if k not in seen:seen.add(k);out.append(x)
    return out

def describe_search_intent(query):
    spec=split_structured_query(query)
    return {
        'topic':spec.get('topic',''), 'authors':spec.get('authors',[]),
        'titles':spec.get('titles',[]), 'institutions':spec.get('institutions',[]), 'orcids':spec.get('orcids',[]),
        'year_from':spec.get('year_from',''), 'year_to':spec.get('year_to','')
    }

def source_search_plan(query, sources):
    """Human-readable plan plus runnable source list for a cross-source query."""
    spec=split_structured_query(query); plans=[]; runnable=[]
    for src in sources or []:
        if src=='arxiv' and (spec.get('institutions') or spec.get('orcids')):
            plans.append({'source':'arxiv','run':True,'summary':'Broad fallback — author/topic/year where available; institution/ORCID verified after retrieval.'}); runnable.append(src); continue
        bits=[]
        if spec.get('authors'):bits.append('author: '+', '.join(spec['authors']))
        if spec.get('orcids'):bits.append('ORCID: '+', '.join(spec['orcids']))
        if spec.get('institutions'):
            expanded=[]
            for x in spec['institutions']: expanded += institution_aliases(x)
            bits.append('affiliation: '+' OR '.join(dict.fromkeys(expanded)))
        if spec.get('titles'):bits.append('title: '+', '.join(spec['titles']))
        if spec.get('topic'):bits.append('topic: '+spec['topic'])
        if spec.get('year_from'):bits.append('year: '+spec['year_from']+('-'+spec['year_to'] if spec['year_to']!=spec['year_from'] else ''))
        plans.append({'source':src,'run':True,'summary':'; '.join(bits) if bits else 'free-text query'})
        runnable.append(src)
    return plans,runnable
