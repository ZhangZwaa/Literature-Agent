from pathlib import Path
import difflib
import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

PMC_S3_BUCKET = 'https://pmc-oa-opendata.s3.amazonaws.com'
_PMC_UA = 'Literature-Agent/2.5.0 (+legal-open-access-resolver)'


def normalize_pmcid(value):
    s = str(value or '').strip()
    if not s:
        return ''
    m = re.search(r'\b(PMC\d{4,12})\b', s, re.I)
    return m.group(1).upper() if m else ''


def pmc_article_url(pmcid):
    pid = normalize_pmcid(pmcid)
    return f'https://pmc.ncbi.nlm.nih.gov/articles/{pid}/' if pid else ''


def safe_filename(name):
    x = re.sub(r'[<>:"/\\|?*]+', '_', str(name or 'paper')).strip().rstrip('.')
    return (x[:160] or 'paper') + '.pdf'


def download_urls(meta, urls, download_dir, timeout=15):
    d = Path(download_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / safe_filename(meta.get('title'))
    if path.exists() and path.stat().st_size > 1024:
        return path, 'local-existing'
    for source, url in urls:
        if not url:
            continue
        try:
            req = urllib.request.Request(url, headers={'User-Agent': _PMC_UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                # Fail fast on non-PDF responses (HTML login/challenge pages) before streaming body.
                head = r.read(4)
                if head != b'%PDF':
                    continue
                data = head + r.read(60 * 1024 * 1024 - 4)
            path.write_bytes(data)
            return path, source
        except Exception:
            continue
    return None, ''


def cleanup_temp_pdf(temp_path, canonical_path):
    """Safely remove an intermediate downloaded PDF once archived under a distinct canonical path."""
    if not temp_path or not canonical_path:
        return False
    try:
        temp_p = Path(temp_path).resolve()
        canon_p = Path(canonical_path).resolve()
        if temp_p == canon_p:
            return False
        if not temp_p.is_file() or not canon_p.is_file():
            return False
        if canon_p.stat().st_size < 512:
            return False
        temp_p.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def attach_local_pdf(agent, parent_key, path, log_file=None, source='oa_recovery', storage_dir=None, cleanup_source=False):
    """Archive a local PDF into the configured directory and record it in SQLite attachments."""
    if not path or not parent_key:
        return False, 'missing path or parent item key'
    path = Path(path).resolve()
    if not path.exists() or path.stat().st_size < 512:
        return False, f'local PDF is missing or empty: {path}'
    try:
        from .local_library import LocalLibrary

        lib = getattr(agent, 'library', None) if agent is not None else None
        if lib is None and hasattr(agent, 'attach_pdf'):
            lib = agent
        if lib is None:
            lib = LocalLibrary()
        att = lib.attach_pdf(
            parent_key,
            path,
            source=source,
            original_filename=path.name,
            storage_dir=storage_dir,
        )
        if cleanup_source:
            cleanup_temp_pdf(path, att.get('abs_path') or '')
        return True, f"archived locally: {att['filename']}"
    except Exception as exc:
        detail = f'{type(exc).__name__}: {exc}'
        if log_file:
            try:
                with Path(log_file).open('a', encoding='utf-8') as f:
                    f.write('\nPDF ATTACHMENT ERROR\n' + f'parent={parent_key} path={path}\n{detail}\n')
            except Exception:
                pass
        return False, detail


def token_estimate(path):
    if not path:
        return 0
    try:
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            chars = sum(len(page.get_text('text') or '') for page in doc)
        return max(1, int(chars / 3.6))
    except Exception:
        try:
            return max(1, int(Path(path).stat().st_size / 18))
        except Exception:
            return 0


def _json_url(url, timeout=9, headers=None):
    h = {'User-Agent': _PMC_UA}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def _bytes_url(url, timeout=10, max_bytes=60 * 1024 * 1024, headers=None):
    h = {'User-Agent': _PMC_UA}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(max_bytes)


def resolve_pmcid(meta, http_json=None):
    """Resolve a paper's PMCID via local fields, NCBI ID Converter API, or Europe PMC."""
    get_json = http_json if callable(http_json) else _json_url
    direct = normalize_pmcid(meta.get('pmcid') or '')
    if direct:
        return direct
    for field in ('url', 'extra'):
        hit = normalize_pmcid(meta.get(field) or '')
        if hit:
            return hit

    pmid = str(meta.get('pmid') or '').strip()
    doi = str(meta.get('doi') or '').strip()
    title = str(meta.get('title') or '').strip()

    # 1. NCBI PMC ID Converter API (supports PMID or DOI).
    for ident in (pmid, doi):
        if not ident:
            continue
        try:
            q = urllib.parse.urlencode({'ids': ident, 'format': 'json'})
            url = 'https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?' + q
            d = get_json(url, timeout=8)
            for rec in (d.get('records') or []):
                pid = normalize_pmcid(rec.get('pmcid') or '')
                if pid:
                    return pid
        except Exception:
            continue

    # 2. Europe PMC search fallback (DOI, PMID, or exact title).
    epmc_queries = []
    if doi:
        epmc_queries.append('DOI:' + doi)
    if pmid:
        epmc_queries.append('EXT_ID:' + pmid)
    if title:
        epmc_queries.append('TITLE:"' + title.replace('"', '') + '"')
    for qstr in epmc_queries:
        try:
            u = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search?' + urllib.parse.urlencode(
                {'query': qstr, 'format': 'json', 'pageSize': 5}
            )
            d = get_json(u, timeout=8)
            for r0 in (d.get('resultList') or {}).get('result') or []:
                pid = normalize_pmcid(r0.get('pmcid') or '')
                if pid:
                    return pid
        except Exception:
            continue
    return ''


def pmc_aws_discover(pmcid, http_bytes=None):
    """Discover the latest version PDF/XML objects on pmc-oa-opendata AWS S3.

    Uses the 2026 per-article-version prefix layout: {PMCID}.{version}/{PMCID}.{version}.{pdf|xml}.
    Fails fast on missing/unreachable prefixes so callers can fall through to Europe PMC.
    """
    pid = normalize_pmcid(pmcid)
    if not pid:
        return {'version': 0, 'pdf_urls': [], 'xml_urls': []}
    get_bytes = http_bytes if callable(http_bytes) else _bytes_url
    list_url = f'{PMC_S3_BUCKET}/?list-type=2&prefix={urllib.parse.quote(pid + ".", safe="")}&max-keys=50'
    try:
        raw_xml = get_bytes(list_url, timeout=8, max_bytes=2 * 1024 * 1024)
        root = ET.fromstring(raw_xml)
    except Exception:
        return {'version': 0, 'pdf_urls': [], 'xml_urls': []}

    # Collect S3 <Key> entries grouped by integer version N from "{PMCID}.{N}/...".
    ver_pat = re.compile(rf'^({re.escape(pid)}\.(\d+))/(.+)$', re.I)
    by_ver = {}
    for elem in root.iter():
        tag = elem.tag.split('}')[-1] if '}' in elem.tag else elem.tag
        if tag != 'Key' or not elem.text:
            continue
        key = elem.text.strip()
        m = ver_pat.match(key)
        if not m:
            continue
        ver = int(m.group(2))
        by_ver.setdefault(ver, []).append(key)

    if not by_ver:
        return {'version': 0, 'pdf_urls': [], 'xml_urls': []}

    latest_ver = max(by_ver.keys())
    keys = by_ver[latest_ver]
    exact_pdf = f'{pid}.{latest_ver}/{pid}.{latest_ver}.pdf'.lower()
    exact_xml = f'{pid}.{latest_ver}/{pid}.{latest_ver}.xml'.lower()

    pdf_keys = [k for k in keys if k.lower() == exact_pdf] + [
        k for k in keys if k.lower().endswith('.pdf') and k.lower() != exact_pdf
    ]
    xml_keys = [k for k in keys if k.lower() == exact_xml] + [
        k for k in keys if k.lower().endswith('.xml') and k.lower() != exact_xml
    ]
    return {
        'version': latest_ver,
        'pdf_urls': [f'{PMC_S3_BUCKET}/{urllib.parse.quote(k, safe="/._-")}' for k in pdf_keys],
        'xml_urls': [f'{PMC_S3_BUCKET}/{urllib.parse.quote(k, safe="/._-")}' for k in xml_keys],
    }


def _xml_element_text(elem):
    return re.sub(r'\s+', ' ', ''.join(elem.itertext())).strip()


def parse_jats_xml_to_text(xml_bytes):
    """Extract clean title, abstract, body sections, and captions from PMC JATS full-text XML."""
    if not xml_bytes:
        return ''
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return ''

    def local_name(tag):
        return tag.split('}')[-1] if '}' in tag else tag

    chunks = []
    # Title
    for elem in root.iter():
        if local_name(elem.tag) == 'article-title':
            t = _xml_element_text(elem)
            if t:
                chunks.append(f'TITLE: {t}')
            break

    # Abstract(s)
    for elem in root.iter():
        if local_name(elem.tag) == 'abstract':
            t = _xml_element_text(elem)
            if t:
                chunks.append(f'ABSTRACT\n{t}')

    # Body sections and paragraphs (preserving headings without duplicating nested sections).
    def walk_body(node, depth=0):
        lname = local_name(node.tag)
        if lname in ('title', 'label') and depth > 0:
            t = _xml_element_text(node)
            if t:
                chunks.append(t)
            return
        if lname in ('p', 'caption'):
            t = _xml_element_text(node)
            if t:
                chunks.append(t)
            return
        for child in node:
            walk_body(child, depth + 1)

    for elem in root.iter():
        if local_name(elem.tag) == 'body':
            walk_body(elem, 0)
            break

    # Fallback if <body/> was empty or missing.
    if len(chunks) <= 2:
        for elem in root.iter():
            if local_name(elem.tag) == 'p':
                t = _xml_element_text(elem)
                if t:
                    chunks.append(t)

    text = '\n\n'.join(chunks)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def fetch_pmc_fulltext_xml(pmcid, http_bytes=None):
    """Fetch OA JATS full-text XML from PMC AWS S3 or Europe PMC and extract plain text."""
    pid = normalize_pmcid(pmcid)
    if not pid:
        return '', ''
    get_bytes = http_bytes if callable(http_bytes) else _bytes_url
    sources = []
    aws = pmc_aws_discover(pid, http_bytes=get_bytes)
    for u in aws.get('xml_urls') or []:
        sources.append(('PMC AWS S3 XML', u, 10))
    sources.append(('Europe PMC XML', f'https://www.ebi.ac.uk/europepmc/webservices/rest/{pid}/fullTextXML', 15))

    for label, url, timeout in sources:
        try:
            raw = get_bytes(url, timeout=timeout, max_bytes=20 * 1024 * 1024)
            if not raw or b'<' not in raw[:500]:
                continue
            text = parse_jats_xml_to_text(raw)
            if len(text) >= 1000:
                return text, label
        except Exception:
            continue
    return '', ''


def _normalize_ascii_text(value):
    s = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def extract_arxiv_id(text):
    """Extract canonical arXiv ID from DOI (10.48550/arXiv.*), URL, or arXiv:* string."""
    s = str(text or '').strip()
    if not s:
        return ''
    patterns = (
        r'10\.48550/arXiv\.([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7}(?:v\d+)?)',
        r'(?:export\.)?arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7}(?:v\d+)?)(?:\.pdf)?',
        r'arxiv\s*:\s*([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7}(?:v\d+)?)',
    )
    for pat in patterns:
        m = re.search(pat, s, re.I)
        if m:
            return m.group(1).strip().rstrip('.')
    return ''


def normalize_oa_urls(url):
    """Rewrite arXiv abs/pdf URLs into direct arxiv.org and export.arxiv.org PDF candidates."""
    u = str(url or '').strip()
    if not u:
        return [], ''
    if re.search(r'(?:export\.)?arxiv\.org/(?:abs|pdf)/', u, re.I):
        aid = extract_arxiv_id(u)
        if aid:
            return [
                f'https://arxiv.org/pdf/{aid}.pdf',
                f'https://export.arxiv.org/pdf/{aid}.pdf',
            ], aid
    return [u], ''


def _extract_first_author_surname(authors):
    if not authors:
        return ''
    first = authors[0] if isinstance(authors, (list, tuple)) else authors
    if isinstance(first, dict):
        raw = str(first.get('last') or first.get('family') or first.get('lastName') or '').strip()
        if not raw:
            raw = str(first.get('name') or '').strip()
    else:
        raw = str(first or '').strip()
    if not raw:
        return ''
    if ',' in raw:
        surname = raw.split(',', 1)[0].strip()
    else:
        parts = raw.split()
        surname = parts[-1] if parts else ''
    return _normalize_ascii_text(surname)


def search_arxiv_by_title(title, authors=None, http_bytes=None):
    """Deterministic arXiv API exact-title fallback requiring similarity >= 0.92 and author match."""
    clean_title = re.sub(r'\s+', ' ', str(title or '')).replace('"', ' ').strip()
    norm_target = _normalize_ascii_text(clean_title)
    if len(norm_target) < 10:
        return ''
    get_bytes = http_bytes if callable(http_bytes) else _bytes_url
    target_surname = _extract_first_author_surname(authors)
    q = urllib.parse.urlencode({'search_query': f'ti:"{clean_title}"', 'max_results': 5})
    url = 'https://export.arxiv.org/api/query?' + q
    try:
        raw_xml = get_bytes(url, timeout=9, max_bytes=2 * 1024 * 1024)
        root = ET.fromstring(raw_xml)
    except Exception:
        return ''

    atom_ns = '{http://www.w3.org/2005/Atom}'
    best_id = ''
    best_sim = 0.0
    for entry in root.findall(f'{atom_ns}entry'):
        t_elem = entry.find(f'{atom_ns}title')
        id_elem = entry.find(f'{atom_ns}id')
        cand_title = _normalize_ascii_text(t_elem.text if t_elem is not None else '')
        cand_id = extract_arxiv_id(id_elem.text if id_elem is not None else '')
        if not cand_title or not cand_id:
            continue
        sim = difflib.SequenceMatcher(None, norm_target, cand_title).ratio()
        if sim < 0.92:
            continue
        if target_surname:
            a_elems = entry.findall(f'{atom_ns}author/{atom_ns}name')
            if not a_elems:
                continue
            cand_surname = _extract_first_author_surname([a_elems[0].text or ''])
            if cand_surname != target_surname:
                continue
        if sim > best_sim:
            best_sim = sim
            best_id = cand_id
    return best_id


_STOPWORDS = {
    'the', 'and', 'for', 'with', 'from', 'into', 'over', 'under', 'using', 'based',
    'via', 'towards', 'toward', 'study', 'analysis', 'new', 'approach', 'method',
}


def pdf_first_page_matches_title(expected_title, first_page_text):
    """Lightweight sanity check rejecting glaringly unrelated OA PDFs while passing scans."""
    norm_title = _normalize_ascii_text(expected_title)
    norm_page = _normalize_ascii_text(first_page_text[:3000])
    # Never reject short titles or scanned/image-only PDFs with minimal extracted text.
    if len(norm_title) < 10 or len(norm_page) < 40:
        return True
    if norm_title in norm_page:
        return True
    title_words = [w for w in norm_title.split() if len(w) >= 3 and w not in _STOPWORDS]
    if not title_words:
        title_words = [w for w in norm_title.split() if len(w) >= 2]
    page_words = set(norm_page.split())
    if title_words:
        overlap = sum(1 for w in title_words if w in page_words) / len(title_words)
        if overlap >= 0.50:
            return True
    # Check sliding window over the opening tokens for OCR/formatting drift.
    t_tokens = norm_title.split()
    p_tokens = norm_page.split()[:220]
    win = len(t_tokens)
    if win and len(p_tokens) >= win:
        step = max(1, win // 4)
        for i in range(0, len(p_tokens) - win + 1, step):
            chunk = ' '.join(p_tokens[i : i + win])
            if difflib.SequenceMatcher(None, norm_title, chunk).ratio() >= 0.65:
                return True
    return False


def oa_candidates(meta, contact_email='', pmcid=None, http_json=None, http_bytes=None):
    """Return ordered legal/open full-text candidates. No publisher HTML scraping or auth bypass."""
    get_json = http_json if callable(http_json) else _json_url
    doi = str(meta.get('doi') or '').strip()
    out = []
    seen = set()
    found_arxiv_id = ''

    def add(source, url, version='', license_='', arxiv_id=''):
        nonlocal found_arxiv_id
        raw_u = str(url or '').strip()
        if not raw_u.startswith('http'):
            return
        urls, aid_from_url = normalize_oa_urls(raw_u)
        eff_aid = str(arxiv_id or aid_from_url or '').strip()
        if eff_aid and not found_arxiv_id:
            found_arxiv_id = eff_aid
        for u in urls:
            if u.startswith('http') and u not in seen:
                seen.add(u)
                row = {'source': source, 'url': u, 'version': version, 'license': license_}
                if eff_aid:
                    row['arxiv_id'] = eff_aid
                out.append(row)

    def add_arxiv_pair(source, aid, version='preprint'):
        nonlocal found_arxiv_id
        clean_aid = str(aid or '').strip().rstrip('.')
        if not clean_aid:
            return
        if clean_aid.lower().endswith('.pdf'):
            clean_aid = clean_aid[:-4]
        if not found_arxiv_id:
            found_arxiv_id = clean_aid
        add(source, f'https://arxiv.org/pdf/{clean_aid}.pdf', version, arxiv_id=clean_aid)
        add(source, f'https://export.arxiv.org/pdf/{clean_aid}.pdf', version, arxiv_id=clean_aid)

    def maybe_add_arxiv_landing(source, landing_url, version='preprint', license_=''):
        lu = str(landing_url or '').strip()
        if not lu or not re.search(r'(?:export\.)?arxiv\.org/(?:abs|pdf)/', lu, re.I):
            return
        aid = extract_arxiv_id(lu)
        if aid:
            add(source, lu, version, license_, arxiv_id=aid)

    # 1. Resolve PMCID and check NCBI PMC AWS S3 Open Data first (no Proof-of-Work gates).
    resolved_pmc = normalize_pmcid(pmcid) or resolve_pmcid(meta, http_json=get_json)
    if resolved_pmc:
        aws = pmc_aws_discover(resolved_pmc, http_bytes=http_bytes)
        ver_label = f'v{aws["version"]}' if aws.get('version') else ''
        for pdf_url in aws.get('pdf_urls') or []:
            add('PMC AWS S3', pdf_url, ver_label)
        # 2. Europe PMC REST fullTextPDF and render archive fallback.
        add('Europe PMC', f'https://www.ebi.ac.uk/europepmc/webservices/rest/{resolved_pmc}/fullTextPDF', 'published')
        add('Europe PMC Archive', f'https://europepmc.org/backend/ptpmcrender.fcgi?accid={resolved_pmc}&blobtype=pdf', 'published')

    # 3. Deterministic arXiv ID from metadata (including 10.48550/arXiv.* DOIs and abs/pdf URLs).
    direct_aid = str(meta.get('arxiv_id') or '').strip()
    if direct_aid:
        parsed_direct = extract_arxiv_id(direct_aid) or extract_arxiv_id('arXiv:' + direct_aid) or direct_aid
        add_arxiv_pair('arXiv', parsed_direct, 'preprint')
    else:
        for field in ('doi', 'url', 'extra'):
            parsed = extract_arxiv_id(meta.get(field) or '')
            if parsed:
                add_arxiv_pair('arXiv', parsed, 'preprint')
                break

    if doi:
        qdoi = urllib.parse.quote(doi, safe='')
        # 4. Unpaywall (requires contact email).
        if contact_email:
            try:
                d = get_json('https://api.unpaywall.org/v2/' + qdoi + '?' + urllib.parse.urlencode({'email': contact_email}))
                locs = []
                if d.get('best_oa_location'):
                    locs.append(d['best_oa_location'])
                locs += list(d.get('oa_locations') or [])
                for loc in locs:
                    add('Unpaywall', loc.get('url_for_pdf'), loc.get('version', ''), loc.get('license', ''))
                    maybe_add_arxiv_landing('Unpaywall', loc.get('url_for_landing_page'), loc.get('version', ''), loc.get('license', ''))
            except Exception:
                pass
        # 5. OpenAlex OA locations.
        try:
            d = get_json('https://api.openalex.org/works/https://doi.org/' + qdoi)
            locs = []
            if d.get('best_oa_location'):
                locs.append(d['best_oa_location'])
            locs += list(d.get('locations') or [])
            for loc in locs:
                add('OpenAlex', loc.get('pdf_url'), loc.get('version', ''), loc.get('license', ''))
                maybe_add_arxiv_landing('OpenAlex', loc.get('landing_page_url'), loc.get('version', ''), loc.get('license', ''))
        except Exception:
            pass
        # 6. Semantic Scholar OA (optional API key avoids 429 cooldowns).
        try:
            s2_hdrs = {}
            s2_val = os.getenv('SEMANTIC_SCHOLAR_API_KEY', '').strip()
            if s2_val:
                s2_hdrs['x-api-key'] = s2_val
            d = get_json(
                'https://api.semanticscholar.org/graph/v1/paper/DOI:' + qdoi + '?fields=title,openAccessPdf,externalIds',
                headers=s2_hdrs,
            )
            oa = d.get('openAccessPdf') or {}
            add('Semantic Scholar', oa.get('url'), oa.get('status', ''))
            s2_arxiv = str((d.get('externalIds') or {}).get('ArXiv') or '').strip()
            if s2_arxiv:
                add_arxiv_pair('Semantic Scholar (arXiv)', s2_arxiv, 'preprint')
        except Exception:
            pass
        # 7. Crossref full-text/TDM links.
        try:
            d = get_json('https://api.crossref.org/works/' + qdoi)
            for link in (d.get('message') or {}).get('link', []) or []:
                ctype = str(link.get('content-type') or '').lower()
                if 'pdf' in ctype:
                    add('Crossref', link.get('URL'), link.get('content-version', ''))
                else:
                    maybe_add_arxiv_landing('Crossref', link.get('URL'), link.get('content-version', ''))
        except Exception:
            pass

    # 8. Deterministic arXiv API exact-title fallback when no arXiv ID was found yet.
    if not found_arxiv_id and meta.get('title'):
        matched_aid = search_arxiv_by_title(meta.get('title'), authors=meta.get('authors'), http_bytes=http_bytes)
        if matched_aid:
            add_arxiv_pair('arXiv (title match)', matched_aid, 'preprint')

    return out


def _validate_pdf_file(path, expected_title='', check_title=True):
    """Validate PDF readability and first-page title sanity with guaranteed closed PyMuPDF handle."""
    pages = 0
    first_text = ''
    try:
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            pages = len(doc)
            if pages >= 1:
                first_text = (doc[0].get_text('text') or '')[:3000]
        if pages < 1:
            return False, 'empty PDF'
    except Exception:
        return False, 'unreadable PDF'
    if check_title and expected_title and not pdf_first_page_matches_title(expected_title, first_text):
        return False, 'first-page title mismatch'
    return True, ''


def download_candidates(meta, candidates, download_dir, timeout=15, check_title=True):
    d = Path(download_dir)
    d.mkdir(parents=True, exist_ok=True)
    expected_title = str(meta.get('title') or '').strip()
    path = d / safe_filename(expected_title)
    if path.exists() and path.stat().st_size > 1024:
        ok_existing, _ = _validate_pdf_file(path, expected_title=expected_title, check_title=check_title)
        if ok_existing:
            return path, {'source': 'local-existing', 'url': '', 'version': '', 'license': ''}
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    for c in candidates:
        try:
            req = urllib.request.Request(c['url'], headers={'User-Agent': _PMC_UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                head = r.read(4)
                # Strict %PDF magic check fails fast on HTML error/challenge pages.
                if head != b'%PDF':
                    continue
                data = head + r.read(60 * 1024 * 1024 - 4)
            path.write_bytes(data)
            ok_pdf, _ = _validate_pdf_file(path, expected_title=expected_title, check_title=check_title)
            if not ok_pdf:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            return path, c
        except Exception:
            continue
    return None, {}
