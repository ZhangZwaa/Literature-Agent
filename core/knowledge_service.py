import math
import re
from collections import Counter

STOP = {
    'the','and','for','with','from','that','this','these','those','into','onto','using','use','used','are','was','were','is','be','been','to','of','in','on','a','an','or','as','by','at','it','its','we','our','their','paper','papers','study','studies','method','methods','show','shows','what','which','how','why','can','could','would','should','do','does','did','about','find','library','my'
}

def _tokens(text):
    return [x for x in re.findall(r"[A-Za-z][A-Za-z0-9_.+-]{1,}|[\u4e00-\u9fff]{2,}", (text or '').lower()) if x not in STOP]

def _norm_title(text):
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]+',' ',(text or '').lower()).strip()

def _doi(row):
    return str(row.get('doi') or '').strip().lower().replace('https://doi.org/','').replace('http://doi.org/','')

def _author_text(row):
    """Search-friendly author aliases from Zotero creators; initials broaden recall, never prove identity."""
    vals=[]
    for a in row.get('authors') or []:
        if isinstance(a,dict):
            first=str(a.get('first') or '').strip(); last=str(a.get('last') or '').strip(); name=str(a.get('name') or '').strip()
            if name: vals.append(name)
            if last:
                vals.append(last)
                if first:
                    initials=''.join(x[0] for x in re.findall(r"[A-Za-z]+",first) if x)
                    if initials:
                        vals.extend([initials+' '+last,' '.join(initials)+' '+last])
        else:
            vals.append(str(a))
    return ' '.join(vals).lower()



def _norm_person(text):
    return re.sub(r'[^a-z0-9]+',' ',str(text or '').lower()).strip()

def _author_names(row):
    out=[]
    for a in row.get('authors') or []:
        if isinstance(a,dict):
            name=str(a.get('name') or '').strip()
            first=str(a.get('first') or '').strip(); last=str(a.get('last') or '').strip()
            if name: out.append(name)
            elif first or last: out.append(' '.join(x for x in (first,last) if x))
        elif str(a).strip(): out.append(str(a).strip())
    return out

def _extract_author_constraint(question):
    """Extract an explicit author constraint from common natural-language forms.
    This only detects explicit author intent; it never guesses an author from topic text.
    """
    q=str(question or '').strip()
    patterns=[
        r'author\s*:\s*["“]?([^"”\n;,]+)["”]?',
        r'papers?\s+(?:written\s+)?by\s+([A-Za-z][A-Za-z .\-\']{2,80})',
        r'articles?\s+(?:written\s+)?by\s+([A-Za-z][A-Za-z .\-\']{2,80})',
        r'find\s+(?:me\s+)?(?:papers?|articles?)\s+(?:written\s+)?by\s+([A-Za-z][A-Za-z .\-\']{2,80})',
        r'(?:找|查|看看|搜索)(?:一下)?\s*([A-Za-z][A-Za-z .\-\']{2,80})\s*(?:写的|写得|发表的|的)(?:论文|文章)',
        r'([A-Za-z][A-Za-z .\-\']{2,80})\s*(?:写的|写得|发表的)(?:论文|文章)',
    ]
    for pat in patterns:
        m=re.search(pat,q,re.I)
        if not m: continue
        name=m.group(1).strip(' .,:;，。；：')
        # Trim common trailing request words accidentally captured by English patterns.
        name=re.split(r'\b(?:about|on|regarding|from|in|between|since|before|after)\b',name,1,flags=re.I)[0].strip()
        if len(_norm_person(name))>=2:
            return name
    return ''


def _extract_structured_constraints(question):
    q=str(question or '')
    out={'tag':'','year_from':'','year_to':'','doi':''}
    m=re.search(r'tag\s*:\s*["“]?([^"”\n;,]+)["”]?',q,re.I)
    if m: out['tag']=m.group(1).strip()
    m=re.search(r'year\s*:\s*(\d{4})(?:\s*-\s*(\d{4}))?',q,re.I)
    if m: out['year_from']=m.group(1); out['year_to']=m.group(2) or m.group(1)
    m=re.search(r'(?:doi\s*:\s*)?(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)',q,re.I)
    if m: out['doi']=m.group(1).rstrip('.,;)').lower()
    return out

