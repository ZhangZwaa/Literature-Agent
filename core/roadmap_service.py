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


PAPER_ROLES = (
    ("foundational", "Foundational", "#7c3aed"),
    ("method", "Method", "#1d4ed8"),
    ("benchmark", "Benchmark", "#d97706"),
    ("application", "Application", "#059669"),
    ("survey", "Survey", "#0891b2"),
)
_ROLE_COLOR_MAP = {k: (lbl, col) for k, lbl, col in PAPER_ROLES}


def _infer_paper_role(raw_role, paper=None, node=None):
    """Normalize or deterministically infer a paper's scientific role."""
    s = re.sub(r"[^a-z]+", " ", str(raw_role or "").lower()).strip()
    if s:
        if any(w in s for w in ("foundat", "seminal", "milestone", "pioneer", "classic")):
            return "foundational"
        if any(w in s for w in ("survey", "review", "overview", "taxonomy", "meta analysis")):
            return "survey"
        if any(w in s for w in ("bench", "dataset", "eval", "corpus", "metric", "challenge")):
            return "benchmark"
        if any(w in s for w in ("app", "domain", "clinical", "medical", "deploy", "system", "biomed")):
            return "application"
        if any(w in s for w in ("method", "model", "arch", "algo", "train", "optim", "framework")):
            return "method"

    blob = " ".join(
        str(x or "")
        for x in (
            (node or {}).get("title"),
            (paper or {}).get("title"),
            (paper or {}).get("quick_meta"),
            (node or {}).get("stage"),
        )
    ).lower()
    if re.search(r"\b(survey|review|tutorial|overview|meta-analysis|systematic review)\b", blob):
        return "survey"
    if re.search(r"\b(benchmark|dataset|corpus|leaderboard|evaluation suite|shared task)\b", blob):
        return "benchmark"
    if re.search(r"\b(clinical|diagnosis|patient|biomedical|imaging|segmentation|radiology|drug|protein|genomic|application|real-world)\b", blob):
        return "application"
    if re.search(r"\b(foundation|foundational|seminal|residual learning|attention is all you need|transformer|imagenet|alexnet|bert|gpt)\b", blob):
        return "foundational"
    return "method"


def _build_default_reading_path(nodes, links=None):
    """Build a deterministic 3-tier Guided Reading Path using roles and link topology."""
    if not nodes:
        return []
    in_deg = {n["key"]: 0 for n in nodes if n.get("key")}
    out_deg = {n["key"]: 0 for n in nodes if n.get("key")}
    for ln in links or []:
        fk = str(ln.get("from_key") or "")
        tk = str(ln.get("to_key") or "")
        if fk in out_deg and tk in in_deg and fk != tk:
            out_deg[fk] += 1
            in_deg[tk] += 1

    def _sort_key(n):
        k = n.get("key") or ""
        return (-(out_deg.get(k, 0)), _year_sort_key(n.get("year")), int(n.get("paper_index") or 0))

    tier1, tier2, tier3 = [], [], []
    for n in sorted(nodes, key=_sort_key):
        role = _infer_paper_role(n.get("role"), node=n)
        focus = _clean_text(
            n.get("methodological_leap") or n.get("key_result") or n.get("bottleneck_addressed") or "Core contribution and problem framing.",
            180,
        )
        item = {
            "paper_index": int(n.get("paper_index") or 0),
            "key": str(n.get("key") or ""),
            "title": str(n.get("title") or n.get("short_label") or "Paper"),
            "short_label": str(n.get("short_label") or n.get("title") or "Paper"),
            "year": str(n.get("year") or ""),
            "role": role,
            "focus": focus,
        }
        if role in ("foundational", "survey", "benchmark"):
            tier1.append(item)
        elif role == "application":
            tier3.append(item)
        else:
            tier2.append(item)

    # Ensure balanced progression when roles collapse into a single bucket.
    if not tier1 and tier2:
        tier1.append(tier2.pop(0))
    if not tier3 and len(tier2) >= 2:
        tier2.sort(key=lambda x: (_year_sort_key(x.get("year")), x.get("paper_index") or 0))
        tier3.append(tier2.pop(-1))

    tiers = []
    for tid, label, items in (
        ("tier_1", "Tier 1: Foundations", tier1),
        ("tier_2", "Tier 2: Core Methods", tier2),
        ("tier_3", "Tier 3: Applications & Frontier", tier3),
    ):
        if items:
            items.sort(key=lambda x: (_year_sort_key(x.get("year")), x.get("paper_index") or 0))
            tiers.append({"id": tid, "label": label, "items": items})
    return tiers


