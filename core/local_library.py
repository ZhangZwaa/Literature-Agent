"""Local-first SQLite literature library backend."""

import difflib
import hashlib
import html
import json
import re
import shutil
import sqlite3
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from .local_store import conn
from .pdf_resolver import normalize_pmcid, pmc_article_url

ROLE_ORDER = ("inbox", "research", "methods", "review", "projects")
ROLE_PREFIX = {
    "inbox": "00",
    "research": "01",
    "methods": "02",
    "review": "03",
    "projects": "04",
}
DEFAULT_COLLECTIONS = [
    ("00_Inbox", "inbox", 0),
    ("01_Research", "research", 1),
    ("02_Methods", "methods", 2),
    ("03_Review", "review", 3),
    ("04_Projects", "projects", 4),
]
UNFILED_KEY = "__unfiled__"
AI_TAG = "ai-summarized"
VALID_DOC_TYPES = ("published", "manuscript", "local_doc")
_USER_AGENT = "Literature-Agent/2.5.0 (local-first research tool)"


def normalize_doc_type(value, default="published"):
    v = str(value or "").strip().lower()
    if v in VALID_DOC_TYPES:
        return v
    return default


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _new_key(prefix=""):
    return f"{prefix}{uuid.uuid4().hex[:8].upper()}"


def normalize_doi(value):
    s = str(value or "").strip()
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s, flags=re.I)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    return s.strip().rstrip(".,;)").lower()


def normalize_arxiv(value):
    s = str(value or "").strip()
    m = re.search(
        r"(?:arxiv(?:\.org/(?:abs|pdf)/|:\s*))?([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?)",
        s,
        re.I,
    )
    if not m:
        return ""
    return re.sub(r"v\d+$", "", m.group(1).lower())


def normalize_pmid(value):
    s = str(value or "").strip()
    m = re.search(r"(?:pmid\s*[:=]?\s*)?(\d{4,10})", s, re.I)
    return m.group(1) if m else ""


def normalize_title(value):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", str(value or "").lower()).strip()


def extract_year(value):
    m = re.search(r"\b(1[89]\d{2}|20\d{2}|21\d{2})\b", str(value or ""))
    return m.group(1) if m else ""


def safe_pdf_filename(name):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "paper")).strip().rstrip(".")
    if cleaned.lower().endswith(".pdf"):
        cleaned = cleaned[:-4]
    cleaned = (cleaned[:140] or "paper").strip().rstrip(".")
    return cleaned + ".pdf"


def parse_identifier(raw):
    """Classify a raw identifier string as DOI, arXiv ID, PMCID, or PMID."""
    text = str(raw or "").strip()
    if not text:
        return {}
    if re.search(r"10\.\d{4,9}/", text):
        return {"doi": normalize_doi(text)}
    if re.search(r"arxiv", text, re.I) or re.fullmatch(
        r"[0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?", text, re.I
    ):
        aid = normalize_arxiv(text)
        if aid:
            return {"arxiv_id": aid}
    if re.fullmatch(r"(?:pmcid\s*[:=]?\s*)?PMC\d{4,12}", text, re.I) or re.search(
        r"pmc\.ncbi\.nlm\.nih\.gov/articles/(PMC\d{4,12})", text, re.I
    ):
        pmcid = normalize_pmcid(text)
        if pmcid:
            return {"pmcid": pmcid}
    if re.fullmatch(r"(?:pmid\s*[:=]?\s*)?\d{4,10}", text, re.I):
        pid = normalize_pmid(text)
        if pid:
            return {"pmid": pid}
    return {}


def normalize_authors(authors):
    """Normalize author lists from strings, creator dicts, or internal dicts."""
    out = []
    if isinstance(authors, str):
        parts = [p.strip() for p in re.split(r"[;\n]+", authors) if p.strip()]
        if len(parts) == 1 and "," in parts[0] and len(parts[0].split(",")) > 2:
            parts = [p.strip() for p in parts[0].split(",") if p.strip()]
        authors = parts
    for a in authors or []:
        if isinstance(a, dict):
            first = str(a.get("first") or a.get("firstName") or "").strip()
            last = str(a.get("last") or a.get("lastName") or "").strip()
            name = str(a.get("name") or "").strip()
            ctype = str(a.get("creator_type") or a.get("creatorType") or "author").strip() or "author"
            if not name:
                name = " ".join(x for x in (first, last) if x).strip()
            elif not (first or last):
                toks = name.split()
                if len(toks) >= 2:
                    first, last = " ".join(toks[:-1]), toks[-1]
                else:
                    last = name
            if name:
                out.append({"name": name, "first": first, "last": last, "creator_type": ctype})
        else:
            name = str(a or "").strip()
            if not name:
                continue
            toks = name.split()
            if len(toks) >= 2:
                first, last = " ".join(toks[:-1]), toks[-1]
            else:
                first, last = "", name
            out.append({"name": name, "first": first, "last": last, "creator_type": "author"})
    return out


def authors_to_creators(authors):
    out = []
    for a in normalize_authors(authors):
        out.append({
            "creatorType": a.get("creator_type", "author"),
            "firstName": a.get("first", ""),
            "lastName": a.get("last", ""),
            "name": a.get("name", ""),
        })
    return out


def compute_paper_id(meta):
    """Compute a deterministic scholarly identity key for deduplication."""
    doi = normalize_doi(meta.get("doi") or meta.get("DOI"))
    if doi:
        return "doi:" + doi
    arxiv = normalize_arxiv(meta.get("arxiv_id") or "")
    if not arxiv:
        blob = " ".join(str(meta.get(k) or "") for k in ("url", "extra"))
        m = re.search(
            r"arxiv(?:\.org/(?:abs|pdf)/|:\s*)([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?)",
            blob,
            re.I,
        )
        if m:
            arxiv = re.sub(r"v\d+$", "", m.group(1).lower())
    if arxiv:
        return "arxiv:" + arxiv
    pmid = normalize_pmid(meta.get("pmid") or "")
    if pmid:
        return "pmid:" + pmid
    title = normalize_title(meta.get("title") or "")
    year = extract_year(meta.get("year") or meta.get("published") or meta.get("date") or "")
    return "fp:" + hashlib.sha256(f"{title}|{year}".encode("utf-8")).hexdigest()[:24]


def _normalize_tags(tags):
    out = []
    seen = set()
    for t in tags or []:
        val = str(t.get("tag") if isinstance(t, dict) else t or "").strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            out.append(val)
    return out


def _strip_markup(text):
    s = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _http_get_bytes(url, timeout=20, accept="application/json"):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _http_get_json(url, timeout=20):
    return json.loads(_http_get_bytes(url, timeout=timeout, accept="application/json").decode("utf-8", "replace"))


def _openalex_abstract(inv):
    if not isinstance(inv, dict):
        return ""
    pairs = []
    for word, positions in inv.items():
        for pos in positions or []:
            pairs.append((int(pos), word))
    pairs.sort()
    return " ".join(w for _, w in pairs).strip()