def _tag_values(row):
    vals=[]
    for x in row.get('tags') or []:
        vals.append(str(x.get('tag','') if isinstance(x,dict) else x).strip().lower())
    return vals

def _author_match(row, requested):
    """Hard-match explicit author queries against Zotero creators.
    Full names are exact after normalization. Initial+surname forms are recall-oriented.
    """
    req=_norm_person(requested)
    if not req: return False
    rp=req.split()
    for name in _author_names(row):
        n=_norm_person(name); np=n.split()
        if not n: continue
        if n==req: return True
        # tolerate Zotero display order: Zhao Zhongming vs Zhongming Zhao
        if len(rp)>=2 and len(np)>=2 and rp[0]==np[-1] and rp[-1]==np[0]: return True
        # Initial + surname, e.g. Z Zhao / Zhao Z. This broadens recall but still requires surname.
        if len(rp)==2 and len(np)>=2:
            if len(rp[0])==1 and rp[1]==np[-1] and np[0].startswith(rp[0]): return True
            if len(rp[1])==1 and rp[0]==np[-1] and np[0].startswith(rp[1]): return True
    return False

def _card_text_parts(row):
    card = row.get('card') if isinstance(row.get('card'), dict) else {}
    bits = []
    for field in ('keywords', 'problem', 'approach', 'results', 'limitations', 'quick_meta'):
        val = str(card.get(field) or '').strip()
        if val:
            bits.append(val)
    return ' '.join(bits)


def _card_excerpt(row):
    card = row.get('card') if isinstance(row.get('card'), dict) else {}
    lines = []
    for field, label in (
        ('keywords', 'Keywords'),
        ('problem', 'Problem'),
        ('approach', 'Approach'),
        ('results', 'Results'),
        ('limitations', 'Limitations'),
    ):
        val = str(card.get(field) or '').strip()
        if val:
            lines.append(f'{label}: {val[:900]}')
    return '\n'.join(lines)


def _evidence_level(row):
    card_txt = _card_excerpt(row)
    if card_txt:
        return 'research_card'
    if str(row.get('abstract') or '').strip():
        return 'abstract'
    return 'metadata-only'


def _keywords(row):
    tags = row.get('tags') or []
    if isinstance(tags, list):
        tags = ' '.join((x.get('tag', '') if isinstance(x, dict) else str(x)) for x in tags)
    card = row.get('card') if isinstance(row.get('card'), dict) else {}
    card_kw = str(card.get('keywords') or '')
    return (str(tags or '') + ' ' + card_kw + ' ' + str(row.get('extra') or ''))[:2500]


def _dedupe(items):
    out = []; seen_keys = set(); seen_doi = set(); seen_titles = set()
    for row in items:
        key = str(row.get('key') or '')
        doi = _doi(row); nt = _norm_title(row.get('title'))
        if key and key in seen_keys: continue
        if doi and doi in seen_doi: continue
        if nt and nt in seen_titles: continue
        if key: seen_keys.add(key)
        if doi: seen_doi.add(doi)
        if nt: seen_titles.add(nt)
        out.append(row)
    return out


def _descendant_keys(tree, root_key):
    found = set()
    def walk(nodes, active=False):
        for n in nodes or []:
            here = active or n.get('key') == root_key
            if here: found.add(n.get('key'))
            walk(n.get('children') or [], here)
    walk(tree or [])
    return found


def _scope_items(cache, collection_key=None, include_subcollections=True):
    items = list((cache.get('items') or {}).values())
    if not collection_key: return items
    keys = _descendant_keys(cache.get('tree') or [], collection_key) if include_subcollections else {collection_key}
    return [r for r in items if keys.intersection(set(r.get('collection_keys') or []))]


