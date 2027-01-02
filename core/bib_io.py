"""Stdlib BibTeX/RIS import and BibTeX/RIS/APA export helpers."""

import re
import urllib.parse

from .local_library import (
    extract_year,
    normalize_arxiv,
    normalize_authors,
    normalize_doi,
    normalize_pmid,
)

_LATEX_ACCENTS = {
    "'": {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "y": "ý", "A": "Á", "E": "É", "I": "Í", "O": "Ó", "U": "Ú", "c": "ć", "n": "ń", "s": "ś", "z": "ź"},
    "`": {"a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù", "A": "À", "E": "È", "I": "Ì", "O": "Ò", "U": "Ù"},
    '"': {"a": "ä", "e": "ë", "i": "ï", "o": "ö", "u": "ü", "y": "ÿ", "A": "Ä", "E": "Ë", "I": "Ï", "O": "Ö", "U": "Ü"},
    "^": {"a": "â", "e": "ê", "i": "î", "o": "ô", "u": "û", "A": "Â", "E": "Ê", "I": "Î", "O": "Ô", "U": "Û"},
    "~": {"a": "ã", "n": "ñ", "o": "õ", "A": "Ã", "N": "Ñ", "O": "Õ"},
    "c": {"c": "ç", "C": "Ç"},
    "v": {"c": "č", "s": "š", "z": "ž", "C": "Č", "S": "Š", "Z": "Ž"},
    "r": {"a": "å", "A": "Å"},
}

_BIB_TYPE_MAP = {
    "article": "journalArticle",
    "inproceedings": "conferencePaper",
    "conference": "conferencePaper",
    "incollection": "conferencePaper",
    "book": "book",
    "inbook": "bookSection",
    "phdthesis": "thesis",
    "mastersthesis": "thesis",
    "techreport": "report",
    "unpublished": "preprint",
    "misc": "document",
}

_RIS_TYPE_MAP = {
    "JOUR": "journalArticle",
    "EJOUR": "journalArticle",
    "CONF": "conferencePaper",
    "CPAPER": "conferencePaper",
    "BOOK": "book",
    "CHAP": "bookSection",
    "THES": "thesis",
    "RPRT": "report",
    "UNPB": "preprint",
}

_ITEM_TO_BIB_TYPE = {
    "journalArticle": "article",
    "conferencePaper": "inproceedings",
    "book": "book",
    "bookSection": "incollection",
    "thesis": "phdthesis",
    "report": "techreport",
    "preprint": "misc",
}

_ITEM_TO_RIS_TYPE = {
    "journalArticle": "JOUR",
    "conferencePaper": "CONF",
    "book": "BOOK",
    "bookSection": "CHAP",
    "thesis": "THES",
    "report": "RPRT",
    "preprint": "UNPB",
}


def _unescape_zotero_field(text):
    """Unescape backslash-escaped punctuation used by Zotero BibTeX file fields."""
    out = []
    i = 0
    s = str(text or "")
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] in (":", ";", "\\", "{", "}", ",", "_"):
            out.append(s[i + 1])
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _clean_latex(text):
    """Convert common LaTeX escapes/accents to plain UTF-8 text and drop grouping braces."""
    s = str(text or "")
    if not s:
        return ""
    # Accent patterns: {\"o}, \"{o}, \"o
    def _rep_accent(m):
        cmd, ch = m.group(1), m.group(2)
        return _LATEX_ACCENTS.get(cmd, {}).get(ch, ch)

    s = re.sub(r"\\(['\"`^~cvr])\s*\{?([A-Za-z])\}?", _rep_accent, s)
    s = s.replace("\\&", "&").replace("\\%", "%").replace("\\_", "_").replace("\\$", "$").replace("\\#", "#")
    s = s.replace("--", "-").replace("---", "-")
    s = re.sub(r"\\(?:textit|textbf|emph|textrm|text|url|href)\s*\{([^{}]*)\}", r"\1", s)
    # Remove remaining grouping braces while preserving content.
    s = s.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", s).strip()


def _normalize_local_file_path(raw):
    """Normalize a local PDF path from Zotero BibTeX or RIS L1/L2 fields."""
    s = str(raw or "").strip().strip('"').strip("'")
    if not s:
        return ""
    if s.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(s)
        path = urllib.parse.unquote(parsed.path or "")
        # Windows file:///C:/foo/bar.pdf -> C:/foo/bar.pdf
        if re.match(r"^/[A-Za-z]:[/\\]", path):
            path = path[1:]
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path = f"//{parsed.netloc}{path}"
        s = path
    else:
        s = urllib.parse.unquote(s) if "%" in s and re.search(r"%[0-9A-Fa-f]{2}", s) else s
    return s.strip()


