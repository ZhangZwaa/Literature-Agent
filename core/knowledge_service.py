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

def _keywords(row):
    # Knowledge retrieval never consumes Research Cards or PDF text. Tags/extra are cheap metadata only.
    tags=row.get('tags') or []
    if isinstance(tags,list):
        tags=' '.join((x.get('tag','') if isinstance(x,dict) else str(x)) for x in tags)
    return (str(tags or '')+' '+str(row.get('extra') or ''))[:2500]

def _dedupe(items):
    out=[]; seen_keys=set(); seen_doi=set(); seen_titles=set()
    for row in items:
        key=str(row.get('key') or '')
        doi=_doi(row); nt=_norm_title(row.get('title'))
        if key and key in seen_keys: continue
        if doi and doi in seen_doi: continue
        if nt and nt in seen_titles: continue
        if key: seen_keys.add(key)
        if doi: seen_doi.add(doi)
        if nt: seen_titles.add(nt)
        out.append(row)
    return out

def _descendant_keys(tree, root_key):
    found=set()
    def walk(nodes, active=False):
        for n in nodes or []:
            here=active or n.get('key')==root_key
            if here: found.add(n.get('key'))
            walk(n.get('children') or [], here)
    walk(tree or [])
    return found

def _scope_items(cache, collection_key=None, include_subcollections=True):
    items=list((cache.get('items') or {}).values())
    if not collection_key: return items
    keys=_descendant_keys(cache.get('tree') or [], collection_key) if include_subcollections else {collection_key}
    return [r for r in items if keys.intersection(set(r.get('collection_keys') or []))]

def retrieve(cache, question, limit=8, collection_key=None, include_subcollections=True, prefilter_limit=40, threshold=28):
    """Two-stage local retrieval, zero LLM/network calls.

    Stage 1: title + keyword/tag/metadata prefilter.
    Stage 2: abstract rerank only for the prefiltered papers.
    Research Cards and PDF text are deliberately excluded.
    """
    items=_dedupe(_scope_items(cache, collection_key, include_subcollections))
    screened_total=len(items)
    author_constraint=_extract_author_constraint(question)
    structured=_extract_structured_constraints(question)
    if structured['doi']:
        items=[r for r in items if _doi(r)==structured['doi']]
    if structured['tag']:
        wanted=structured['tag'].lower(); items=[r for r in items if wanted in _tag_values(r)]
    if structured['year_from']:
        a=int(structured['year_from']); b=int(structured['year_to']); items=[r for r in items if str(r.get('year') or '')[:4].isdigit() and a<=int(str(r.get('year'))[:4])<=b]
    if author_constraint:
        items=[r for r in items if _author_match(r,author_constraint)]
        # For an author-only request, matching Zotero creators are already the answer set.
        stripped=re.sub(re.escape(author_constraint),' ',str(question or ''),flags=re.I)
        stripped=re.sub(r'author\s*:\s*[\"“”]?',' ',stripped,flags=re.I)
        residual=[t for t in _tokens(stripped) if t not in {'written','author','authors','article','articles','write','wrote'}]
        if not residual:
            out=[]
            for row in items[:max(1,int(limit))]:
                out.append({'key':row.get('key',''),'title':row.get('title') or 'Untitled','year':row.get('year',''),
                    'doi':row.get('doi',''),'relevance':100.0,'abstract':str(row.get('abstract') or '')[:3200],
                    'evidence':'metadata-only','has_pdf':bool(row.get('has_pdf')),'authors':row.get('authors') or [],'tags':row.get('tags') or []})
            return out, {'screened':screened_total,'prefiltered':len(items),'eligible':len(out),'author_filter':author_constraint,'author_matches':len(items),'structured_only':True}
    stripped_q=str(question or '')
    stripped_q=re.sub(r'tag\s*:\s*(?:"[^"]+"|[^\s]+)',' ',stripped_q,flags=re.I)
    stripped_q=re.sub(r'year\s*:\s*\d{4}(?:\s*-\s*\d{4})?',' ',stripped_q,flags=re.I)
    stripped_q=re.sub(r'(?:doi\s*:\s*)?10\.\d{4,9}/[-._;()/:A-Za-z0-9]+',' ',stripped_q,flags=re.I)
    q=_tokens(stripped_q)
    if not q and items and any(structured.values()):
        out=[]
        for row in items[:max(1,int(limit))]:
            out.append({'key':row.get('key',''),'title':row.get('title') or 'Untitled','year':row.get('year',''),'doi':row.get('doi',''),'relevance':100.0,'abstract':str(row.get('abstract') or '')[:3200],'evidence':'metadata-only','has_pdf':bool(row.get('has_pdf')),'authors':row.get('authors') or [],'tags':row.get('tags') or []})
        return out, {'screened':screened_total,'prefiltered':len(items),'eligible':len(out),'author_filter':author_constraint,'author_matches':len(items) if author_constraint else None,'structured_only':True,'filters':structured}
    if not q or not items:
        return [], {'screened':screened_total,'prefiltered':0,'eligible':0,'author_filter':author_constraint,'author_matches':len(items) if author_constraint else None,'filters':structured}

    # Stage 1: cheap title/keyword coverage. Do not touch abstracts for the full library.
    stage1=[]
    qset=set(q)
    for row in items:
        title=str(row.get('title') or '')
        kw=_keywords(row); author=_author_text(row)
        tt=_tokens(title); kt=_tokens(kw); au=_tokens(author)
        tset=set(tt); kset=set(kt); aset=set(au)
        title_hits=len(qset & tset); kw_hits=len(qset & kset); author_hits=len(qset & aset)
        phrase_bonus=1.5 if any(' ' in x and x in title.lower() for x in [question.lower().strip()]) else 0
        # Exact query-term coverage dominates; title is much stronger than metadata keywords.
        score=(title_hits*4.0)+(author_hits*3.2)+(kw_hits*1.25)+phrase_bonus
        # Keep a small lexical fallback for longer scientific terms.
        if score<=0:
            score=sum(0.35 for t in qset if any(t in x or x in t for x in tset if len(x)>4))
        if score>0: stage1.append((score,row))
    stage1.sort(key=lambda x:x[0],reverse=True)
    stage1=stage1[:max(int(prefilter_limit),int(limit)*3)]
    if not stage1:
        return [], {'screened':screened_total,'prefiltered':0,'eligible':0,'author_filter':author_constraint,'author_matches':len(items) if author_constraint else None}

    # Stage 2: BM25-style abstract rerank on only the small stage-1 pool.
    docs=[]; df=Counter()
    for s1,row in stage1:
        abstract=str(row.get('abstract') or '')
        at=_tokens(abstract); tf=Counter(at)
        docs.append((s1,row,abstract,tf,len(at)))
        for t in set(at): df[t]+=1
    n=len(docs); avgdl=sum(x[4] for x in docs)/max(1,n)
    raw=[]
    for s1,row,abstract,tf,dl in docs:
        bm=0.0
        for term in q:
            f=tf.get(term,0)
            if not f: continue
            idf=math.log(1+(n-df.get(term,0)+0.5)/(df.get(term,0)+0.5))
            bm += idf*(f*2.2/(f+1.2*(1-0.72+0.72*dl/max(1,avgdl))))
        coverage=len(set(q)&set(_tokens((row.get('title') or '')+' '+abstract)))/max(1,len(set(q)))
        raw_score=s1*1.8+bm*2.0+coverage*8.0
        raw.append((raw_score,coverage,row,abstract))
    raw.sort(key=lambda x:x[0],reverse=True)
    top=raw[0][0] if raw else 1.0
    out=[]
    for raw_score,coverage,row,abstract in raw:
        relative=100.0*raw_score/max(top,1e-9)
        # Require either meaningful query coverage or strong relative retrieval score.
        relevance=min(100, round(relative*0.72 + coverage*28,1))
        if relevance < float(threshold): continue
        evidence='abstract' if abstract.strip() else 'metadata-only'
        out.append({
            'key':row.get('key',''),'title':row.get('title') or 'Untitled','year':row.get('year',''),
            'doi':row.get('doi',''),'relevance':relevance,'abstract':abstract[:3200],
            'evidence':evidence,'has_pdf':bool(row.get('has_pdf')),'authors':row.get('authors') or [],'tags':row.get('tags') or [],
        })
        if len(out)>=max(1,int(limit)): break
    return out, {'screened':screened_total,'prefiltered':len(stage1),'eligible':len(out),'author_filter':author_constraint,'author_matches':len(items) if author_constraint else None}

