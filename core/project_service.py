"""04_Projects Research Workbench service (PR 5A core).

Provides project discovery, per-project paper roles, Brief CRUD, versioned
artifact storage, PyMuPDF-safe manuscript text extraction with context budgeting,
and evidence-grounded Related Work, Claim & Citation Check, and Mock Peer Review
prompt builders, strict citation validators, and Markdown/LaTeX exporters.
"""

import json
import re
import uuid
from datetime import datetime, timezone

from .bib_io import assign_bibtex_keys
from .local_store import conn

VALID_PROJECT_ROLES = (
    "my_manuscript",
    "baseline",
    "core_citation",
    "dataset_tool",
    "background",
)
ROLE_LABELS = {
    "my_manuscript": "My Manuscript",
    "baseline": "Baseline",
    "core_citation": "Core Citation",
    "dataset_tool": "Dataset / Tool",
    "background": "Background",
}
_ROLE_PRIORITY = {
    "baseline": 0,
    "core_citation": 1,
    "dataset_tool": 2,
    "background": 3,
    "my_manuscript": 4,
}
VALID_ARTIFACT_TYPES = (
    "related_work",
    "citation_check",
    "peer_review",
    "method_matrix",
)
VALID_REVIEW_MODES = ("constructive", "strict")

_LANGUAGE_MAP = {
    "english": "English",
    "chinese": "Chinese",
    "bilingual": "English followed by concise Chinese",
}


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _author_names(item):
    out = []
    for a in item.get("authors") or []:
        if isinstance(a, dict):
            nm = str(a.get("name") or " ".join(x for x in (a.get("first", ""), a.get("last", "")) if x)).strip()
        else:
            nm = str(a or "").strip()
        if nm:
            out.append(nm)
    return out


def _evidence_level(item):
    card = item.get("card") if isinstance(item.get("card"), dict) else {}
    if any(str(card.get(f) or "").strip() for f in ("quick_meta", "problem", "approach", "results", "limitations", "keywords")):
        return "research_card"
    if str(item.get("abstract") or "").strip():
        return "abstract"
    return "metadata"


def _lang_name(language):
    return _LANGUAGE_MAP.get(str(language or "english").strip().lower(), "English")