def fetch_metadata_by_identifier(doi="", arxiv_id="", pmid="", pmcid=""):
    """Fetch paper metadata from Crossref / OpenAlex / Europe PMC / arXiv without an LLM."""
    doi = normalize_doi(doi)
    arxiv_id = normalize_arxiv(arxiv_id)
    pmid = normalize_pmid(pmid)
    pmcid = normalize_pmcid(pmcid)

    if doi:
        qdoi = urllib.parse.quote(doi, safe="")
        # Crossref
        try:
            data = _http_get_json(f"https://api.crossref.org/works/{qdoi}")
            msg = data.get("message") or {}
            title = " ".join(msg.get("title") or []).strip()
            if title:
                authors = []
                for a in msg.get("author") or []:
                    first = str(a.get("given") or "").strip()
                    last = str(a.get("family") or "").strip()
                    name = str(a.get("name") or "").strip() or " ".join(x for x in (first, last) if x)
                    if name:
                        authors.append({"name": name, "first": first, "last": last, "creator_type": "author"})
                published = ""
                for dk in ("published-print", "published-online", "issued", "created"):
                    parts = ((msg.get(dk) or {}).get("date-parts") or [[]])[0]
                    if parts:
                        published = "-".join(str(x).zfill(2) if i > 0 else str(x) for i, x in enumerate(parts[:3]))
                        break
                journal = " ".join(msg.get("container-title") or []).strip()
                abstract = _strip_markup(msg.get("abstract") or "")
                result = {
                    "title": title,
                    "authors": authors,
                    "year": extract_year(published),
                    "published": published,
                    "journal": journal,
                    "doi": doi,
                    "pmid": "",
                    "pmcid": pmcid,
                    "arxiv_id": arxiv_id,
                    "url": str(msg.get("URL") or f"https://doi.org/{doi}"),
                    "abstract": abstract,
                    "source": "Crossref",
                }
                if not abstract or not result.get("pmcid"):
                    # Try OpenAlex or Europe PMC to fill missing abstract / PMCID.
                    oa = _fetch_openalex_by_doi(doi)
                    if oa:
                        if not result["abstract"] and oa.get("abstract"):
                            result["abstract"] = oa["abstract"]
                        if not result["pmid"] and oa.get("pmid"):
                            result["pmid"] = oa["pmid"]
                        if not result["pmcid"] and oa.get("pmcid"):
                            result["pmcid"] = oa["pmcid"]
                    if not result["abstract"] or not result.get("pmcid"):
                        epmc = _fetch_europe_pmc(f"DOI:{doi}")
                        if epmc:
                            if not result["abstract"] and epmc.get("abstract"):
                                result["abstract"] = epmc["abstract"]
                            if not result["pmid"] and epmc.get("pmid"):
                                result["pmid"] = epmc.get("pmid", "")
                            if not result["pmcid"] and epmc.get("pmcid"):
                                result["pmcid"] = epmc.get("pmcid", "")
                return result
        except Exception:
            pass
        # OpenAlex fallback
        oa = _fetch_openalex_by_doi(doi)
        if oa:
            return oa
        # Europe PMC fallback
        epmc = _fetch_europe_pmc(f"DOI:{doi}")
        if epmc:
            return epmc

    if arxiv_id:
        try:
            url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": arxiv_id})
            raw = _http_get_bytes(url, timeout=20, accept="application/atom+xml").decode("utf-8", "replace")
            root = ET.fromstring(raw)
            ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
            entry = root.find("atom:entry", ns)
            if entry is not None:
                title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", ns) or "")).strip()
                if title and title.lower() != "error":
                    abstract = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", ns) or "")).strip()
                    published = (entry.findtext("atom:published", "", ns) or "")[:10]
                    authors = []
                    for a in entry.findall("atom:author", ns):
                        nm = (a.findtext("atom:name", "", ns) or "").strip()
                        if nm:
                            authors.append(nm)
                    doi_el = entry.findtext("arxiv:doi", "", ns) or ""
                    return {
                        "title": title,
                        "authors": normalize_authors(authors),
                        "year": extract_year(published),
                        "published": published,
                        "journal": "arXiv",
                        "doi": normalize_doi(doi_el),
                        "pmid": "",
                        "pmcid": "",
                        "arxiv_id": arxiv_id,
                        "url": f"https://arxiv.org/abs/{arxiv_id}",
                        "abstract": abstract,
                        "source": "arXiv",
                    }
        except Exception:
            pass

    if pmcid:
        epmc = _fetch_europe_pmc(f"PMCID:{pmcid}")
        if epmc:
            if not epmc.get("pmcid"):
                epmc["pmcid"] = pmcid
            return epmc

    if pmid:
        epmc = _fetch_europe_pmc(f"EXT_ID:{pmid}")
        if epmc:
            if not epmc.get("pmid"):
                epmc["pmid"] = pmid
            return epmc
        # NCBI ESummary fallback
        try:
            url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urllib.parse.urlencode(
                {"db": "pubmed", "id": pmid, "retmode": "json"}
            )
            data = _http_get_json(url)
            rec = (data.get("result") or {}).get(pmid) or {}
            title = _strip_markup(rec.get("title") or "").rstrip(".")
            if title:
                authors = [a.get("name", "") for a in (rec.get("authors") or []) if a.get("name")]
                published = str(rec.get("pubdate") or rec.get("sortpubdate") or "").strip()
                doi_val = ""
                pmcid_val = ""
                for aid in rec.get("articleids") or []:
                    if aid.get("idtype") == "doi":
                        doi_val = normalize_doi(aid.get("value"))
                    elif aid.get("idtype") == "pmc":
                        pmcid_val = normalize_pmcid(aid.get("value"))
                return {
                    "title": title,
                    "authors": normalize_authors(authors),
                    "year": extract_year(published),
                    "published": published,
                    "journal": str(rec.get("fulljournalname") or rec.get("source") or "").strip(),
                    "doi": doi_val,
                    "pmid": pmid,
                    "pmcid": pmcid_val,
                    "arxiv_id": "",
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    "abstract": "",
                    "source": "PubMed",
                }
        except Exception:
            pass

    return None


def _fetch_openalex_by_doi(doi):
    try:
        qdoi = urllib.parse.quote(doi, safe="")
        w = _http_get_json(f"https://api.openalex.org/works/https://doi.org/{qdoi}")
        title = str(w.get("title") or "").strip()
        if not title:
            return None
        authors = []
        for auth in w.get("authorships") or []:
            nm = ((auth.get("author") or {}).get("display_name") or "").strip()
            if nm:
                authors.append(nm)
        pub_date = str(w.get("publication_date") or w.get("publication_year") or "").strip()
        journal = str((((w.get("primary_location") or {}).get("source") or {}).get("display_name") or "")).strip()
        ids = w.get("ids") or {}
        return {
            "title": title,
            "authors": normalize_authors(authors),
            "year": extract_year(pub_date),
            "published": pub_date,
            "journal": journal,
            "doi": normalize_doi(w.get("doi") or doi),
            "pmid": normalize_pmid(ids.get("pmid") or ""),
            "pmcid": normalize_pmcid(ids.get("pmcid") or ""),
            "arxiv_id": "",
            "url": f"https://doi.org/{doi}",
            "abstract": _openalex_abstract(w.get("abstract_inverted_index")),
            "source": "OpenAlex",
        }
    except Exception:
        return None


def _fetch_europe_pmc(query):
    try:
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(
            {"query": query, "format": "json", "pageSize": 3, "resultType": "core"}
        )
        data = _http_get_json(url)
        results = (data.get("resultList") or {}).get("result") or []
        if not results:
            return None
        r = results[0]
        title = _strip_markup(r.get("title") or "").rstrip(".")
        if not title:
            return None
        author_str = str(r.get("authorString") or "").strip()
        authors = [x.strip() for x in author_str.split(",") if x.strip()] if author_str else []
        published = str(r.get("firstPublicationDate") or r.get("pubYear") or "").strip()
        doi = normalize_doi(r.get("doi") or "")
        pmid = normalize_pmid(r.get("pmid") or "")
        pmcid = normalize_pmcid(r.get("pmcid") or "")
        fallback_url = (
            f"https://doi.org/{doi}"
            if doi
            else (f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else pmc_article_url(pmcid))
        )
        return {
            "title": title,
            "authors": normalize_authors(authors),
            "year": extract_year(published),
            "published": published,
            "journal": str(r.get("journalTitle") or "").strip(),
            "doi": doi,
            "pmid": pmid,
            "pmcid": pmcid,
            "arxiv_id": "",
            "url": fallback_url,
            "abstract": _strip_markup(r.get("abstractText") or ""),
            "source": "Europe PMC",
        }
    except Exception:
        return None


_TITLE_STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "for", "and", "or", "to", "with", "by", "from",
    "via", "using", "toward", "towards", "based", "into", "over", "under", "between",
    "study", "analysis", "approach", "method", "methods", "new", "novel",
}


def _significant_tokens(text):
    norm = normalize_title(text)
    return [t for t in norm.split() if len(t) >= 2 and t not in _TITLE_STOPWORDS]


