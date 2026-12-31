"""Deterministic source routing for literature search.

The semantic planner describes the task; this module scores source capabilities and runtime
health. It never calls an LLM or network. Saved/manual source selections remain hard allow-lists.
"""
from __future__ import annotations
import re

PROFILES={
 'pubmed': {'biomedical':5,'ai':1,'general':2,'preprint':0,'person':3,'grant':2,'metadata':4,'cost':1,'redundancy':'biomed'},
 'europe_pmc': {'biomedical':5,'ai':1,'general':2,'preprint':2,'person':4,'grant':5,'metadata':5,'cost':1,'redundancy':'biomed'},
 'openalex': {'biomedical':4,'ai':4,'general':5,'preprint':3,'person':5,'grant':2,'metadata':5,'cost':1,'redundancy':'broad'},
 'arxiv': {'biomedical':1,'ai':5,'general':2,'preprint':5,'person':1,'grant':0,'metadata':2,'cost':1,'redundancy':'preprint'},
 'crossref': {'biomedical':3,'ai':3,'general':5,'preprint':1,'person':1,'grant':1,'metadata':5,'cost':1,'redundancy':'broad'},
 'semantic_scholar': {'biomedical':4,'ai':5,'general':5,'preprint':3,'person':3,'grant':0,'metadata':4,'cost':2,'redundancy':'broad'},
}

def _blob(plan,query,instructions):
    vals=[query,instructions,str((plan or {}).get('target_description') or '')]
    for x in (plan or {}).get('items') or []: vals += [str(x.get('value') or ''),str(x.get('source_text') or '')]
    return ' '.join(vals).lower()

def _needs(plan,query,instructions):
    b=_blob(plan,query,instructions); mode=str((plan or {}).get('mode') or '').upper()
    biomedical=bool(re.search(r'biomed|clinical|medicine|medical|health|cancer|gene|genom|protein|cell|disease|patient|biostat|biomarker|epidemi',b))
    ai=bool(re.search(r'\bai\b|artificial intelligence|machine learning|deep learning|foundation model|large language model|\bllm\b|neural|computer vision',b))
    grant=bool(re.search(r'\b(?:r|p|u|k|t|f|dp|uh|ug|rm|rf)\d{2}[a-z]{2}\d{5,7}\b|\bgrant\b|\bnih\b',b,re.I)) or mode=='PROJECT_PUBLICATIONS'
    person=mode=='ENTITY_PUBLICATIONS'
    preprints=bool(re.search(r'preprint|early|very latest|as soon as|最新预印|预印本',b))
    broad=bool(re.search(r'broad|comprehensive|as many|尽可能找全|尽量找全|广泛',b))
    cheap=bool(re.search(r'few requests|low cost|reduce requests|节省|少请求|减少开销',b))
    return {'biomedical':biomedical,'ai':ai,'grant':grant,'person':person,'preprint':preprints,'broad':broad,'cheap':cheap}

def route_sources(plan,query,instructions,allowed,health=None):
    """Return ordered source plan. `allowed` is a user override/allow-list, never expanded beyond it."""
    health=health or {}; needs=_needs(plan,query,instructions); allowed=[s for s in allowed if s in PROFILES]
    scored=[]
    for s in allowed:
        p=PROFILES[s]; score=2.0; reasons=[]
        if needs['biomedical']:
            score += p['biomedical']*2; reasons.append('biomedical fit')
        if needs['ai']:
            score += p['ai']*2; reasons.append('AI/CS fit')
        if not needs['biomedical'] and not needs['ai']:
            score += p['general']*1.5; reasons.append('general coverage')
        if needs['person']:
            score += p['person']*2.5; reasons.append('author identity')
        if needs['grant']:
            score += p['grant']*3; reasons.append('grant/project metadata')
        if needs['preprint']:
            score += p['preprint']*2; reasons.append('preprint coverage')
        score += p['metadata']*.5
        h=health.get(s) or {}; fails=int(h.get('consecutive_failures') or 0)
        if fails: score -= min(10,fails*3); reasons.append(f'{fails} recent failure'+('s' if fails!=1 else ''))
        scored.append({'source':s,'score':round(score,1),'reasons':reasons})
    scored.sort(key=lambda x:x['score'],reverse=True)
    # Keep first wave small. Broad requests get one extra source; cheap requests get at most two.
    tier1_n=2 if needs['cheap'] else (4 if needs['broad'] else 3)
    tier1=[x['source'] for x in scored[:tier1_n]]; tier2=[x['source'] for x in scored[tier1_n:]]
    return {'tier1':tier1,'tier2':tier2,'ranked':scored,'needs':needs,'strategy':'adaptive'}