_NON_LATIN_RE = re.compile(
    r'[\u0400-\u04ff\u0590-\u06ff\u0900-\u0dff\u0e00-\u0eff'
    r'\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]'
)

CROSS_LINGUAL_VEC_FLOOR = 0.46
CROSS_LINGUAL_REL_RATIO = 0.84
CROSS_LINGUAL_VEC_CEIL = 0.75


def _has_non_latin(text):
    return bool(_NON_LATIN_RE.search(str(text or '')))


def retrieve(cache, question, limit=8, collection_key=None, include_subcollections=True, prefilter_limit=40, threshold=28, vector_scores=None):
    """Hybrid local retrieval (0 generative LLM calls): BM25 + optional local-vector RRF.

    Covers title, authors, tags, abstract, Research Card sections, and My Notes.
    When vector_scores is supplied, strong semantic hits bypass lexical prefiltering so
    cross-lingual (e.g. Chinese -> English) and conceptual queries are recalled.
    """
    items = _dedupe(_scope_items(cache, collection_key, include_subcollections))
    screened_total = len(items)
    author_constraint = _extract_author_constraint(question)
    structured = _extract_structured_constraints(question)
    if structured['doi']:
        items = [r for r in items if _doi(r) == structured['doi']]
    if structured['tag']:
        wanted = structured['tag'].lower(); items = [r for r in items if wanted in _tag_values(r)]
    if structured['year_from']:
        a = int(structured['year_from']); b = int(structured['year_to'])
        items = [r for r in items if str(r.get('year') or '')[:4].isdigit() and a <= int(str(r.get('year'))[:4]) <= b]
    if author_constraint:
        items = [r for r in items if _author_match(r, author_constraint)]
        stripped = re.sub(re.escape(author_constraint), ' ', str(question or ''), flags=re.I)
        stripped = re.sub(r'author\s*:\s*[\"“”]?',' ',stripped,flags=re.I)
        residual = [t for t in _tokens(stripped) if t not in {'written','author','authors','article','articles','write','wrote'}]
        if not residual:
            out = []
            for row in items[:max(1, int(limit))]:
                out.append({
                    'key': row.get('key', ''), 'title': row.get('title') or 'Untitled', 'year': row.get('year', ''),
                    'doi': row.get('doi', ''), 'relevance': 100.0, 'abstract': str(row.get('abstract') or '')[:3200],
                    'card_excerpt': _card_excerpt(row), 'user_notes': str(row.get('user_notes') or '')[:1200],
                    'evidence': 'metadata-only', 'has_pdf': bool(row.get('has_pdf')),
                    'authors': row.get('authors') or [], 'tags': row.get('tags') or [],
                })
            return out, {'screened': screened_total, 'prefiltered': len(items), 'eligible': len(out), 'author_filter': author_constraint, 'author_matches': len(items), 'structured_only': True, 'retrieval_mode': 'structured'}

    stripped_q = str(question or '')
    stripped_q = re.sub(r'tag\s*:\s*(?:"[^"]+"|[^\s]+)', ' ', stripped_q, flags=re.I)
    stripped_q = re.sub(r'year\s*:\s*\d{4}(?:\s*-\s*\d{4})?', ' ', stripped_q, flags=re.I)
    stripped_q = re.sub(r'(?:doi\s*:\s*)?10\.\d{4,9}/[-._;()/:A-Za-z0-9]+', ' ', stripped_q, flags=re.I)
    is_non_latin = _has_non_latin(stripped_q)
    q = _tokens(stripped_q)
    if not q and items and any(structured.values()):
        out = []
        for row in items[:max(1, int(limit))]:
            out.append({
                'key': row.get('key', ''), 'title': row.get('title') or 'Untitled', 'year': row.get('year', ''),
                'doi': row.get('doi', ''), 'relevance': 100.0, 'abstract': str(row.get('abstract') or '')[:3200],
                'card_excerpt': _card_excerpt(row), 'user_notes': str(row.get('user_notes') or '')[:1200],
                'evidence': 'metadata-only', 'has_pdf': bool(row.get('has_pdf')),
                'authors': row.get('authors') or [], 'tags': row.get('tags') or [],
            })
        return out, {'screened': screened_total, 'prefiltered': len(items), 'eligible': len(out), 'author_filter': author_constraint, 'author_matches': len(items) if author_constraint else None, 'structured_only': True, 'filters': structured, 'retrieval_mode': 'structured'}

    vec_map = {str(k): float(v) for k, v in (vector_scores or {}).items()} if isinstance(vector_scores, dict) else {}
    has_vectors = bool(vec_map)
    if (not q and not has_vectors) or not items:
        return [], {'screened': screened_total, 'prefiltered': 0, 'eligible': 0, 'author_filter': author_constraint, 'author_matches': len(items) if author_constraint else None, 'filters': structured, 'retrieval_mode': 'hybrid_rrf' if has_vectors else 'bm25', 'cross_lingual_mode': False}

    # Stage 1: lexical prefilter across metadata, tags, Research Card keywords/sections, and My Notes.
    qset = set(q)
    stage1_by_key = {}
    stage1_list = []
    for row in items:
        ik = str(row.get('key') or '')
        title = str(row.get('title') or '')
        kw = _keywords(row); author = _author_text(row)
        card_body = _card_text_parts(row)
        notes_body = str(row.get('user_notes') or '')
        tt = _tokens(title); kt = _tokens(kw); au = _tokens(author)
        ct = _tokens(card_body); nt = _tokens(notes_body)
        tset = set(tt); kset = set(kt); aset = set(au); cset = set(ct); nset = set(nt)
        title_hits = len(qset & tset); kw_hits = len(qset & kset); author_hits = len(qset & aset)
        card_hits = len(qset & cset); note_hits = len(qset & nset)
        phrase_bonus = 1.5 if any(' ' in x and x in title.lower() for x in [question.lower().strip()]) else 0
        score = (title_hits * 4.0) + (author_hits * 3.2) + (kw_hits * 1.6) + (card_hits * 1.25) + (note_hits * 1.1) + phrase_bonus
        if score <= 0 and qset:
            score = sum(0.35 for t in qset if any(t in x or x in t for x in (tset | cset) if len(x) > 4))
        if score > 0:
            stage1_list.append((score, row))
            stage1_by_key[ik] = score

    stage1_list.sort(key=lambda x: x[0], reverse=True)
    pool_limit = max(int(prefilter_limit), int(limit) * 3)
    stage1 = stage1_list[:pool_limit]
    pool_by_key = {str(row.get('key') or ''): (s1, row) for s1, row in stage1}

    # Include semantic hits across the whole scope even when lexical overlap is zero (e.g. Chinese -> English).
    VEC_ABS_FLOOR = 0.45
    VEC_REL_RATIO = 0.78
    vec_ranked = []
    best_vs = 0.0
    if has_vectors:
        item_lookup = {str(r.get('key') or ''): r for r in items}
        in_scope_vecs = sorted(
            ((ik, vs) for ik, vs in vec_map.items() if ik in item_lookup),
            key=lambda x: x[1],
            reverse=True,
        )
        best_vs = in_scope_vecs[0][1] if in_scope_vecs else 0.0
        exp_abs_floor = CROSS_LINGUAL_VEC_FLOOR if is_non_latin else VEC_ABS_FLOOR
        exp_rel_ratio = CROSS_LINGUAL_REL_RATIO if (is_non_latin or not stage1_by_key) else VEC_REL_RATIO
        zero_lex_floor = max(exp_abs_floor, best_vs * exp_rel_ratio)
        for ik, vs in in_scope_vecs:
            if ik in pool_by_key:
                if vs >= 0.30:
                    vec_ranked.append((ik, vs))
            elif vs >= zero_lex_floor:
                vec_ranked.append((ik, vs))
                if len(vec_ranked) <= pool_limit:
                    pool_by_key[ik] = (0.0, item_lookup[ik])

    if not pool_by_key:
        return [], {'screened': screened_total, 'prefiltered': 0, 'eligible': 0, 'author_filter': author_constraint, 'author_matches': len(items) if author_constraint else None, 'retrieval_mode': 'hybrid_rrf' if has_vectors else 'bm25', 'cross_lingual_mode': bool(has_vectors and (is_non_latin or not stage1_by_key))}

    # Stage 2: BM25 across abstract + Research Card + My Notes.
    docs = []; df = Counter()
    for ik, (s1, row) in pool_by_key.items():
        abstract = str(row.get('abstract') or '')
        rich_body = ' '.join(x for x in (abstract, _card_text_parts(row), str(row.get('user_notes') or '')) if x)
        at = _tokens(rich_body); tf = Counter(at)
        docs.append((ik, s1, row, abstract, rich_body, tf, len(at)))
        for t in set(at): df[t] += 1
    n = len(docs); avgdl = sum(x[6] for x in docs) / max(1, n)

    lex_scored = []
    for ik, s1, row, abstract, rich_body, tf, dl in docs:
        bm = 0.0
        for term in q:
            f = tf.get(term, 0)
            if not f: continue
            idf = math.log(1 + (n - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
            bm += idf * (f * 2.2 / (f + 1.2 * (1 - 0.72 + 0.72 * dl / max(1, avgdl))))
        coverage = len(qset & set(_tokens((row.get('title') or '') + ' ' + rich_body))) / max(1, len(qset)) if qset else 0.0
        raw_score = s1 * 1.8 + bm * 2.0 + coverage * 8.0
        lex_scored.append((raw_score, coverage, ik, row, abstract))

    lex_scored.sort(key=lambda x: x[0], reverse=True)
    lex_rank = {ik: idx for idx, (rs, _, ik, _, _) in enumerate(lex_scored, 1) if rs > 0}
    vec_rank = {ik: idx for idx, (ik, _) in enumerate(vec_ranked, 1)}
    cross_lingual_mode = bool(has_vectors and (is_non_latin or not lex_rank))

    combined = []
    if has_vectors and vec_rank:
        rrf_k = 60.0
        for raw_score, coverage, ik, row, abstract in lex_scored:
            lr = lex_rank.get(ik)
            vr = vec_rank.get(ik)
            if lr is None and vr is None:
                continue
            rrf = (1.0 / (rrf_k + lr) if lr is not None else 0.0) + (1.0 / (rrf_k + vr) if vr is not None else 0.0)
            vsim = max(0.0, float(vec_map.get(ik, 0.0)))
            combined.append((rrf, coverage, vsim, raw_score, lr is not None and raw_score > 0, row, abstract))
        # Use RRF for candidate recall; filter by threshold and sort strictly by final relevance desc.
        combined.sort(key=lambda x: (x[0], x[2], x[3]), reverse=True)
        out = []
        cl_floor = max(CROSS_LINGUAL_VEC_FLOOR, best_vs * CROSS_LINGUAL_REL_RATIO)
        zero_lex_floor = cl_floor if cross_lingual_mode else max(VEC_ABS_FLOOR, best_vs * VEC_REL_RATIO)
        for _rrf, coverage, vsim, raw_score, has_lex, row, abstract in combined:
            if not has_lex and vsim < zero_lex_floor:
                continue
            if has_lex and vsim > 0 and coverage < 0.25 and raw_score < 2.5 and vsim < (CROSS_LINGUAL_VEC_FLOOR if cross_lingual_mode else VEC_ABS_FLOOR):
                continue
            vec_score = max(0.0, min(100.0, (vsim - 0.25) / 0.65 * 100.0))
            lex_score = min(100.0, coverage * 62.0 + min(38.0, raw_score * 3.2))
            if not has_lex:
                std_rel = round(vec_score, 1)
            elif vsim > 0:
                hi, lo = (lex_score, vec_score) if lex_score >= vec_score else (vec_score, lex_score)
                std_rel = round(min(100.0, hi * 0.75 + lo * 0.25), 1)
            else:
                std_rel = round(lex_score, 1)
            if cross_lingual_mode and vsim >= cl_floor:
                if vsim <= CROSS_LINGUAL_VEC_CEIL:
                    norm = (vsim - CROSS_LINGUAL_VEC_FLOOR) / max(1e-9, (CROSS_LINGUAL_VEC_CEIL - CROSS_LINGUAL_VEC_FLOOR))
                    cl_rel = round(80.0 + max(0.0, norm) * 19.0, 1)
                else:
                    cl_rel = round(min(99.5, 99.0 + (vsim - CROSS_LINGUAL_VEC_CEIL) * 2.0), 1)
                # Mixed CJK + English queries take max so they are never penalized vs pure-CJK queries.
                relevance = max(std_rel, cl_rel)
            else:
                relevance = std_rel
            if relevance < float(threshold):
                continue
            ev = _evidence_level(row)
            out.append({
                'key': row.get('key', ''), 'title': row.get('title') or 'Untitled', 'year': row.get('year', ''),
                'doi': row.get('doi', ''), 'relevance': relevance, 'abstract': abstract[:3200],
                'card_excerpt': _card_excerpt(row), 'user_notes': str(row.get('user_notes') or '')[:1200],
                'evidence': ev, 'has_pdf': bool(row.get('has_pdf')),
                'authors': row.get('authors') or [], 'tags': row.get('tags') or [],
                'vector_similarity': round(vsim, 4),
            })
        out.sort(key=lambda r: (float(r.get('relevance') or 0.0), float(r.get('vector_similarity') or 0.0)), reverse=True)
        out = out[: max(1, int(limit))]
        return out, {'screened': screened_total, 'prefiltered': len(pool_by_key), 'eligible': len(out), 'author_filter': author_constraint, 'author_matches': len(items) if author_constraint else None, 'retrieval_mode': 'hybrid_rrf', 'cross_lingual_mode': cross_lingual_mode}

    # Pure BM25 fallback (no local embedding backend configured or available).
    top = lex_scored[0][0] if lex_scored else 1.0
    out = []
    for raw_score, coverage, ik, row, abstract in lex_scored:
        if raw_score <= 0:
            continue
        relative = 100.0 * raw_score / max(top, 1e-9)
        relevance = min(100, round(relative * 0.72 + coverage * 28, 1))
        if relevance < float(threshold):
            continue
        ev = _evidence_level(row)
        out.append({
            'key': row.get('key', ''), 'title': row.get('title') or 'Untitled', 'year': row.get('year', ''),
            'doi': row.get('doi', ''), 'relevance': relevance, 'abstract': abstract[:3200],
            'card_excerpt': _card_excerpt(row), 'user_notes': str(row.get('user_notes') or '')[:1200],
            'evidence': ev, 'has_pdf': bool(row.get('has_pdf')),
            'authors': row.get('authors') or [], 'tags': row.get('tags') or [],
        })
    out.sort(key=lambda r: float(r.get('relevance') or 0.0), reverse=True)
    out = out[: max(1, int(limit))]
    return out, {'screened': screened_total, 'prefiltered': len(pool_by_key), 'eligible': len(out), 'author_filter': author_constraint, 'author_matches': len(items) if author_constraint else None, 'retrieval_mode': 'bm25'}


FIND_PAPERS_MIN_RELEVANCE = 80.0


def find_papers(cache, question, limit=8, collection_key=None, include_subcollections=True, prefilter_limit=40, threshold=FIND_PAPERS_MIN_RELEVANCE, vector_scores=None):
    """Find Papers endpoint helper enforcing the >= 80.0 relevance floor and strict descending order."""
    eff_threshold = max(FIND_PAPERS_MIN_RELEVANCE, float(threshold)) if threshold is not None else FIND_PAPERS_MIN_RELEVANCE
    rows, stats = retrieve(
        cache,
        question,
        limit=limit,
        collection_key=collection_key,
        include_subcollections=include_subcollections,
        prefilter_limit=prefilter_limit,
        threshold=eff_threshold,
        vector_scores=vector_scores,
    )
    rows = [r for r in rows if float(r.get('relevance') or 0.0) >= FIND_PAPERS_MIN_RELEVANCE]
    rows.sort(key=lambda r: (float(r.get('relevance') or 0.0), float(r.get('vector_similarity') or 0.0)), reverse=True)
    stats = dict(stats or {})
    stats['eligible'] = len(rows)
    stats['min_relevance'] = FIND_PAPERS_MIN_RELEVANCE
    return rows, stats


def build_prompt(question, rows, language='english', history=None):
    lang = {'english': 'English', 'chinese': 'Chinese', 'bilingual': 'English followed by concise Chinese'}.get(language, 'English')
    sources = []
    for i, r in enumerate(rows, 1):
        ev = str(r.get('evidence') or 'metadata-only')
        card_ex = str(r.get('card_excerpt') or '').strip()
        notes = str(r.get('user_notes') or '').strip()
        body = str(r.get('abstract') or '').strip()
        if card_ex:
            ev_label = 'Research Card'
            evidence = f"Structured Research Card excerpt:\n{card_ex}"
            if notes:
                evidence += f"\nUser Notes:\n{notes[:800]}"
        elif body:
            ev_label = 'Abstract'
            evidence = f"Abstract:\n{body}"
            if notes:
                evidence += f"\nUser Notes:\n{notes[:800]}"
        else:
            ev_label = 'Metadata only'
            evidence = "No abstract or Research Card is available. Use title/year metadata only and do not infer study details."
            if notes:
                evidence += f"\nUser Notes:\n{notes[:800]}"
        author_names = _author_names(r)
        authors = '; '.join(author_names) if author_names else 'Not available in library metadata'
        tags = r.get('tags') or []
        if isinstance(tags, list):
            tags = ', '.join((x.get('tag', '') if isinstance(x, dict) else str(x)) for x in tags if (x.get('tag', '') if isinstance(x, dict) else str(x)))
        sources.append(
            f"SOURCE [{i}]\nTitle: {r['title']}\nAuthors: {authors}\nYear: {r.get('year', '')}\n"
            f"DOI: {r.get('doi', '') or 'Not stated'}\nTags: {tags or 'None'}\nEvidence level: {ev_label} ({ev})\n{evidence}"
        )
    hist = ''
    if history:
        lines = []
        for i, t in enumerate(history, 1):
            lines.append(f"Prior turn {i}: Q={t.get('question', '')} | A excerpt={t.get('answer', '')} | cited={'; '.join(t.get('cited_titles') or [])}")
        hist = '\nCOMPACT CONVERSATION CONTEXT (use only to resolve follow-up references):\n' + '\n'.join(lines) + '\n'
    return f"""You are the Knowledge Agent for ONE researcher's local literature library.
Answer using ONLY the supplied source evidence (Research Card excerpts, abstracts, user notes, or metadata). Respect each source's stated evidence level and never imply full-text reading for Abstract or Metadata-only sources.
Do not use outside knowledge as evidence and do not invent facts. If the supplied evidence is insufficient, state what cannot be established.
Synthesize across papers rather than summarizing each separately unless asked.
Use inline citations like [1], [2]. Every substantive paper-specific claim must have a citation.
Do not overstate methods, numerical results, limitations, or causal conclusions beyond what the supplied evidence explicitly supports.
Output language: {lang}.
Use concise Markdown headings/bullets when they improve readability.
Normally discuss each source once under its single most relevant category. If it is relevant elsewhere, cross-reference it briefly instead of repeating a full description.
Specific numbers, performance metrics, sample sizes, effect sizes, and mechanistic claims may be stated ONLY when they appear explicitly in the supplied source text.

{hist}\nQUESTION\n{question}\n\n""" + '\n\n'.join(sources)
