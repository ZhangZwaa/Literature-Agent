"""Research Synthesis Workspace: Tech Evolution Roadmap & Research Gaps service."""

import hashlib
import html
import json
import re
import textwrap
from datetime import datetime, timezone

from .local_store import conn

MIN_PAPERS = 3
MAX_PAPERS = 25


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _year_sort_key(val):
    m = re.search(r"\b(1[89]\d{2}|20\d{2}|21\d{2})\b", str(val or ""))
    return int(m.group(1)) if m else 9999


def _collect_descendant_keys(tree, root_key):
    out = set()

    def walk(nodes, active=False):
        for n in nodes or []:
            k = str(n.get("key") or "")
            here = active or (k == root_key)
            if here and k:
                out.add(k)
            walk(n.get("children") or [], here)

    walk(tree or [])
    return out


def _paper_evidence_level(item):
    card = item.get("card") if isinstance(item.get("card"), dict) else {}
    if any(str(card.get(f) or "").strip() for f in ("quick_meta", "problem", "approach", "results", "limitations", "keywords")):
        return "research_card"
    if str(item.get("abstract") or "").strip():
        return "abstract"
    return "metadata"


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


def collect_roadmap_papers(cache, item_keys=None, collection_key=None, include_subcollections=True):
    """Collect, deduplicate, validate (3-25), and chronologically order papers for a roadmap."""
    items_map = (cache.get("items") or {}) if isinstance(cache, dict) else {}
    aliases = (cache.get("aliases") or {}) if isinstance(cache, dict) else {}
    selected = []
    seen = set()

    raw_keys = [str(k).strip() for k in (item_keys or []) if str(k).strip()]
    if raw_keys:
        for rk in raw_keys:
            ck = str(aliases.get(rk, rk))
            if ck in items_map and ck not in seen:
                seen.add(ck)
                selected.append(items_map[ck])
    elif collection_key:
        col_key = str(collection_key).strip()
        allowed_cols = (
            _collect_descendant_keys(cache.get("tree") or [], col_key)
            if include_subcollections
            else {col_key}
        )
        for ck, row in items_map.items():
            canon = str(aliases.get(ck, ck))
            if canon in seen:
                continue
            item_cols = set(str(x) for x in (row.get("collection_keys") or []))
            if allowed_cols.intersection(item_cols):
                seen.add(canon)
                selected.append(row)

    if len(selected) < MIN_PAPERS or len(selected) > MAX_PAPERS:
        raise ValueError(f"Select between {MIN_PAPERS} and {MAX_PAPERS} papers (got {len(selected)}).")

    selected.sort(key=lambda r: (_year_sort_key(r.get("year") or r.get("published")), str(r.get("title") or "").lower()))

    # Adjust per-paper excerpt caps smoothly for larger sets so prompts fit local num_ctx.
    per_field = 650 if len(selected) <= 10 else (420 if len(selected) <= 18 else 280)
    abs_cap = 1100 if len(selected) <= 10 else (650 if len(selected) <= 18 else 420)

    papers = []
    for idx, row in enumerate(selected, 1):
        card = row.get("card") if isinstance(row.get("card"), dict) else {}
        ev = _paper_evidence_level(row)
        papers.append({
            "index": idx,
            "key": str(row.get("key") or ""),
            "title": str(row.get("title") or "Untitled").strip(),
            "year": str(row.get("year") or "").strip(),
            "doi": str(row.get("doi") or "").strip(),
            "pmid": str(row.get("pmid") or "").strip(),
            "arxiv_id": str(row.get("arxiv_id") or "").strip(),
            "authors": _author_names(row)[:8],
            "has_pdf": bool(row.get("has_pdf")),
            "evidence_level": ev,
            "quick_meta": str(card.get("quick_meta") or "").strip()[:per_field],
            "keywords": str(card.get("keywords") or "").strip()[:300],
            "problem": str(card.get("problem") or "").strip()[:per_field],
            "approach": str(card.get("approach") or "").strip()[:per_field],
            "results": str(card.get("results") or "").strip()[:per_field],
            "limitations": str(card.get("limitations") or "").strip()[:per_field],
            "abstract": str(row.get("abstract") or "").strip()[:abs_cap] if ev != "research_card" else "",
        })
    return papers