def _parse_zotero_file_field(raw_value):
    """Parse Zotero BibTeX file entries such as 'Title:C\\:/path/paper.pdf:application/pdf'."""
    raw = str(raw_value or "").strip()
    if not raw:
        return []
    entries = [e.strip() for e in re.split(r"(?<!\\);", raw) if e.strip()]
    pdf_paths = []
    seen = set()

    for entry in entries:
        # Split on unescaped colons.
        raw_parts = re.split(r"(?<!\\):", entry)
        parts = [_unescape_zotero_field(p).strip() for p in raw_parts]
        # Rejoin unescaped Windows drive letters (e.g. ['Title', 'C', '/dir/a.pdf', 'application/pdf']).
        merged = []
        i = 0
        while i < len(parts):
            cur = parts[i]
            if (
                len(cur) == 1
                and cur.isalpha()
                and i + 1 < len(parts)
                and (parts[i + 1].startswith("/") or parts[i + 1].startswith("\\"))
            ):
                merged.append(f"{cur}:{parts[i + 1]}")
                i += 2
            else:
                merged.append(cur)
                i += 1

        candidate = ""
        mime = ""
        if len(merged) >= 3:
            candidate = merged[1]
            mime = merged[2].lower()
            # Handle rare case where path itself contained a colon before mime type.
            if not candidate.lower().endswith(".pdf") and len(merged) > 3:
                for idx in range(1, len(merged) - 1):
                    if merged[idx].lower().endswith(".pdf"):
                        candidate = merged[idx]
                        mime = merged[-1].lower()
                        break
        elif len(merged) == 2:
            if merged[0].lower().endswith(".pdf") or merged[0].lower().startswith("file://"):
                candidate = merged[0]
                mime = merged[1].lower()
            else:
                candidate = merged[1]
        elif len(merged) == 1:
            candidate = merged[0]

        norm_path = _normalize_local_file_path(candidate)
        if not norm_path:
            continue
        if norm_path.lower().endswith(".pdf") or "pdf" in mime:
            if norm_path.lower() not in seen:
                seen.add(norm_path.lower())
                pdf_paths.append(norm_path)
    return pdf_paths


def _split_bibtex_authors(raw):
    """Split BibTeX author field on top-level ' and ' and normalize 'Last, First'."""
    s = str(raw or "").strip()
    if not s:
        return []
    parts = []
    buf = []
    depth = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "{":
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
        if depth == 0:
            m = re.match(r"\s+and\s+", s[i:], flags=re.I)
            if m:
                chunk = "".join(buf).strip()
                if chunk:
                    parts.append(chunk)
                buf = []
                i += m.end()
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)

    names = []
    for p in parts:
        cleaned = _clean_latex(p)
        if not cleaned:
            continue
        if "," in cleaned:
            segs = [x.strip() for x in cleaned.split(",") if x.strip()]
            if len(segs) >= 2:
                cleaned = f"{segs[-1]} {' '.join(segs[:-1])}".strip()
        names.append(cleaned)
    return normalize_authors(names)


def _skip_ws(text, i):
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    return i


def _read_braced(text, i):
    n = len(text)
    depth = 0
    start = i
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1 : i], i + 1
        i += 1
    return text[start + 1 :], n


def _read_quoted(text, i):
    n = len(text)
    depth = 0
    start = i + 1
    i += 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
        elif ch == '"' and depth == 0:
            return text[start:i], i + 1
        i += 1
    return text[start:], n


def _read_bib_value(text, i, strings):
    n = len(text)
    parts = []
    while True:
        i = _skip_ws(text, i)
        if i >= n:
            break
        ch = text[i]
        if ch == "{":
            val, i = _read_braced(text, i)
            parts.append(val)
        elif ch == '"':
            val, i = _read_quoted(text, i)
            parts.append(val)
        else:
            start = i
            while i < n and text[i] not in ",}#)\n\r":
                i += 1
            tok = text[start:i].strip()
            parts.append(strings.get(tok.lower(), tok))
        i = _skip_ws(text, i)
        if i < n and text[i] == "#":
            i += 1
            continue
        break
    return "".join(parts).strip(), i