def _extract_json_object(raw_text):
    """Parse JSON object from LLM text, stripping fences and extracting balanced braces."""
    s = str(raw_text or "").strip()
    s = re.sub(r"^\s*```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```\s*$", "", s)
    try:
        parsed = json.loads(s)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    start = s.find("{")
    if start < 0:
        raise ValueError("Model output did not contain a valid JSON object.")
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(s)):
        ch = s[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                chunk = s[start : idx + 1]
                parsed = json.loads(chunk)
                if isinstance(parsed, dict):
                    return parsed
                break
    raise ValueError("Could not parse a valid JSON object from model output.")


def _sanitize_cite_commands(text, allowed_keys, stripped_set):
    """Filter \\cite{...} commands strictly to keys present in allowed_keys."""
    src = str(text or "")
    if not src:
        return ""

    def _repl(match):
        raw_inner = match.group(1) or ""
        kept = []
        seen = set()
        for part in raw_inner.split(","):
            k = part.strip()
            if not k:
                continue
            if k in allowed_keys:
                if k not in seen:
                    seen.add(k)
                    kept.append(k)
            else:
                stripped_set.add(k)
        return f"\\cite{{{', '.join(kept)}}}" if kept else ""

    cleaned = re.sub(r"\\cite[tp]?\{([^}]*)\}", _repl, src)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    return cleaned.strip()


def _escape_latex_preserving_cites(text):
    """Escape LaTeX special characters while keeping \\cite{...} commands intact."""
    cites = []

    def _stash(match):
        idx = len(cites)
        cites.append(match.group(0))
        return f"\x00CITE{idx}\x00"

    s = re.sub(r"\\cite[tp]?\{[^}]*\}", _stash, str(text or ""))
    s = s.replace("\\", r"\textbackslash{}")
    s = s.replace("%", r"\%")
    s = s.replace("&", r"\&")
    s = s.replace("_", r"\_")
    s = s.replace("#", r"\#")
    for idx, cmd in enumerate(cites):
        s = s.replace(f"\x00CITE{idx}\x00", cmd)
    return s


def _cites_to_markdown(text):
    """Convert \\cite{k1, k2} to readable [k1, k2] markers for Markdown output."""
    def _repl(match):
        keys = [k.strip() for k in (match.group(1) or "").split(",") if k.strip()]
        return "[" + ", ".join(keys) + "]" if keys else ""

    return re.sub(r"\\cite[tp]?\{([^}]*)\}", _repl, str(text or ""))


def _as_str_list(value, limit=30):
    if not isinstance(value, list):
        return []
    out = []
    for x in value:
        s = str(x or "").strip()
        if s:
            out.append(s)
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------
# Project Discovery & Roster
# ------------------------------------------------------------------

def get_project_root_keys(lib, settings=None):
    role_sets = lib.get_role_sets(settings) or {}
    return {str(k).strip() for k in (role_sets.get("projects") or []) if str(k).strip()}


def get_primary_project_root_key(lib, settings=None):
    rmap = lib.get_role_map(settings) or {}
    if rmap.get("projects"):
        return str(rmap["projects"])
    keys = sorted(get_project_root_keys(lib, settings))
    return keys[0] if keys else ""


def is_project_collection(lib, collection_key, settings=None):
    """Return (True, catalog_entry) only for depth >= 2 folders under 04_Projects."""
    ck = str(collection_key or "").strip()
    if not ck:
        return False, None
    root_keys = get_project_root_keys(lib, settings)
    if not root_keys:
        return False, None
    for entry in lib.collection_catalog(settings):
        if entry.get("key") == ck:
            if str(entry.get("root_key") or "") in root_keys and len(entry.get("parts") or []) >= 2:
                return True, entry
            return False, entry
    return False, None


def collect_subtree_keys(catalog, root_key):
    rk = str(root_key or "").strip()
    if not rk:
        return set()
    children_map = {}
    for entry in catalog or []:
        parent = entry.get("parent")
        if parent:
            children_map.setdefault(str(parent), []).append(str(entry["key"]))
    keys = {rk}
    stack = [rk]
    while stack:
        cur = stack.pop()
        for ch in children_map.get(cur, []):
            if ch not in keys:
                keys.add(ch)
                stack.append(ch)
    return keys


def _item_sort_key(row):
    """Exact same sort order as /library/export so BibTeX keys always match."""
    return (str(row.get("year") or ""), str(row.get("title") or "").lower())


def list_projects(lib, cache=None, settings=None, db_path=None):
    """List all depth >= 2 project collections under 04_Projects with counts."""
    catalog = lib.collection_catalog(settings)
    root_keys = get_project_root_keys(lib, settings)
    project_entries = [
        e for e in catalog if str(e.get("root_key") or "") in root_keys and len(e.get("parts") or []) >= 2
    ]
    if not project_entries:
        return []

    cache = cache if isinstance(cache, dict) else lib.build_cache_payload(settings)
    items_map = cache.get("items") or {}
    target_db = db_path if db_path is not None else getattr(lib, "db_path", None)

    brief_map = {}
    role_rows = {}
    art_map = {}
    with conn(target_db) as c:
        for r in c.execute("SELECT collection_key, research_question, core_hypothesis, target_venue, updated_at FROM project_briefs").fetchall():
            has_brief = any(str(r[k] or "").strip() for k in ("research_question", "core_hypothesis", "target_venue"))
            brief_map[r["collection_key"]] = (has_brief, r["updated_at"] or "")
        for r in c.execute("SELECT collection_key, item_key, role FROM project_paper_roles").fetchall():
            role_rows.setdefault(r["collection_key"], {})[r["item_key"]] = str(r["role"] or "").strip().lower()
        for r in c.execute(
            "SELECT collection_key, artifact_type, COUNT(*) AS cnt, MAX(created_at) AS last_at "
            "FROM project_artifacts GROUP BY collection_key, artifact_type"
        ).fetchall():
            art_map.setdefault(r["collection_key"], {})[r["artifact_type"]] = (int(r["cnt"] or 0), r["last_at"] or "")

    out = []
    for entry in project_entries:
        pk = entry["key"]
        subtree = collect_subtree_keys(catalog, pk)
        paper_rows = [
            row for row in items_map.values() if subtree.intersection(set(row.get("collection_keys") or []))
        ]
        explicit_roles = role_rows.get(pk, {})
        manuscript_count = 0
        for row in paper_rows:
            ik = str(row.get("key") or "")
            role = explicit_roles.get(ik)
            if role not in VALID_PROJECT_ROLES:
                role = "my_manuscript" if str(row.get("doc_type") or "").lower() == "manuscript" else "background"
            if role == "my_manuscript":
                manuscript_count += 1
        acounts = {at: 0 for at in VALID_ARTIFACT_TYPES}
        last_at = ""
        for at, (cnt, lat) in (art_map.get(pk) or {}).items():
            if at in acounts:
                acounts[at] = cnt
            if lat and lat > last_at:
                last_at = lat
        has_brief, b_updated = brief_map.get(pk, (False, ""))
        if b_updated and b_updated > last_at:
            last_at = b_updated
        out.append({
            "key": pk,
            "name": entry["name"],
            "path": entry["path"],
            "parent": entry.get("parent"),
            "root_key": entry.get("root_key"),
            "depth": len(entry.get("parts") or []),
            "paper_count": len(paper_rows),
            "manuscript_count": manuscript_count,
            "has_brief": bool(has_brief),
            "artifact_counts": acounts,
            "total_artifacts": sum(acounts.values()),
            "updated_at": last_at,
        })
    return out


def collect_project_roster(lib, collection_key, cache=None, settings=None, db_path=None):
    """Return (project_entry, roster_list) with deterministic BibTeX keys and project roles."""
    ok, entry = is_project_collection(lib, collection_key, settings)
    if not ok:
        raise ValueError("Selected folder must be a project subfolder under 04_Projects.")

    catalog = lib.collection_catalog(settings)
    path_by_key = {e["key"]: e["path"] for e in catalog}
    subtree = collect_subtree_keys(catalog, collection_key)

    cache = cache if isinstance(cache, dict) else lib.build_cache_payload(settings)
    items_map = cache.get("items") or {}
    raw_items = [
        row for row in items_map.values() if subtree.intersection(set(row.get("collection_keys") or []))
    ]
    raw_items.sort(key=_item_sort_key)
    bib_key_map = assign_bibtex_keys(raw_items)

    target_db = db_path if db_path is not None else getattr(lib, "db_path", None)
    role_map = {}
    with conn(target_db) as c:
        for r in c.execute(
            "SELECT item_key, role, note FROM project_paper_roles WHERE collection_key=?",
            (str(collection_key),),
        ).fetchall():
            role_map[r["item_key"]] = (str(r["role"] or "").strip().lower(), str(r["note"] or ""))

    roster = []
    for row in raw_items:
        ik = str(row.get("key") or "")
        doc_type = str(row.get("doc_type") or "published").strip().lower()
        explicit = role_map.get(ik)
        if explicit and explicit[0] in VALID_PROJECT_ROLES:
            role = explicit[0]
            role_note = explicit[1]
            role_explicit = True
        else:
            role = "my_manuscript" if doc_type == "manuscript" else "background"
            role_note = ""
            role_explicit = False
        roster.append({
            "key": ik,
            "title": str(row.get("title") or "Untitled").strip(),
            "year": str(row.get("year") or "").strip(),
            "published": str(row.get("published") or "").strip(),
            "authors": _author_names(row),
            "journal": str(row.get("journal") or "").strip(),
            "doi": str(row.get("doi") or "").strip(),
            "doc_type": doc_type,
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
            "role_explicit": role_explicit,
            "role_note": role_note,
            "bibtex_key": bib_key_map.get(ik, ""),
            "has_pdf": bool(row.get("has_pdf")),
            "has_card": bool(row.get("card")),
            "evidence_level": _evidence_level(row),
            "card": row.get("card") if isinstance(row.get("card"), dict) else None,
            "abstract": str(row.get("abstract") or "").strip(),
            "user_notes": str(row.get("user_notes") or "").strip(),
            "locations": [path_by_key[ck] for ck in (row.get("collection_keys") or []) if ck in path_by_key],
        })
    return entry, roster


# ------------------------------------------------------------------
# Brief, Role & Versioned Artifact CRUD
# ------------------------------------------------------------------

def get_project_brief(collection_key, db_path=None):
    ck = str(collection_key or "").strip()
    with conn(db_path) as c:
        row = c.execute(
            "SELECT collection_key, research_question, core_hypothesis, target_venue, deadline, notes, updated_at "
            "FROM project_briefs WHERE collection_key=?",
            (ck,),
        ).fetchone()
    if not row:
        return {
            "collection_key": ck,
            "research_question": "",
            "core_hypothesis": "",
            "target_venue": "",
            "deadline": "",
            "notes": "",
            "updated_at": "",
        }
    return dict(row)


def save_project_brief(collection_key, data, db_path=None):
    ck = str(collection_key or "").strip()
    if not ck:
        raise ValueError("collection_key is required")
    src = data if isinstance(data, dict) else {}
    now = _now_iso()
    record = {
        "collection_key": ck,
        "research_question": str(src.get("research_question") or "").strip(),
        "core_hypothesis": str(src.get("core_hypothesis") or "").strip(),
        "target_venue": str(src.get("target_venue") or "").strip(),
        "deadline": str(src.get("deadline") or "").strip(),
        "notes": str(src.get("notes") or "").strip(),
        "updated_at": now,
    }
    with conn(db_path) as c:
        c.execute(
            """INSERT INTO project_briefs(
                collection_key, research_question, core_hypothesis, target_venue, deadline, notes, updated_at
            ) VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(collection_key) DO UPDATE SET
                research_question=excluded.research_question,
                core_hypothesis=excluded.core_hypothesis,
                target_venue=excluded.target_venue,
                deadline=excluded.deadline,
                notes=excluded.notes,
                updated_at=excluded.updated_at""",
            (
                record["collection_key"],
                record["research_question"],
                record["core_hypothesis"],
                record["target_venue"],
                record["deadline"],
                record["notes"],
                now,
            ),
        )
    return record


def set_project_paper_role(collection_key, item_key, role, note="", db_path=None):
    ck = str(collection_key or "").strip()
    ik = str(item_key or "").strip()
    rl = str(role or "").strip().lower()
    if not ck or not ik:
        raise ValueError("collection_key and item_key are required")
    if rl not in VALID_PROJECT_ROLES:
        raise ValueError(f"role must be one of: {', '.join(VALID_PROJECT_ROLES)}")
    now = _now_iso()
    clean_note = str(note or "").strip()
    with conn(db_path) as c:
        c.execute(
            """INSERT INTO project_paper_roles(collection_key, item_key, role, note, updated_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(collection_key, item_key) DO UPDATE SET
                role=excluded.role,
                note=excluded.note,
                updated_at=excluded.updated_at""",
            (ck, ik, rl, clean_note, now),
        )
    return {
        "collection_key": ck,
        "item_key": ik,
        "role": rl,
        "role_label": ROLE_LABELS.get(rl, rl),
        "note": clean_note,
        "updated_at": now,
    }


def _hydrate_artifact_row(row):
    if not row:
        return None
    try:
        content = json.loads(row["content_json"] or "{}")
    except Exception:
        content = {}
    try:
        input_summary = json.loads(row["input_summary_json"] or "{}")
    except Exception:
        input_summary = {}
    return {
        "id": row["id"],
        "collection_key": row["collection_key"],
        "artifact_type": row["artifact_type"],
        "version": int(row["version"]),
        "title": row["title"] or "",
        "manuscript_key": row["manuscript_key"] or "",
        "model": row["model"] or "",
        "input_summary": input_summary,
        "content": content,
        "markdown": row["markdown"] or "",
        "created_at": row["created_at"] or "",
    }


def summarize_project_artifacts(collection_key, db_path=None):
    ck = str(collection_key or "").strip()
    out = {at: {"count": 0, "latest_version": 0, "updated_at": ""} for at in VALID_ARTIFACT_TYPES}
    with conn(db_path) as c:
        rows = c.execute(
            "SELECT artifact_type, COUNT(*) AS cnt, MAX(version) AS max_ver, MAX(created_at) AS last_at "
            "FROM project_artifacts WHERE collection_key=? GROUP BY artifact_type",
            (ck,),
        ).fetchall()
    for r in rows:
        at = str(r["artifact_type"] or "")
        if at in out:
            out[at] = {
                "count": int(r["cnt"] or 0),
                "latest_version": int(r["max_ver"] or 0),
                "updated_at": r["last_at"] or "",
            }
    return out


def list_project_artifact_versions(collection_key, artifact_type, db_path=None):
    ck = str(collection_key or "").strip()
    at = str(artifact_type or "").strip().lower()
    with conn(db_path) as c:
        rows = c.execute(
            "SELECT id, version, title, manuscript_key, model, created_at "
            "FROM project_artifacts WHERE collection_key=? AND artifact_type=? ORDER BY version DESC",
            (ck, at),
        ).fetchall()
    return [dict(r) for r in rows]


def save_project_artifact(
    collection_key,
    artifact_type,
    content_json,
    markdown,
    title="",
    manuscript_key="",
    model="",
    input_summary=None,
    db_path=None,
):
    ck = str(collection_key or "").strip()
    at = str(artifact_type or "").strip().lower()
    if at not in VALID_ARTIFACT_TYPES:
        raise ValueError(f"Unsupported artifact_type: {at}")
    aid = "pa_" + uuid.uuid4().hex[:12]
    now = _now_iso()
    with conn(db_path) as c:
        max_ver = c.execute(
            "SELECT COALESCE(MAX(version), 0) AS mv FROM project_artifacts WHERE collection_key=? AND artifact_type=?",
            (ck, at),
        ).fetchone()["mv"]
        next_ver = int(max_ver or 0) + 1
        c.execute(
            """INSERT INTO project_artifacts(
                id, collection_key, artifact_type, version, title, manuscript_key,
                model, input_summary_json, content_json, markdown, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                aid,
                ck,
                at,
                next_ver,
                str(title or "").strip(),
                str(manuscript_key or "").strip(),
                str(model or "").strip(),
                json.dumps(input_summary or {}, ensure_ascii=False),
                json.dumps(content_json or {}, ensure_ascii=False),
                str(markdown or ""),
                now,
            ),
        )
    res = get_project_artifact(ck, at, version=next_ver, db_path=db_path)
    return res


def get_project_artifact(collection_key, artifact_type, version=None, db_path=None):
    ck = str(collection_key or "").strip()
    at = str(artifact_type or "").strip().lower()
    if at not in VALID_ARTIFACT_TYPES:
        raise ValueError(f"Unsupported artifact_type: {at}")
    versions = list_project_artifact_versions(ck, at, db_path=db_path)
    with conn(db_path) as c:
        if version is not None:
            row = c.execute(
                "SELECT * FROM project_artifacts WHERE collection_key=? AND artifact_type=? AND version=?",
                (ck, at, int(version)),
            ).fetchone()
        else:
            row = c.execute(
                "SELECT * FROM project_artifacts WHERE collection_key=? AND artifact_type=? ORDER BY version DESC LIMIT 1",
                (ck, at),
            ).fetchone()
    art = _hydrate_artifact_row(row)
    return {
        "found": art is not None,
        "artifact": art,
        "versions": versions,
        "version_count": len(versions),
    }


def delete_project_artifact_version(collection_key, artifact_type, version, db_path=None):
    ck = str(collection_key or "").strip()
    at = str(artifact_type or "").strip().lower()
    if at not in VALID_ARTIFACT_TYPES:
        raise ValueError(f"Unsupported artifact_type: {at}")
    ver = int(version)
    with conn(db_path) as c:
        cur = c.execute(
            "DELETE FROM project_artifacts WHERE collection_key=? AND artifact_type=? AND version=?",
            (ck, at, ver),
        )
        deleted = cur.rowcount > 0
        rem = c.execute(
            "SELECT version FROM project_artifacts WHERE collection_key=? AND artifact_type=? ORDER BY version DESC",
            (ck, at),
        ).fetchall()
    remaining_versions = [int(r["version"]) for r in rem]
    return {
        "deleted": deleted,
        "remaining_versions": remaining_versions,
        "latest_version": remaining_versions[0] if remaining_versions else None,
        "remaining_count": len(remaining_versions),
    }


# ------------------------------------------------------------------
# Context Budgeting & Safe Manuscript Extraction
# ------------------------------------------------------------------

def compute_prompt_budget(side="online", num_ctx=16384):
    """Compute character budgets keeping prompts safely inside Online or Local num_ctx."""
    if str(side or "online").strip().lower() == "local":
        eff_ctx = max(4096, min(65536, int(num_ctx or 16384)))
        total_chars = max(9000, int(eff_ctx * 2.2))
        return {
            "total_chars": total_chars,
            "manuscript_chars": int(total_chars * 0.45),
            "ref_total_chars": int(total_chars * 0.42),
        }
    return {
        "total_chars": 48000,
        "manuscript_chars": 24000,
        "ref_total_chars": 20000,
    }


def _truncate_head_tail(text, max_chars):
    raw = str(text or "").strip()
    cap = max(1000, int(max_chars or 24000))
    if len(raw) <= cap:
        return raw, False
    marker = "\n\n[... middle section omitted for context budget ...]\n\n"
    head_len = max(400, int(cap * 0.68))
    tail_len = max(200, int(cap * 0.28))
    if head_len + tail_len + len(marker) > cap:
        head_len = max(200, cap - tail_len - len(marker))
    return raw[:head_len].rstrip() + marker + raw[-tail_len:].lstrip(), True


def extract_manuscript_text(lib, item_key, max_chars=24000, injected_text=None):
    """Extract manuscript text via PyMuPDF with guaranteed handle closing, or abstract fallback."""
    if injected_text is not None:
        txt, trunc = _truncate_head_tail(injected_text, max_chars)
        return {
            "text": txt,
            "source_kind": "pdf_full_text",
            "page_count": 0,
            "truncated": trunc,
            "char_count": len(txt),
        }

    ik = str(item_key or "").strip()
    att = lib.get_primary_pdf(ik)
    page_count = 0
    extracted = ""
    if att and att.get("abs_path"):
        try:
            import pymupdf

            with pymupdf.open(str(att["abs_path"])) as doc:
                page_count = len(doc)
                chunks = []
                for idx, page in enumerate(doc, 1):
                    pt = (page.get_text("text") or "").strip()
                    if pt:
                        chunks.append(f"[Page {idx}]\n{pt}")
                extracted = "\n\n".join(chunks).strip()
        except Exception:
            extracted = ""

    if extracted:
        txt, trunc = _truncate_head_tail(extracted, max_chars)
        return {
            "text": txt,
            "source_kind": "pdf_full_text",
            "page_count": page_count,
            "truncated": trunc,
            "char_count": len(txt),
        }

    item = lib.get_item(ik) or {}
    card = item.get("card") if isinstance(item.get("card"), dict) else {}
    parts = [f"Title: {item.get('title') or 'Untitled'}"]
    if item.get("abstract"):
        parts.append("Abstract:\n" + str(item.get("abstract")).strip())
    for label, field in (
        ("Problem", "problem"),
        ("Approach", "approach"),
        ("Results", "results"),
        ("Limitations", "limitations"),
    ):
        val = str(card.get(field) or "").strip()
        if val:
            parts.append(f"{label}:\n{val}")
    if item.get("user_notes"):
        parts.append("Author Notes:\n" + str(item.get("user_notes")).strip())
    fallback = "\n\n".join(parts).strip()
    txt, trunc = _truncate_head_tail(fallback, max_chars)
    return {
        "text": txt,
        "source_kind": "abstract_fallback",
        "page_count": page_count,
        "truncated": trunc,
        "char_count": len(txt),
    }


def _format_brief_block(brief):
    b = brief or {}
    lines = []
    if b.get("research_question"):
        lines.append(f"Research Question: {b['research_question']}")
    if b.get("core_hypothesis"):
        lines.append(f"Core Hypothesis: {b['core_hypothesis']}")
    if b.get("target_venue"):
        lines.append(f"Target Venue: {b['target_venue']}")
    if b.get("deadline"):
        lines.append(f"Deadline: {b['deadline']}")
    if b.get("notes"):
        lines.append(f"Notes: {b['notes']}")
    return "\n".join(lines) if lines else "No project brief entered yet."


def _format_reference_block(papers, total_char_budget):
    ordered = sorted(
        list(papers or []),
        key=lambda p: (_ROLE_PRIORITY.get(p.get("role", "background"), 9), str(p.get("year") or ""), str(p.get("title") or "").lower()),
    )
    if not ordered:
        return "(No reference papers available.)"
    budget = max(3000, int(total_char_budget or 16000))
    per_paper = max(450, min(1800, budget // max(1, len(ordered))))
    per_field = max(140, min(420, per_paper // 4))
    blocks = []
    used = 0
    for p in ordered:
        if used >= budget:
            break
        card = p.get("card") if isinstance(p.get("card"), dict) else {}
        ev = p.get("evidence_level") or _evidence_level(p)
        authors = ", ".join((p.get("authors") or [])[:4])
        if len(p.get("authors") or []) > 4:
            authors += " et al."
        lines = [
            f"- BibTeX key: {p.get('bibtex_key')}",
            f"  Title: {p.get('title') or 'Untitled'} ({p.get('year') or 'n.d.'})",
            f"  Role: {ROLE_LABELS.get(p.get('role', 'background'), p.get('role', 'background'))} | Evidence: {ev}",
        ]
        if authors:
            lines.append(f"  Authors: {authors}")
        if p.get("journal"):
            lines.append(f"  Venue: {p['journal']}")
        if p.get("doi"):
            lines.append(f"  DOI: {p['doi']}")
        if ev == "research_card":
            for label, field in (
                ("Keywords", "keywords"),
                ("Problem", "problem"),
                ("Approach", "approach"),
                ("Results", "results"),
                ("Limitations", "limitations"),
            ):
                val = str(card.get(field) or "").strip()
                if val:
                    lines.append(f"  {label}: {val[:per_field]}")
        elif p.get("abstract"):
            lines.append(f"  Abstract: {str(p['abstract']).strip()[:per_paper]}")
        if p.get("role_note"):
            lines.append(f"  Project Note: {str(p['role_note']).strip()[:220]}")
        block = "\n".join(lines)
        if used + len(block) > budget and blocks:
            break
        blocks.append(block)
        used += len(block) + 2
    return "\n\n".join(blocks)


def _roster_by_bibkey(roster):
    return {str(p.get("bibtex_key") or ""): p for p in (roster or []) if p.get("bibtex_key")}


def _roster_refs(roster, manuscript_key=""):
    mk = str(manuscript_key or "").strip()
    return [p for p in (roster or []) if not mk or str(p.get("key") or "") != mk]


# ------------------------------------------------------------------
# Tool 1: Related Work Skeleton Generator
# ------------------------------------------------------------------

def build_related_work_prompt(project_name, brief, roster, focus="", language="english", budget=None):
    b = budget or compute_prompt_budget("online")
    refs = [p for p in (roster or []) if p.get("role") != "my_manuscript"]
    manuscripts = [p for p in (roster or []) if p.get("role") == "my_manuscript"]
    if not refs:
        refs = list(roster or [])
    allowed_keys = [p["bibtex_key"] for p in refs if p.get("bibtex_key")]
    if not allowed_keys:
        raise ValueError("Add at least one reference paper to this project before generating Related Work.")

    ms_summary_lines = []
    for m in manuscripts[:2]:
        m_card = m.get("card") if isinstance(m.get("card"), dict) else {}
        snippet = str(m_card.get("problem") or m.get("abstract") or "").strip()[:500]
        ms_summary_lines.append(f"- {m.get('title')} ({m.get('year') or 'draft'}): {snippet}")
    ms_block = "\n".join(ms_summary_lines) if ms_summary_lines else "None attached yet."

    focus_line = f"User Focus Instructions: {str(focus).strip()}" if str(focus or "").strip() else "User Focus Instructions: Balanced thematic synthesis."
    ref_block = _format_reference_block(refs, b["ref_total_chars"])

    return (
        f"You are an academic writing assistant drafting a publication-style Related Work skeleton in {_lang_name(language)}.\n"
        f"Project: {project_name}\n\n"
        f"PROJECT BRIEF:\n{_format_brief_block(brief)}\n\n"
        f"PROJECT MANUSCRIPT CONTEXT (for contrast only — do not cite the project's own draft as prior work):\n{ms_block}\n\n"
        f"{focus_line}\n\n"
        f"ALLOWED BIBTEX KEYS (use ONLY these exact keys in \\cite{{key}} and cited_keys):\n{', '.join(allowed_keys)}\n\n"
        f"PROJECT REFERENCE EVIDENCE:\n{ref_block}\n\n"
        "STRICT RULES:\n"
        "1. NEVER invent, guess, or mention any citation key outside ALLOWED BIBTEX KEYS.\n"
        "2. Ground every claim strictly in the provided Research Cards or abstracts.\n"
        "3. Organize into 2 to 5 coherent thematic subsections showing progression and trade-offs, and contrast each theme with the Project Brief.\n"
        "4. Use LaTeX inline citations \\cite{key} inside overview, narrative, contrast_with_project, and positioning_paragraph.\n"
        "5. Output ONLY valid JSON (no markdown fences or commentary) matching this exact schema:\n"
        '{"title":"Related Work","overview":"...","themes":[{"heading":"...","summary":"...","narrative":"... \\\\cite{realKey} ...","cited_keys":["realKey"],"contrast_with_project":"..."}],"positioning_paragraph":"..."}'
    )


def parse_and_validate_related_work(raw_text, roster):
    obj = _extract_json_object(raw_text)
    refs = [p for p in (roster or []) if p.get("role") != "my_manuscript"] or list(roster or [])
    allowed_keys = {str(p.get("bibtex_key") or "") for p in refs if p.get("bibtex_key")}
    stripped = set()
    used_keys = []
    used_set = set()

    def _record_keys(text):
        for m in re.finditer(r"\\cite[tp]?\{([^}]*)\}", text):
            for part in (m.group(1) or "").split(","):
                k = part.strip()
                if k in allowed_keys and k not in used_set:
                    used_set.add(k)
                    used_keys.append(k)

    overview = _sanitize_cite_commands(obj.get("overview") or "", allowed_keys, stripped)
    _record_keys(overview)

    themes_out = []
    for t in obj.get("themes") or []:
        if not isinstance(t, dict):
            continue
        heading = str(t.get("heading") or "Theme").strip()
        summary = _sanitize_cite_commands(t.get("summary") or "", allowed_keys, stripped)
        narrative = _sanitize_cite_commands(t.get("narrative") or "", allowed_keys, stripped)
        contrast = _sanitize_cite_commands(t.get("contrast_with_project") or "", allowed_keys, stripped)
        cited_clean = []
        seen_c = set()
        for raw_k in (t.get("cited_keys") or []):
            k = str(raw_k or "").strip()
            if not k:
                continue
            if k in allowed_keys:
                if k not in seen_c:
                    seen_c.add(k)
                    cited_clean.append(k)
                if k not in used_set:
                    used_set.add(k)
                    used_keys.append(k)
            else:
                stripped.add(k)
        for txt in (summary, narrative, contrast):
            for m in re.finditer(r"\\cite[tp]?\{([^}]*)\}", txt):
                for part in (m.group(1) or "").split(","):
                    k = part.strip()
                    if k in allowed_keys:
                        if k not in seen_c:
                            seen_c.add(k)
                            cited_clean.append(k)
                        if k not in used_set:
                            used_set.add(k)
                            used_keys.append(k)
        themes_out.append({
            "heading": heading,
            "summary": summary,
            "narrative": narrative,
            "cited_keys": cited_clean,
            "contrast_with_project": contrast,
        })

    if not themes_out:
        raise ValueError("Model returned no Related Work themes.")

    positioning = _sanitize_cite_commands(obj.get("positioning_paragraph") or "", allowed_keys, stripped)
    _record_keys(positioning)

    return {
        "title": str(obj.get("title") or "Related Work").strip(),
        "overview": overview,
        "themes": themes_out,
        "positioning_paragraph": positioning,
        "used_keys": used_keys,
        "stripped_citations": sorted(stripped),
    }


def related_work_to_markdown(content, roster):
    by_key = _roster_by_bibkey(roster)
    lines = [f"# {content.get('title') or 'Related Work'}", ""]
    if content.get("overview"):
        lines.extend([_cites_to_markdown(content["overview"]), ""])
    for theme in content.get("themes") or []:
        lines.append(f"## {theme.get('heading') or 'Theme'}")
        if theme.get("summary"):
            lines.append(f"*{_cites_to_markdown(theme['summary'])}*")
            lines.append("")
        if theme.get("narrative"):
            lines.append(_cites_to_markdown(theme["narrative"]))
            lines.append("")
        if theme.get("contrast_with_project"):
            lines.append(f"**Contrast with this project:** {_cites_to_markdown(theme['contrast_with_project'])}")
            lines.append("")
    if content.get("positioning_paragraph"):
        lines.extend(["## Positioning", _cites_to_markdown(content["positioning_paragraph"]), ""])
    used = content.get("used_keys") or []
    if used:
        lines.append("## References")
        for k in used:
            p = by_key.get(k) or {}
            title = p.get("title") or k
            yr = p.get("year") or "n.d."
            doi = f" · https://doi.org/{p['doi']}" if p.get("doi") else ""
            lines.append(f"- `[{k}]` {title} ({yr}){doi}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def related_work_to_latex(content, roster):
    lines = [r"\section{Related Work}"]
    if content.get("overview"):
        lines.append(_escape_latex_preserving_cites(content["overview"]))
        lines.append("")
    for theme in content.get("themes") or []:
        heading = _escape_latex_preserving_cites(theme.get("heading") or "Theme")
        lines.append(f"\\subsection{{{heading}}}")
        if theme.get("narrative"):
            lines.append(_escape_latex_preserving_cites(theme["narrative"]))
            lines.append("")
        elif theme.get("summary"):
            lines.append(_escape_latex_preserving_cites(theme["summary"]))
            lines.append("")
        if theme.get("contrast_with_project"):
            lines.append(_escape_latex_preserving_cites(theme["contrast_with_project"]))
            lines.append("")
    if content.get("positioning_paragraph"):
        lines.append(r"\subsection{Positioning}")
        lines.append(_escape_latex_preserving_cites(content["positioning_paragraph"]))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


# ------------------------------------------------------------------
# Tool 2: Claim & Citation Checker
# ------------------------------------------------------------------

def build_citation_check_prompt(project_name, brief, manuscript, manuscript_text, references, language="english", budget=None):
    b = budget or compute_prompt_budget("online")
    ref_keys = [p["bibtex_key"] for p in (references or []) if p.get("bibtex_key")]
    if not ref_keys:
        raise ValueError("Add at least one reference paper to this project before running Citation Check.")
    ref_block = _format_reference_block(references, b["ref_total_chars"])
    return (
        f"You are a careful scientific citation auditor responding in {_lang_name(language)}.\n"
        f"Project: {project_name}\n"
        f"Manuscript Under Check: {manuscript.get('title') or 'Untitled'} ({manuscript.get('year') or 'draft'})\n\n"
        f"PROJECT BRIEF:\n{_format_brief_block(brief)}\n\n"
        f"ALLOWED PROJECT REFERENCE KEYS (do NOT invent external papers or keys):\n{', '.join(ref_keys)}\n\n"
        f"PROJECT REFERENCE EVIDENCE:\n{ref_block}\n\n"
        f"MANUSCRIPT TEXT:\n{manuscript_text}\n\n"
        "Audit the manuscript strictly against the provided project papers. Output ONLY valid JSON:\n"
        '{"summary":"...","unsupported_claims":[{"claim_excerpt":"...","issue":"...","suggested_keys":["realKey"],"recommendation":"..."}],'
        '"missing_project_citations":[{"bibtex_key":"realKey","role":"...","reason":"...","where_to_cite":"..."}],'
        '"potential_discrepancies":[{"manuscript_claim":"...","project_key":"realKey","source_evidence":"...","severity":"high|medium|low","explanation":"..."}]}'
    )


def parse_and_validate_citation_check(raw_text, roster, manuscript_key):
    obj = _extract_json_object(raw_text)
    refs = _roster_refs(roster, manuscript_key)
    ref_keys = {str(p.get("bibtex_key") or "") for p in refs if p.get("bibtex_key")}
    by_key = _roster_by_bibkey(refs)

    unsupported = []
    for row in obj.get("unsupported_claims") or []:
        if not isinstance(row, dict):
            continue
        claim = str(row.get("claim_excerpt") or "").strip()
        if not claim:
            continue
        skeys = [str(k).strip() for k in (row.get("suggested_keys") or []) if str(k).strip() in ref_keys]
        unsupported.append({
            "claim_excerpt": claim,
            "issue": str(row.get("issue") or "").strip(),
            "suggested_keys": list(dict.fromkeys(skeys)),
            "recommendation": str(row.get("recommendation") or "").strip(),
        })

    missing = []
    seen_missing = set()
    for row in obj.get("missing_project_citations") or []:
        if not isinstance(row, dict):
            continue
        k = str(row.get("bibtex_key") or "").strip()
        if k not in ref_keys or k in seen_missing:
            continue
        seen_missing.add(k)
        p = by_key.get(k) or {}
        missing.append({
            "bibtex_key": k,
            "title": p.get("title") or k,
            "role": str(row.get("role") or p.get("role_label") or "").strip(),
            "reason": str(row.get("reason") or "").strip(),
            "where_to_cite": str(row.get("where_to_cite") or "").strip(),
        })

    discrepancies = []
    for row in obj.get("potential_discrepancies") or []:
        if not isinstance(row, dict):
            continue
        k = str(row.get("project_key") or "").strip()
        if k not in ref_keys:
            continue
        sev = str(row.get("severity") or "medium").strip().lower()
        if sev not in ("high", "medium", "low"):
            sev = "medium"
        discrepancies.append({
            "manuscript_claim": str(row.get("manuscript_claim") or "").strip(),
            "project_key": k,
            "source_evidence": str(row.get("source_evidence") or "").strip(),
            "severity": sev,
            "explanation": str(row.get("explanation") or "").strip(),
        })

    return {
        "summary": str(obj.get("summary") or "").strip(),
        "unsupported_claims": unsupported,
        "missing_project_citations": missing,
        "potential_discrepancies": discrepancies,
    }


def citation_check_to_markdown(content, roster, manuscript):
    by_key = _roster_by_bibkey(roster)
    lines = [f"# Claim & Citation Check: {manuscript.get('title') or 'Manuscript'}", ""]
    if content.get("summary"):
        lines.extend([content["summary"], ""])
    lines.append(f"## Unsupported / Under-cited Claims ({len(content.get('unsupported_claims') or [])})")
    for row in content.get("unsupported_claims") or []:
        skeys = ", ".join(f"`[{k}]`" for k in (row.get("suggested_keys") or []))
        lines.append(f"- **Claim:** \"{row.get('claim_excerpt')}\"")
        if row.get("issue"):
            lines.append(f"  - Issue: {row['issue']}")
        if skeys:
            lines.append(f"  - Suggested project refs: {skeys}")
        if row.get("recommendation"):
            lines.append(f"  - Recommendation: {row['recommendation']}")
    if not (content.get("unsupported_claims") or []):
        lines.append("- None flagged.")
    lines.append("")

    lines.append(f"## Missing Relevant Project Citations ({len(content.get('missing_project_citations') or [])})")
    for row in content.get("missing_project_citations") or []:
        k = row.get("bibtex_key") or ""
        t = (by_key.get(k) or {}).get("title") or row.get("title") or k
        lines.append(f"- `[{k}]` **{t}** ({row.get('role') or 'Reference'})")
        if row.get("reason"):
            lines.append(f"  - Why: {row['reason']}")
        if row.get("where_to_cite"):
            lines.append(f"  - Where to cite: {row['where_to_cite']}")
    if not (content.get("missing_project_citations") or []):
        lines.append("- None flagged.")
    lines.append("")

    lines.append(f"## Potential Discrepancies / Conflicts ({len(content.get('potential_discrepancies') or [])})")
    for row in content.get("potential_discrepancies") or []:
        k = row.get("project_key") or ""
        lines.append(f"- **[{str(row.get('severity') or 'medium').upper()}]** vs `[{k}]`: {row.get('manuscript_claim')}")
        if row.get("source_evidence"):
            lines.append(f"  - Reference evidence: {row['source_evidence']}")
        if row.get("explanation"):
            lines.append(f"  - Explanation: {row['explanation']}")
    if not (content.get("potential_discrepancies") or []):
        lines.append("- None flagged.")
    lines.append("")
    return "\n".join(lines).strip() + "\n"


# ------------------------------------------------------------------
# Tool 3: Domain-Aware Mock Peer Review
# ------------------------------------------------------------------

def build_peer_review_prompt(
    project_name,
    brief,
    manuscript,
    manuscript_text,
    references,
    mode="constructive",
    prior_review=None,
    language="english",
    budget=None,
):
    b = budget or compute_prompt_budget("online")
    eff_mode = str(mode or "constructive").strip().lower()
    if eff_mode not in VALID_REVIEW_MODES:
        eff_mode = "constructive"
    mode_desc = (
        "Strict Top-Venue Reviewer (high bar for novelty, ablations, competing baselines, statistical rigor, and reproducibility)"
        if eff_mode == "strict"
        else "Constructive Pre-Submission Reviewer (candid, specific, and actionable feedback to strengthen the draft before submission)"
    )
    ref_keys = [p["bibtex_key"] for p in (references or []) if p.get("bibtex_key")]
    ref_block = _format_reference_block(references, b["ref_total_chars"])

    prior_block = ""
    if isinstance(prior_review, dict) and prior_review:
        p_mw = prior_review.get("major_weaknesses") or {}
        p_items = []
        for cat in ("novelty_positioning", "methodology_rigor", "experiments_baselines", "limitations_reproducibility"):
            for txt in (p_mw.get(cat) or [])[:4]:
                p_items.append(f"- [{cat}] {str(txt)[:260]}")
        for chk in (prior_review.get("revision_checklist") or [])[:6]:
            if isinstance(chk, dict) and chk.get("item"):
                p_items.append(f"- [checklist/{chk.get('priority', 'medium')}] {str(chk['item'])[:220]}")
        if p_items:
            prior_block = (
                "\nPRIOR REVIEW CONCERNS (evaluate which have been addressed and which remain open in the revised draft):\n"
                + "\n".join(p_items)
                + "\n"
            )

    compare_schema = (
        '{"summary":"...","addressed":["..."],"still_open":["..."]}'
        if prior_block
        else "null"
    )
    return (
        f"You are a domain-expert peer reviewer responding in {_lang_name(language)}.\n"
        f"Review Mode: {mode_desc}\n"
        f"Project: {project_name}\n"
        f"Manuscript: {manuscript.get('title') or 'Untitled'}\n\n"
        f"PROJECT BRIEF:\n{_format_brief_block(brief)}\n\n"
        f"PROJECT REFERENCE KEYS (cite only keys from this list if referencing project papers):\n"
        f"{', '.join(ref_keys) if ref_keys else '(none)'}\n\n"
        f"DOMAIN REFERENCE CARDS (baselines, core citations, datasets/tools):\n{ref_block}\n"
        f"{prior_block}\n"
        f"MANUSCRIPT TEXT:\n{manuscript_text}\n\n"
        "Provide a rigorous, evidence-grounded peer review. Do not invent external papers. Output ONLY valid JSON:\n"
        '{"summary":"...","strengths":["..."],'
        '"major_weaknesses":{"novelty_positioning":["..."],"methodology_rigor":["..."],"experiments_baselines":["..."],"limitations_reproducibility":["..."]},'
        '"minor_issues":["..."],'
        '"revision_checklist":[{"priority":"high|medium|low","item":"...","target_section":"..."}],'
        '"readiness_verdict":{"rating":"...","rationale":"..."},'
        f'"prior_review_comparison":{compare_schema}}}'
    )


def parse_and_validate_peer_review(raw_text, roster, mode="constructive", has_prior=False):
    obj = _extract_json_object(raw_text)
    allowed_keys = {str(p.get("bibtex_key") or "") for p in (roster or []) if p.get("bibtex_key")}
    stripped = set()

    def _clean(val):
        return _sanitize_cite_commands(val, allowed_keys, stripped)

    def _clean_list(vals, limit=15):
        return [_clean(x) for x in _as_str_list(vals, limit=limit)]

    mw_raw = obj.get("major_weaknesses") if isinstance(obj.get("major_weaknesses"), dict) else {}
    major_weaknesses = {
        cat: _clean_list(mw_raw.get(cat) or [])
        for cat in ("novelty_positioning", "methodology_rigor", "experiments_baselines", "limitations_reproducibility")
    }

    checklist = []
    for row in obj.get("revision_checklist") or []:
        if not isinstance(row, dict):
            continue
        item = _clean(row.get("item") or "")
        if not item:
            continue
        prio = str(row.get("priority") or "medium").strip().lower()
        if prio not in ("high", "medium", "low"):
            prio = "medium"
        checklist.append({
            "priority": prio,
            "item": item,
            "target_section": str(row.get("target_section") or "").strip(),
        })

    verdict_raw = obj.get("readiness_verdict") if isinstance(obj.get("readiness_verdict"), dict) else {}
    readiness_verdict = {
        "rating": str(verdict_raw.get("rating") or "Needs Revision").strip(),
        "rationale": _clean(verdict_raw.get("rationale") or ""),
    }

    prior_cmp = None
    if has_prior and isinstance(obj.get("prior_review_comparison"), dict):
        pc = obj["prior_review_comparison"]
        prior_cmp = {
            "summary": _clean(pc.get("summary") or ""),
            "addressed": _clean_list(pc.get("addressed") or []),
            "still_open": _clean_list(pc.get("still_open") or []),
        }

    eff_mode = str(mode or "constructive").strip().lower()
    if eff_mode not in VALID_REVIEW_MODES:
        eff_mode = "constructive"

    return {
        "mode": eff_mode,
        "summary": _clean(obj.get("summary") or ""),
        "strengths": _clean_list(obj.get("strengths") or []),
        "major_weaknesses": major_weaknesses,
        "minor_issues": _clean_list(obj.get("minor_issues") or []),
        "revision_checklist": checklist,
        "readiness_verdict": readiness_verdict,
        "prior_review_comparison": prior_cmp,
        "stripped_citations": sorted(stripped),
    }


def peer_review_to_markdown(content, roster, manuscript):
    mode_lbl = "Strict Top-Venue" if content.get("mode") == "strict" else "Constructive Pre-Submission"
    lines = [
        f"# Mock Peer Review ({mode_lbl}): {manuscript.get('title') or 'Manuscript'}",
        "",
    ]
    verdict = content.get("readiness_verdict") or {}
    if verdict.get("rating"):
        lines.append(f"**Readiness Verdict:** {verdict['rating']}")
        if verdict.get("rationale"):
            lines.append(verdict["rationale"])
        lines.append("")
    if content.get("summary"):
        lines.extend(["## Summary", _cites_to_markdown(content["summary"]), ""])
    lines.append("## Strengths")
    for s in content.get("strengths") or []:
        lines.append(f"- {_cites_to_markdown(s)}")
    if not (content.get("strengths") or []):
        lines.append("- None listed.")
    lines.append("")
    lines.append("## Major Weaknesses")
    mw = content.get("major_weaknesses") or {}
    for label, key in (
        ("Novelty & Positioning", "novelty_positioning"),
        ("Methodology & Rigor", "methodology_rigor"),
        ("Experiments, Ablations & Missing Baselines", "experiments_baselines"),
        ("Limitations & Reproducibility", "limitations_reproducibility"),
    ):
        items = mw.get(key) or []
        lines.append(f"### {label}")
        if items:
            for it in items:
                lines.append(f"- {_cites_to_markdown(it)}")
        else:
            lines.append("- No major issues noted.")
        lines.append("")
    lines.append("## Minor Issues & Clarity")
    for m in content.get("minor_issues") or []:
        lines.append(f"- {_cites_to_markdown(m)}")
    if not (content.get("minor_issues") or []):
        lines.append("- None listed.")
    lines.append("")
    lines.append("## Actionable Revision Checklist")
    for chk in content.get("revision_checklist") or []:
        sec = f" ({chk['target_section']})" if chk.get("target_section") else ""
        lines.append(f"- [ ] **[{str(chk.get('priority') or 'medium').upper()}]**{sec} {_cites_to_markdown(chk.get('item') or '')}")
    if not (content.get("revision_checklist") or []):
        lines.append("- None listed.")
    lines.append("")
    pc = content.get("prior_review_comparison")
    if isinstance(pc, dict):
        lines.append("## Comparison Against Prior Review")
        if pc.get("summary"):
            lines.append(_cites_to_markdown(pc["summary"]))
        if pc.get("addressed"):
            lines.append("### Addressed")
            for a in pc["addressed"]:
                lines.append(f"- {_cites_to_markdown(a)}")
        if pc.get("still_open"):
            lines.append("### Still Open")
            for o in pc["still_open"]:
                lines.append(f"- {_cites_to_markdown(o)}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"