def _validate_or_build_reading_path(raw_rp, nodes, links=None, papers=None):
    by_key = {str(n.get("key") or ""): n for n in (nodes or []) if n.get("key")}
    by_idx = {int(n.get("paper_index") or 0): n for n in (nodes or []) if n.get("paper_index")}
    if not isinstance(raw_rp, list) or not raw_rp:
        return _build_default_reading_path(nodes, links)

    default_labels = (
        ("tier_1", "Tier 1: Foundations"),
        ("tier_2", "Tier 2: Core Methods"),
        ("tier_3", "Tier 3: Applications & Frontier"),
    )
    tiers = []
    used_keys = set()
    for t_i, raw_t in enumerate(raw_rp[:3]):
        if not isinstance(raw_t, dict):
            continue
        def_id, def_lbl = default_labels[min(t_i, 2)]
        label = _clean_text(raw_t.get("label") or raw_t.get("tier") or def_lbl, 60) or def_lbl
        items = []
        for raw_item in raw_t.get("items") or raw_t.get("papers") or []:
            if not isinstance(raw_item, dict):
                continue
            key = str(raw_item.get("key") or "").strip()
            node = by_key.get(key)
            if node is None:
                try:
                    node = by_idx.get(int(raw_item.get("paper_index")))
                except Exception:
                    node = None
            if node is None or node["key"] in used_keys:
                continue
            used_keys.add(node["key"])
            focus = _clean_text(
                raw_item.get("focus") or raw_item.get("reason") or node.get("methodological_leap") or node.get("key_result") or "",
                180,
            ) or "Review core methodology and empirical takeaway."
            items.append({
                "paper_index": int(node.get("paper_index") or 0),
                "key": str(node.get("key") or ""),
                "title": str(node.get("title") or node.get("short_label") or "Paper"),
                "short_label": str(node.get("short_label") or node.get("title") or "Paper"),
                "year": str(node.get("year") or ""),
                "role": _infer_paper_role(node.get("role"), node=node),
                "focus": focus,
            })
        if items:
            tiers.append({"id": def_id, "label": label, "items": items})

    if not tiers:
        return _build_default_reading_path(nodes, links)

    # Append any omitted papers to Tier 2 (or last tier) so no roadmap paper is dropped.
    remaining = [n for n in (nodes or []) if n.get("key") not in used_keys]
    if remaining:
        target = tiers[1] if len(tiers) >= 2 else tiers[-1]
        for n in remaining:
            target["items"].append({
                "paper_index": int(n.get("paper_index") or 0),
                "key": str(n.get("key") or ""),
                "title": str(n.get("title") or n.get("short_label") or "Paper"),
                "short_label": str(n.get("short_label") or n.get("title") or "Paper"),
                "year": str(n.get("year") or ""),
                "role": _infer_paper_role(n.get("role"), node=n),
                "focus": _clean_text(n.get("methodological_leap") or n.get("key_result") or "Compare against tier peers.", 180),
            })
    return tiers


def ensure_roadmap_compat(result, sources=None):
    """Non-destructively enrich saved/legacy roadmaps with roles, cohesion/outliers, and Guided Reading Path."""
    res = dict(result or {})
    src_by_key = {str(s.get("key") or ""): s for s in (sources or []) if isinstance(s, dict)}
    outliers = []
    outlier_keys = set()
    for raw_o in res.get("outliers") or []:
        if not isinstance(raw_o, dict):
            continue
        ok = str(raw_o.get("key") or "").strip()
        if not ok or ok in outlier_keys:
            continue
        src = src_by_key.get(ok, {})
        outlier_keys.add(ok)
        outliers.append({
            "paper_index": int(raw_o.get("paper_index") or src.get("index") or 0),
            "key": ok,
            "title": _clean_text(raw_o.get("title") or src.get("title") or ok, 220),
            "year": _clean_text(raw_o.get("year") or src.get("year") or "", 12),
            "reason": _clean_text(raw_o.get("reason") or "Weak thematic overlap with the remaining papers.", 260),
        })
    cohesion = str(res.get("cohesion") or "high").strip().lower()
    if cohesion not in ("high", "mixed", "low"):
        cohesion = "mixed" if outliers else "high"
    res["cohesion"] = cohesion
    res["cohesion_note"] = _clean_text(res.get("cohesion_note") or "", 320)
    res["outliers"] = outliers

    nodes = []
    for raw_n in res.get("nodes") or []:
        if not isinstance(raw_n, dict):
            continue
        nk = str(raw_n.get("key") or "").strip()
        if nk in outlier_keys:
            continue
        n = dict(raw_n)
        src = src_by_key.get(nk, {})
        n["role"] = _infer_paper_role(n.get("role"), paper=src, node=n)
        if not n.get("title") and src.get("title"):
            n["title"] = src["title"]
        nodes.append(n)
    active_keys = {str(n.get("key") or "") for n in nodes}
    links = [
        ln for ln in (res.get("links") or [])
        if isinstance(ln, dict)
        and str(ln.get("from_key") or "") in active_keys
        and str(ln.get("to_key") or "") in active_keys
    ]
    res["nodes"] = nodes
    res["links"] = links
    res["reading_path"] = _validate_or_build_reading_path(res.get("reading_path"), nodes, links, sources)
    return res


def _shorten_track_name(name, fallback="Evolution"):
    s = _clean_text(name or fallback, 60)
    if len(s) <= 20:
        return s
    words = s.split()
    out = ""
    for w in words:
        cand = (out + " " + w).strip()
        if len(cand) <= 20:
            out = cand
        else:
            break
    return out or s[:20].rstrip(" -/,&")