def _parse_bib_fields(body, strings):
    fields = {}
    i = 0
    n = len(body)
    while i < n:
        i = _skip_ws(body, i)
        if i >= n:
            break
        if body[i] == ",":
            i += 1
            continue
        m = re.match(r"([A-Za-z_][A-Za-z0-9_.:-]*)", body[i:])
        if not m:
            i += 1
            continue
        name = m.group(1).lower()
        i = _skip_ws(body, i + m.end())
        if i >= n or body[i] != "=":
            continue
        val, i = _read_bib_value(body, i + 1, strings)
        if name in fields and name in ("file", "keywords"):
            sep = ";" if name == "file" else ", "
            fields[name] = f"{fields[name]}{sep}{val}" if val else fields[name]
        else:
            fields[name] = val
    return fields


def parse_bibtex(text):
    """Parse BibTeX entries into normalized metadata dictionaries."""
    src = str(text or "").lstrip("\ufeff")
    n = len(src)
    i = 0
    strings = {}
    records = []

    while i < n:
        at = src.find("@", i)
        if at < 0:
            break
        m = re.match(r"@([A-Za-z]+)\s*([{(])", src[at:])
        if not m:
            i = at + 1
            continue
        entry_type = m.group(1).lower()
        opener = m.group(2)
        closer = "}" if opener == "{" else ")"
        start_body = at + m.end()

        depth = 1
        j = start_body
        in_quote = False
        while j < n and depth > 0:
            ch = src[j]
            if ch == "\\" and j + 1 < n:
                j += 2
                continue
            if ch == '"' and depth == 1:
                in_quote = not in_quote
            elif not in_quote:
                if ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
            j += 1
        raw_body = src[start_body : j - 1] if depth == 0 else src[start_body:]
        i = j

        if entry_type in ("comment", "preamble"):
            continue
        if entry_type == "string":
            parsed_str = _parse_bib_fields(raw_body, strings)
            for k, v in parsed_str.items():
                strings[k.lower()] = v
            continue

        # Split citation key from field assignments.
        comma_idx = raw_body.find(",")
        if comma_idx < 0:
            continue
        fields = _parse_bib_fields(raw_body[comma_idx + 1 :], strings)
        title = _clean_latex(fields.get("title") or "")
        doi = normalize_doi(_clean_latex(fields.get("doi") or ""))
        eprint = _clean_latex(fields.get("eprint") or "")
        archive_prefix = _clean_latex(fields.get("archiveprefix") or fields.get("primaryclass") or "").lower()
        arxiv_id = ""
        if eprint and ("arxiv" in archive_prefix or re.fullmatch(r"[0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?", eprint, re.I)):
            arxiv_id = normalize_arxiv(eprint)
        url = _clean_latex(fields.get("url") or "")
        if not arxiv_id and url:
            arxiv_id = normalize_arxiv(url)
        if not arxiv_id and doi and "arxiv." in doi.lower():
            arxiv_id = normalize_arxiv(doi)
        pmid = normalize_pmid(_clean_latex(fields.get("pmid") or ""))
        if not pmid and "pubmed.ncbi.nlm.nih.gov" in url.lower():
            pmid = normalize_pmid(url)

        year = extract_year(fields.get("year") or fields.get("date") or "")
        published = _clean_latex(fields.get("date") or year or "")
        journal = _clean_latex(fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle") or "")
        abstract = _clean_latex(fields.get("abstract") or "")
        authors = _split_bibtex_authors(fields.get("author") or "")
        kw_raw = _clean_latex(fields.get("keywords") or fields.get("keyword") or "")
        tags = [t.strip() for t in re.split(r"[,;]+", kw_raw) if t.strip()]
        notes_parts = [_clean_latex(fields.get(k) or "") for k in ("annote", "note") if fields.get(k)]
        user_notes = "\n".join(p for p in notes_parts if p).strip()
        local_files = _parse_zotero_file_field(fields.get("file") or "")

        item_type = _BIB_TYPE_MAP.get(entry_type, "journalArticle")
        if entry_type == "misc" and arxiv_id:
            item_type = "preprint"

        if not (title or doi or arxiv_id or pmid):
            continue
        records.append({
            "title": title or "Untitled",
            "authors": authors,
            "year": year,
            "published": published,
            "journal": journal,
            "doi": doi,
            "arxiv_id": arxiv_id,
            "pmid": pmid,
            "url": url,
            "abstract": abstract,
            "tags": tags,
            "user_notes": user_notes,
            "item_type": item_type,
            "local_files": local_files,
        })
    return records


def parse_ris(text):
    """Parse RIS records into normalized metadata dictionaries."""
    src = str(text or "").lstrip("\ufeff")
    lines = re.split(r"\r\n|\r|\n", src)
    raw_entries = []
    cur = None
    last_tag = None

    for line in lines:
        m = re.match(r"^([A-Z][A-Z0-9])\s{0,2}-\s?(.*)$", line)
        if m:
            tag, val = m.group(1), m.group(2).strip()
            if tag == "TY":
                if cur:
                    raw_entries.append(cur)
                cur = {"TY": [val]}
                last_tag = "TY"
            elif tag == "ER":
                if cur:
                    raw_entries.append(cur)
                    cur = None
                last_tag = None
            else:
                if cur is None:
                    cur = {}
                cur.setdefault(tag, []).append(val)
                last_tag = tag
        elif cur is not None and last_tag and line.strip():
            if last_tag not in ("TY", "ER") and cur.get(last_tag):
                cur[last_tag][-1] = f"{cur[last_tag][-1]} {line.strip()}".strip()

    if cur:
        raw_entries.append(cur)

    records = []
    for ent in raw_entries:
        ty = (ent.get("TY") or ["JOUR"])[0].upper()
        title = " ".join(ent.get("TI") or ent.get("T1") or ent.get("CT") or []).strip()
        authors_raw = []
        for k in ("AU", "A1"):
            for a in ent.get(k) or []:
                if "," in a:
                    segs = [s.strip() for s in a.split(",") if s.strip()]
                    if len(segs) >= 2:
                        a = f"{segs[-1]} {' '.join(segs[:-1])}".strip()
                if a.strip():
                    authors_raw.append(a.strip())
        authors = normalize_authors(authors_raw)

        published = ((ent.get("DA") or ent.get("Y1") or ent.get("PY") or [""])[0] or "").strip().strip("/")
        year = extract_year((ent.get("PY") or [""])[0] or published)
        journal = ((ent.get("JF") or ent.get("JO") or ent.get("T2") or ent.get("JA") or [""])[0] or "").strip()
        doi = normalize_doi((ent.get("DO") or [""])[0] if ent.get("DO") else "")
        urls = [u.strip() for u in (ent.get("UR") or []) if u.strip()]
        url = urls[0] if urls else ""
        abstract = " ".join(ent.get("AB") or ent.get("N2") or []).strip()

        tags = []
        for kw in ent.get("KW") or []:
            for part in re.split(r"[,;]+", kw):
                if part.strip():
                    tags.append(part.strip())
        user_notes = "\n".join(n.strip() for n in (ent.get("N1") or []) if n.strip()).strip()

        pmid = ""
        for an in ent.get("AN") or []:
            if re.fullmatch(r"(?:pmid\s*[:=]?\s*)?\d{4,10}", an.strip(), re.I):
                pmid = normalize_pmid(an)
                break
        if not pmid:
            for u in urls:
                if "pubmed.ncbi.nlm.nih.gov" in u.lower():
                    pmid = normalize_pmid(u)
                    break

        arxiv_id = ""
        for blob in [*urls, doi, *(ent.get("M1") or []), *(ent.get("N1") or [])]:
            if "arxiv" in str(blob).lower():
                aid = normalize_arxiv(blob)
                if aid:
                    arxiv_id = aid
                    break

        local_files = []
        seen_files = set()
        for k in ("L1", "L2"):
            for raw_l in ent.get(k) or []:
                cleaned = _normalize_local_file_path(raw_l)
                if cleaned and cleaned.lower().endswith(".pdf") and cleaned.lower() not in seen_files:
                    seen_files.add(cleaned.lower())
                    local_files.append(cleaned)

        item_type = _RIS_TYPE_MAP.get(ty, "journalArticle")
        if ty in ("GEN", "ELEC") and arxiv_id:
            item_type = "preprint"

        if not (title or doi or arxiv_id or pmid):
            continue
        records.append({
            "title": title or "Untitled",
            "authors": authors,
            "year": year,
            "published": published or year,
            "journal": journal,
            "doi": doi,
            "arxiv_id": arxiv_id,
            "pmid": pmid,
            "url": url,
            "abstract": abstract,
            "tags": tags,
            "user_notes": user_notes,
            "item_type": item_type,
            "local_files": local_files,
        })
    return records


def parse_references(text, filename=""):
    """Auto-detect BibTeX vs RIS and return (format_name, records)."""
    fname = str(filename or "").strip().lower()
    src = str(text or "").lstrip("\ufeff")
    if fname.endswith(".ris"):
        return "ris", parse_ris(src)
    if fname.endswith(".bib") or fname.endswith(".bibtex"):
        return "bibtex", parse_bibtex(src)
    if re.search(r"^TY\s{0,2}-", src, flags=re.M) and not re.search(r"@[A-Za-z]+\s*[{(]", src):
        return "ris", parse_ris(src)
    if re.search(r"@[A-Za-z]+\s*[{(]", src):
        return "bibtex", parse_bibtex(src)
    if re.search(r"^TI\s{0,2}-|^AU\s{0,2}-|^ER\s{0,2}-", src, flags=re.M):
        return "ris", parse_ris(src)
    return "bibtex", parse_bibtex(src)


def _bib_escape(val):
    return str(val or "").replace("\r", " ").replace("\n", " ").strip()


def _make_citekey(item, used):
    authors = normalize_authors(item.get("authors") or item.get("creators") or [])
    last = re.sub(r"[^A-Za-z0-9]", "", (authors[0].get("last") if authors else "") or "paper") or "paper"
    year = extract_year(item.get("year") or item.get("published") or "") or "nd"
    words = re.findall(r"[A-Za-z0-9]+", str(item.get("title") or "untitled"))
    skip = {"a", "an", "the", "of", "on", "in", "for", "and", "to", "with"}
    tword = next((w.lower() for w in words if w.lower() not in skip), (words[0].lower() if words else "untitled"))
    base = f"{last}{year}{tword}"
    key = base
    idx = 2
    while key.lower() in used:
        key = f"{base}{idx}"
        idx += 1
    used.add(key.lower())
    return key


def assign_bibtex_keys(items):
    """Assign deterministic BibTeX citation keys matching export_bibtex() order."""
    used = set()
    out = {}
    for idx, item in enumerate(_items_list(items)):
        ck = _make_citekey(item, used)
        ik = str(item.get("key") or item.get("item_key") or f"idx_{idx}")
        out[ik] = ck
    return out


def _items_list(items):
    if isinstance(items, dict):
        return [items]
    return list(items or [])


def _extract_tags(item):
    out = []
    for t in item.get("tags") or []:
        val = str(t.get("tag") if isinstance(t, dict) else t or "").strip()
        if val:
            out.append(val)
    return out


def export_bibtex(items):
    """Export one item or a list of items as BibTeX."""
    rows = _items_list(items)
    key_map = assign_bibtex_keys(rows)
    blocks = []
    for idx, item in enumerate(rows):
        item_type = str(item.get("item_type") or "journalArticle")
        doc_type = str(item.get("doc_type") or "published").strip().lower()
        if doc_type == "manuscript":
            bib_type = "unpublished"
        elif doc_type == "local_doc":
            bib_type = "misc"
        else:
            bib_type = _ITEM_TO_BIB_TYPE.get(item_type, "article")
        key = key_map[str(item.get("key") or item.get("item_key") or f"idx_{idx}")]
        authors = normalize_authors(item.get("authors") or item.get("creators") or [])
        year = extract_year(item.get("year") or item.get("published") or "")
        journal = _bib_escape(item.get("journal") or "")
        doi = normalize_doi(item.get("doi") or "")
        arxiv_id = normalize_arxiv(item.get("arxiv_id") or "")
        pmid = normalize_pmid(item.get("pmid") or "")
        url = _bib_escape(item.get("url") or "")
        abstract = _bib_escape(item.get("abstract") or "")
        tags = _extract_tags(item)

        fields = [("title", "{" + _bib_escape(item.get("title") or "Untitled") + "}")]
        if authors:
            fields.append(("author", " and ".join(a["name"] for a in authors if a.get("name"))))
        if journal:
            jfield = "booktitle" if bib_type == "inproceedings" else "journal"
            fields.append((jfield, journal))
        elif doc_type == "manuscript":
            fields.append(("note", "Unpublished manuscript"))
        elif doc_type == "local_doc":
            fields.append(("note", "Local document"))
        if year:
            fields.append(("year", year))
        if doi:
            fields.append(("doi", doi))
        if arxiv_id:
            fields.append(("eprint", arxiv_id))
            fields.append(("archivePrefix", "arXiv"))
        if pmid:
            fields.append(("pmid", pmid))
        if url:
            fields.append(("url", url))
        if abstract:
            fields.append(("abstract", abstract))
        if tags:
            fields.append(("keywords", ", ".join(tags)))

        lines = [f"@{bib_type}{{{key},"]
        for idx, (fk, fv) in enumerate(fields):
            comma = "," if idx < len(fields) - 1 else ""
            lines.append(f"  {fk} = {{{fv}}}{comma}")
        lines.append("}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def export_ris(items):
    """Export one item or a list of items as RIS."""
    blocks = []
    for item in _items_list(items):
        item_type = str(item.get("item_type") or "journalArticle")
        doc_type = str(item.get("doc_type") or "published").strip().lower()
        if doc_type == "manuscript":
            ty = "UNPB"
        elif doc_type == "local_doc":
            ty = "GEN"
        else:
            ty = _ITEM_TO_RIS_TYPE.get(item_type, "JOUR")
        lines = [f"TY  - {ty}"]
        title = _bib_escape(item.get("title") or "Untitled")
        lines.append(f"TI  - {title}")
        for a in normalize_authors(item.get("authors") or item.get("creators") or []):
            if a.get("last") and a.get("first"):
                lines.append(f"AU  - {a['last']}, {a['first']}")
            elif a.get("name"):
                lines.append(f"AU  - {a['name']}")
        year = extract_year(item.get("year") or item.get("published") or "")
        if year:
            lines.append(f"PY  - {year}")
        pub = _bib_escape(item.get("published") or "")
        if pub:
            lines.append(f"DA  - {pub}")
        journal = _bib_escape(item.get("journal") or "")
        if journal:
            lines.append(f"JO  - {journal}")
        doi = normalize_doi(item.get("doi") or "")
        if doi:
            lines.append(f"DO  - {doi}")
        pmid = normalize_pmid(item.get("pmid") or "")
        if pmid:
            lines.append(f"AN  - {pmid}")
        url = _bib_escape(item.get("url") or "")
        if url:
            lines.append(f"UR  - {url}")
        abstract = _bib_escape(item.get("abstract") or "")
        if abstract:
            lines.append(f"AB  - {abstract}")
        for tg in _extract_tags(item):
            lines.append(f"KW  - {tg}")
        note = _bib_escape(item.get("user_notes") or "")
        if note:
            lines.append(f"N1  - {note}")
        lines.append("ER  - ")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def export_apa(item):
    """Format a single item as an APA 7th-style plain-text citation."""
    authors = normalize_authors(item.get("authors") or item.get("creators") or [])
    formatted_authors = []
    for a in authors:
        last = str(a.get("last") or "").strip()
        first = str(a.get("first") or "").strip()
        if last and first:
            initials = " ".join(f"{tok[0].upper()}." for tok in re.split(r"[\s-]+", first) if tok)
            formatted_authors.append(f"{last}, {initials}")
        elif a.get("name"):
            formatted_authors.append(a["name"].strip())

    if len(formatted_authors) == 0:
        auth_str = ""
    elif len(formatted_authors) == 1:
        auth_str = formatted_authors[0]
    elif len(formatted_authors) <= 20:
        auth_str = ", ".join(formatted_authors[:-1]) + ", & " + formatted_authors[-1]
    else:
        auth_str = ", ".join(formatted_authors[:19]) + ", . . . " + formatted_authors[-1]

    year = extract_year(item.get("year") or item.get("published") or "") or "n.d."
    title = _bib_escape(item.get("title") or "Untitled").rstrip(".")
    journal = _bib_escape(item.get("journal") or "").rstrip(".")
    doi = normalize_doi(item.get("doi") or "")
    url = _bib_escape(item.get("url") or "")

    parts = []
    if auth_str:
        parts.append(f"{auth_str} ({year}).")
    else:
        parts.append(f"{title}. ({year}).")
    if auth_str:
        parts.append(f"{title}.")
    if journal:
        parts.append(f"{journal}.")
    if doi:
        parts.append(f"https://doi.org/{doi}")
    elif url:
        parts.append(url)
    return " ".join(parts).strip()
