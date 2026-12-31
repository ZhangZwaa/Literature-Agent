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


def parse_research_card(raw_text):
    """Parse a raw Research Card / Abstract Card text into structured fields."""
    note = str(raw_text or "").strip()
    if not note:
        return None
    if "RESEARCH CARD" not in note.upper() and "AI LITERATURE SUMMARY" not in note.upper():
        return None
    return {
        "evidence_level": "abstract" if "ABSTRACT-BASED RESEARCH CARD" in strip_html(note).upper() else "full_text",
        "paper_type": extract_section(note, "Paper Type"),
        "research_area": extract_section(note, "Research Area"),
        "methodology": extract_section(note, "Methodology"),
        "priority": extract_section(note, "Priority to Read"),
        "evidence": extract_section(note, "Evidence Strength"),
        "methodological_value": extract_section(note, "Methodological Value"),
        "novelty": extract_section(note, "Novelty"),
        "recommended_collection": extract_section(note, "Recommended Collection"),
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