def build_roadmap_prompt(papers, scope_label="", output_language="english", cohesion_hint=None):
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

    hint_block = ""
    if isinstance(cohesion_hint, dict) and cohesion_hint.get("available"):
        low_keys = set(str(k) for k in (cohesion_hint.get("low_overlap_keys") or []))
        per_p = cohesion_hint.get("per_paper") or {}
        if low_keys:
            low_lines = []
            for p in papers:
                if p["key"] in low_keys:
                    st = per_p.get(p["key"], {})
                    low_lines.append(
                        f"- [{p['index']}] key={p['key']} ({p['title'][:60]}): "
                        f"mean_sim={st.get('mean', 0):.2f}, max_sim={st.get('max', 0):.2f}"
                    )
            if low_lines:
                hint_block = (
                    "\nEMBEDDING COHESION HINT (objective local vector similarity signal; "
                    f"set mean pairwise similarity={float(cohesion_hint.get('mean_pairwise') or 0.0):.2f}):\n"
                    "The following papers show unusually low semantic overlap with the rest of the set. "
                    "Verify whether they are genuinely off-topic outliers (e.g., unrelated domain or mis-fetched PDF) "
                    "before placing them in `outliers`:\n"
                    + "\n".join(low_lines)
                    + "\n"
                )

    scope_line = f"Scope / Topic: {scope_label}\n" if scope_label else ""
    schema = {
        "title": "4-10 word descriptive roadmap title",
        "summary": "2-4 sentence chronological synthesis of paradigm shifts",
        "cohesion": "high|mixed|low",
        "cohesion_note": "1 short sentence explaining cohesion or empty string when high",
        "outliers": [
            {"paper_index": 9, "key": "OUTLIER_KEY", "reason": "Why it does not belong to the main lineage"}
        ],
        "tracks": [
            {"id": "track_1", "name": "Short label (<=20 chars)", "description": "1 short sentence"}
        ],
        "nodes": [
            {
                "paper_index": 1,
                "key": "ITEM_KEY",
                "year": "2020",
                "short_label": "3-6 word short node label",
                "track_id": "track_1",
                "role": "foundational|method|benchmark|application|survey",
                "stage": "Foundation|Scaling|Refinement|Application|Evaluation",
                "bottleneck_addressed": "prior limitation tackled",
                "methodological_leap": "Crisp 4-8 word core breakthrough phrase",
                "key_result": "headline empirical finding",
                "remaining_limitation": "unresolved weakness",
            }
        ],
        "links": [
            {
                "from_key": "KEY_A",
                "to_key": "KEY_B",
                "relation": "extends|improves|adapts|backbone_for",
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
        "reading_path": [
            {
                "label": "Tier 1: Foundations",
                "items": [
                    {"paper_index": 1, "key": "ITEM_KEY", "focus": "1 concise sentence on what to focus on"}
                ],
            },
            {
                "label": "Tier 2: Core Methods",
                "items": [],
            },
            {
                "label": "Tier 3: Applications & Frontier",
                "items": [],
            },
        ],
    }
    return (
        "You are a rigorous scientific synthesis architect building a topology-aware Tech Evolution Roadmap and Research Gaps map.\n"
        f"{scope_line}"
        f"Output language: {lang}. Keep JSON keys strictly in English.\n"
        f"{hint_block}"
        "RULES:\n"
        "1. Use ONLY evidence explicitly present in the supplied papers (respect each paper's Evidence level; never invent full-text claims for Abstract or Metadata-only papers).\n"
        "2. Adaptive track count (1-4): Emit 1 SINGLE track when all in-scope papers belong to one cohesive lineage. Do NOT artificially split a single topic into fragmented 1-paper tracks. Use short track names (2-3 words, <= 20 chars).\n"
        "3. Outlier isolation: If 1-2 (or more) papers are clearly off-topic outliers (unrelated domain or mis-fetched PDF), place them in `outliers` with a concise `reason` instead of creating a bogus track or stretching the timeline. Set `cohesion` to `mixed` or `low` and add a concise `cohesion_note`. Never put every paper in `outliers`.\n"
        "4. Include EVERY non-outlier paper exactly once in `nodes` (preserving exact `key` and `paper_index`), assign `role` strictly from: foundational, method, benchmark, application, survey, and write `methodological_leap` as a crisp 4-8 word phrase.\n"
        "5. STRICT evidence-backed `links` ONLY: use `extends`, `improves`, `adapts`, or `backbone_for`. NEVER connect papers merely because they share a track or follow chronologically. Drop generic 'both evaluated on ImageNet' links. Disconnected nodes, disconnected subgraphs, and an empty `links: []` array are explicitly valid when papers lack direct lineage.\n"
        "6. Precise `research_gaps` (0-5, typically 1-3): output ONLY genuinely recurring, concrete, still-unsolved gaps backed by the supplied papers. Explicitly EXCLUDE historical limitations already solved by later papers in this set. Return `[]` if no strong unsolved gap exists.\n"
        "7. Build `reading_path` with up to 3 ordered tiers (Tier 1: Foundations, Tier 2: Core Methods, Tier 3: Applications & Frontier) covering non-outlier nodes with a 1-line reading `focus`.\n"
        "8. Return valid JSON ONLY matching SCHEMA (no Markdown fences, no commentary).\n\n"
        f"SCHEMA={json.dumps(schema, ensure_ascii=False)}\n\n"
        "PAPERS:\n" + "\n\n".join(blocks)
    )


def _clean_text(val, max_len=420):
    s = re.sub(r"\s+", " ", str(val or "")).strip()
    return s[:max_len]


def _build_fallback_roadmap(papers, fallback_title="Research Roadmap"):
    nodes = []
    for p in papers:
        short = " ".join(p["title"].split()[:6])
        if len(p["title"].split()) > 6:
            short += "..."
        role = _infer_paper_role("", paper=p)
        nodes.append({
            "paper_index": p["index"],
            "key": p["key"],
            "title": p["title"],
            "year": p["year"],
            "short_label": short,
            "track_id": "track_main",
            "role": role,
            "stage": "Chronological",
            "evidence_level": p["evidence_level"],
            "bottleneck_addressed": p["problem"][:200] or "See source paper",
            "methodological_leap": _clean_text(p["approach"] or "Structured synthesis unavailable", 68),
            "key_result": p["results"][:200] or "See source paper",
            "remaining_limitation": p["limitations"][:200] or "Not stated",
        })
    return {
        "title": _clean_text(fallback_title, 100) or "Research Roadmap",
        "summary": "Chronological fallback roadmap generated from available paper metadata and Research Cards (no unverified links inferred).",
        "cohesion": "high",
        "cohesion_note": "",
        "outliers": [],
        "tracks": [{"id": "track_main", "name": "Timeline", "description": "Papers ordered by publication year without auto-chained edges."}],
        "nodes": nodes,
        "links": [],
        "research_gaps": [],
        "reading_path": _build_default_reading_path(nodes, []),
        "fallback": True,
    }


def parse_and_validate_roadmap(raw_text, papers, fallback_title="Research Roadmap"):
    """Validate LLM roadmap JSON with adaptive tracks, outlier isolation, strict links, and 0-5 gaps."""
    obj = _extract_json_object(raw_text)
    if not obj:
        return _build_fallback_roadmap(papers, fallback_title=fallback_title)

    by_key = {p["key"]: p for p in papers}
    by_idx = {p["index"]: p for p in papers}

    # Validate outliers first, always keeping at least 1 paper in the graph.
    outliers = []
    outlier_keys = set()
    max_outliers = max(0, len(papers) - 1)
    for raw_o in obj.get("outliers") or []:
        if len(outliers) >= max_outliers:
            break
        if not isinstance(raw_o, dict):
            continue
        p = by_key.get(str(raw_o.get("key") or "").strip())
        if p is None:
            try:
                p = by_idx.get(int(raw_o.get("paper_index")))
            except Exception:
                p = None
        if p is None or p["key"] in outlier_keys:
            continue
        outlier_keys.add(p["key"])
        outliers.append({
            "paper_index": p["index"],
            "key": p["key"],
            "title": p["title"],
            "year": p["year"],
            "reason": _clean_text(raw_o.get("reason") or "Weak thematic overlap with the core paper set.", 260),
        })

    cohesion = str(obj.get("cohesion") or "").strip().lower()
    if cohesion not in ("high", "mixed", "low"):
        cohesion = "mixed" if outliers else "high"
    cohesion_note = _clean_text(obj.get("cohesion_note") or "", 320)
    if cohesion in ("mixed", "low") and not cohesion_note and outliers:
        cohesion_note = f"{len(outliers)} weakly related paper(s) were isolated from the main evolution graph."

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
            "name": _shorten_track_name(t.get("name") or tid),
            "description": _clean_text(t.get("description") or "", 200),
        })
    if not tracks:
        tracks = [{"id": "track_main", "name": "Main Track", "description": "Primary research progression."}]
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
        if p is None or p["key"] in outlier_keys or p["key"] in nodes_by_key:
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
            "role": _infer_paper_role(n.get("role"), paper=p, node=n),
            "stage": _clean_text(n.get("stage") or "", 40),
            "evidence_level": p["evidence_level"],
            "bottleneck_addressed": _clean_text(n.get("bottleneck_addressed") or "", 320),
            "methodological_leap": _clean_text(n.get("methodological_leap") or "", 220),
            "key_result": _clean_text(n.get("key_result") or "", 320),
            "remaining_limitation": _clean_text(n.get("remaining_limitation") or "", 320),
        }

    # Guarantee every non-outlier paper appears exactly once.
    nodes = []
    for p in papers:
        if p["key"] in outlier_keys:
            continue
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
                "role": _infer_paper_role("", paper=p),
                "stage": "",
                "evidence_level": p["evidence_level"],
                "bottleneck_addressed": p["problem"][:220],
                "methodological_leap": _clean_text(p["approach"] or "", 120),
                "key_result": p["results"][:220],
                "remaining_limitation": p["limitations"][:220],
            })

    active_keys = {n["key"] for n in nodes}
    links = []
    seen_edges = set()
    for ln in obj.get("links") or []:
        if not isinstance(ln, dict):
            continue
        fk = str(ln.get("from_key") or "").strip()
        tk = str(ln.get("to_key") or "").strip()
        if fk not in active_keys or tk not in active_keys or fk == tk:
            continue
        rel = _clean_text(ln.get("relation") or "extends", 40).lower()
        if rel == "chronological":
            continue
        if (fk, tk) in seen_edges:
            continue
        seen_edges.add((fk, tk))
        links.append({
            "from_key": fk,
            "to_key": tk,
            "relation": rel or "extends",
            "bottleneck_addressed": _clean_text(ln.get("bottleneck_addressed") or "", 260),
            "leap": _clean_text(ln.get("leap") or "", 260),
        })

    gaps = []
    for g in (obj.get("research_gaps") or [])[:5]:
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
            if pi in by_idx and by_idx[pi]["key"] in active_keys and pi not in p_indices:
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
    reading_path = _validate_or_build_reading_path(obj.get("reading_path"), nodes, links, papers)

    return {
        "title": _clean_text(obj.get("title") or fallback_title, 110) or fallback_title,
        "summary": _clean_text(obj.get("summary") or "", 800),
        "cohesion": cohesion,
        "cohesion_note": cohesion_note,
        "outliers": outliers,
        "tracks": tracks,
        "nodes": nodes,
        "links": links,
        "research_gaps": gaps,
        "reading_path": reading_path,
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


def rename_roadmap(roadmap_id, new_title, db_path=None):
    clean = _clean_text(new_title, 120)
    if not clean:
        return None
    now = _now_iso()
    with conn(db_path) as c:
        row = c.execute("SELECT versions_json FROM roadmaps WHERE roadmap_id=?", (str(roadmap_id or ""),)).fetchone()
        if not row:
            return None
        try:
            versions = json.loads(row["versions_json"] or "[]")
        except Exception:
            versions = []
        # Keep the latest version title aligned with the custom display title.
        for ver in versions:
            if isinstance(ver, dict) and isinstance(ver.get("result"), dict):
                ver["result"]["title"] = clean
        c.execute(
            "UPDATE roadmaps SET title=?, versions_json=?, updated_at=? WHERE roadmap_id=?",
            (clean, json.dumps(versions, ensure_ascii=False), now, str(roadmap_id)),
        )
    return get_roadmap(roadmap_id, db_path=db_path)


def delete_roadmap_version(roadmap_id, version_num, db_path=None):
    """Delete a 1-based version from a roadmap; remove the parent roadmap if it was the last version."""
    rid = str(roadmap_id or "")
    now = _now_iso()
    with conn(db_path) as c:
        row = c.execute("SELECT versions_json FROM roadmaps WHERE roadmap_id=?", (rid,)).fetchone()
        if not row:
            return None
        try:
            versions = json.loads(row["versions_json"] or "[]")
        except Exception:
            versions = []
        idx = int(version_num) - 1
        if idx < 0 or idx >= len(versions):
            return {"error": "Version not found", "remaining_versions": len(versions), "deleted_roadmap": False}
        versions.pop(idx)
        if not versions:
            c.execute("DELETE FROM roadmaps WHERE roadmap_id=?", (rid,))
            return {"deleted_roadmap": True, "remaining_versions": 0}
        c.execute(
            "UPDATE roadmaps SET versions_json=?, updated_at=? WHERE roadmap_id=?",
            (json.dumps(versions, ensure_ascii=False), now, rid),
        )
        return {"deleted_roadmap": False, "remaining_versions": len(versions)}


def delete_roadmap(roadmap_id, db_path=None):
    with conn(db_path) as c:
        cur = c.execute("DELETE FROM roadmaps WHERE roadmap_id=?", (str(roadmap_id or ""),))
        return cur.rowcount > 0


def scan_roadmap_milestones(roadmap_record, cache, min_overlap=2, limit=12, http_get=None, db_path=None):
    """Deterministic OpenAlex co-citation scan for missing foundational papers."""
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


def _wrap_label_lines(text, width=25, max_lines=2, break_long_words=True):
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ["Untitled"]
    wrapped = textwrap.wrap(clean, width=width, break_long_words=break_long_words, break_on_hyphens=True)
    if len(wrapped) <= max_lines:
        return wrapped
    kept = wrapped[:max_lines]
    last = kept[-1].rstrip(" .,-;:")
    if len(last) >= width - 1:
        cut = last[: max(1, width - 3)].rstrip()
        if " " in cut and len(cut) > width // 2:
            cut = cut.rsplit(" ", 1)[0].rstrip(" .,-;:")
        last = cut
    kept[-1] = last + "..."
    return kept


_EDGE_PILL_LABELS = {
    "extends": "extends",
    "improves": "improves",
    "adapts": "adapts",
    "backbone_for": "backbone",
    "addresses_limitation": "addresses",
    "contrasts": "contrasts",
    "combines": "combines",
    "evaluates": "evaluates",
}


def roadmap_to_svg(result, sources=None):
    """Render a self-contained, XML-safe true-timeline swimlane SVG (zero external CDNs)."""
    res = ensure_roadmap_compat(result, sources)
    outlier_keys = {str(o.get("key") or "") for o in (res.get("outliers") or []) if isinstance(o, dict)}
    tracks = list(res.get("tracks") or [{"id": "track_main", "name": "Timeline"}])
    nodes = [n for n in (res.get("nodes") or []) if str(n.get("key") or "") not in outlier_keys]
    active_keys = {str(n.get("key") or "") for n in nodes}
    links = [
        ln for ln in (res.get("links") or [])
        if str(ln.get("from_key") or "") in active_keys and str(ln.get("to_key") or "") in active_keys
    ]
    title = str(res.get("title") or "Research Roadmap")

    # Group nodes into chronological year columns.
    numeric_years = sorted({
        _year_sort_key(n.get("year"))
        for n in nodes
        if _year_sort_key(n.get("year")) != 9999
    })
    has_undated = any(_year_sort_key(n.get("year")) == 9999 for n in nodes)
    year_cols = list(numeric_years) + ([9999] if has_undated else [])
    if not year_cols:
        year_cols = [9999]
    col_index = {y: i for i, y in enumerate(year_cols)}

    by_track = {t["id"]: [] for t in tracks}
    for n in nodes:
        tid = n.get("track_id") if n.get("track_id") in by_track else tracks[0]["id"]
        by_track[tid].append(n)
    used_tracks = [t for t in tracks if by_track.get(t["id"])] or [tracks[0]]
    for tid in by_track:
        by_track[tid].sort(key=lambda x: (_year_sort_key(x.get("year")), int(x.get("paper_index") or 0)))

    rail_x = 14
    rail_w = 152
    left_pad = 188
    ruler_y = 74
    lane_start_y = 112
    card_w = 224
    card_h = 122
    col_gap = 64
    stack_gap = 16
    lane_pad_y = 18
    lane_gap = 14

    col_step = card_w + col_gap
    right_pad = 36
    width = max(860, left_pad + len(year_cols) * card_w + max(0, len(year_cols) - 1) * col_gap + right_pad)

    # Pre-compute vertical stacking and lane heights per (track_id, year_col).
    positions = {}
    node_track = {}
    node_boxes = []
    lane_meta = []
    cur_y = lane_start_y
    for r_idx, t in enumerate(used_tracks):
        tid = t["id"]
        cell_buckets = {}
        for n in by_track[tid]:
            yc = col_index.get(_year_sort_key(n.get("year")), len(year_cols) - 1)
            cell_buckets.setdefault(yc, []).append(n)
        max_stack = max((len(v) for v in cell_buckets.values()), default=1)
        lane_h = lane_pad_y * 2 + max_stack * card_h + max(0, max_stack - 1) * stack_gap
        lane_meta.append((r_idx, t, cur_y, lane_h))
        for yc, bucket in cell_buckets.items():
            nx = left_pad + yc * col_step
            for s_i, n in enumerate(bucket):
                ny = cur_y + lane_pad_y + s_i * (card_h + stack_gap)
                positions[n["key"]] = (nx, ny)
                node_track[n["key"]] = tid
                node_boxes.append((nx - 2, ny - 2, nx + card_w + 2, ny + card_h + 2))
        cur_y += lane_h + lane_gap

    height = cur_y + 18

    svg_parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{_xml_esc(title)}">',
        '<defs>',
        '<marker id="rm-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">',
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b"/>',
        '</marker>',
        '<marker id="rm-arrow-cross" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">',
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8"/>',
        '</marker>',
        '<marker id="rm-arrow-focus" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#1769e0"/>',
        '</marker>',
        '</defs>',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="12" fill="#fafbfc" stroke="#e2e8f0"/>',
        f'<text x="20" y="30" font-family="Segoe UI, Arial, sans-serif" font-size="16" font-weight="700" fill="#0f172a">{_xml_esc(title[:95])}</text>',
    ]

    # Scientific paper role legend (no evidence-level dots inside the SVG graph).
    lx = 20
    for role_key, role_lbl, role_col in PAPER_ROLES:
        svg_parts.append(f'<rect x="{lx}" y="44" width="10" height="10" rx="3" fill="{role_col}"/>')
        svg_parts.append(
            f'<text x="{lx + 15}" y="53" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="600" fill="#334155">{_xml_esc(role_lbl)}</text>'
        )
        lx += max(82, len(role_lbl) * 7 + 34)

    # Track swimlanes and embedded left labels (also exposes data-track-* for sticky browser rail).
    for r_idx, t, ly, lh in lane_meta:
        tid = t["id"]
        short_name = _shorten_track_name(t.get("name") or tid)
        lane_bg = "#f1f5f9" if r_idx % 2 == 0 else "#f8fafc"
        lane_tip = f'<title>{_xml_esc(short_name + (": " + t["description"] if t.get("description") else ""))}</title>'
        t_lines = _wrap_label_lines(short_name, width=16, max_lines=2)
        text_start_y = ly + lh / 2 - ((len(t_lines) - 1) * 8) + 4
        t_texts = "".join(
            f'<text x="{rail_x + 12}" y="{text_start_y + li * 16:.1f}" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#1e293b">{_xml_esc(tl)}</text>'
            for li, tl in enumerate(t_lines)
        )
        svg_parts.append(
            f'<g class="rmLane" data-track-id="{_xml_esc(tid)}" data-track-name="{_xml_esc(short_name)}" data-track-y="{ly}" data-track-h="{lh}">'
            f'{lane_tip}'
            f'<rect x="{rail_x}" y="{ly}" width="{width - rail_x - 14}" height="{lh}" rx="8" fill="{lane_bg}" stroke="#e2e8f0"/>'
            f'<rect x="{rail_x}" y="{ly}" width="{rail_w}" height="{lh}" rx="8" fill="{lane_bg}" stroke="#e2e8f0"/>'
            f'{t_texts}</g>'
        )

    # True chronological year ruler and vertical dashed gridlines.
    grid_bottom = max(lane_start_y + 20, cur_y - lane_gap)
    svg_parts.append(
        f'<rect x="{left_pad - 10}" y="{ruler_y - 4}" width="{width - left_pad - right_pad + 20}" height="28" rx="6" fill="#eef2f6"/>'
    )
    svg_parts.append(
        f'<text x="{rail_x + 12}" y="{ruler_y + 14}" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="700" fill="#475569">YEAR</text>'
    )
    for yc, yr in enumerate(year_cols):
        cx = left_pad + yc * col_step + card_w / 2
        ylbl = str(yr) if yr != 9999 else "Undated"
        svg_parts.append(
            f'<line x1="{cx:.1f}" y1="{ruler_y + 24}" x2="{cx:.1f}" y2="{grid_bottom}" stroke="#cbd5e1" stroke-width="1" stroke-dasharray="4 4" opacity="0.65"/>'
        )
        svg_parts.append(
            f'<rect x="{cx - 32:.1f}" y="{ruler_y}" width="64" height="20" rx="10" fill="#1e293b"/>'
            f'<text x="{cx:.1f}" y="{ruler_y + 14}" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="700" fill="#ffffff">{_xml_esc(ylbl)}</text>'
        )

    # Directed evolution edges drawn behind node cards (0 links is valid).
    edge_pill_candidates = []
    for ln in links:
        fk = str(ln.get("from_key") or "")
        tk = str(ln.get("to_key") or "")
        if fk not in positions or tk not in positions:
            continue
        x1, y1 = positions[fk]
        x2, y2 = positions[tk]
        is_cross = node_track.get(fk) != node_track.get(tk)
        if x1 == x2:
            sx, sy = x1 + card_w / 2, y1 + card_h if y1 < y2 else y1
            ex, ey = x2 + card_w / 2, y2 if y1 < y2 else y2 + card_h
            cx1, cy1, cx2, cy2 = sx + 30, (sy + ey) / 2, ex + 30, (sy + ey) / 2
            mx, my = 0.125 * sx + 0.375 * cx1 + 0.375 * cx2 + 0.125 * ex, 0.125 * sy + 0.375 * cy1 + 0.375 * cy2 + 0.125 * ey
        elif x1 < x2:
            sx, sy = x1 + card_w, y1 + card_h / 2
            ex, ey = x2, y2 + card_h / 2
            dx = max(24, (ex - sx) * 0.42)
            cx1, cy1, cx2, cy2 = sx + dx, sy, ex - dx, ey
            mx, my = 0.125 * sx + 0.375 * cx1 + 0.375 * cx2 + 0.125 * ex, 0.125 * sy + 0.375 * cy1 + 0.375 * cy2 + 0.125 * ey
        else:
            sx, sy = x1, y1 + card_h / 2
            ex, ey = x2 + card_w, y2 + card_h / 2
            cx1, cy1, cx2, cy2 = sx - 28, sy - 24, ex + 28, ey - 24
            mx, my = 0.125 * sx + 0.375 * cx1 + 0.375 * cx2 + 0.125 * ex, 0.125 * sy + 0.375 * cy1 + 0.375 * cy2 + 0.125 * ey
        rel = str(ln.get("relation") or "extends").strip().lower()
        edge_tip = f"{rel}: {ln.get('bottleneck_addressed','')} -> {ln.get('leap','')}".strip(" :->")
        cls = "rmEdge rmEdgeCross" if is_cross else "rmEdge"
        stroke = "#94a3b8" if is_cross else "#64748b"
        dash = ' stroke-dasharray="5 4"' if is_cross else ""
        op = "0.42" if is_cross else "0.88"
        marker = "url(#rm-arrow-cross)" if is_cross else "url(#rm-arrow)"
        svg_parts.append(
            f'<path class="{cls}" data-from-key="{_xml_esc(fk)}" data-to-key="{_xml_esc(tk)}" '
            f'd="M {sx:.1f} {sy:.1f} C {cx1:.1f} {cy1:.1f}, {cx2:.1f} {cy2:.1f}, {ex:.1f} {ey:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="1.6"{dash} opacity="{op}" marker-end="{marker}">'
            f'<title>{_xml_esc(edge_tip)}</title></path>'
        )
        pill_txt = _EDGE_PILL_LABELS.get(rel, rel.replace("_", " ")[:14])
        if pill_txt:
            edge_pill_candidates.append((fk, tk, mx, my, pill_txt, is_cross, edge_tip))

    # Semantic edge label pills with white <rect> background and collision avoidance.
    def _overlaps(box_a, box_b):
        return not (box_a[2] <= box_b[0] or box_a[0] >= box_b[2] or box_a[3] <= box_b[1] or box_a[1] >= box_b[3])

    placed_pills = []
    for fk, tk, mx, my, pill_txt, is_cross, edge_tip in edge_pill_candidates:
        pw = max(44, len(pill_txt) * 5.8 + 14)
        ph = 16
        chosen = None
        for dy in (0, -18, 18, -36, 36):
            px = mx - pw / 2
            py = my - ph / 2 + dy
            if px < left_pad - 6 or px + pw > width - 14 or py < lane_start_y - 4 or py + ph > height - 8:
                continue
            cand = (px - 2, py - 2, px + pw + 2, py + ph + 2)
            if any(_overlaps(cand, nb) for nb in node_boxes):
                continue
            if any(_overlaps(cand, pb) for pb in placed_pills):
                continue
            chosen = (px, py, cand)
            break
        if chosen is None:
            continue
        px, py, cand = chosen
        placed_pills.append(cand)
        pstroke = "#cbd5e1" if is_cross else "#94a3b8"
        pfill_txt = "#64748b" if is_cross else "#334155"
        svg_parts.append(
            f'<g class="rmEdgePill" data-from-key="{_xml_esc(fk)}" data-to-key="{_xml_esc(tk)}" opacity="{"0.82" if is_cross else "0.96"}">'
            f'<title>{_xml_esc(edge_tip)}</title>'
            f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph}" rx="8" fill="#ffffff" fill-opacity="0.96" stroke="{pstroke}" stroke-width="0.9"/>'
            f'<text x="{px + pw / 2:.1f}" y="{py + 11.5:.1f}" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="9.5" font-weight="600" fill="{pfill_txt}">{_xml_esc(pill_txt)}</text>'
            f'</g>'
        )

    # Paper nodes with role accent, short label, and readable 2-line breakthrough summary.
    for n in nodes:
        key = str(n.get("key") or "")
        if key not in positions:
            continue
        nx, ny = positions[key]
        role = _infer_paper_role(n.get("role"), node=n)
        role_lbl, role_col = _ROLE_COLOR_MAP.get(role, ("Method", "#1d4ed8"))
        tid = node_track.get(key, "")
        label_lines = _wrap_label_lines(n.get("short_label") or n.get("title") or "Paper", width=26, max_lines=2, break_long_words=False)
        snippet_src = n.get("methodological_leap") or n.get("key_result") or n.get("bottleneck_addressed") or ""
        snippet_lines = _wrap_label_lines(snippet_src, width=32, max_lines=2, break_long_words=False) if snippet_src else []
        year_txt = str(n.get("year") or "—")
        idx_txt = f"[{n.get('paper_index','')}]"
        tooltip_parts = [
            f"[{n.get('paper_index','')}] {n.get('title','Untitled')} ({year_txt})",
            f"Role: {role_lbl}",
        ]
        if n.get("bottleneck_addressed"):
            tooltip_parts.append("Bottleneck: " + n["bottleneck_addressed"])
        if n.get("methodological_leap"):
            tooltip_parts.append("Breakthrough: " + n["methodological_leap"])
        if n.get("key_result"):
            tooltip_parts.append("Result: " + n["key_result"])
        if n.get("remaining_limitation"):
            tooltip_parts.append("Limitation: " + n["remaining_limitation"])
        tip_text = "\n".join(tooltip_parts)

        snip_y0 = ny + 84 if len(label_lines) >= 2 else ny + 72
        svg_parts.append(
            f'<g class="rmNode" data-paper-key="{_xml_esc(key)}" data-track-id="{_xml_esc(tid)}" data-role="{_xml_esc(role)}" tabindex="0" role="button" style="cursor:pointer">'
            f'<title>{_xml_esc(tip_text)}</title>'
            f'<rect x="{nx}" y="{ny}" width="{card_w}" height="{card_h}" rx="9" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.3"/>'
            f'<rect x="{nx}" y="{ny}" width="5" height="{card_h}" rx="3" fill="{role_col}"/>'
            f'<circle cx="{nx + 16}" cy="{ny + 16}" r="4" fill="{role_col}"/>'
            f'<text x="{nx + 25}" y="{ny + 20}" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="700" fill="#334155">{_xml_esc(idx_txt + " " + year_txt)}</text>'
            f'<text x="{nx + card_w - 10}" y="{ny + 20}" text-anchor="end" font-family="Segoe UI, Arial, sans-serif" font-size="10" font-weight="700" fill="{role_col}">{_xml_esc(role_lbl)}</text>'
            + "".join(
                f'<text x="{nx + 14}" y="{ny + 42 + li * 16}" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="600" fill="#0f172a">{_xml_esc(ll)}</text>'
                for li, ll in enumerate(label_lines)
            )
            + "".join(
                f'<text x="{nx + 14}" y="{snip_y0 + si * 14}" font-family="Segoe UI, Arial, sans-serif" font-size="10.2" fill="#475569">{_xml_esc(sl)}</text>'
                for si, sl in enumerate(snippet_lines)
            )
            + '</g>'
        )

    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


