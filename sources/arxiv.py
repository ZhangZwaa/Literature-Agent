"""Conservative arXiv Atom API adapter.

Only arXiv-native author/title/free-text concepts are sent to arXiv.  Unsupported
identity metadata (institution, ORCID, grants, etc.) is deliberately stripped and
validated elsewhere.  Requests are rate-limited and use the transport form used by
the maintained arxiv.py client (including a user-agent query parameter) because
some arXiv edge paths reject otherwise valid automated requests with HTTP 406.
"""
import re, time, urllib.parse, urllib.request, urllib.error, xml.etree.ElementTree as ET

UA='Literature-Agent/1.12.2 (personal scholarly search; local desktop app)'
_LAST_REQUEST_AT=0.0
_FIELD_RE=re.compile(r'\b(author|title|institution|affiliation|orcid|grant|pmid|pmcid|doi)\s*:\s*("[^"]*"|[^\s()]+)',re.I)

def _portable_parts(query):
    raw=str(query or '').strip(); authors=[]; titles=[]
    def repl(m):
        field=m.group(1).lower(); value=m.group(2).strip().strip('"').strip()
        if field=='author' and value: authors.append(value)
        elif field=='title' and value: titles.append(value)
        return ' '
    topic=_FIELD_RE.sub(repl,raw)
    topic=re.sub(r'\bANDNOT\b',' NOT ',topic,flags=re.I)
    topic=re.sub(r'\s+',' ',topic).strip()
    topic=re.sub(r'^(?:AND|OR|NOT)\b|\b(?:AND|OR|NOT)$','',topic,flags=re.I).strip()
    topic=re.sub(r'\(\s*\)|\(\s*(?:AND|OR|NOT)\s*|\s*(?:AND|OR|NOT)\s*\)',' ',topic,flags=re.I)
    return {'topic':re.sub(r'\s+',' ',topic).strip(' ()'),'authors':authors,'titles':titles}

def _topic_native(topic):
    """Translate our small Boolean topic language to explicit arXiv all: clauses."""
    s=str(topic or '').strip()
    if not s:return ''
    toks=re.split(r'\s+(AND|OR|NOT)\s+',s,flags=re.I); out=[]
    for tok in toks:
        u=tok.upper().strip()
        if u in ('AND','OR'): out.append(u); continue
        if u=='NOT': out.append('ANDNOT'); continue
        term=tok.strip().strip('()').strip()
        if not term:continue
        # Preserve a quoted phrase; otherwise quote whitespace-containing text.
        if term.startswith('"') and term.endswith('"'): val=term
        else:
            val=term.strip('"')
            val='"'+val.replace('"','')+'"' if re.search(r'\s',val) else val
        out.append('all:'+val)
    return ' '.join(out)

def _native_query(query,categories=None):
    f=_portable_parts(query); parts=[]
    topic=_topic_native(f.get('topic'))
    if topic:parts.append(topic)
    parts += ['ti:"'+str(x).replace('"','')+'"' for x in f.get('titles') or []]
    parts += ['au:"'+str(x).replace('"','')+'"' for x in f.get('authors') or []]
    if not parts:return ''
    cq=' AND '.join(parts)
    cats=[str(x).strip() for x in (categories or []) if str(x).strip()]
    if cats:cq='('+cq+') AND ('+' OR '.join('cat:'+x for x in cats)+')'
    return cq

def _request_url(cq,max_results):
    params={'search_query':cq,'start':0,'max_results':max(1,min(int(max_results),50)),
            'sortBy':'submittedDate','sortOrder':'descending','user-agent':UA}
    return 'https://export.arxiv.org/api/query?'+urllib.parse.urlencode(params,quote_via=urllib.parse.quote_plus)

def _get(url,timeout=25,retries=1):
    global _LAST_REQUEST_AT
    # arXiv asks clients making repeated API calls to leave ~3 seconds between requests.
    wait=3.05-(time.monotonic()-_LAST_REQUEST_AT)
    if wait>0:time.sleep(wait)
    last=None
    for i in range(retries+1):
        try:
            # Avoid an over-specific Accept header: the API itself returns Atom XML.
            req=urllib.request.Request(url,headers={'User-Agent':UA},method='GET')
            _LAST_REQUEST_AT=time.monotonic()
            with urllib.request.urlopen(req,timeout=timeout) as r:return r.read().decode('utf-8','replace')
        except urllib.error.HTTPError as exc:
            last=exc
            # Do not downgrade HTTPS to HTTP on a 406: urllib follows a 302 redirect back
            # to HTTPS, which only repeats the failure. Instead retry the same HTTPS endpoint
            # once without the optional user-agent query parameter.
            if exc.code==406 and i<retries:
                parsed=urllib.parse.urlsplit(url)
                q=urllib.parse.parse_qsl(parsed.query,keep_blank_values=True)
                q=[(k,v) for (k,v) in q if k.lower()!='user-agent']
                url=urllib.parse.urlunsplit((parsed.scheme,parsed.netloc,parsed.path,urllib.parse.urlencode(q,quote_via=urllib.parse.quote_plus),parsed.fragment))
                time.sleep(3.05);continue
            if exc.code in (429,500,502,503,504) and i<retries:
                time.sleep(max(3.05,3.05*(i+1)));continue
            raise
        except urllib.error.URLError as exc:
            last=exc
            if i<retries:time.sleep(3.05);continue
            raise
    raise last

def search(query,max_results=25,policy=None,since=None,category='methods'):
    policy=policy or {}; ap=policy.get('arxiv') or {}; cq=_native_query(query,ap.get('categories') or [])
    if not cq:return []
    root=ET.fromstring(_get(_request_url(cq,max_results))); ns={'a':'http://www.w3.org/2005/Atom'}; out=[]
    for e in root.findall('a:entry',ns):
        u=e.findtext('a:id','',ns); eid=u.rsplit('/',1)[-1]; pub=e.findtext('a:published','',ns); doi=''
        for link in e.findall('a:link',ns):
            href=str(link.attrib.get('href') or '')
            if 'doi.org/' in href:doi=href.split('doi.org/',1)[-1]
        out.append({'source':'arxiv','external_id':eid,'title':' '.join((e.findtext('a:title','',ns) or '').split()),'abstract':' '.join((e.findtext('a:summary','',ns) or '').split()),'year':pub[:4],'published':pub[:10],'doi':doi,'authors':[a.findtext('a:name','',ns) for a in e.findall('a:author',ns)][:20],'journal':'arXiv','url':u,'native_query':cq})
    return out

def smoke_test():return search('spatial transcriptomics',3,{'arxiv':{'categories':[]}})