def _extract_json_object(raw_text):
    s = str(raw_text or "").strip()
    s = re.sub(r"^\s*```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```\s*$", "", s)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(s[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def build_roadmap_prompt(papers, scope_label="", output_language="english"):
    lang = {
        "english": "English",
        "chinese": "Chinese",
        "bilingual": "concise English followed by concise Chinese",
    }.get(str(output_language or "english").lower(), "English")

    blocks = []
    for p in papers:
        lines = [
            f"[{p['index']}] key={p['key']} | Year: {p['year'] or 'Unknown'} | Title: {p['title']}",
            f"Evidence level: {p['evidence_level']}",
        ]
        if p["evidence_level"] == "research_card":
            for field, lbl in (
                ("quick_meta", "Quick Meta"),
                ("keywords", "Keywords"),
                ("problem", "Problem"),
                ("approach", "Approach"),
                ("results", "Results"),
                ("limitations", "Limitations"),
            ):
                if p.get(field):
                    lines.append(f"{lbl}: {p[field]}")
        elif p["evidence_level"] == "abstract":
            lines.append(f"Abstract: {p['abstract']}")
        else:
            lines.append("Metadata only (no Research Card or abstract available).")
        blocks.append("\n".join(lines))

    scope_line = f"Scope / Topic: {scope_label}\n" if scope_label else ""
    schema = {
        "title": "4-10 word descriptive roadmap title",
        "summary": "2-4 sentence chronological synthesis of paradigm shifts",
        "tracks": [
            {"id": "track_1", "name": "Track Name", "description": "1 short sentence"}
        ],
        "nodes": [
            {
                "paper_index": 1,
                "key": "ITEM_KEY",
                "year": "2020",
                "short_label": "3-6 word short node label",
                "track_id": "track_1",
                "stage": "Foundation|Scaling|Refinement|Application|Evaluation",
                "bottleneck_addressed": "prior limitation tackled",
                "methodological_leap": "core technical advance",
                "key_result": "headline empirical finding",
                "remaining_limitation": "unresolved weakness",
            }
        ],
        "links": [
            {
                "from_key": "KEY_A",
                "to_key": "KEY_B",
                "relation": "addresses_limitation|extends|contrasts|combines|evaluates",
                "bottleneck_addressed": "what limitation of A prompted B",
                "leap": "how B moved beyond A",
            }
        ],
        "research_gaps": [
            {
                "title": "Recurring gap title",
                "description": "Concise synthesis grounded in supplied papers",
                "severity": "high|medium",
                "paper_indices": [1, 2],
                "suggested_direction": "Concrete open research direction",
            }
        ],
    }
    return (
        "You are a rigorous scientific synthesis architect building a Tech Evolution Roadmap and Research Gaps map.\n"
        f"{scope_line}"
        f"Output language: {lang}. Keep JSON keys strictly in English.\n"
        "RULES:\n"
        "1. Use ONLY evidence explicitly present in the supplied papers (respect each paper's Evidence level; never invent full-text claims for Abstract or Metadata-only papers).\n"
        "2. Group papers into 1-4 coherent technical evolution tracks (e.g., Architecture, Training, Evaluation, Domain Application).\n"
        "3. Include EVERY supplied paper exactly once in `nodes`, preserving its exact `key` and `paper_index`.\n"
        "4. Build directed `links` connecting earlier/prior papers to later papers that build on or solve their bottlenecks.\n"
        "5. Cluster 3-5 recurring unsolved `research_gaps` grounded in the supplied limitations with valid `paper_indices`.\n"
        "6. Return valid JSON ONLY matching SCHEMA (no Markdown fences, no commentary).\n\n"
        f"SCHEMA={json.dumps(schema, ensure_ascii=False)}\n\n"
        "PAPERS:\n" + "\n\n".join(blocks)
    )


def _clean_text(val, max_len=420):
    s = re.sub(r"\s+", " ", str(val or "")).strip()
    return s[:max_len]


def _build_fallback_roadmap(papers, fallback_title="Research Roadmap"):
    nodes = []
    links = []
    for i, p in enumerate(papers):
        short = " ".join(p["title"].split()[:6])
        if len(p["title"].split()) > 6:
            short += "..."
        nodes.append({
            "paper_index": p["index"],
            "key": p["key"],
            "title": p["title"],
            "year": p["year"],
            "short_label": short,
            "track_id": "track_main",
            "stage": "Chronological",
            "evidence_level": p["evidence_level"],
            "bottleneck_addressed": p["problem"][:200] or "See source paper",
            "methodological_leap": p["approach"][:200] or "Structured synthesis unavailable",
            "key_result": p["results"][:200] or "See source paper",
            "remaining_limitation": p["limitations"][:200] or "Not stated",
        })
        if i > 0:
            links.append({
                "from_key": papers[i - 1]["key"],
                "to_key": p["key"],
                "relation": "chronological",
                "bottleneck_addressed": "",
                "leap": "Subsequent publication in selected set",
            })
    return {
        "title": _clean_text(fallback_title, 100) or "Research Roadmap",
        "summary": "Chronological fallback roadmap generated from available paper metadata and Research Cards.",
        "tracks": [{"id": "track_main", "name": "Chronological Progression", "description": "Papers ordered by publication year."}],
        "nodes": nodes,
        "links": links,
        "research_gaps": [],
        "fallback": True,
    }


def parse_and_validate_roadmap(raw_text, papers, fallback_title="Research Roadmap"):
    """Validate LLM roadmap JSON and guarantee every paper is represented cleanly."""
    obj = _extract_json_object(raw_text)
    if not obj:
        return _build_fallback_roadmap(papers, fallback_title=fallback_title)

    by_key = {p["key"]: p for p in papers}
    by_idx = {p["index"]: p for p in papers}

    tracks = []
    seen_tracks = set()
    for t in obj.get("tracks") or []:
        if not isinstance(t, dict):
            continue
        tid = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(t.get("id") or f"track_{len(tracks)+1}")).strip("_") or f"track_{len(tracks)+1}"
        if tid in seen_tracks:
            continue
        seen_tracks.add(tid)
        tracks.append({
            "id": tid,
            "name": _clean_text(t.get("name") or tid, 70),
            "description": _clean_text(t.get("description") or "", 200),
        })
    if not tracks:
        tracks = [{"id": "track_main", "name": "Main Evolution Track", "description": "Primary research progression."}]
    valid_track_ids = {t["id"] for t in tracks}
    default_track = tracks[0]["id"]

    nodes_by_key = {}
    for n in obj.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        key = str(n.get("key") or "").strip()
        p = by_key.get(key)
        if p is None:
            try:
                p = by_idx.get(int(n.get("paper_index")))
            except Exception:
                p = None
        if p is None or p["key"] in nodes_by_key:
            continue
        tid = str(n.get("track_id") or "").strip()
        if tid not in valid_track_ids:
            tid = default_track
        short = _clean_text(n.get("short_label") or "", 64)
        if not short:
            words = p["title"].split()
            short = " ".join(words[:6]) + ("..." if len(words) > 6 else "")
        nodes_by_key[p["key"]] = {
            "paper_index": p["index"],
            "key": p["key"],
            "title": p["title"],
            "year": _clean_text(p["year"] or n.get("year") or "", 12),
            "short_label": short,
            "track_id": tid,
            "stage": _clean_text(n.get("stage") or "", 40),
            "evidence_level": p["evidence_level"],
            "bottleneck_addressed": _clean_text(n.get("bottleneck_addressed") or "", 320),
            "methodological_leap": _clean_text(n.get("methodological_leap") or "", 320),
            "key_result": _clean_text(n.get("key_result") or "", 320),
            "remaining_limitation": _clean_text(n.get("remaining_limitation") or "", 320),
        }

    # Guarantee every selected paper appears exactly once.
    nodes = []
    for p in papers:
        if p["key"] in nodes_by_key:
            nodes.append(nodes_by_key[p["key"]])
        else:
            words = p["title"].split()
            short = " ".join(words[:6]) + ("..." if len(words) > 6 else "")
            nodes.append({
                "paper_index": p["index"],
                "key": p["key"],
                "title": p["title"],
                "year": p["year"],
                "short_label": short,
                "track_id": default_track,
                "stage": "",
                "evidence_level": p["evidence_level"],
                "bottleneck_addressed": p["problem"][:220],
                "methodological_leap": p["approach"][:220],
                "key_result": p["results"][:220],
                "remaining_limitation": p["limitations"][:220],
            })

    links = []
    seen_edges = set()
    for ln in obj.get("links") or []:
        if not isinstance(ln, dict):
            continue
        fk = str(ln.get("from_key") or "").strip()
        tk = str(ln.get("to_key") or "").strip()
        if fk not in by_key or tk not in by_key or fk == tk:
            continue
        if (fk, tk) in seen_edges:
            continue
        seen_edges.add((fk, tk))
        links.append({
            "from_key": fk,
            "to_key": tk,
            "relation": _clean_text(ln.get("relation") or "extends", 40),
            "bottleneck_addressed": _clean_text(ln.get("bottleneck_addressed") or "", 260),
            "leap": _clean_text(ln.get("leap") or "", 260),
        })

    gaps = []
    for g in (obj.get("research_gaps") or [])[:6]:
        if not isinstance(g, dict):
            continue
        g_title = _clean_text(g.get("title") or "", 100)
        g_desc = _clean_text(g.get("description") or "", 500)
        if not g_title and not g_desc:
            continue
        p_indices = []
        p_keys = []
        for raw_i in g.get("paper_indices") or []:
            try:
                pi = int(raw_i)
            except Exception:
                continue
            if pi in by_idx and pi not in p_indices:
                p_indices.append(pi)
                p_keys.append(by_idx[pi]["key"])
        sev = str(g.get("severity") or "medium").strip().lower()
        if sev not in ("high", "medium", "low"):
            sev = "medium"
        gaps.append({
            "title": g_title or "Open Research Gap",
            "description": g_desc,
            "severity": sev,
            "paper_indices": p_indices,
            "paper_keys": p_keys,
            "suggested_direction": _clean_text(g.get("suggested_direction") or "", 300),
        })

    # Keep only tracks that have nodes (falling back cleanly to first track if empty).
    used_tids = {n["track_id"] for n in nodes}
    tracks = [t for t in tracks if t["id"] in used_tids] or [tracks[0]]

    return {
        "title": _clean_text(obj.get("title") or fallback_title, 110) or fallback_title,
        "summary": _clean_text(obj.get("summary") or "", 800),
        "tracks": tracks,
        "nodes": nodes,
        "links": links,
        "research_gaps": gaps,
        "fallback": False,
    }


def compute_roadmap_id(paper_keys, scope_key=""):
    sig = "|".join(sorted(set(str(k) for k in paper_keys))) + "::" + str(scope_key or "")
    return "rm_" + hashlib.sha256(sig.encode("utf-8")).hexdigest()[:12]


def save_roadmap_version(roadmap_id, scope_key, title, paper_keys, version_entry, db_path=None):
    now = _now_iso()
    keys_sorted = sorted(set(str(k) for k in paper_keys if str(k)))
    with conn(db_path) as c:
        row = c.execute("SELECT versions_json, created_at FROM roadmaps WHERE roadmap_id=?", (roadmap_id,)).fetchone()
        if row:
            try:
                versions = json.loads(row["versions_json"] or "[]")
            except Exception:
                versions = []
            created_at = row["created_at"] or now
        else:
            versions = []
            created_at = now
        entry = dict(version_entry or {})
        entry.setdefault("created_at", now)
        versions.append(entry)
        c.execute(
            """INSERT INTO roadmaps(roadmap_id, scope_key, title, paper_keys_json, versions_json, milestones_json, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(roadmap_id) DO UPDATE SET
                   scope_key=excluded.scope_key,
                   title=excluded.title,
                   paper_keys_json=excluded.paper_keys_json,
                   versions_json=excluded.versions_json,
                   updated_at=excluded.updated_at""",
            (
                roadmap_id,
                str(scope_key or ""),
                _clean_text(title, 120) or "Research Roadmap",
                json.dumps(keys_sorted, ensure_ascii=False),
                json.dumps(versions, ensure_ascii=False),
                json.dumps([], ensure_ascii=False),
                created_at,
                now,
            ),
        )
    return len(versions)


def list_roadmaps(db_path=None):
    with conn(db_path) as c:
        rows = c.execute(
            "SELECT roadmap_id, scope_key, title, paper_keys_json, versions_json, milestones_json, created_at, updated_at "
            "FROM roadmaps ORDER BY updated_at DESC"
        ).fetchall()
    out = []
    for r in rows:
        try:
            pkeys = json.loads(r["paper_keys_json"] or "[]")
        except Exception:
            pkeys = []
        try:
            vers = json.loads(r["versions_json"] or "[]")
        except Exception:
            vers = []
        try:
            miles = json.loads(r["milestones_json"] or "[]")
        except Exception:
            miles = []
        out.append({
            "id": r["roadmap_id"],
            "scope_key": r["scope_key"] or "",
            "title": r["title"] or "Research Roadmap",
            "paper_count": len(pkeys),
            "version_count": len(vers),
            "milestone_count": len(miles),
            "created_at": r["created_at"] or "",
            "updated_at": r["updated_at"] or "",
        })
    return out


def get_roadmap(roadmap_id, db_path=None):
    with conn(db_path) as c:
        row = c.execute("SELECT * FROM roadmaps WHERE roadmap_id=?", (str(roadmap_id or ""),)).fetchone()
    if not row:
        return None
    try:
        paper_keys = json.loads(row["paper_keys_json"] or "[]")
    except Exception:
        paper_keys = []
    try:
        versions = json.loads(row["versions_json"] or "[]")
    except Exception:
        versions = []
    try:
        milestones = json.loads(row["milestones_json"] or "[]")
    except Exception:
        milestones = []
    return {
        "id": row["roadmap_id"],
        "scope_key": row["scope_key"] or "",
        "title": row["title"] or "Research Roadmap",
        "paper_keys": paper_keys,
        "versions": versions,
        "milestones": milestones,
        "created_at": row["created_at"] or "",
        "updated_at": row["updated_at"] or "",
    }


def update_roadmap_milestones(roadmap_id, milestones, db_path=None):
    now = _now_iso()
    with conn(db_path) as c:
        cur = c.execute("SELECT roadmap_id FROM roadmaps WHERE roadmap_id=?", (str(roadmap_id or ""),)).fetchone()
        if not cur:
            return False
        c.execute(
            "UPDATE roadmaps SET milestones_json=?, updated_at=? WHERE roadmap_id=?",
            (json.dumps(list(milestones or []), ensure_ascii=False), now, str(roadmap_id)),
        )
    return True


def delete_roadmap(roadmap_id, db_path=None):
    with conn(db_path) as c:
        cur = c.execute("DELETE FROM roadmaps WHERE roadmap_id=?", (str(roadmap_id or ""),))
        return cur.rowcount > 0


def scan_roadmap_milestones(roadmap_record, cache, min_overlap=2, limit=12, http_get=None, db_path=None):
    """Deterministic 0-LLM OpenAlex co-citation scan for missing foundational papers."""
    from sources.openalex import find_missing_milestones

    items_map = (cache.get("items") or {}) if isinstance(cache, dict) else {}
    pkeys = list(roadmap_record.get("paper_keys") or [])
    seeds = []
    for k in pkeys:
        row = items_map.get(k)
        if row:
            seeds.append({
                "title": row.get("title", ""),
                "doi": row.get("doi", ""),
                "pmid": row.get("pmid", ""),
                "arxiv_id": row.get("arxiv_id", ""),
            })
    if not seeds:
        return []
    lib_dois = {str(r.get("doi") or "").strip().lower() for r in items_map.values() if r.get("doi")}
    lib_titles = {str(r.get("title") or "").strip() for r in items_map.values() if r.get("title")}
    found = find_missing_milestones(
        seeds,
        library_dois=lib_dois,
        library_titles=lib_titles,
        min_overlap=min_overlap,
        limit=limit,
        http_get=http_get,
    )
    if roadmap_record.get("id"):
        update_roadmap_milestones(roadmap_record["id"], found, db_path=db_path)
    return found


def _xml_esc(text):
    return html.escape(str(text or ""), quote=True)


def _wrap_label_lines(text, width=25, max_lines=2):
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ["Untitled"]
    wrapped = textwrap.wrap(clean, width=width, break_long_words=True, break_on_hyphens=True)
    if len(wrapped) <= max_lines:
        return wrapped
    kept = wrapped[:max_lines]
    last = kept[-1].rstrip(" .,-;:")
    if len(last) >= width - 1:
        last = last[: max(1, width - 3)].rstrip()
    kept[-1] = last + "..."
    return kept


def roadmap_to_svg(result, sources=None):
    """Render a self-contained, XML-safe interactive SVG evolution graph (zero external CDNs)."""
    tracks = list((result or {}).get("tracks") or [{"id": "track_main", "name": "Evolution Track"}])
    nodes = list((result or {}).get("nodes") or [])
    links = list((result or {}).get("links") or [])
    title = str((result or {}).get("title") or "Research Roadmap")

    by_track = {t["id"]: [] for t in tracks}
    for n in nodes:
        tid = n.get("track_id") if n.get("track_id") in by_track else tracks[0]["id"]
        by_track[tid].append(n)
    for tid in by_track:
        by_track[tid].sort(key=lambda x: (_year_sort_key(x.get("year")), int(x.get("paper_index") or 0)))

    left_pad = 190
    top_pad = 78
    card_w = 210
    card_h = 86
    col_gap = 56
    row_gap = 46

    max_cols = max((len(v) for v in by_track.values()), default=1)
    width = max(780, left_pad + max_cols * (card_w + col_gap) + 40)
    height = top_pad + len(tracks) * (card_h + row_gap) + 32

    ev_colors = {
        "research_card": ("#137333", "Research Card"),
        "abstract": ("#1769e0", "Abstract"),
        "metadata": ("#69727b", "Metadata only"),
    }

    positions = {}
    svg_parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{_xml_esc(title)}">',
        '<defs>',
        '<marker id="rm-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b"/>',
        '</marker>',
        '</defs>',
        '<rect x="0" y="0" width="100%" height="100%" rx="12" fill="#fafbfc" stroke="#e2e8f0"/>',
        f'<text x="20" y="30" font-family="Segoe UI, Arial, sans-serif" font-size="16" font-weight="700" fill="#1e293b">{_xml_esc(title[:90])}</text>',
    ]

    # Compact evidence legend.
    lx = 20
    for ev_key, (col, lbl) in ev_colors.items():
        svg_parts.append(f'<circle cx="{lx + 5}" cy="50" r="5" fill="{col}"/>')
        svg_parts.append(f'<text x="{lx + 15}" y="54" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">{_xml_esc(lbl)}</text>')
        lx += 118 if ev_key == "research_card" else 96

    # Track lanes and node positions.
    for r_idx, t in enumerate(tracks):
        ty = top_pad + r_idx * (card_h + row_gap)
        lane_bg = "#f1f5f9" if r_idx % 2 == 0 else "#f8fafc"
        lane_tip = f'<title>{_xml_esc(t.get("name","") + ": " + t.get("description",""))}</title>' if t.get("description") else ""
        t_lines = _wrap_label_lines(t.get("name") or t["id"], width=18, max_lines=2)
        t_texts = "".join(
            f'<text x="26" y="{ty + 30 + li * 16}" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#334155">{_xml_esc(tl)}</text>'
            for li, tl in enumerate(t_lines)
        )
        svg_parts.append(
            f'<g>{lane_tip}<rect x="14" y="{ty - 12}" width="{width - 28}" height="{card_h + 24}" rx="8" fill="{lane_bg}" stroke="#e2e8f0"/>{t_texts}</g>'
        )
        for c_idx, n in enumerate(by_track[t["id"]]):
            nx = left_pad + c_idx * (card_w + col_gap)
            ny = ty
            positions[n["key"]] = (nx, ny)

    # Directed evolution edges drawn behind node cards.
    for ln in links:
        fk = ln.get("from_key")
        tk = ln.get("to_key")
        if fk not in positions or tk not in positions:
            continue
        x1, y1 = positions[fk]
        x2, y2 = positions[tk]
        if x1 == x2:
            sx, sy = x1 + card_w / 2, y1 + card_h
            ex, ey = x2 + card_w / 2, y2
            cx1, cy1, cx2, cy2 = sx + 28, sy + 20, ex + 28, ey - 20
        elif x1 < x2:
            sx, sy = x1 + card_w, y1 + card_h / 2
            ex, ey = x2, y2 + card_h / 2
            dx = max(24, (ex - sx) * 0.45)
            cx1, cy1, cx2, cy2 = sx + dx, sy, ex - dx, ey
        else:
            sx, sy = x1, y1 + card_h / 2
            ex, ey = x2 + card_w, y2 + card_h / 2
            cx1, cy1, cx2, cy2 = sx - 32, sy - 26, ex + 32, ey - 26
        edge_tip = f"{ln.get('relation','extends')}: {ln.get('bottleneck_addressed','')} -> {ln.get('leap','')}".strip(" :")
        svg_parts.append(
            f'<path d="M {sx:.1f} {sy:.1f} C {cx1:.1f} {cy1:.1f}, {cx2:.1f} {cy2:.1f}, {ex:.1f} {ey:.1f}" '
            f'fill="none" stroke="#64748b" stroke-width="1.6" marker-end="url(#rm-arrow)">'
            f'<title>{_xml_esc(edge_tip)}</title></path>'
        )

    # Paper nodes with safe data-paper-key attribute and full XML-escaped <title> tooltip.
    for n in nodes:
        key = str(n.get("key") or "")
        if key not in positions:
            continue
        nx, ny = positions[key]
        ev = str(n.get("evidence_level") or "metadata")
        dot_color, ev_label = ev_colors.get(ev, ev_colors["metadata"])
        label_lines = _wrap_label_lines(n.get("short_label") or n.get("title") or "Paper", width=24, max_lines=2)
        year_txt = str(n.get("year") or "—")
        idx_txt = f"[{n.get('paper_index','')}]"
        stage_txt = str(n.get("stage") or "")[:18]
        tooltip_parts = [
            f"[{n.get('paper_index','')}] {n.get('title','Untitled')} ({year_txt})",
            f"Evidence: {ev_label}",
        ]
        if n.get("bottleneck_addressed"):
            tooltip_parts.append("Bottleneck: " + n["bottleneck_addressed"])
        if n.get("methodological_leap"):
            tooltip_parts.append("Leap: " + n["methodological_leap"])
        if n.get("key_result"):
            tooltip_parts.append("Result: " + n["key_result"])
        if n.get("remaining_limitation"):
            tooltip_parts.append("Limitation: " + n["remaining_limitation"])
        tip_text = "\n".join(tooltip_parts)

        svg_parts.append(
            f'<g class="rmNode" data-paper-key="{_xml_esc(key)}" tabindex="0" role="button" style="cursor:pointer">'
            f'<title>{_xml_esc(tip_text)}</title>'
            f'<rect x="{nx}" y="{ny}" width="{card_w}" height="{card_h}" rx="10" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.3"/>'
            f'<circle cx="{nx + 14}" cy="{ny + 15}" r="4.5" fill="{dot_color}"/>'
            f'<text x="{nx + 24}" y="{ny + 19}" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="700" fill="#334155">{_xml_esc(idx_txt + " " + year_txt)}</text>'
            + (
                f'<text x="{nx + card_w - 10}" y="{ny + 19}" text-anchor="end" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#64748b">{_xml_esc(stage_txt)}</text>'
                if stage_txt
                else ""
            )
            + "".join(
                f'<text x="{nx + 12}" y="{ny + 42 + li * 17}" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="600" fill="#0f172a">{_xml_esc(ll)}</text>'
                for li, ll in enumerate(label_lines)
            )
            + '</g>'
        )

    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