def roadmap_to_markdown(result, sources=None, milestones=None):
    """Export a validated roadmap as clean Markdown including cohesion, outliers, and Guided Reading Path."""
    r = ensure_roadmap_compat(result, sources)
    lines = [f"# {r.get('title') or 'Research Roadmap'}", ""]
    if r.get("summary"):
        lines.extend([r["summary"], ""])
    if r.get("cohesion_note"):
        lines.extend([f"> **Cohesion ({r.get('cohesion', 'mixed')}):** {r['cohesion_note']}", ""])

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
            role_lbl = _ROLE_COLOR_MAP.get(n.get("role", "method"), ("Method", "#1d4ed8"))[0]
            lines.append(f"- **[{n.get('paper_index','')}] {n.get('title','Untitled')} ({n.get('year','')})** — *{role_lbl}*")
            if n.get("bottleneck_addressed"):
                lines.append(f"  - Bottleneck addressed: {n['bottleneck_addressed']}")
            if n.get("methodological_leap"):
                lines.append(f"  - Methodological leap: {n['methodological_leap']}")
            if n.get("key_result"):
                lines.append(f"  - Key result: {n['key_result']}")
            if n.get("remaining_limitation"):
                lines.append(f"  - Remaining limitation: {n['remaining_limitation']}")
        lines.append("")

    outliers = r.get("outliers") or []
    if outliers:
        lines.extend(["## Outliers / Weakly Related", ""])
        for o in outliers:
            lines.append(f"- **[{o.get('paper_index','')}] {o.get('title','Untitled')} ({o.get('year','')})** — {o.get('reason','')}")
        lines.append("")

    reading_path = r.get("reading_path") or []
    if reading_path:
        lines.extend(["## Guided Reading Path", ""])
        for tier in reading_path:
            lines.append(f"### {tier.get('label') or 'Stage'}")
            for item in tier.get("items") or []:
                role_lbl = _ROLE_COLOR_MAP.get(item.get("role", "method"), ("Method", "#1d4ed8"))[0]
                lines.append(
                    f"- **[{item.get('paper_index','')}] {item.get('title','Untitled')} ({item.get('year','')})** "
                    f"*({role_lbl})* — Focus: {item.get('focus','')}"
                )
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
