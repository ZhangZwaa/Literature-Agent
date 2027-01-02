"""Deterministic source routing for literature search.

The semantic planner describes the task; this module scores source capabilities and runtime
health. It never calls an LLM or network. Saved/manual source selections remain hard allow-lists.
"""
from __future__ import annotations
from datetime import datetime
import os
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
    s2_has_key = bool(os.getenv('SEMANTIC_SCHOLAR_API_KEY', '').strip())
    demote_s2 = (not s2_has_key) and ('semantic_scholar' in allowed) and (len(allowed) > 1)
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
        if s == 'semantic_scholar' and demote_s2:
            reasons.append('no API key; deferred to tier 2')
        scored.append({'source':s,'score':round(score,1),'reasons':reasons})
    scored.sort(key=lambda x:x['score'],reverse=True)
    # Keep first wave small. Broad requests get one extra source; cheap requests get at most two.
    tier1_n=2 if needs['cheap'] else (4 if needs['broad'] else 3)
    if demote_s2:
        tier1_pool = [x['source'] for x in scored if x['source'] != 'semantic_scholar']
        tier1 = tier1_pool[:tier1_n]
        tier2 = [x['source'] for x in scored if x['source'] not in tier1]
    else:
        tier1=[x['source'] for x in scored[:tier1_n]]; tier2=[x['source'] for x in scored[tier1_n:]]
    return {'tier1':tier1,'tier2':tier2,'ranked':scored,'needs':needs,'strategy':'adaptive'}


MILESTONE_ANCHORS = (
    (re.compile(r'(?<![A-Za-z0-9])resnet(?![A-Za-z0-9])', re.I), 2015, 'Deep Residual Learning for Image Recognition'),
    (re.compile(r'(?<![A-Za-z0-9])attention is all you need(?![A-Za-z0-9])|(?<![A-Za-z0-9])transformer(?:s)?(?![A-Za-z0-9])', re.I), 2017, 'Attention Is All You Need'),
    (re.compile(r'(?<![A-Za-z0-9])alexnet(?![A-Za-z0-9])', re.I), 2012, 'ImageNet Classification with Deep Convolutional Neural Networks'),
    (re.compile(r'(?<![A-Za-z0-9])bert(?![A-Za-z0-9])', re.I), 2018, 'BERT Pre-training of Deep Bidirectional Transformers'),
    (re.compile(r'(?<![A-Za-z0-9])vision transformer(?![A-Za-z0-9])|(?<![A-Za-z0-9])vit(?![A-Za-z0-9])', re.I), 2020, 'An Image is Worth 16x16 Words'),
    (re.compile(r'(?<![A-Za-z0-9])gpt[- ]?3(?![A-Za-z0-9])', re.I), 2020, 'Language Models are Few-Shot Learners'),
    (re.compile(r'(?<![A-Za-z0-9])ddpm(?![A-Za-z0-9])|(?<![A-Za-z0-9])denoising diffusion(?![A-Za-z0-9])', re.I), 2020, 'Denoising Diffusion Probabilistic Models'),
)

TOPIC_FILLER_WORDS = {
    'algorithm', 'algorithms', 'technology', 'technologies', 'development',
    'developments', 'progress', 'milestone', 'milestones', 'history', 'evolution',
    'overview', 'research', 'study', 'studies', 'paper', 'papers', 'literature',
    'method', 'methods', 'approach', 'approaches', 'technique', 'techniques',
    'starting', 'from', 'since', 'after', 'about', 'related', 'field',
}


def infer_milestone_year_and_anchor(text):
    """Deterministically infer (year_from, year_to, anchor_queries) from temporal/milestone wording."""
    raw = str(text or '').strip()
    cur_year = datetime.now().year
    year_from = None
    year_to = None
    anchors = []

    m_range = re.search(r'(?<!\d)(19\d{2}|20\d{2})\s*[-\u2013~]\s*(19\d{2}|20\d{2})(?!\d)', raw)
    if m_range:
        y1, y2 = int(m_range.group(1)), int(m_range.group(2))
        if y1 <= y2:
            year_from, year_to = y1, y2
    if year_from is None:
        for pat in (
            r'(?<![A-Za-z0-9])(?:since|after|from|starting\s+(?:from|in|with))\s+(19\d{2}|20\d{2})(?!\d)',
            r'(?<!\d)(19\d{2}|20\d{2})\s*(?:\u5e74\u8d77|\u5e74\u4ee5\u6765|\u5e74\u4e4b\u540e|\u5e74\u5f00\u59cb)',
        ):
            m_yr = re.search(pat, raw, re.I)
            if m_yr:
                year_from = int(m_yr.group(1))
                year_to = cur_year
                break

    for pat, yr, title in MILESTONE_ANCHORS:
        if pat.search(raw):
            if title not in anchors:
                anchors.append(title)
            if year_from is None and re.search(
                r'since|after|from|starting|\u5f00\u59cb|\u4e4b\u540e|\u4ee5\u6765|\u8d77',
                raw,
                re.I,
            ):
                year_from = yr
                year_to = cur_year
    return year_from, year_to, anchors


def smart_topic_clause(val):
    """Keep short (<=3 word) exact phrases quoted; loosen 4+ word phrases by removing generic fillers."""
    s = str(val or '').replace('"', '').strip()
    if not s:
        return ''
    words = s.split()
    if len(words) <= 3:
        return f'"{s}"'
    core = [w for w in words if w.lower() not in TOPIC_FILLER_WORDS]
    if not core:
        core = words
    if len(core) <= 3:
        return f'"{" ".join(core)}"'
    return ' '.join(core[:6])

