import html
import json
import re
import threading

from .local_store import conn

_card_cache = {}
_card_cache_lock = threading.Lock()


def clear_card_cache(item_key=None):
    with _card_cache_lock:
        if item_key is None:
            _card_cache.clear()
        else:
            _card_cache.pop(item_key, None)


def strip_html(text):
    text = re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I)
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def extract_section(text, name):
    plain = strip_html(text)
    m = re.search(r"\[" + re.escape(name) + r"\]\s*(.*?)(?=\n\s*\[[^\]]+\]|\Z)", plain, re.S | re.I)
    return m.group(1).strip() if m else ""


_NONE_VALUES = {
    "",
    "none",
    "n/a",
    "na",
    "none needed",
    "no suggestion",
    "no match",
    "no matching folder",
    "null",
    "-",
}


def _is_none_value(text):
    """Return True when a model recommendation value explicitly indicates empty/none."""
    cleaned = re.sub(r"[.\s]+$", "", str(text or "").strip()).lower()
    cleaned = re.sub(r"^`+|`+$", "", cleaned).strip()
    return cleaned in _NONE_VALUES


def _norm_folder_path(raw):
    text = str(raw or "").replace("→", "->").replace("/", "->")
    text = re.sub(r"^(?:[\-\*\u2022]+\s+|\d+[\.\)]\s+)", "", text.strip())
    parts = [p.strip() for p in text.split("->") if p.strip()]
    return " -> ".join(parts)


def _split_rec_entries(raw):
    """Split one recommendation field value into discrete folder paths."""
    s = str(raw or "").strip()
    if _is_none_value(s):
        return []
    chunks = []
    for line in re.split(r"[\r\n;]+", s):
        line = line.strip()
        if not line or _is_none_value(line):
            continue
        # Handle concatenated legacy recommendations separated by numeric roots.
        sub_parts = re.split(r"\s+(?=\d{2}_[A-Za-z0-9])", line)
        for sp in sub_parts:
            p = _norm_folder_path(sp)
            if p and not _is_none_value(p):
                chunks.append(p)
    return chunks


def _path_depth(path):
    return len([p.strip() for p in _norm_folder_path(path).split(" -> ") if p.strip()])


def _excluded_inbox_keys_and_names(existing_catalog, inbox_key=None):
    """Identify Inbox keys, all descendants, and Inbox root names to exclude from filing."""
    rows = [r for r in (existing_catalog or []) if isinstance(r, dict)]
    excluded = {"__unfiled__"}
    if inbox_key:
        excluded.add(str(inbox_key).strip())
    inbox_root_names = set()

    for row in rows:
        key = str(row.get("key") or row.get("collection_key") or "").strip()
        role = str(row.get("role") or "").strip().lower()
        path = _norm_folder_path(row.get("path") or row.get("name") or "")
        parts = row.get("parts") or [p.strip() for p in path.split(" -> ") if p.strip()]
        if role == "inbox" or (key and key in excluded):
            if key:
                excluded.add(key)
            if parts and len(parts) == 1:
                inbox_root_names.add(parts[0].strip().lower())

    changed = True
    while changed:
        changed = False
        for row in rows:
            key = str(row.get("key") or row.get("collection_key") or "").strip()
            if not key or key in excluded:
                continue
            parent = str(row.get("parent") or row.get("parent_key") or "").strip()
            root_key = str(row.get("root_key") or "").strip()
            path = _norm_folder_path(row.get("path") or row.get("name") or "")
            parts = row.get("parts") or [p.strip() for p in path.split(" -> ") if p.strip()]
            first_lower = parts[0].strip().lower() if parts else ""
            if (parent and parent in excluded) or (root_key and root_key in excluded) or (first_lower and first_lower in inbox_root_names):
                excluded.add(key)
                changed = True
    return excluded, inbox_root_names


def split_filing_folder_context(existing_catalog, inbox_key=None, max_subfolders=120):
    """Split non-Inbox catalog rows into depth-1 allowed roots and depth >= 2 existing subfolders."""
    excluded, inbox_root_names = _excluded_inbox_keys_and_names(existing_catalog, inbox_key=inbox_key)
    roots = []
    seen_roots = set()
    subfolders = []
    seen_subs = set()

    for row in existing_catalog or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or row.get("collection_key") or "").strip()
        if not key or key in excluded:
            continue
        role = str(row.get("role") or "").strip().lower()
        if role == "inbox":
            continue
        path = _norm_folder_path(row.get("path") or row.get("name") or "")
        if not path:
            continue
        parts = [p.strip() for p in path.split(" -> ") if p.strip()]
        if not parts:
            continue
        if parts[0].lower() in inbox_root_names:
            continue
        if len(parts) == 1:
            norm_root = parts[0]
            if norm_root.lower() not in seen_roots:
                seen_roots.add(norm_root.lower())
                roots.append(norm_root)
        else:
            if path.lower() not in seen_subs:
                seen_subs.add(path.lower())
                subfolders.append(path)

    return {"roots": roots, "subfolders": subfolders[:max_subfolders]}


