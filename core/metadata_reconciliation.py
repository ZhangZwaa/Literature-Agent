"""Cross-source scholarly metadata reconciliation.

Treat source records as observations, not truth. Records are grouped conservatively by DOI,
then normalized title+year. Field values are merged with provenance and conflicts preserved.
No network calls and no LLM calls occur here.
"""
import re
from collections import Counter, defaultdict


def _norm_doi(v):
    x=str(v or '').strip().lower()
    for p in ('https://doi.org/','http://doi.org/','doi:'):
        if x.startswith(p): x=x[len(p):]
    return x.strip().rstrip('.,;')


def _norm_title(v): return re.sub(r'[^a-z0-9]+',' ',str(v or '').lower()).strip()
def _clean(v): return str(v or '').strip()


def _key(r):
    doi=_norm_doi(r.get('doi'))
    if doi: return ('doi',doi)
    title=_norm_title(r.get('title'))
    year=str(r.get('year') or '')[:4]
    return ('title-year',title,year) if title else ('source-id',str(r.get('source')),str(r.get('external_id') or r.get('openalex_id') or ''))


def _best_scalar(rows, field):
    vals=[]
    for r in rows:
        v=_clean(r.get(field))
        if v: vals.append((v,str(r.get('source') or 'unknown')))
    if not vals: return '', [], False
    # Prefer consensus after case-insensitive normalization; ties prefer the more informative string.
    groups=defaultdict(list)
    for v,s in vals: groups[v.lower()].append((v,s))
    best=max(groups.values(),key=lambda g:(len(g),max(len(x[0]) for x in g)))
    value=max((x[0] for x in best),key=len)
    distinct={v.lower() for v,_ in vals}
    return value,[{'source':s,'value':v} for v,s in vals],len(distinct)>1


def _authors(rows):
    obs=[]
    for r in rows:
        a=r.get('authors') or []
        if a: obs.append((list(a),str(r.get('source') or 'unknown')))
    if not obs: return [],[],False
    # Prefer the longest list; source agreement is still recorded independently.
    value=max(obs,key=lambda x:len(x[0]))[0]
    normalized={tuple(_norm_title(x) for x in a) for a,_ in obs}
    return value,[{'source':s,'value':a} for a,s in obs],len(normalized)>1


def reconcile_records(records):
    """Return one enriched record per scholarly identity with field-level provenance."""
    groups=defaultdict(list)
    for r in records or []: groups[_key(r)].append(dict(r))
    out=[]
    for _,rows in groups.items():
        # Keep the richest row as a carrier, then reconcile core metadata field by field.
        base=max(rows,key=lambda r:sum(bool(r.get(k)) for k in ('doi','title','abstract','authors','published','journal','url'))).copy()
        provenance={}; conflicts=[]
        for field in ('title','doi','published','year','journal','url','abstract'):
            value,obs,conflict=_best_scalar(rows,field)
            if value: base[field]=value
            if obs: provenance[field]=obs
            if conflict: conflicts.append(field)
        av,ao,ac=_authors(rows)
        if av: base['authors']=av
        if ao: provenance['authors']=ao
        if ac: conflicts.append('authors')
        sources=[]
        source_ids={}
        for r in rows:
            s=str(r.get('source') or 'unknown')
            if s not in sources: sources.append(s)
            sid=str(r.get('external_id') or r.get('openalex_id') or '')
            if sid: source_ids.setdefault(s,[]).append(sid)
        base['metadata_sources']=sources
        base['metadata_source_count']=len(sources)
        base['metadata_provenance']=provenance
        base['metadata_conflicts']=sorted(set(conflicts))
        base['source_ids']=source_ids
        # Confidence is descriptive, not a scientific-quality score.
        base['metadata_confidence']='high' if len(sources)>=2 and not conflicts else ('medium' if len(sources)>=2 or not conflicts else 'low')
        out.append(base)
    return out