def build_prompt(question, rows, language='english', history=None):
    lang={'english':'English','chinese':'Chinese','bilingual':'English followed by concise Chinese'}.get(language,'English')
    sources=[]
    for i,r in enumerate(rows,1):
        body=r.get('abstract','').strip()
        if body:
            evidence=f"Abstract:\n{body}"
        else:
            evidence="No abstract is available. Use title/year metadata only and do not infer study details."
        author_names=_author_names(r)
        authors='; '.join(author_names) if author_names else 'Not available in Zotero metadata'
        tags=r.get('tags') or []
        if isinstance(tags,list): tags=', '.join((x.get('tag','') if isinstance(x,dict) else str(x)) for x in tags if (x.get('tag','') if isinstance(x,dict) else str(x)))
        sources.append(f"SOURCE [{i}]\nTitle: {r['title']}\nAuthors: {authors}\nYear: {r.get('year','')}\nDOI: {r.get('doi','') or 'Not stated'}\nTags: {tags or 'None'}\nEvidence level: {r.get('evidence','abstract')}\n{evidence}")
    hist=''
    if history:
        lines=[]
        for i,t in enumerate(history,1):
            lines.append(f"Prior turn {i}: Q={t.get('question','')} | A excerpt={t.get('answer','')} | cited={'; '.join(t.get('cited_titles') or [])}")
        hist='\nCOMPACT CONVERSATION CONTEXT (no prior abstracts; use only to resolve follow-up references):\n'+'\n'.join(lines)+'\n'
    return f"""You are the Knowledge Agent for ONE researcher's local literature library.
Answer using ONLY the supplied title/abstract/metadata evidence. Never claim to have read a PDF or full Research Card in this task.
Do not use outside knowledge as evidence and do not invent facts. If the abstracts are insufficient, state what cannot be established.
Synthesize across papers rather than summarizing each separately unless asked.
Use inline citations like [1], [2]. Every substantive paper-specific claim must have a citation.
Treat abstract evidence as preliminary: do not overstate methods, numerical results, limitations, or causal conclusions beyond what the abstract explicitly supports.
Output language: {lang}.
Use concise Markdown headings/bullets when they improve readability.
Normally discuss each source once under its single most relevant category. If it is relevant elsewhere, cross-reference it briefly instead of repeating a full description.
Specific numbers, performance metrics, sample sizes, effect sizes, and mechanistic claims may be stated ONLY when they appear explicitly in the supplied abstract/metadata. Otherwise omit them or state that the abstract does not establish them.

{hist}\nQUESTION\n{question}\n\n""" + '\n\n'.join(sources)