def _build_catalog_lookup(existing_catalog):
    """Build exact lowercase lookup (depth >= 2 only) and numeric-prefix root resolver from collection_catalog()."""
    by_path_lower = {}
    roots_by_prefix = {}
    excluded, inbox_root_names = _excluded_inbox_keys_and_names(existing_catalog)
    for row in existing_catalog or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or row.get("collection_key") or "").strip()
        path = _norm_folder_path(row.get("path") or row.get("name") or "")
        if not key or not path or key in excluded:
            continue
        role = str(row.get("role") or "").strip().lower()
        if role == "inbox":
            continue
        parts = [p.strip() for p in path.split(" -> ") if p.strip()]
        if not parts or parts[0].lower() in inbox_root_names:
            continue
        if len(parts) == 1:
            m = re.match(r"^(\d{2})(?:[_\- &]|$)", parts[0])
            if m:
                roots_by_prefix.setdefault(m.group(1), []).append(parts[0])
            continue
        by_path_lower[path.lower()] = {"key": key, "path": path}
    return by_path_lower, roots_by_prefix


def _resolve_renamed_root(path, roots_by_prefix):
    parts = [p.strip() for p in path.split(" -> ") if p.strip()]
    if not parts:
        return path
    m = re.match(r"^(\d{2})(?:[_\- &]|$)", parts[0])
    if m and len(roots_by_prefix.get(m.group(1), [])) == 1:
        parts[0] = roots_by_prefix[m.group(1)][0]
        return " -> ".join(parts)
    return path


def parse_filing_recommendations(raw_text, existing_catalog=None):
    """Parse [Recommended Collection] into verified depth >= 2 subfolders and new suggestions.

    Strictly rejects bare top-level (depth-1) roots from both existing and suggested_new,
    treats NONE / None / N/A as empty, and preserves compatibility with legacy cards.
    """
    if isinstance(raw_text, dict):
        text = str(raw_text.get("recommended_collection") or "").strip()
    else:
        text = str(raw_text or "").strip()
    if not text:
        return {"existing": [], "suggested_new": [], "is_legacy": False}

    by_path_lower, roots_by_prefix = _build_catalog_lookup(existing_catalog)
    has_catalog = existing_catalog is not None

    def match_existing(candidate_path):
        norm = _norm_folder_path(candidate_path)
        if not norm or _is_none_value(norm) or _path_depth(norm) < 2:
            return None
        if not has_catalog:
            return None
        hit = by_path_lower.get(norm.lower())
        if hit:
            return hit
        resolved = _resolve_renamed_root(norm, roots_by_prefix)
        if _path_depth(resolved) < 2:
            return None
        return by_path_lower.get(resolved.lower())

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    has_structured = any(
        re.match(r"^(?:existing\s+folder|new\s+folder\s+suggestion)\s*:", ln, re.I)
        for ln in lines
    )

    existing_out = []
    seen_existing = set()
    new_out = []
    seen_new = set()

    def add_existing(entry):
        path_val = _norm_folder_path(entry.get("path") or "")
        if _path_depth(path_val) < 2:
            return
        ident = entry["key"] or path_val.lower()
        if ident not in seen_existing and len(existing_out) < 2:
            seen_existing.add(ident)
            existing_out.append({"key": entry["key"], "path": path_val})

    def add_new(path_str):
        norm = _norm_folder_path(path_str)
        if not norm or _is_none_value(norm) or _path_depth(norm) < 2:
            return
        resolved = _resolve_renamed_root(norm, roots_by_prefix) if roots_by_prefix else norm
        if _path_depth(resolved) < 2:
            return
        if resolved.lower() not in seen_new and len(new_out) < 2:
            seen_new.add(resolved.lower())
            new_out.append(resolved)

    if has_structured:
        raw_existing = []
        raw_new = []
        mode = None
        for ln in lines:
            m_ex = re.match(r"^existing\s+folders?\s*:\s*(.*)$", ln, re.I)
            m_nw = re.match(r"^new\s+folder\s+suggestions?\s*:\s*(.*)$", ln, re.I)
            if m_ex:
                mode = "existing"
                val = m_ex.group(1).strip()
                if val and not _is_none_value(val):
                    raw_existing.extend(_split_rec_entries(val))
            elif m_nw:
                mode = "new"
                val = m_nw.group(1).strip()
                if val and not _is_none_value(val):
                    raw_new.extend(_split_rec_entries(val))
            elif mode == "existing" and not _is_none_value(ln):
                raw_existing.extend(_split_rec_entries(ln))
            elif mode == "new" and not _is_none_value(ln):
                raw_new.extend(_split_rec_entries(ln))

        for cand in raw_existing:
            if _path_depth(cand) < 2:
                continue
            if has_catalog:
                hit = match_existing(cand)
                if hit:
                    add_existing(hit)
                elif not raw_new:
                    # Demote hallucinated non-existent subfolder path out of existing.
                    add_new(cand)
            else:
                add_existing({"key": "", "path": _norm_folder_path(cand)})

        for cand in raw_new:
            if _path_depth(cand) < 2:
                continue
            hit = match_existing(cand)
            if hit:
                add_existing(hit)
            else:
                add_new(cand)
                break

        return {
            "existing": existing_out,
            "suggested_new": new_out[:1],
            "is_legacy": False,
        }

    # Legacy card fallback: classify each depth >= 2 path against the real folder catalog.
    for cand in _split_rec_entries(text):
        if _path_depth(cand) < 2:
            continue
        hit = match_existing(cand)
        if hit:
            add_existing(hit)
        elif not has_catalog:
            add_existing({"key": "", "path": _norm_folder_path(cand)})
        else:
            add_new(cand)

    return {
        "existing": existing_out,
        "suggested_new": new_out,
        "is_legacy": True,
    }