def roadmap_to_markdown(result, sources=None, milestones=None):
    """Export a validated roadmap as clean Markdown for meetings or related-work drafts."""
    r = result or {}
    lines = [f"# {r.get('title') or 'Research Roadmap'}", ""]
    if r.get("summary"):
        lines.extend([r["summary"], ""])

    track_map = {t["id"]: t for t in (r.get("tracks") or [])}
    by_track = {}
    for n in r.get("nodes") or []:
        tid = n.get("track_id") or "track_main"
        by_track.setdefault(tid, []).append(n)

    lines.extend(["## Evolution Tracks & Stages", ""])
    for tid, tnodes in by_track.items():
        tinfo = track_map.get(tid, {"name": tid, "description": ""})
        lines.append(f"### {tinfo.get('name') or tid}")
        if tinfo.get("description"):
            lines.append(tinfo["description"])
        lines.append("")
        for n in sorted(tnodes, key=lambda x: (_year_sort_key(x.get("year")), int(x.get("paper_index") or 0))):
            lines.append(f"- **[{n.get('paper_index','')}] {n.get('title','Untitled')} ({n.get('year','')})** — *{n.get('evidence_level','metadata')}*")
            if n.get("bottleneck_addressed"):
                lines.append(f"  - Bottleneck addressed: {n['bottleneck_addressed']}")
            if n.get("methodological_leap"):
                lines.append(f"  - Methodological leap: {n['methodological_leap']}")
            if n.get("key_result"):
                lines.append(f"  - Key result: {n['key_result']}")
            if n.get("remaining_limitation"):
                lines.append(f"  - Remaining limitation: {n['remaining_limitation']}")
        lines.append("")

    links = r.get("links") or []
    if links:
        node_by_key = {n["key"]: n for n in (r.get("nodes") or [])}
        lines.extend(["## Directed Evolution Links", ""])
        for ln in links:
            fn = node_by_key.get(ln.get("from_key"), {})
            tn = node_by_key.get(ln.get("to_key"), {})
            lines.append(
                f"- **[{fn.get('paper_index','?')}] {fn.get('short_label', ln.get('from_key'))}** "
                f"→ **[{tn.get('paper_index','?')}] {tn.get('short_label', ln.get('to_key'))}** "
                f"({ln.get('relation','extends')}): {ln.get('leap') or ln.get('bottleneck_addressed') or ''}"
            )
        lines.append("")

    gaps = r.get("research_gaps") or []
    if gaps:
        lines.extend(["## Clustered Research Gaps", ""])
        for i, g in enumerate(gaps, 1):
            cites = ", ".join(f"[{pi}]" for pi in (g.get("paper_indices") or []))
            lines.append(f"{i}. **{g.get('title','Gap')}** ({g.get('severity','medium')}){(' · ' + cites) if cites else ''}")
            if g.get("description"):
                lines.append(f"   - {g['description']}")
            if g.get("suggested_direction"):
                lines.append(f"   - Direction: {g['suggested_direction']}")
        lines.append("")

    if milestones:
        lines.extend(["## Missing Milestones (Co-Citation Scan)", ""])
        for m in milestones:
            lines.append(
                f"- **{m.get('title','Untitled')}** ({m.get('year','')}) — "
                f"cited by {m.get('overlap_count',0)} seed paper(s), {m.get('cited_by_count',0)} total citations"
            )
        lines.append("")

    if sources:
        lines.extend(["## Sources", ""])
        for s in sources:
            lines.append(f"- [{s.get('index','')}] {s.get('title','Untitled')} ({s.get('year','')}) — {s.get('evidence_level','metadata')}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