def title_similarity_score(title_a, title_b):
    """Compute a conservative title similarity score in [0.0, 1.0]."""
    na = normalize_title(title_a)
    nb = normalize_title(title_b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta = set(_significant_tokens(title_a))
    tb = set(_significant_tokens(title_b))
    if not ta or not tb:
        return round(seq, 4)
    dice = (2.0 * len(ta & tb)) / (len(ta) + len(tb))
    overlap = len(ta & tb) / min(len(ta), len(tb))
    return round(max(seq, dice, 0.85 * overlap if min(len(ta), len(tb)) >= 3 else 0.0), 4)


def title_matches_pdf_text(candidate_title, first_page_text, fallback_title=""):
    """Verify whether a candidate title matches a PDF's extracted page-1 text/title."""
    cand_tokens = _significant_tokens(candidate_title)
    page_norm = normalize_title(first_page_text)
    fb_score = title_similarity_score(candidate_title, fallback_title) if fallback_title else 0.0

    if not page_norm or len(page_norm) < 12:
        if fallback_title and cand_tokens:
            return (fb_score >= 0.55, fb_score)
        return (True, 1.0)

    if not cand_tokens:
        return (fb_score >= 0.55, fb_score)

    # Localized top-of-page match so scattered citation words cannot impersonate the paper title.
    head_norm = normalize_title(str(first_page_text or "")[:1500])
    head_tokens = head_norm.split()

    # Substring check for short exact titles.
    cand_norm = normalize_title(candidate_title)
    if cand_norm and len(cand_norm) >= 12 and cand_norm in head_norm:
        return (True, max(fb_score, 0.95))

    cand_set = set(cand_tokens)
    win_size = max(len(cand_tokens) * 3, 12)
    if len(head_tokens) <= win_size:
        best_hits = len(cand_set & set(head_tokens))
    else:
        best_hits = 0
        for i in range(0, len(head_tokens) - win_size + 1):
            hits = len(cand_set & set(head_tokens[i : i + win_size]))
            if hits > best_hits:
                best_hits = hits
                if best_hits == len(cand_set):
                    break

    coverage = (best_hits / len(cand_set)) if cand_set else 0.0
    score = max(fb_score, coverage * 0.9)
    matched = (fb_score >= 0.62) or (coverage >= 0.75 and best_hits >= min(2, len(cand_set)))
    return (matched, round(score, 4))


def inspect_pdf_document(pdf_path, fallback_filename=None, injected_text=None, injected_info=None):
    """Inspect pages 1-2 of a PDF safely (context-managed PyMuPDF) and extract identifiers/title."""
    path = Path(pdf_path)
    page_count = 0
    first_page_text = ""
    first_pages_text = ""
    pdf_info = {}

    if injected_text is not None:
        if isinstance(injected_text, (list, tuple)):
            first_page_text = str(injected_text[0] if injected_text else "")
            first_pages_text = "\n".join(str(p) for p in injected_text[:2])
            page_count = len(injected_text)
        else:
            first_page_text = str(injected_text)
            first_pages_text = first_page_text
            page_count = 1
        pdf_info = dict(injected_info or {})
    else:
        try:
            import pymupdf

            with pymupdf.open(str(path)) as doc:
                page_count = len(doc)
                pdf_info = dict(doc.metadata or {})
                chunks = []
                for idx in range(min(2, len(doc))):
                    chunks.append(doc[idx].get_text("text") or "")
                first_page_text = chunks[0] if chunks else ""
                first_pages_text = "\n".join(chunks)
        except Exception:
            pass

    # Prioritize metadata and top of page 1 before scanning page 2 so cited DOIs do not preempt.
    priority_blob = " ".join(
        [
            str(pdf_info.get("subject") or ""),
            str(pdf_info.get("keywords") or ""),
            first_page_text[:2500],
        ]
    )
    full_blob = priority_blob + "\n" + first_pages_text[:12000]

    candidate_dois = []
    for raw_doi in re.findall(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", priority_blob):
        nd = normalize_doi(raw_doi)
        if nd and nd not in candidate_dois:
            candidate_dois.append(nd)
    for raw_doi in re.findall(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", full_blob):
        nd = normalize_doi(raw_doi)
        if nd and nd not in candidate_dois:
            candidate_dois.append(nd)

    doi = candidate_dois[0] if candidate_dois else ""
    arxiv_match = re.search(
        r"arxiv(?:\.org/(?:abs|pdf)/|:\s*)([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?)",
        priority_blob,
        re.I,
    ) or re.search(
        r"arxiv(?:\.org/(?:abs|pdf)/|:\s*)([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?)",
        full_blob,
        re.I,
    )
    arxiv_id = normalize_arxiv(arxiv_match.group(1)) if arxiv_match else ""

    pmid_match = re.search(r"\bPMID\s*[:=]?\s*(\d{4,10})\b", priority_blob, re.I) or re.search(
        r"\bPMID\s*[:=]?\s*(\d{4,10})\b", full_blob, re.I
    )
    pmid = normalize_pmid(pmid_match.group(1)) if pmid_match else ""
    pmcid_match = re.search(r"\b(PMC\d{4,12})\b", priority_blob, re.I) or re.search(
        r"\b(PMC\d{4,12})\b", full_blob, re.I
    )
    pmcid = normalize_pmcid(pmcid_match.group(1)) if pmcid_match else ""

    # Candidate title from PDF metadata or top lines of page 1.
    detected_title = ""
    raw_title = str(pdf_info.get("title") or "").strip()
    if raw_title and len(raw_title) >= 8 and not raw_title.lower().endswith(".pdf") and "untitled" not in raw_title.lower():
        detected_title = raw_title
    elif first_page_text or first_pages_text:
        for line in (first_page_text or first_pages_text).splitlines():
            clean = re.sub(r"\s+", " ", line).strip()
            if 15 <= len(clean) <= 220 and not re.match(
                r"^(?:doi|http|arxiv|pmid|page\s+\d+|volume|journal|copyright|issn|received|accepted|published)",
                clean,
                re.I,
            ):
                detected_title = clean
                break

    if not detected_title:
        stem = Path(fallback_filename or path.name).stem
        detected_title = re.sub(r"[_]+", " ", stem).strip() or "Untitled"

    authors = normalize_authors(str(pdf_info.get("author"))) if pdf_info.get("author") else []
    return {
        "title": detected_title,
        "detected_title": detected_title,
        "authors": authors,
        "doi": doi,
        "candidate_dois": candidate_dois,
        "arxiv_id": arxiv_id,
        "pmid": pmid,
        "pmcid": pmcid,
        "page_count": page_count,
        "first_page_text": first_page_text,
        "first_pages_text": first_pages_text,
        "filename": Path(fallback_filename or path.name).name,
    }


def extract_pdf_metadata(
    pdf_path,
    fallback_filename=None,
    online_lookup=True,
    fetcher=None,
    enricher=None,
    injected_text=None,
    injected_info=None,
):
    """Extract DOI/arXiv/PMID/PMCID/title from pages 1-2 with stray-DOI cross-check."""
    inspected = inspect_pdf_document(
        pdf_path,
        fallback_filename=fallback_filename,
        injected_text=injected_text,
        injected_info=injected_info,
    )
    meta = {
        "title": inspected["detected_title"],
        "authors": list(inspected["authors"]),
        "year": "",
        "published": "",
        "journal": "",
        "doi": inspected["doi"],
        "pmid": inspected["pmid"],
        "pmcid": inspected["pmcid"],
        "arxiv_id": inspected["arxiv_id"],
        "url": "",
        "abstract": "",
        "page_count": inspected["page_count"],
        "metadata_warning": "",
        "online_match_found": False,
    }

    if online_lookup:
        lookup_fn = fetcher if callable(fetcher) else fetch_metadata_by_identifier

        def _enrich_fn(t, d):
            if callable(enricher):
                return enricher(t, d)
            from .metadata_enrichment import enrich_metadata
            return enrich_metadata(t, d)

        found = None
        first_page_text = inspected["first_page_text"]
        detected_title = inspected["detected_title"]
        has_text = len(normalize_title(first_page_text)) >= 20

        if meta["doi"] or meta["arxiv_id"] or meta["pmid"]:
            cand = lookup_fn(doi=meta["doi"], arxiv_id=meta["arxiv_id"], pmid=meta["pmid"])
            if cand and cand.get("title") and has_text:
                ok_match, _ = title_matches_pdf_text(cand["title"], first_page_text, detected_title)
                if not ok_match:
                    bad_id = meta["doi"] or meta["arxiv_id"] or meta["pmid"]
                    meta["metadata_warning"] = (
                        f"Ignored mismatched identifier ({bad_id}) from PDF; fell back to title lookup."
                    )
                    meta["doi"] = ""
                    meta["arxiv_id"] = ""
                    meta["pmid"] = ""
                    cand = None
            found = cand

        if not found and detected_title and len(detected_title) >= 12:
            try:
                enriched = _enrich_fn(detected_title, "")
                cand = None
                if enriched and enriched.get("doi"):
                    cand = lookup_fn(doi=enriched["doi"])
                    if cand and not cand.get("abstract") and enriched.get("abstract"):
                        cand["abstract"] = enriched["abstract"]
                elif enriched and enriched.get("title"):
                    cand = {
                        "title": enriched.get("title") or "",
                        "doi": normalize_doi(enriched.get("doi") or ""),
                        "pmid": normalize_pmid(enriched.get("pmid") or ""),
                        "pmcid": normalize_pmcid(enriched.get("pmcid") or ""),
                        "abstract": enriched.get("abstract") or "",
                    }
                elif enriched:
                    cand = {
                        "doi": normalize_doi(enriched.get("doi") or ""),
                        "pmid": normalize_pmid(enriched.get("pmid") or ""),
                        "pmcid": normalize_pmcid(enriched.get("pmcid") or ""),
                        "abstract": enriched.get("abstract") or "",
                    }
                if cand and cand.get("title") and has_text:
                    ok_match, _ = title_matches_pdf_text(cand["title"], first_page_text, detected_title)
                    if not ok_match:
                        cand = None
                found = cand
            except Exception:
                pass

        if found:
            meta["online_match_found"] = True
            for k in ("title", "authors", "year", "published", "journal", "doi", "pmid", "pmcid", "arxiv_id", "url", "abstract"):
                val = found.get(k)
                if k == "authors" and val:
                    meta["authors"] = normalize_authors(val)
                elif val and (not meta.get(k) or k in ("title", "journal", "published", "year", "abstract")):
                    meta[k] = val
    return meta


def check_pdf_match_for_item(item, inspected, library=None):
    """Compare an uploaded PDF's extracted metadata against the target library item.

    Returns {mismatch, reason, similarity, matched_paper}.
    """
    target_key = str(item.get("key") or item.get("item_key") or "").strip()
    id_checks = (
        ("doi", "DOI", normalize_doi),
        ("arxiv_id", "arXiv ID", normalize_arxiv),
        ("pmid", "PMID", normalize_pmid),
    )
    mismatch = False
    reason = ""
    similarity = 1.0
    id_matched = False

    for field, label, norm_fn in id_checks:
        t_val = norm_fn(item.get(field) or "")
        p_val = norm_fn(inspected.get(field) or "")
        if t_val and p_val:
            if t_val == p_val:
                id_matched = True
            else:
                mismatch = True
                reason = f"{label} mismatch: paper has {t_val}, PDF has {p_val}."
                similarity = 0.0
                break

    if not mismatch and not id_matched:
        fp_text = str(inspected.get("first_page_text") or "")
        if len(normalize_title(fp_text)) >= 40:
            ok_match, score = title_matches_pdf_text(
                item.get("title") or "",
                fp_text,
                inspected.get("detected_title") or "",
            )
            similarity = score
            if not ok_match:
                mismatch = True
                reason = f"Title mismatch (similarity {int(round(score * 100))}%)."

    matched_paper = None
    if mismatch and library is not None:
        p_doi = normalize_doi(inspected.get("doi") or "")
        p_arxiv = normalize_arxiv(inspected.get("arxiv_id") or "")
        p_pmid = normalize_pmid(inspected.get("pmid") or "")
        fp_text = str(inspected.get("first_page_text") or "")
        det_title = str(inspected.get("detected_title") or "")
        det_norm = normalize_title(det_title)
        best_row = None
        best_rank = (-1.0, -1)
        with library._conn() as c:
            rows = c.execute("SELECT item_key, title, year, doi, arxiv_id, pmid FROM items").fetchall()
            att_keys = {
                r["item_key"] for r in c.execute("SELECT DISTINCT item_key FROM attachments").fetchall()
            }
        for r in rows:
            ik = r["item_key"]
            if ik == target_key:
                continue
            has_pdf = ik in att_keys
            rank = None
            if (
                (p_doi and normalize_doi(r["doi"] or "") == p_doi)
                or (p_arxiv and normalize_arxiv(r["arxiv_id"] or "") == p_arxiv)
                or (p_pmid and normalize_pmid(r["pmid"] or "") == p_pmid)
            ):
                rank = (2.0, 0 if has_pdf else 1)
            else:
                ok_m, sc = title_matches_pdf_text(r["title"] or "", fp_text, det_title)
                if not ok_m and det_norm and len(det_norm) >= 12 and normalize_title(r["title"] or "") == det_norm:
                    ok_m, sc = True, 0.95
                if ok_m and sc >= 0.65:
                    rank = (round(sc, 2), 0 if has_pdf else 1)
            if rank is not None and rank > best_rank:
                best_rank = rank
                best_row = {
                    "key": ik,
                    "title": r["title"] or "Untitled",
                    "year": r["year"] or "",
                    "doi": r["doi"] or "",
                    "arxiv_id": r["arxiv_id"] or "",
                    "pmid": r["pmid"] or "",
                    "has_pdf": has_pdf,
                }
        matched_paper = best_row

    return {
        "mismatch": mismatch,
        "reason": reason,
        "similarity": round(float(similarity), 4),
        "matched_paper": matched_paper,
    }


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class LocalLibrary:
    """Thread-safe local-first literature library backed by SQLite."""

    def __init__(self, base_dir=None, db_path=None, settings_reader=None):
        self.base_dir = Path(base_dir) if base_dir else Path(__file__).resolve().parent.parent
        self.db_path = Path(db_path) if db_path else None
        self._settings_reader = settings_reader
        self.ensure_default_collections()

    def _conn(self):
        return conn(self.db_path)

    def _read_settings(self, settings=None):
        if settings is not None:
            return settings
        if callable(self._settings_reader):
            try:
                return self._settings_reader() or {}
            except Exception:
                return {}
        try:
            path = self.base_dir / "agent_settings.json"
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
        return {}

    # ------------------------------------------------------------------
    # Collections & Roles
    # ------------------------------------------------------------------

    def ensure_default_collections(self):
        now = _now_iso()
        with self._conn() as c:
            count = c.execute("SELECT COUNT(*) AS n FROM collections").fetchone()["n"]
            if count == 0:
                for name, role, order in DEFAULT_COLLECTIONS:
                    c.execute(
                        "INSERT INTO collections(collection_key, name, parent_key, role, sort_order, created_at) VALUES(?,?,?,?,?,?)",
                        (_new_key("C_"), name, None, role, order, now),
                    )

    def list_collections(self):
        self.ensure_default_collections()
        with self._conn() as c:
            rows = c.execute(
                "SELECT collection_key, name, parent_key, role, sort_order, created_at FROM collections ORDER BY sort_order ASC, lower(name) ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_role_sets(self, settings=None):
        """Resolve role -> list of top-level collection keys.

        Stale legacy Zotero keys saved in agent_settings.json are ignored and
        automatically fall back to local collections.role (then numeric prefix).
        """
        colls = self.list_collections()
        tops = [r for r in colls if not r.get("parent_key")]
        top_keys = {r["collection_key"] for r in tops}
        by_role = {role: [] for role in ROLE_ORDER}
        for r in tops:
            rv = str(r.get("role") or "").strip().lower()
            if rv in by_role:
                by_role[rv].append(r["collection_key"])

        cfg_root = self._read_settings(settings)
        cfg = cfg_root.get("library_roles") or cfg_root.get("zotero_integration") or {}
        saved_sets = cfg.get("role_sets") or {}
        legacy = cfg.get("roles") or {}
        out = {}
        for role in ROLE_ORDER:
            if role == "inbox":
                raw_vals = [str(cfg.get("inbox_key") or legacy.get("inbox") or "").strip()]
            else:
                vals = saved_sets.get(role)
                raw_vals = vals if isinstance(vals, list) else [str(legacy.get(role) or "").strip()]
            valid = list(dict.fromkeys(str(k).strip() for k in (raw_vals or []) if str(k).strip() in top_keys))
            if not valid:
                valid = list(by_role.get(role) or [])
            if not valid:
                prefix = ROLE_PREFIX[role]
                matches = [r["collection_key"] for r in tops if str(r.get("name") or "").startswith(prefix)]
                if len(matches) == 1:
                    valid = matches
            out[role] = valid
        return out

    def get_role_map(self, settings=None):
        sets = self.get_role_sets(settings)
        cfg_root = self._read_settings(settings)
        cfg = cfg_root.get("library_roles") or cfg_root.get("zotero_integration") or {}
        defaults = cfg.get("role_defaults") or {}
        legacy = cfg.get("roles") or {}
        out = {}
        for role in ROLE_ORDER:
            if role == "inbox":
                if sets[role]:
                    out[role] = sets[role][0]
            else:
                k = str(defaults.get(role) or legacy.get(role) or "").strip()
                if k in sets[role]:
                    out[role] = k
                elif sets[role]:
                    out[role] = sets[role][0]
        return out

    def get_inbox_key(self, settings=None):
        rmap = self.get_role_map(settings)
        if rmap.get("inbox"):
            return rmap["inbox"]
        colls = self.list_collections()
        for r in colls:
            if str(r.get("role") or "").lower() == "inbox":
                return r["collection_key"]
        for r in colls:
            if str(r.get("name") or "").startswith("00"):
                return r["collection_key"]
        if colls:
            return colls[0]["collection_key"]
        created = self.create_collection("00_Inbox", parent_key=None, role="inbox")
        return created["collection_key"]

    def get_integration_snapshot(self, settings=None):
        colls = self.list_collections()
        tops = [r for r in colls if not r.get("parent_key")]
        sets = self.get_role_sets(settings)
        defaults = self.get_role_map(settings)
        rows = sorted(
            [{"key": r["collection_key"], "name": r["name"], "role": r.get("role", "")} for r in tops],
            key=lambda x: x["name"].lower(),
        )
        names = {x["key"]: x["name"] for x in rows}
        cfg_root = self._read_settings(settings)
        cfg = cfg_root.get("library_roles") or cfg_root.get("zotero_integration") or {}
        return {
            "roles": defaults,
            "role_sets": sets,
            "role_defaults": defaults,
            "role_names": {r: names.get(k, "") for r, k in defaults.items()},
            "collections": rows,
            "sync_status_tags": bool(cfg.get("sync_status_tags", True)),
        }

    def collection_catalog(self, settings=None):
        colls = self.list_collections()
        by_key = {r["collection_key"]: r for r in colls}
        rows = []
        for r in colls:
            parts = [r["name"]]
            parent = r.get("parent_key")
            seen = {r["collection_key"]}
            root_key = r["collection_key"]
            while parent and parent in by_key and parent not in seen:
                seen.add(parent)
                root_key = parent
                pr = by_key[parent]
                parts.insert(0, pr["name"])
                parent = pr.get("parent_key")
            rows.append({
                "key": r["collection_key"],
                "name": r["name"],
                "path": " -> ".join(parts),
                "parts": parts,
                "root": parts[0] if parts else "",
                "root_key": root_key,
                "parent": r.get("parent_key") or None,
                "role": r.get("role") or "",
                "sort_order": int(r.get("sort_order") or 0),
            })
        rows.sort(key=lambda x: [p.lower() for p in x["parts"]])
        return rows

    def create_collection(self, name, parent_key=None, role=""):
        clean = str(name or "").strip()
        if not clean:
            raise ValueError("Folder name is required")
        parent = str(parent_key or "").strip() or None
        role = str(role or "").strip().lower()
        if role and role not in ROLE_ORDER:
            role = ""
        with self._conn() as c:
            if parent:
                exists = c.execute(
                    "SELECT 1 FROM collections WHERE collection_key=?", (parent,)
                ).fetchone()
                if not exists:
                    raise ValueError(f"Parent folder not found: {parent}")
            dup = c.execute(
                "SELECT collection_key FROM collections WHERE COALESCE(parent_key,'')=? AND lower(name)=lower(?)",
                (parent or "", clean),
            ).fetchone()
            if dup:
                raise ValueError(f"Folder already exists: {clean}")
            max_order = c.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS m FROM collections WHERE COALESCE(parent_key,'')=?",
                (parent or "",),
            ).fetchone()["m"]
            key = _new_key("C_")
            now = _now_iso()
            c.execute(
                "INSERT INTO collections(collection_key, name, parent_key, role, sort_order, created_at) VALUES(?,?,?,?,?,?)",
                (key, clean, parent, role, int(max_order) + 1, now),
            )
        return {
            "collection_key": key,
            "key": key,
            "name": clean,
            "parent_key": parent,
            "role": role,
            "sort_order": int(max_order) + 1,
            "created_at": now,
        }

    def create_collection_path(self, raw_path, settings=None):
        parts = [p.strip() for p in str(raw_path or "").replace("→", "->").split("->") if p.strip()]
        if not parts:
            raise ValueError("Folder path is required")
        catalog = self.collection_catalog(settings)
        top_by_name = {x["name"].lower(): x for x in catalog if not x.get("parent")}
        root_entry = top_by_name.get(parts[0].lower())
        if not root_entry:
            m = re.match(r"^(\d{2})(?:[_\- &]|$)", parts[0])
            if m:
                role = next((r for r, p in ROLE_PREFIX.items() if p == m.group(1)), None)
                role_key = self.get_role_map(settings).get(role) if role else None
                root_entry = next((x for x in catalog if x["key"] == role_key), None)
        if not root_entry:
            root_created = self.create_collection(parts[0], parent_key=None)
            parent = root_created["collection_key"]
            current_path = parts[0]
        else:
            parent = root_entry["key"]
            current_path = root_entry["name"]

        for seg in parts[1:]:
            catalog = self.collection_catalog(settings)
            nxt_path = f"{current_path} -> {seg}"
            existing = next(
                (x for x in catalog if x.get("parent") == parent and x["name"].lower() == seg.lower()),
                None,
            )
            if existing:
                parent = existing["key"]
                current_path = existing["path"]
            else:
                created = self.create_collection(seg, parent_key=parent)
                parent = created["collection_key"]
                current_path = nxt_path
        return {"key": parent, "path": current_path}

    def rename_collection(self, collection_key, new_name):
        key = str(collection_key or "").strip()
        clean = str(new_name or "").strip()
        if not key or not clean:
            raise ValueError("Folder key and new name are required")
        with self._conn() as c:
            row = c.execute(
                "SELECT collection_key, parent_key FROM collections WHERE collection_key=?", (key,)
            ).fetchone()
            if not row:
                raise KeyError(f"Folder not found: {key}")
            dup = c.execute(
                "SELECT 1 FROM collections WHERE COALESCE(parent_key,'')=? AND lower(name)=lower(?) AND collection_key<>?",
                (row["parent_key"] or "", clean, key),
            ).fetchone()
            if dup:
                raise ValueError(f"A sibling folder named '{clean}' already exists")
            c.execute("UPDATE collections SET name=? WHERE collection_key=?", (clean, key))
        return {"key": key, "name": clean}

    def delete_collection(self, collection_key, settings=None):
        """Delete a folder and its subfolders safely without deleting any papers.

        Any paper that would be left with zero collection memberships is
        automatically moved into the active Inbox folder so it stays visible.
        """
        key = str(collection_key or "").strip()
        if not key:
            raise ValueError("Folder key is required")
        inbox_key = self.get_inbox_key(settings)
        if key == inbox_key:
            raise ValueError("Cannot delete the active Inbox folder")

        colls = self.list_collections()
        by_key = {r["collection_key"]: r for r in colls}
        if key not in by_key:
            raise KeyError(f"Folder not found: {key}")

        children_map = {}
        for r in colls:
            p = r.get("parent_key")
            if p:
                children_map.setdefault(p, []).append(r["collection_key"])

        to_delete = []
        stack = [key]
        while stack:
            cur = stack.pop()
            if cur in to_delete:
                continue
            to_delete.append(cur)
            stack.extend(children_map.get(cur, []))

        if inbox_key in to_delete:
            raise ValueError("Cannot delete a folder containing the active Inbox")

        placeholders = ",".join("?" for _ in to_delete)
        moved_to_inbox = []
        with self._conn() as c:
            affected = [
                r["item_key"]
                for r in c.execute(
                    f"SELECT DISTINCT item_key FROM item_collections WHERE collection_key IN ({placeholders})",
                    to_delete,
                ).fetchall()
            ]
            c.execute(f"DELETE FROM item_collections WHERE collection_key IN ({placeholders})", to_delete)
            c.execute(f"DELETE FROM project_paper_roles WHERE collection_key IN ({placeholders})", to_delete)
            c.execute(f"DELETE FROM project_artifacts WHERE collection_key IN ({placeholders})", to_delete)
            c.execute(f"DELETE FROM project_briefs WHERE collection_key IN ({placeholders})", to_delete)
            # Delete deepest children first to keep parent_key clean.
            for dk in reversed(to_delete):
                c.execute("DELETE FROM collections WHERE collection_key=?", (dk,))
            for ik in affected:
                rem = c.execute(
                    "SELECT COUNT(*) AS n FROM item_collections WHERE item_key=?", (ik,)
                ).fetchone()["n"]
                if rem == 0:
                    c.execute(
                        "INSERT OR IGNORE INTO item_collections(item_key, collection_key) VALUES(?,?)",
                        (ik, inbox_key),
                    )
                    moved_to_inbox.append(ik)
        return {
            "deleted_keys": to_delete,
            "affected_items": len(affected),
            "moved_to_inbox": moved_to_inbox,
            "inbox_key": inbox_key,
        }

    # ------------------------------------------------------------------
    # Items, Deduplication, Tags, Locations
    # ------------------------------------------------------------------

    def find_duplicate(self, meta):
        pid = compute_paper_id(meta)
        doi = normalize_doi(meta.get("doi") or meta.get("DOI"))
        arxiv_id = normalize_arxiv(meta.get("arxiv_id") or "")
        pmid = normalize_pmid(meta.get("pmid") or "")
        pmcid = normalize_pmcid(meta.get("pmcid") or meta.get("PMCID") or "")
        title = normalize_title(meta.get("title") or "")
        year = extract_year(meta.get("year") or meta.get("published") or meta.get("date") or "")
        with self._conn() as c:
            row = c.execute("SELECT item_key FROM items WHERE paper_id=?", (pid,)).fetchone()
            if row:
                return row["item_key"]
            if doi:
                row = c.execute("SELECT item_key FROM items WHERE lower(doi)=? AND doi<>''", (doi,)).fetchone()
                if row:
                    return row["item_key"]
            if arxiv_id:
                row = c.execute(
                    "SELECT item_key FROM items WHERE lower(arxiv_id)=? AND arxiv_id<>''", (arxiv_id,)
                ).fetchone()
                if row:
                    return row["item_key"]
            if pmid:
                row = c.execute("SELECT item_key FROM items WHERE pmid=? AND pmid<>''", (pmid,)).fetchone()
                if row:
                    return row["item_key"]
            if pmcid:
                row = c.execute("SELECT item_key FROM items WHERE upper(pmcid)=? AND pmcid<>''", (pmcid,)).fetchone()
                if row:
                    return row["item_key"]
            if title and len(title) >= 8:
                rows = c.execute("SELECT item_key, title, year FROM items").fetchall()
                for r in rows:
                    if normalize_title(r["title"]) == title and (not year or not r["year"] or r["year"] == year):
                        return r["item_key"]
        return None

    def _hydrate_item(self, c, row):
        if not row:
            return None
        d = dict(row)
        ik = d["item_key"]
        try:
            authors = normalize_authors(json.loads(d.get("authors_json") or "[]"))
        except Exception:
            authors = []
        cols = [
            r["collection_key"]
            for r in c.execute(
                "SELECT collection_key FROM item_collections WHERE item_key=?", (ik,)
            ).fetchall()
        ]
        tags = [
            r["tag"]
            for r in c.execute(
                "SELECT tag FROM item_tags WHERE item_key=? ORDER BY lower(tag) ASC", (ik,)
            ).fetchall()
        ]
        atts = [
            dict(r)
            for r in c.execute(
                "SELECT attachment_key, item_key, file_path, filename, sha256, source, page_count, created_at FROM attachments WHERE item_key=? ORDER BY created_at DESC",
                (ik,),
            ).fetchall()
        ]
        card_row = c.execute(
            "SELECT item_key, evidence_level, card_json, raw_text, model, updated_at FROM research_cards WHERE item_key=?",
            (ik,),
        ).fetchone()
        card = None
        if card_row:
            try:
                parsed = json.loads(card_row["card_json"] or "{}")
            except Exception:
                parsed = {}
            if parsed:
                parsed.setdefault("evidence_level", card_row["evidence_level"] or "full_text")
                card = parsed
        has_pdf = any(self._resolve_attachment_path(a["file_path"]).is_file() for a in atts)
        summarized = bool(card) or any(t.lower() == AI_TAG.lower() for t in tags)
        pmcid = normalize_pmcid(d.get("pmcid") or "")
        doc_type = normalize_doc_type(d.get("doc_type") or "published")
        return {
            "key": ik,
            "item_key": ik,
            "action_key": ik,
            "zotero_keys": [ik],
            "duplicate_count": 1,
            "paper_id": d["paper_id"],
            "title": d["title"] or "Untitled",
            "authors": authors,
            "creators": authors_to_creators(authors),
            "year": d["year"] or "",
            "published": d["published"] or d["year"] or "",
            "journal": d["journal"] or "",
            "doi": d["doi"] or "",
            "pmid": d["pmid"] or "",
            "pmcid": pmcid,
            "pmc_url": pmc_article_url(pmcid),
            "arxiv_id": d["arxiv_id"] or "",
            "url": d["url"] or "",
            "abstract": d["abstract"] or "",
            "extra": "",
            "item_type": d["item_type"] or "journalArticle",
            "doc_type": doc_type,
            "date_added": d["date_added"] or "",
            "updated_at": d["updated_at"] or "",
            "source_origin": d["source_origin"] or "manual",
            "user_notes": d["user_notes"] or "",
            "collection_keys": cols,
            "tags": [{"tag": t} for t in tags],
            "attachments": atts,
            "has_pdf": has_pdf,
            "card": card,
            "summarized": summarized,
        }

    def get_item(self, item_key):
        with self._conn() as c:
            row = c.execute("SELECT * FROM items WHERE item_key=?", (str(item_key or ""),)).fetchone()
            return self._hydrate_item(c, row)

    def add_item(self, meta, collection_keys=None, tags=None, source_origin="manual", deduplicate=True, settings=None):
        """Insert a paper or merge into an existing duplicate. Returns (item_dict, is_duplicate)."""
        doi = normalize_doi(meta.get("doi") or meta.get("DOI"))
        arxiv_id = normalize_arxiv(meta.get("arxiv_id") or "")
        pmid = normalize_pmid(meta.get("pmid") or "")
        pmcid = normalize_pmcid(meta.get("pmcid") or meta.get("PMCID") or "")
        title = str(meta.get("title") or "").strip() or "Untitled"
        published = str(meta.get("published") or meta.get("date") or meta.get("year") or "").strip()
        year = extract_year(meta.get("year") or published)
        authors = normalize_authors(meta.get("authors") or meta.get("creators") or [])
        journal = str(meta.get("journal") or "").strip()
        url = str(meta.get("url") or "").strip()
        if not url and doi:
            url = f"https://doi.org/{doi}"
        elif not url and arxiv_id:
            url = f"https://arxiv.org/abs/{arxiv_id}"
        elif not url and pmid:
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        elif not url and pmcid:
            url = pmc_article_url(pmcid)
        abstract = str(meta.get("abstract") or meta.get("abstractNote") or "").strip()
        item_type = str(meta.get("item_type") or meta.get("itemType") or "journalArticle").strip() or "journalArticle"
        doc_type = normalize_doc_type(meta.get("doc_type") or "published")
        user_notes = str(meta.get("user_notes") or "").strip()
        clean_tags = _normalize_tags(tags if tags is not None else meta.get("tags"))
        clean_cols = [str(k).strip() for k in (collection_keys or []) if str(k).strip()]
        if not clean_cols:
            clean_cols = [self.get_inbox_key(settings)]

        if deduplicate:
            existing_key = self.find_duplicate(
                {"title": title, "year": year, "published": published, "doi": doi, "arxiv_id": arxiv_id, "pmid": pmid, "pmcid": pmcid, "url": url}
            )
            if existing_key:
                now = _now_iso()
                with self._conn() as c:
                    cur = c.execute("SELECT * FROM items WHERE item_key=?", (existing_key,)).fetchone()
                    updates = {}
                    for col, val in (
                        ("doi", doi),
                        ("pmid", pmid),
                        ("pmcid", pmcid),
                        ("arxiv_id", arxiv_id),
                        ("journal", journal),
                        ("url", url),
                        ("abstract", abstract),
                        ("year", year),
                        ("published", published),
                    ):
                        if val and not str(cur[col] if col in cur.keys() else "").strip():
                            updates[col] = val
                    cur_doc_type = normalize_doc_type(cur["doc_type"] if "doc_type" in cur.keys() else "published")
                    if doc_type != "published" and cur_doc_type == "published":
                        updates["doc_type"] = doc_type
                    if authors and (not cur["authors_json"] or cur["authors_json"] == "[]"):
                        updates["authors_json"] = json.dumps(authors, ensure_ascii=False)
                    if updates:
                        updates["updated_at"] = now
                        sets_sql = ", ".join(f"{k}=?" for k in updates)
                        c.execute(f"UPDATE items SET {sets_sql} WHERE item_key=?", (*updates.values(), existing_key))
                    valid_cols = {
                        r["collection_key"] for r in c.execute("SELECT collection_key FROM collections").fetchall()
                    }
                    for ck in clean_cols:
                        if ck in valid_cols:
                            c.execute(
                                "INSERT OR IGNORE INTO item_collections(item_key, collection_key) VALUES(?,?)",
                                (existing_key, ck),
                            )
                    for tg in clean_tags:
                        c.execute("INSERT OR IGNORE INTO item_tags(item_key, tag) VALUES(?,?)", (existing_key, tg))
                return self.get_item(existing_key), True

        pid = compute_paper_id(
            {"title": title, "year": year, "published": published, "doi": doi, "arxiv_id": arxiv_id, "pmid": pmid, "url": url}
        )
        now = _now_iso()
        ik = _new_key("L_")
        with self._conn() as c:
            # Guard against rare paper_id collision when deduplicate=False.
            if c.execute("SELECT 1 FROM items WHERE paper_id=?", (pid,)).fetchone():
                pid = f"{pid}:{ik}"
            c.execute(
                """INSERT INTO items(
                    item_key, paper_id, title, authors_json, year, published, journal,
                    doi, pmid, pmcid, arxiv_id, url, abstract, item_type, doc_type, date_added, updated_at, source_origin, user_notes
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ik,
                    pid,
                    title,
                    json.dumps(authors, ensure_ascii=False),
                    year,
                    published,
                    journal,
                    doi,
                    pmid,
                    pmcid,
                    arxiv_id,
                    url,
                    abstract,
                    item_type,
                    doc_type,
                    now,
                    now,
                    str(source_origin or "manual"),
                    user_notes,
                ),
            )
            valid_cols = {
                r["collection_key"] for r in c.execute("SELECT collection_key FROM collections").fetchall()
            }
            assigned = 0
            for ck in clean_cols:
                if ck in valid_cols:
                    c.execute(
                        "INSERT OR IGNORE INTO item_collections(item_key, collection_key) VALUES(?,?)",
                        (ik, ck),
                    )
                    assigned += 1
            if assigned == 0:
                fallback_inbox = self.get_inbox_key(settings)
                c.execute(
                    "INSERT OR IGNORE INTO item_collections(item_key, collection_key) VALUES(?,?)",
                    (ik, fallback_inbox),
                )
            for tg in clean_tags:
                c.execute("INSERT OR IGNORE INTO item_tags(item_key, tag) VALUES(?,?)", (ik, tg))
        return self.get_item(ik), False

    def update_item(self, item_key, fields):
        ik = str(item_key or "").strip()
        if not ik:
            raise ValueError("item_key is required")
        allowed = {}
        if "title" in fields:
            t = str(fields.get("title") or "").strip()
            if not t:
                raise ValueError("Title cannot be empty")
            allowed["title"] = t
        if "authors" in fields or "creators" in fields:
            raw_a = fields.get("authors") if "authors" in fields else fields.get("creators")
            allowed["authors_json"] = json.dumps(normalize_authors(raw_a), ensure_ascii=False)
        if "published" in fields:
            pub = str(fields.get("published") or "").strip()
            allowed["published"] = pub
            if "year" not in fields:
                allowed["year"] = extract_year(pub)
        if "year" in fields:
            allowed["year"] = extract_year(fields.get("year")) or str(fields.get("year") or "").strip()[:4]
        for k in ("journal", "url", "abstract", "item_type", "user_notes"):
            if k in fields:
                allowed[k] = str(fields.get(k) or "").strip()
        if "doc_type" in fields:
            allowed["doc_type"] = normalize_doc_type(fields.get("doc_type"))
        if "abstractNote" in fields and "abstract" not in fields:
            allowed["abstract"] = str(fields.get("abstractNote") or "").strip()
        if "doi" in fields or "DOI" in fields:
            raw_d = fields.get("doi") if "doi" in fields else fields.get("DOI")
            allowed["doi"] = normalize_doi(raw_d)
        if "pmid" in fields:
            allowed["pmid"] = normalize_pmid(fields.get("pmid"))
        if "pmcid" in fields:
            allowed["pmcid"] = normalize_pmcid(fields.get("pmcid"))
        if "arxiv_id" in fields:
            allowed["arxiv_id"] = normalize_arxiv(fields.get("arxiv_id"))

        with self._conn() as c:
            cur = c.execute("SELECT * FROM items WHERE item_key=?", (ik,)).fetchone()
            if not cur:
                raise KeyError(f"Item not found: {ik}")
            if allowed:
                allowed["updated_at"] = _now_iso()
                sets_sql = ", ".join(f"{k}=?" for k in allowed)
                c.execute(f"UPDATE items SET {sets_sql} WHERE item_key=?", (*allowed.values(), ik))
            if "tags" in fields and fields.get("tags") is not None:
                c.execute("DELETE FROM item_tags WHERE item_key=?", (ik,))
                for tg in _normalize_tags(fields.get("tags")):
                    c.execute("INSERT OR IGNORE INTO item_tags(item_key, tag) VALUES(?,?)", (ik, tg))
            if "collection_keys" in fields and isinstance(fields.get("collection_keys"), list):
                valid_cols = {
                    r["collection_key"] for r in c.execute("SELECT collection_key FROM collections").fetchall()
                }
                c.execute("DELETE FROM item_collections WHERE item_key=?", (ik,))
                for ck in fields["collection_keys"]:
                    if ck in valid_cols:
                        c.execute(
                            "INSERT OR IGNORE INTO item_collections(item_key, collection_key) VALUES(?,?)",
                            (ik, ck),
                        )
        return self.get_item(ik)

    def delete_item(self, item_key, delete_files=False):
        ik = str(item_key or "").strip()
        if not ik:
            return False
        files_to_remove = []
        with self._conn() as c:
            row = c.execute("SELECT 1 FROM items WHERE item_key=?", (ik,)).fetchone()
            if not row:
                return False
            if delete_files:
                for r in c.execute("SELECT file_path FROM attachments WHERE item_key=?", (ik,)).fetchall():
                    files_to_remove.append(self._resolve_attachment_path(r["file_path"]))
            c.execute("DELETE FROM project_paper_roles WHERE item_key=?", (ik,))
            c.execute("UPDATE project_artifacts SET manuscript_key='' WHERE manuscript_key=?", (ik,))
            c.execute("DELETE FROM items WHERE item_key=?", (ik,))
            c.execute("DELETE FROM papers WHERE item_key=?", (ik,))
            c.execute("DELETE FROM kv WHERE key=?", (f"embedding_hash:{ik}",))
        for p in files_to_remove:
            try:
                if p.is_file():
                    p.unlink()
            except Exception:
                pass
        return True

    def set_item_collections(self, item_key, collection_keys, remove_inbox=False, settings=None):
        ik = str(item_key or "").strip()
        inbox_key = self.get_inbox_key(settings)
        selected = list(dict.fromkeys(str(k).strip() for k in (collection_keys or []) if str(k).strip()))
        with self._conn() as c:
            if not c.execute("SELECT 1 FROM items WHERE item_key=?", (ik,)).fetchone():
                raise KeyError(f"Item not found: {ik}")
            valid_cols = {
                r["collection_key"] for r in c.execute("SELECT collection_key FROM collections").fetchall()
            }
            selected = [k for k in selected if k in valid_cols]
            if remove_inbox and inbox_key:
                selected = [k for k in selected if k != inbox_key]
                if not selected:
                    raise ValueError("Cannot remove from Inbox until at least one destination is selected.")
            c.execute("DELETE FROM item_collections WHERE item_key=?", (ik,))
            for ck in selected:
                c.execute(
                    "INSERT OR IGNORE INTO item_collections(item_key, collection_key) VALUES(?,?)",
                    (ik, ck),
                )
            c.execute("UPDATE items SET updated_at=? WHERE item_key=?", (_now_iso(), ik))
        return selected

    def add_tag(self, item_key, tag):
        ik = str(item_key or "").strip()
        tg = str(tag or "").strip()
        if not ik or not tg:
            raise ValueError("item_key and tag are required")
        with self._conn() as c:
            if not c.execute("SELECT 1 FROM items WHERE item_key=?", (ik,)).fetchone():
                raise KeyError(f"Item not found: {ik}")
            existing = [
                r["tag"] for r in c.execute("SELECT tag FROM item_tags WHERE item_key=?", (ik,)).fetchall()
            ]
            if not any(x.lower() == tg.lower() for x in existing):
                c.execute("INSERT INTO item_tags(item_key, tag) VALUES(?,?)", (ik, tg))
                existing.append(tg)
            existing.sort(key=str.lower)
        return [{"tag": t} for t in existing]

    def remove_tag(self, item_key, tag):
        ik = str(item_key or "").strip()
        tg = str(tag or "").strip()
        if not ik or not tg:
            raise ValueError("item_key and tag are required")
        with self._conn() as c:
            if not c.execute("SELECT 1 FROM items WHERE item_key=?", (ik,)).fetchone():
                raise KeyError(f"Item not found: {ik}")
            c.execute("DELETE FROM item_tags WHERE item_key=? AND lower(tag)=lower(?)", (ik, tg))
            remaining = [
                r["tag"]
                for r in c.execute(
                    "SELECT tag FROM item_tags WHERE item_key=? ORDER BY lower(tag) ASC", (ik,)
                ).fetchall()
            ]
        return [{"tag": t} for t in remaining]

    # ------------------------------------------------------------------
    # PDF Attachments
    # ------------------------------------------------------------------

    def get_pdf_storage_dir(self, settings=None):
        cfg = self._read_settings(settings)
        raw = str((cfg.get("automation") or {}).get("pdf_download_directory") or "data/pdfs").strip()
        p = Path(raw).expanduser()
        target = p if p.is_absolute() else (self.base_dir / p)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _resolve_attachment_path(self, raw_path):
        p = Path(str(raw_path or "")).expanduser()
        if p.is_absolute():
            return p
        return (self.base_dir / p).resolve()

    def attach_pdf(self, item_key, source_path, source="local", original_filename=None, storage_dir=None, settings=None):
        """Validate, archive, and record a PDF attachment in SQLite."""
        ik = str(item_key or "").strip()
        if not ik:
            raise ValueError("item_key is required")
        src = Path(source_path).resolve()
        if not src.is_file() or src.stat().st_size < 512:
            raise ValueError(f"PDF file is missing or too small: {src}")
        with open(src, "rb") as f:
            head = f.read(5)
        if head[:4] != b"%PDF":
            raise ValueError("File is not a valid PDF document")

        dest_dir = Path(storage_dir).resolve() if storage_dir else self.get_pdf_storage_dir(settings).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        fname = safe_pdf_filename(original_filename or src.name)
        dest = dest_dir / f"{ik}_{fname}"
        if src != dest:
            shutil.copy2(src, dest)

        sha = _sha256_file(dest)
        page_count = 0
        try:
            import pymupdf

            with pymupdf.open(str(dest)) as doc:
                page_count = len(doc)
        except Exception:
            page_count = 0

        try:
            stored_path = str(dest.relative_to(self.base_dir.resolve()))
        except ValueError:
            stored_path = str(dest)

        att_key = _new_key("A_")
        now = _now_iso()
        with self._conn() as c:
            if not c.execute("SELECT 1 FROM items WHERE item_key=?", (ik,)).fetchone():
                raise KeyError(f"Item not found: {ik}")
            # Avoid duplicate identical attachment rows for the same paper.
            existing = c.execute(
                "SELECT attachment_key FROM attachments WHERE item_key=? AND sha256=?", (ik, sha)
            ).fetchone()
            if existing:
                att_key = existing["attachment_key"]
                c.execute(
                    "UPDATE attachments SET file_path=?, filename=?, source=?, page_count=?, created_at=? WHERE attachment_key=?",
                    (stored_path, fname, str(source or "local"), page_count, now, att_key),
                )
            else:
                c.execute(
                    "INSERT INTO attachments(attachment_key, item_key, file_path, filename, sha256, source, page_count, created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (att_key, ik, stored_path, fname, sha, str(source or "local"), page_count, now),
                )
            c.execute("UPDATE items SET updated_at=? WHERE item_key=?", (now, ik))
        return {
            "attachment_key": att_key,
            "item_key": ik,
            "file_path": stored_path,
            "abs_path": str(dest),
            "filename": fname,
            "sha256": sha,
            "source": str(source or "local"),
            "page_count": page_count,
            "created_at": now,
        }

    def get_primary_pdf(self, item_key):
        with self._conn() as c:
            rows = c.execute(
                "SELECT attachment_key, item_key, file_path, filename, sha256, source, page_count, created_at FROM attachments WHERE item_key=? ORDER BY created_at DESC, rowid DESC",
                (str(item_key or ""),),
            ).fetchall()
        for r in rows:
            p = self._resolve_attachment_path(r["file_path"])
            if p.is_file():
                d = dict(r)
                d["abs_path"] = str(p)
                return d
        return None

    # ------------------------------------------------------------------
    # Research Cards
    # ------------------------------------------------------------------

    def save_research_card(self, item_key, raw_text, card_dict=None, evidence_level=None, model=""):
        ik = str(item_key or "").strip()
        if not ik:
            raise ValueError("item_key is required")
        raw = str(raw_text or "").strip()
        if card_dict is None:
            from .research_card import parse_research_card

            card_dict = parse_research_card(raw)
        level = evidence_level or (card_dict or {}).get("evidence_level") or (
            "abstract" if "ABSTRACT-BASED RESEARCH CARD" in raw.upper() else "full_text"
        )
        if card_dict is not None:
            card_dict = dict(card_dict)
            card_dict["evidence_level"] = level
        now = _now_iso()
        with self._conn() as c:
            if not c.execute("SELECT 1 FROM items WHERE item_key=?", (ik,)).fetchone():
                raise KeyError(f"Item not found: {ik}")
            c.execute(
                """INSERT INTO research_cards(item_key, evidence_level, card_json, raw_text, model, updated_at)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(item_key) DO UPDATE SET
                    evidence_level=excluded.evidence_level,
                    card_json=excluded.card_json,
                    raw_text=excluded.raw_text,
                    model=excluded.model,
                    updated_at=excluded.updated_at""",
                (ik, level, json.dumps(card_dict or {}, ensure_ascii=False), raw, str(model or ""), now),
            )
            c.execute("UPDATE items SET updated_at=? WHERE item_key=?", (now, ik))
        return card_dict

    def get_research_card(self, item_key):
        with self._conn() as c:
            row = c.execute(
                "SELECT item_key, evidence_level, card_json, raw_text, model, updated_at FROM research_cards WHERE item_key=?",
                (str(item_key or ""),),
            ).fetchone()
        if not row:
            return None
        try:
            card = json.loads(row["card_json"] or "{}")
        except Exception:
            card = {}
        if not card and row["raw_text"]:
            from .research_card import parse_research_card

            card = parse_research_card(row["raw_text"])
        if not card:
            return None
        card.setdefault("evidence_level", row["evidence_level"] or "full_text")
        return card

    def get_research_card_raw(self, item_key):
        with self._conn() as c:
            row = c.execute(
                "SELECT raw_text FROM research_cards WHERE item_key=?", (str(item_key or ""),)
            ).fetchone()
        return str(row["raw_text"] or "") if row else ""

    def delete_research_card(self, item_key):
        with self._conn() as c:
            c.execute("DELETE FROM research_cards WHERE item_key=?", (str(item_key or ""),))

    # ------------------------------------------------------------------
    # Optional Backup Directory
    # ------------------------------------------------------------------

    def get_backup_dir(self, settings=None):
        cfg = self._read_settings(settings)
        return str((cfg.get("backup") or {}).get("directory") or "").strip()

    def resolve_backup_dir(self, raw_dir=None, settings=None):
        """Return resolved backup directory Path, or None when disabled (empty)."""
        raw = str(raw_dir if raw_dir is not None else self.get_backup_dir(settings)).strip()
        if not raw:
            return None
        base_resolved = self.base_dir.resolve()
        candidate = Path(raw).expanduser()
        resolved = (candidate if candidate.is_absolute() else (base_resolved / candidate)).resolve()

        if resolved == base_resolved:
            raise ValueError("Backup directory cannot be the project root itself.")
        if resolved == resolved.parent:
            raise ValueError("Backup directory cannot be a filesystem root.")
        for sub in ("data", "downloads", "core", "web", "scripts", "sources", "config", "user"):
            if resolved == (base_resolved / sub).resolve():
                raise ValueError(f"Backup directory cannot be the reserved project directory: {sub}")
        data_root = (base_resolved / "data").resolve()
        if resolved.is_relative_to(data_root):
            raise ValueError("Backup directory cannot be inside the internal data directory.")

        cfg = self._read_settings(settings)
        mirror_raw = str(((cfg.get("mirror") or {}).get("directory") or "mirrored_library")).strip()
        if mirror_raw:
            m_cand = Path(mirror_raw).expanduser()
            mirror_resolved = (m_cand if m_cand.is_absolute() else (base_resolved / m_cand)).resolve()
            if resolved == mirror_resolved or resolved.is_relative_to(mirror_resolved):
                raise ValueError("Backup directory cannot be inside the mirrored library directory.")
        return resolved

    def backup_status(self, settings=None):
        raw_dir = self.get_backup_dir(settings)
        abs_path = ""
        error = ""
        if raw_dir:
            try:
                resolved = self.resolve_backup_dir(raw_dir, settings=settings)
                abs_path = str(resolved) if resolved else ""
            except Exception as exc:
                error = str(exc)
        last_backup = None
        try:
            with self._conn() as c:
                row = c.execute("SELECT value FROM kv WHERE key='last_backup_json'").fetchone()
            if row and row["value"]:
                parsed = json.loads(row["value"])
                if isinstance(parsed, dict):
                    last_backup = parsed
        except Exception:
            last_backup = None
        return {
            "configured": bool(raw_dir),
            "directory": raw_dir,
            "abs_path": abs_path,
            "last_backup": last_backup,
            "error": error,
        }

    def backup_now(self, raw_dir=None, settings=None):
        """Create a consistent SQLite backup plus PDFs and notes/cards JSON."""
        dest_dir = self.resolve_backup_dir(raw_dir, settings=settings)
        if dest_dir is None:
            raise ValueError("Backup directory is not configured.")
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        snapshot_dir = dest_dir / f"backup_{stamp}"
        if snapshot_dir.exists():
            snapshot_dir = dest_dir / f"backup_{stamp}_{uuid.uuid4().hex[:4]}"
        snapshot_dir.mkdir(parents=True, exist_ok=True)

        # 1. Safe SQLite online backup (consistent even under WAL mode).
        db_backup_path = snapshot_dir / "literature.db"
        dst = sqlite3.connect(str(db_backup_path))
        try:
            with self._conn() as src:
                src.backup(dst)
        finally:
            dst.close()

        # 2. Collect metadata, notes, research cards, and attachment paths.
        with self._conn() as c:
            item_rows = [
                dict(r)
                for r in c.execute(
                    "SELECT item_key, title, doi, year, user_notes FROM items ORDER BY lower(title) ASC"
                ).fetchall()
            ]
            card_rows = [
                dict(r)
                for r in c.execute(
                    "SELECT item_key, evidence_level, card_json, raw_text, model, updated_at FROM research_cards"
                ).fetchall()
            ]
            att_rows = [
                dict(r) for r in c.execute("SELECT file_path, filename FROM attachments").fetchall()
            ]

        # 3. Copy PDFs (referenced attachments + files in canonical PDF vault).
        pdfs_dir = snapshot_dir / "pdfs"
        pdfs_dir.mkdir(parents=True, exist_ok=True)
        candidates = []
        for a in att_rows:
            p = self._resolve_attachment_path(a.get("file_path") or "")
            if p.is_file():
                candidates.append(p)
        try:
            vault = self.get_pdf_storage_dir(settings)
            if vault.is_dir():
                for p in sorted(vault.iterdir()):
                    if p.is_file() and p.suffix.lower() == ".pdf":
                        candidates.append(p)
        except Exception:
            pass

        staged_root = (self.base_dir / "data" / "staged_uploads").resolve()
        seen_src = set()
        used_names = set()
        pdf_count = 0
        pdf_bytes = 0
        for src_path in candidates:
            try:
                resolved_src = src_path.resolve()
                key = str(resolved_src)
            except OSError:
                continue
            if resolved_src.is_relative_to(staged_root):
                continue
            if key in seen_src:
                continue
            seen_src.add(key)
            name = src_path.name
            if name.lower() in used_names:
                name = f"{_sha256_file(src_path)[:8]}_{name}"
            used_names.add(name.lower())
            target = pdfs_dir / name
            shutil.copy2(src_path, target)
            pdf_count += 1
            try:
                pdf_bytes += target.stat().st_size
            except OSError:
                pass

        # 4. Export user notes and research cards in readable JSON.
        cards_by_key = {}
        for r in card_rows:
            try:
                parsed = json.loads(r.get("card_json") or "{}")
            except Exception:
                parsed = {}
            cards_by_key[r["item_key"]] = {
                "evidence_level": r.get("evidence_level") or "",
                "card": parsed,
                "raw_text": r.get("raw_text") or "",
                "model": r.get("model") or "",
                "updated_at": r.get("updated_at") or "",
            }
        notes_and_cards = []
        notes_count = 0
        for it in item_rows:
            note = str(it.get("user_notes") or "")
            if note.strip():
                notes_count += 1
            card = cards_by_key.get(it["item_key"])
            if note.strip() or card:
                notes_and_cards.append({
                    "item_key": it["item_key"],
                    "title": it.get("title") or "",
                    "doi": it.get("doi") or "",
                    "year": it.get("year") or "",
                    "user_notes": note,
                    "research_card": card,
                })
        (snapshot_dir / "notes_and_cards.json").write_text(
            json.dumps(notes_and_cards, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        # 5. Write manifest and persist last backup metadata.
        now = _now_iso()
        db_bytes = db_backup_path.stat().st_size if db_backup_path.is_file() else 0
        summary = {
            "version": 1,
            "created_at": now,
            "directory": str(raw_dir if raw_dir is not None else self.get_backup_dir(settings)).strip(),
            "abs_path": str(dest_dir),
            "snapshot_dir": str(snapshot_dir),
            "db_file": "literature.db",
            "db_bytes": db_bytes,
            "pdf_count": pdf_count,
            "pdf_bytes": pdf_bytes,
            "items_count": len(item_rows),
            "notes_count": notes_count,
            "cards_count": len(card_rows),
        }
        (snapshot_dir / "backup_manifest.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        with self._conn() as c:
            c.execute(
                "INSERT INTO kv(key, value) VALUES('last_backup_json', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(summary, ensure_ascii=False),),
            )
        return summary

    # ------------------------------------------------------------------
    # Dashboard /cache Compatibility Snapshot
    # ------------------------------------------------------------------

    def build_cache_payload(self, settings=None):
        """Build the exact /cache JSON structure expected by the frontend and algorithms."""
        self.ensure_default_collections()
        catalog = self.collection_catalog(settings)
        valid_cols = {r["key"]: r for r in catalog}
        children = {k: [] for k in valid_cols}
        roots = []
        for r in catalog:
            p = r.get("parent")
            if p and p in valid_cols:
                children[p].append(r["key"])
            else:
                roots.append(r["key"])
        for ks in children.values():
            ks.sort(key=lambda k: (valid_cols[k]["sort_order"], valid_cols[k]["name"].lower()))
        roots.sort(key=lambda k: (valid_cols[k]["sort_order"], valid_cols[k]["name"].lower()))

        items_map = {}
        aliases = {}
        record_states = {}
        direct = {k: [] for k in valid_cols}
        unfiled_items = []
        summarized = pending = no_pdf = 0

        with self._conn() as c:
            item_rows = c.execute("SELECT * FROM items ORDER BY lower(title) ASC").fetchall()
            ic_map = {}
            for r in c.execute("SELECT item_key, collection_key FROM item_collections").fetchall():
                ic_map.setdefault(r["item_key"], []).append(r["collection_key"])
            tag_map = {}
            for r in c.execute("SELECT item_key, tag FROM item_tags ORDER BY lower(tag) ASC").fetchall():
                tag_map.setdefault(r["item_key"], []).append({"tag": r["tag"]})
            att_map = {}
            for r in c.execute(
                "SELECT item_key, file_path FROM attachments ORDER BY created_at DESC"
            ).fetchall():
                if r["item_key"] not in att_map and self._resolve_attachment_path(r["file_path"]).is_file():
                    att_map[r["item_key"]] = True
            card_map = {}
            for r in c.execute("SELECT item_key, evidence_level, card_json FROM research_cards").fetchall():
                try:
                    parsed = json.loads(r["card_json"] or "{}")
                except Exception:
                    parsed = {}
                if parsed:
                    parsed.setdefault("evidence_level", r["evidence_level"] or "full_text")
                    card_map[r["item_key"]] = parsed

            for r in item_rows:
                ik = r["item_key"]
                try:
                    authors = normalize_authors(json.loads(r["authors_json"] or "[]"))
                except Exception:
                    authors = []
                tags = tag_map.get(ik, [])
                cols = [ck for ck in ic_map.get(ik, []) if ck in valid_cols]
                card = card_map.get(ik)
                has_pdf = bool(att_map.get(ik))
                done = bool(card) or any(str(t.get("tag") or "").lower() == AI_TAG.lower() for t in tags)
                if done:
                    summarized += 1
                elif has_pdf:
                    pending += 1
                else:
                    no_pdf += 1
                pmcid_val = normalize_pmcid(r["pmcid"] if "pmcid" in r.keys() else "")
                doc_type_val = normalize_doc_type(r["doc_type"] if "doc_type" in r.keys() else "published")
                row = {
                    "key": ik,
                    "action_key": ik,
                    "zotero_keys": [ik],
                    "duplicate_count": 1,
                    "paper_id": r["paper_id"],
                    "title": r["title"] or "Untitled",
                    "year": r["year"] or "",
                    "published": r["published"] or r["year"] or "",
                    "date_added": r["date_added"] or "",
                    "journal": r["journal"] or "",
                    "doi": r["doi"] or "",
                    "pmid": r["pmid"] or "",
                    "pmcid": pmcid_val,
                    "pmc_url": pmc_article_url(pmcid_val),
                    "arxiv_id": r["arxiv_id"] or "",
                    "url": r["url"] or "",
                    "abstract": r["abstract"] or "",
                    "extra": "",
                    "tags": tags,
                    "creators": authors_to_creators(authors),
                    "authors": authors,
                    "summarized": done,
                    "has_pdf": has_pdf,
                    "card": card,
                    "collection_keys": cols,
                    "user_notes": r["user_notes"] or "",
                    "source_origin": r["source_origin"] or "manual",
                    "doc_type": doc_type_val,
                }
                items_map[ik] = row
                aliases[ik] = ik
                record_states[ik] = {"has_pdf": has_pdf, "summarized": done, "has_card": bool(card)}
                mini = {
                    "key": ik,
                    "title": row["title"],
                    "year": row["year"],
                    "summarized": done,
                    "has_pdf": has_pdf,
                    "doc_type": doc_type_val,
                    "duplicate_count": 1,
                }
                if cols:
                    for ck in cols:
                        direct[ck].append(dict(mini))
                else:
                    unfiled_items.append(dict(mini))

        for rows in direct.values():
            rows.sort(key=lambda x: (x.get("title") or "").lower())

        def build_node(ck):
            meta = valid_cols[ck]
            return {
                "key": ck,
                "name": meta["name"],
                "path": meta["path"],
                "role": meta.get("role", ""),
                "items": direct[ck],
                "children": [build_node(c) for c in children[ck]],
            }

        tree = [build_node(k) for k in roots]
        # Safeguard: ensure orphaned papers with zero folder links stay visible.
        if unfiled_items:
            unfiled_items.sort(key=lambda x: (x.get("title") or "").lower())
            tree.append({
                "key": UNFILED_KEY,
                "name": "Unfiled",
                "path": "Unfiled",
                "role": "",
                "items": unfiled_items,
                "children": [],
            })

        return {
            "ready": True,
            "syncing": False,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "tree": tree,
            "items": items_map,
            "aliases": aliases,
            "record_states": record_states,
            "total": len(items_map),
            "summarized": summarized,
            "pending": pending,
            "no_pdf": no_pdf,
        }