def parse_research_card(raw_text):
    """Parse a raw Research Card / Abstract Card text into structured fields."""
    note = str(raw_text or "").strip()
    if not note:
        return None
    if "RESEARCH CARD" not in note.upper() and "AI LITERATURE SUMMARY" not in note.upper():
        return None
    recommended_raw = extract_section(note, "Recommended Collection")
    parsed_recs = parse_filing_recommendations(recommended_raw, existing_catalog=None)
    return {
        "evidence_level": "abstract" if "ABSTRACT-BASED RESEARCH CARD" in strip_html(note).upper() else "full_text",
        "paper_type": extract_section(note, "Paper Type"),
        "research_area": extract_section(note, "Research Area"),
        "methodology": extract_section(note, "Methodology"),
        "priority": extract_section(note, "Priority to Read"),
        "evidence": extract_section(note, "Evidence Strength"),
        "methodological_value": extract_section(note, "Methodological Value"),
        "novelty": extract_section(note, "Novelty"),
        "recommended_collection": recommended_raw,
        "existing_folder_recommendations": [x["path"] for x in parsed_recs["existing"]],
        "new_folder_suggestions": list(parsed_recs["suggested_new"]),
        "citation_role": extract_section(note, "Citation Role"),
        "why_it_matters": extract_section(note, "Why It Matters"),
        "quick_meta": extract_section(note, "Quick Meta"),
        "problem": extract_section(note, "Problem"),
        "approach": extract_section(note, "Approach"),
        "results": extract_section(note, "Results"),
        "limitations": extract_section(note, "Limitations"),
        "reproducibility": extract_section(note, "Reproducibility"),
        "keywords": extract_section(note, "Keywords"),
    }


def _load_card_from_db(item_key, db_path=None):
    with conn(db_path) as c:
        row = c.execute(
            "SELECT evidence_level, card_json, raw_text FROM research_cards WHERE item_key=?",
            (item_key,),
        ).fetchone()
    if not row:
        return None
    card = None
    try:
        parsed = json.loads(row["card_json"] or "{}")
        if isinstance(parsed, dict) and parsed:
            card = parsed
    except Exception:
        card = None
    if card is None and row["raw_text"]:
        card = parse_research_card(row["raw_text"])
    if card is not None:
        card.setdefault("evidence_level", row["evidence_level"] or "full_text")
    return card


def research_card_for_item(agent=None, item_key=None, db_path=None):
    """Read a Research Card from SQLite research_cards (never calls Zotero).

    Supports both legacy research_card_for_item(agent, item_key) and
    research_card_for_item(item_key) call forms.
    """
    if item_key is None:
        item_key = agent
        agent = None
    key = str(item_key or "").strip()
    if not key:
        return None

    resolved_db = db_path
    if resolved_db is None and agent is not None:
        lib = getattr(agent, "library", None)
        if lib is not None:
            resolved_db = getattr(lib, "db_path", None)

    cache_key = (str(resolved_db or ""), key)
    with _card_cache_lock:
        if cache_key in _card_cache:
            return _card_cache[cache_key]
        if resolved_db is None and key in _card_cache:
            return _card_cache[key]

    card = _load_card_from_db(key, db_path=resolved_db)

    with _card_cache_lock:
        _card_cache[cache_key] = card
        if resolved_db is None:
            _card_cache[key] = card
    return card
