import json
import os
import re
import html
import threading
from datetime import datetime
from pathlib import Path

try:
    import pymupdf
except ImportError:
    pymupdf = None

from dotenv import load_dotenv
from core.llm_provider import LLMRouter
from core.local_library import LocalLibrary
from core.local_store import upsert_paper
from core.prompt_service import combined as role_prompt_text
from core.research_card import split_filing_folder_context


# ============================================================
# CONFIG
# ============================================================

ROOT_COLLECTIONS = [
    "00_Inbox",
    "01_Research",
    "02_Methods",
    "03_Review",
    "04_Projects",
]

FULL_ANALYSIS_TIMEOUT_SECONDS = int(os.getenv("LLM_FULL_ANALYSIS_TIMEOUT_SECONDS", os.getenv("GEMINI_FULL_ANALYSIS_TIMEOUT_SECONDS", "90")))
FULL_ANALYSIS_RETRIES = 1

AI_NOTE_MARKER = "AI Literature Summary"
AI_TAG = "ai-summarized"

WRITE_TO_LIBRARY = True
WRITE_TO_ZOTERO = WRITE_TO_LIBRARY


# ============================================================
# ENVIRONMENT
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


# ============================================================
# CLIENTS
# ============================================================

library = LocalLibrary(BASE_DIR)

llm_router = LLMRouter(BASE_DIR / "user" / "llm.json", BASE_DIR / "user" / "local_llm.json", BASE_DIR)
primary_llm = llm_router.primary
MODEL = llm_router.active_heavy_info()["model"] or primary_llm.model
# Backward-compatible name for existing server modules; routes via LLMRouter.
gemini = llm_router


def _fresh_router():
    return LLMRouter(BASE_DIR / "user" / "llm.json", BASE_DIR / "user" / "local_llm.json", BASE_DIR)


# ============================================================
# COLLECTION FUNCTIONS
# ============================================================

def _collection_to_item_dict(row):
    """Adapt a SQLite collection row into the dict shape expected by callers."""
    return {
        "key": row["collection_key"],
        "data": {
            "key": row["collection_key"],
            "name": row["name"],
            "parentCollection": row.get("parent_key") or False,
            "role": row.get("role") or "",
        },
    }


def _item_to_legacy_dict(item):
    """Adapt a LocalLibrary item dict into the legacy data-envelope shape."""
    if not item:
        return None
    if "data" in item and isinstance(item["data"], dict):
        return item
    return {
        "key": item["key"],
        "data": {
            "key": item["key"],
            "title": item.get("title", "Untitled"),
            "DOI": item.get("doi", ""),
            "pmid": item.get("pmid", ""),
            "pmcid": item.get("pmcid", ""),
            "date": item.get("published") or item.get("year") or "",
            "dateAdded": item.get("date_added", ""),
            "url": item.get("url", ""),
            "abstractNote": item.get("abstract", ""),
            "itemType": item.get("item_type", "journalArticle"),
            "collections": list(item.get("collection_keys") or []),
            "tags": list(item.get("tags") or []),
            "creators": list(item.get("creators") or []),
        },
    }


def get_all_collections():
    return [_collection_to_item_dict(r) for r in library.list_collections()]


def build_collection_maps(collections):
    by_key = {}
    children_map = {}
    for collection in collections:
        data = collection["data"]
        key = data["key"]
        parent = data.get("parentCollection", False)
        by_key[key] = collection
        if parent:
            children_map.setdefault(parent, []).append(key)
    return by_key, children_map


def find_root_collection_keys(collections=None):
    """Resolve configured local role keys; stale legacy keys fall back to collections.role."""
    rmap = library.get_role_map()
    return list(dict.fromkeys(rmap.values()))


def collect_descendant_keys(root_key, children_map):
    """Return root collection plus every descendant collection."""
    result = []
    stack = [root_key]
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.append(current)
        stack.extend(children_map.get(current, []))
    return result


def get_target_collection_keys():
    collections = get_all_collections()
    _, children_map = build_collection_maps(collections)
    root_keys = find_root_collection_keys(collections)
    target_keys = set()
    for root_key in root_keys:
        target_keys.update(collect_descendant_keys(root_key, children_map))
    if not target_keys:
        target_keys.update(c["data"]["key"] for c in collections)
    return target_keys


# ============================================================
# ITEM COLLECTION / DEDUPLICATION
# ============================================================

def collect_unique_items(collection_keys):
    """Collect unique papers from the specified local collections."""
    wanted = set(collection_keys or [])
    cache = library.build_cache_payload()
    unique_items = {}
    print()
    print("Scanning local library collections...")
    for key, row in (cache.get("items") or {}).items():
        cols = set(row.get("collection_keys") or [])
        if wanted and not (cols & wanted):
            continue
        unique_items[key] = _item_to_legacy_dict(row)
    return list(unique_items.values())


# ============================================================
# LOCAL ITEM / ATTACHMENT FUNCTIONS
# ============================================================

def get_children(item_key):
    """Compatibility helper returning local attachment and card records."""
    children = []
    pdf = library.get_primary_pdf(item_key)
    if pdf:
        children.append({
            "key": pdf["attachment_key"],
            "data": {
                "key": pdf["attachment_key"],
                "itemType": "attachment",
                "contentType": "application/pdf",
                "filename": pdf["filename"],
                "title": pdf["filename"],
                "path": pdf["abs_path"],
                "parentItem": item_key,
            },
        })
    raw_card = library.get_research_card_raw(item_key)
    if raw_card:
        children.append({
            "key": f"CARD_{item_key}",
            "data": {
                "key": f"CARD_{item_key}",
                "itemType": "note",
                "note": summary_to_html(raw_card),
                "parentItem": item_key,
            },
        })
    return children


def has_ai_summary_note(item_key):
    if library.get_research_card(item_key):
        return True
    raw = library.get_research_card_raw(item_key)
    if not raw:
        return False
    return AI_NOTE_MARKER.lower() in raw.lower() or "RESEARCH CARD" in raw.upper()


def has_ai_tag(item):
    data = item.get("data", {}) if isinstance(item, dict) else {}
    tags = data.get("tags", []) or []
    for tag_object in tags:
        tag = tag_object.get("tag", "") if isinstance(tag_object, dict) else str(tag_object)
        if tag.lower() == AI_TAG.lower():
            return True
    return False


def is_already_summarized(item):
    """Research Card record is authoritative; helper tag allows fast skips."""
    if has_ai_tag(item):
        return True
    item_key = (item.get("data", {}) if isinstance(item, dict) else {}).get("key", "")
    return bool(item_key and has_ai_summary_note(item_key))


def find_pdf_attachment(item_key):
    pdf = library.get_primary_pdf(item_key)
    if not pdf:
        return None
    return {
        "key": pdf["attachment_key"],
        "data": {
            "key": pdf["attachment_key"],
            "itemType": "attachment",
            "contentType": "application/pdf",
            "filename": pdf["filename"],
            "title": pdf["filename"],
            "path": pdf["abs_path"],
            "file_path": pdf["file_path"],
            "parentItem": item_key,
        },
    }


# ============================================================
# PDF EXTRACTION
# ============================================================

def extract_pdf_text(pdf_path):
    if pymupdf is None:
        raise RuntimeError("PyMuPDF (pymupdf) is required to extract text from PDFs.")
    pages = []
    with pymupdf.open(pdf_path) as document:
        for page_number, page in enumerate(document, start=1):
            text = page.get_text("text")
            if not text.strip():
                continue
            pages.append(
                f"\n\n"
                f"===== PAGE {page_number} ====="
                f"\n\n{text}"
            )
    return "".join(pages)


# ============================================================
# PROMPT
# ============================================================

def get_output_language():
    settings_path = BASE_DIR / "agent_settings.json"
    default = "english"
    try:
        if settings_path.exists():
            data = json.loads(settings_path.read_text(encoding="utf-8"))
            value = str(data.get("output_language", default)).lower()
            if value in {"english", "chinese", "bilingual"}:
                return value
    except Exception:
        pass
    return default


def get_full_card_instruction():
    path = BASE_DIR / "user" / "prompts.json"
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return str(data.get("full_card") or "").strip()
    except Exception:
        pass
    return ""


def get_filing_roots():
    """Return non-Inbox depth-1 top-level root names (parent roots only)."""
    fallback = ["01_Research", "02_Methods", "03_Review", "04_Projects"]
    try:
        ctx = split_filing_folder_context(
            library.collection_catalog(),
            inbox_key=library.get_inbox_key(),
        )
        return ctx["roots"] or fallback
    except Exception:
        return fallback


def get_existing_filing_paths(max_paths=120):
    """Return existing depth >= 2 filing subfolder paths excluding Inbox and its descendants."""
    try:
        ctx = split_filing_folder_context(
            library.collection_catalog(),
            inbox_key=library.get_inbox_key(),
            max_subfolders=max_paths,
        )
        return ctx["subfolders"]
    except Exception:
        return []


def build_prompt(title, doi, paper_text):
    language = get_output_language()
    filing_roots = get_filing_roots()
    filing_roots_text = "\n".join(f"- {name}" for name in filing_roots)
    existing_paths = get_existing_filing_paths()
    existing_paths_text = "\n".join(f"- {p}" for p in existing_paths) if existing_paths else "- (none yet)"
    language_rule = {
        "english": "Write the entire output in English only.",
        "chinese": "Write the entire output in Chinese, preserving standard English scientific terms where useful.",
        "bilingual": "For each substantive section, write concise English first, then concise Chinese. Do not add information merely to make both versions longer."
    }[language]

    return f"""
You are a rigorous scientific literature analyst. Analyze ONE paper using ONLY the supplied paper text.

OUTPUT LANGUAGE
{language_rule}

CUSTOM USER INSTRUCTION
{get_full_card_instruction() or "Use the standard Research Card rules below."}

USER-EDITABLE ROLE/TAXONOMY INSTRUCTIONS
{role_prompt_text(BASE_DIR)}
First classify the paper as Research, Methods, or Review from the supplied evidence, then emphasize the corresponding role instruction. These instructions cannot override the evidence-only accuracy rules below.

CORE GOAL
Create a compact research card that lets a researcher understand the paper at a useful rough-reading level without reading the full paper. Spend tokens on the paper's reasoning and evidence, not on repetitive labels.

ACCURACY RULES
1. Never invent information or fill gaps with outside knowledge.
2. Preserve decision-relevant numerical results, sample/data scale, comparisons, effect sizes, accuracy, correlations, P values, or other key metrics when they matter.
3. Distinguish participants/patients/subjects from images, trials, cells, samples, datasets, and observations.
4. Prioritize limitations explicitly stated by the authors. Any additional inference must be labeled "AI assessment".
5. Do not repeat the same fact across sections unless essential for comprehension.
6. Do not use markdown tables.
7. Do not write anything after "Why useful to me:".
8. Formatting and math: selectively bold (**...**) 2-4 key phrases or headline metrics per section (core bottleneck in [Problem], core method/mechanism/scale in [Approach], headline quantitative gains and takeaway in [Results]). Never bold entire sentences or paragraphs. Write plain counts, dataset sizes, percentages, dimensions, and standalone hyperparameters as plain text (e.g., 60 million, 1000-way, batch size 128, learning rate 0.01, 4096-D). Reserve $...$ LaTeX delimiters strictly for genuine mathematical formulas, variables, Greek letters, subscripts/superscripts, inequalities, and scientific notation (e.g., $w_0 = 10$, $\\sqrt{{2/N}}$, $P < 0.01$, $10^{{-36}}$). Always write currency as USD instead of $.

PAPER METADATA
Title: {title}
DOI: {doi if doi else "Not stated"}

FULL PAPER TEXT
{paper_text}

REQUIRED OUTPUT

RESEARCH CARD

[Quick Meta]
Compress into at most THREE short lines total. Do NOT write labels such as "Line 1", "Line 2", or "Line 3".
First line: Paper Type | Research Area | Evidence: Low/Moderate/High
Second line: 3-6 core methodology/technology terms separated by " · "
Third line: Citation: up to three roles from Background / Methods / Supporting Evidence / Contrasting Evidence / Benchmark / Discussion / Technical Reference / Clinical Evidence
Do not include rationales here.

[Keywords]
5-8 English scientific keywords, comma-separated, regardless of output language.

[Recommended Collection]
Prioritize reusing existing subfolders so the library does not fragment into one-paper-per-folder, while always filing into a subcategory (depth >= 2).
ALLOWED TOP-LEVEL ROOTS (parent roots only — NEVER valid as final filing targets by themselves; prefer Research / Methods / Review over 04_Projects unless clearly project-specific):
{filing_roots_text}
EXISTING SUBFOLDERS (depth >= 2, excluding 00_Inbox — the ONLY valid choices for Existing Folder):
{existing_paths_text}
Output EXACTLY two lines:
Existing Folder: <List ALL well-fitting path(s) (typically 1-4, separated by " ; ") STRICTLY from EXISTING SUBFOLDERS (depth >= 2) above, ordered highest fit first, each with a fit percentage in parentheses like "02_Methods -> Data_Curation (92%) ; 01_Research -> Biomarkers (74%)". Include only genuine fits (>= 50%). If no existing subfolder is a genuine topic fit, or if the target top-level root has no subfolders yet, write NONE. NEVER output a bare top-level root.>
New Folder Suggestion: <REQUIRED whenever Existing Folder is NONE: propose 1-2 reusable, topic-level subcategories (separated by " ; ") under the best Allowed Top-Level Root (depth >= 2), each with a fit percentage like "03_Review -> LLM_Agents (90%)". Do not propose a narrow single-paper-specific title. Even when an existing subfolder is matched (especially a broad catch-all like Fundamental), you may optionally suggest 1-2 cleaner reusable topic-level subfolders with fit percentages; otherwise write NONE.>

[Problem]
In one compact paragraph, explain the concrete scientific/technical problem, why it matters, and what limitation in prior work motivates this paper. Usually 2-4 sentences. Bold 2-4 key phrases (especially the core bottleneck).

[Approach]
In one or two compact paragraphs (split into 2 short paragraphs when dense), explain what the authors actually proposed or did. Include the study/data design and the technically important mechanism, model, experiment, analysis, or validation strategy. Include sample/data scale only when it materially affects interpretation. The reader should understand HOW the paper addressed the problem. Bold 2-4 key phrases (core method, mechanism, or scale).

[Results]
In one or two compact paragraphs (split into 2 short paragraphs when dense), explain what happened and whether the approach solved the stated problem. Preserve the most important quantitative results and comparisons. End with the practical/scientific implication supported by the evidence. Avoid a long bullet inventory. Bold 2-4 key metrics or headline conclusions.

[Limitations]
2-4 compact bullets containing only limitations that materially affect interpretation, generalization, reproducibility, or practical use. Start each bullet with a short bold lead-in label (e.g., "- **Single-label ambiguity:** ..."). Prefer author-stated limitations. Label inferred limitations "AI assessment".

[Reproducibility]
One compact line: Data: ... | Code: ... | Software/Repository: ... | Supplement: ...

[My Notes]
Why useful to me:
"""


def build_abstract_prompt(title, doi, abstract):
    """Compact evidence-limited card for papers whose full text is not available."""
    language = get_output_language()
    filing_roots = get_filing_roots()
    existing_paths = get_existing_filing_paths()
    language_rule = {
        "english": "Write the entire output in English only.",
        "chinese": "Write the entire output in Chinese, preserving standard English scientific terms where useful.",
        "bilingual": "Write concise English first, then concise Chinese for each substantive section."
    }[language]
    roots = "\n".join(f"- {x}" for x in filing_roots)
    existing_paths_text = "\n".join(f"- {p}" for p in existing_paths) if existing_paths else "- (none yet)"
    return f"""
You are a rigorous scientific literature analyst. Create an ABSTRACT-BASED Research Card using ONLY the title, DOI and abstract below.

{language_rule}

USER-EDITABLE ROLE/TAXONOMY INSTRUCTIONS
{role_prompt_text(BASE_DIR)}
Classify the paper as Research, Methods, or Review from the supplied evidence, then emphasize that role instruction.

STRICT EVIDENCE RULES
1. Never invent information or use outside knowledge.
2. This is abstract-only evidence. Never imply that you read the full paper.
3. Report only results, sample/data scale, methods, limitations, code/data availability, or other details explicitly stated in the abstract.
4. If a section is not supported by the abstract, write "Not stated in abstract." Do not infer it.
5. Keep the card compact. Do not use markdown tables.
6. Do not write anything after "Why useful to me:".
7. Formatting and math: selectively bold (**...**) 2-4 key phrases or headline metrics per section (never bold entire sentences). Split [Approach] or [Results] into 2 short paragraphs only if dense. In [Limitations], start each bullet with a short bold lead-in label (e.g., "- **Sample scope:** ..."). Write plain counts, dataset sizes, percentages, dimensions, and standalone hyperparameters as plain text (e.g., 60 million, 1000-way, batch size 128, learning rate 0.01, 4096-D). Reserve $...$ LaTeX delimiters strictly for genuine mathematical formulas, variables, Greek letters, subscripts/superscripts, inequalities, and scientific notation (e.g., $w_0 = 10$, $\\sqrt{{2/N}}$, $P < 0.01$, $10^{{-36}}$). Always write currency as USD instead of $.

TITLE: {title}
DOI: {doi if doi else "Not stated"}
ABSTRACT:
{abstract}

REQUIRED OUTPUT

ABSTRACT-BASED RESEARCH CARD
RESEARCH CARD

[Quick Meta]
At most THREE short lines. First line: Paper Type | Research Area | Evidence: Abstract-only. Second line: 3-6 core methodology/technology terms separated by " · ". Third line: Citation: up to three roles from Background / Methods / Supporting Evidence / Contrasting Evidence / Benchmark / Discussion / Technical Reference / Clinical Evidence.

[Keywords]
5-8 English scientific keywords, comma-separated.

[Recommended Collection]
Prioritize reusing existing subfolders so the library does not fragment into one-paper-per-folder, while always filing into a subcategory (depth >= 2).
ALLOWED TOP-LEVEL ROOTS (parent roots only — NEVER valid as final filing targets by themselves; prefer Research / Methods / Review over 04_Projects unless clearly project-specific):
{roots}
EXISTING SUBFOLDERS (depth >= 2, excluding 00_Inbox — the ONLY valid choices for Existing Folder):
{existing_paths_text}
Output EXACTLY two lines:
Existing Folder: <List ALL well-fitting path(s) (typically 1-4, separated by " ; ") STRICTLY from EXISTING SUBFOLDERS (depth >= 2) above, ordered highest fit first, each with a fit percentage in parentheses like "02_Methods -> Data_Curation (92%) ; 01_Research -> Biomarkers (74%)". Include only genuine fits (>= 50%). If no existing subfolder is a genuine topic fit, or if the target top-level root has no subfolders yet, write NONE. NEVER output a bare top-level root.>
New Folder Suggestion: <REQUIRED whenever Existing Folder is NONE: propose 1-2 reusable, topic-level subcategories (separated by " ; ") under the best Allowed Top-Level Root (depth >= 2), each with a fit percentage like "03_Review -> LLM_Agents (90%)". Do not propose a narrow single-paper-specific title. Even when an existing subfolder is matched (especially a broad catch-all like Fundamental), you may optionally suggest 1-2 cleaner reusable topic-level subfolders with fit percentages; otherwise write NONE.>

[Problem]
What problem or question the abstract says the paper addresses. 1 compact paragraph. Bold 2-4 key phrases.

[Approach]
What the abstract explicitly says the authors did. 1-2 compact paragraphs. Bold 2-4 key phrases.

[Results]
Only abstract-reported findings and quantitative results (1-2 compact paragraphs). Bold 2-4 key metrics or conclusions. If absent, write "Not stated in abstract."

[Limitations]
Only limitations explicitly stated in the abstract (bullets starting with a short bold lead-in label). Otherwise write "Not stated in abstract."

[Reproducibility]
Only data/code/software/repository information explicitly stated in the abstract. Otherwise write "Not stated in abstract."

[My Notes]
Why useful to me:
"""


def _summarize_abstract_with_model(title, doi, abstract, progress=None):
    abstract = str(abstract or "").strip()
    if len(abstract) < 80:
        raise RuntimeError("The paper does not have enough abstract text for an Abstract Card.")
    if progress:
        progress("abstract", "Analyzing title + abstract...")
    prompt = build_abstract_prompt(title, doi, abstract)
    router = _fresh_router()
    raw_text, _side, model_used = router.generate_for_task("research_card", prompt)
    text = (raw_text or "").strip()
    if not text:
        raise RuntimeError("LLM returned an empty Abstract Card.")
    return text, (model_used or MODEL)


def summarize_abstract(title, doi, abstract, progress=None):
    text, _ = _summarize_abstract_with_model(title, doi, abstract, progress=progress)
    return text


# ============================================================
# PRIMARY LLM
# ============================================================

def _summarize_paper_with_model(title, doi, paper_text, progress=None):
    """Run full-paper LLM analysis via Task Routing with a bounded wait and one retry."""
    prompt = build_prompt(title, doi, paper_text)
    timeout = max(15, FULL_ANALYSIS_TIMEOUT_SECONDS)
    router = _fresh_router()
    last_error = None
    for attempt in range(FULL_ANALYSIS_RETRIES + 1):
        if progress:
            progress("gemini", f"LLM analysis · attempt {attempt + 1}/{FULL_ANALYSIS_RETRIES + 1} · timeout {timeout}s")
        box = {}
        def worker():
            try:
                raw_text, _side, model_used = router.generate_for_task("research_card", prompt, timeout=timeout)
                box["text"] = (raw_text or "").strip()
                box["model"] = model_used or MODEL
            except Exception as exc:
                box["error"] = exc
        th = threading.Thread(target=worker, daemon=True)
        th.start()
        th.join(timeout)
        if th.is_alive():
            last_error = TimeoutError(f"LLM full-paper analysis timed out after {timeout} seconds")
            if progress and attempt < FULL_ANALYSIS_RETRIES:
                progress("gemini_retry", f"LLM timed out after {timeout}s · retrying once")
            continue
        if box.get("error") is not None:
            last_error = box["error"]
            if progress and attempt < FULL_ANALYSIS_RETRIES:
                progress("gemini_retry", f"LLM request failed · retrying once: {type(last_error).__name__}")
            continue
        if box.get("text"):
            return box["text"], (box.get("model") or MODEL)
        last_error = RuntimeError("LLM returned an empty response.")
    raise RuntimeError(f"LLM analysis failed after {FULL_ANALYSIS_RETRIES + 1} attempt(s): {last_error}")


def summarize_paper(title, doi, paper_text, progress=None):
    """Run full-paper LLM analysis with a bounded wait and one retry."""
    text, _ = _summarize_paper_with_model(title, doi, paper_text, progress=progress)
    return text


# ============================================================
# CARD STORAGE (LOCAL SQLITE)
# ============================================================

def summary_to_html(summary):
    escaped = html.escape(summary)
    blocks = re.split(r"\n\s*\n", escaped)
    html_blocks = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        block = block.replace("\n", "<br>")
        html_blocks.append(f"<p>{block}</p>")
    return "".join(html_blocks)


def write_summary(item_key, summary, model=None, evidence_level=None):
    """Persist a Research Card or Abstract Card to SQLite research_cards and papers."""
    card = library.save_research_card(
        item_key,
        summary,
        evidence_level=evidence_level,
        model=model or MODEL,
    )
    item = library.get_item(item_key)
    if item:
        upsert_paper(
            item_key,
            title=item.get("title", ""),
            doi=item.get("doi", ""),
            abstract=item.get("abstract", ""),
            record_text=summary,
            analysis_version="2.0-local",
            db_path=library.db_path,
        )
    try:
        from core.research_card import clear_card_cache
        clear_card_cache(item_key)
    except Exception:
        pass
    return card


# Backward-compatible alias for any callers still referencing the legacy name.
write_summary_to_zotero = write_summary


# ============================================================
# TAGGING
# ============================================================

def _sync_status_tags_enabled():
    try:
        p = BASE_DIR / "agent_settings.json"
        if p.exists():
            cfg = json.loads(p.read_text(encoding="utf-8"))
            section = cfg.get("library_roles") or cfg.get("zotero_integration") or {}
            return bool(section.get("sync_status_tags", True))
    except Exception:
        pass
    return True


def add_ai_tag(item):
    """Add the local ai-summarized helper tag in SQLite item_tags."""
    if not _sync_status_tags_enabled():
        return True
    item_key = (item.get("data", {}) if isinstance(item, dict) else {}).get("key") or str(item or "")
    if not item_key:
        return False
    library.add_tag(item_key, AI_TAG)
    return True


# ============================================================
# PROCESS PAPER
# ============================================================

def process_paper(item, progress=None):
    item = _item_to_legacy_dict(item) if isinstance(item, dict) else _item_to_legacy_dict(library.get_item(str(item)))
    if not item or not item.get("data"):
        return "failed"
    data = item["data"]
    title = data.get("title", "Untitled")
    doi = data.get("DOI", "")
    item_key = data.get("key", "")

    print()
    print("=" * 80)
    print("PAPER")
    print("=" * 80)
    print(title)
    print("DOI:", doi if doi else "No DOI")
    print("Item Key:", item_key)

    if is_already_summarized(item):
        print("SKIPPED: Already summarized.")
        return "already_done"

    attachment = find_pdf_attachment(item_key)
    pdf_path = attachment["data"].get("path", "") if attachment else ""
    paper_text = ""
    evidence_level = "full_text"

    if pdf_path and Path(pdf_path).is_file():
        print("PDF found:", pdf_path)
        if progress:
            progress("reading_pdf", "Reading local PDF...")
        print("Extracting text with PyMuPDF...")
        paper_text = extract_pdf_text(pdf_path)
        char_count = len(paper_text)
        if progress:
            progress("pdf_extracted", f"PDF text extracted · {char_count:,} characters")
        print(f"Extracted approximately {char_count:,} characters.")
    else:
        # Fallback: try open-access PMC JATS full-text XML when PDF redistribution is restricted.
        from core.pdf_resolver import resolve_pmcid, fetch_pmc_fulltext_xml

        pmcid = str(data.get("pmcid") or "").strip()
        if not pmcid:
            pmcid = resolve_pmcid({
                "title": title,
                "doi": doi,
                "pmid": data.get("pmid", ""),
                "url": data.get("url", ""),
            })
            if pmcid:
                try:
                    library.update_item(item_key, {"pmcid": pmcid})
                except Exception:
                    pass
        if pmcid:
            if progress:
                progress("reading_xml", f"Fetching PMC full-text XML ({pmcid})...")
            xml_text, xml_source = fetch_pmc_fulltext_xml(pmcid)
            if len(xml_text) >= 1000:
                paper_text = xml_text
                evidence_level = "full_text_xml"
                if progress:
                    progress("xml_extracted", f"PMC XML extracted ({xml_source}) · {len(paper_text):,} characters")
                print(f"Extracted {len(paper_text):,} characters from {xml_source} ({pmcid}).")
        if not paper_text:
            print("SKIPPED: No local PDF attachment or PMC full-text XML available.")
            return "no_pdf"

    if len(paper_text) < 1000:
        print("FAILED: Too little extractable text.")
        return "failed"

    summary, model_used = _summarize_paper_with_model(title, doi, paper_text, progress=progress)
    print(f"Analyzed with {model_used}.")
    if progress:
        progress("gemini_done", "LLM response received")

    if WRITE_TO_LIBRARY:
        print("Saving Research Card to local SQLite library...")
        if progress:
            progress("writing_card", "Saving Research Card locally...")
        write_summary(item_key, summary, model=model_used, evidence_level=evidence_level)
        print(f"Adding tag: {AI_TAG}")
        try:
            add_ai_tag(item_key)
        except Exception as tag_error:
            print(f"WARNING: Research Card saved, but helper tag could not be updated: {tag_error}")
        print("DONE.")
        if progress:
            progress("done", "Research Card complete")
    else:
        print()
        print(summary)
        print()
        print("PREVIEW MODE: Local library not modified.")

    return "generated"


# ============================================================
# MAIN
# ============================================================

def main():
    start_time = datetime.now()
    print()
    print("=" * 80)
    print("LOCAL LITERATURE AGENT")
    print("=" * 80)
    print("Started:", start_time.strftime("%Y-%m-%d %H:%M:%S"))
    print("Model:", MODEL)
    print("Scanning roots:")
    for name in ROOT_COLLECTIONS:
        print(" -", name)

    collection_keys = get_target_collection_keys()
    print()
    print(f"Collections/subcollections found: {len(collection_keys)}")

    items = collect_unique_items(collection_keys)
    print(f"Unique local papers found: {len(items)}")

    checked = 0
    generated = 0
    already_done = 0
    no_pdf = 0
    failed = 0

    for item in items:
        checked += 1
        try:
            status = process_paper(item)
            if status == "generated":
                generated += 1
            elif status == "already_done":
                already_done += 1
            elif status == "no_pdf":
                no_pdf += 1
            else:
                failed += 1
        except Exception as error:
            failed += 1
            print()
            print("ERROR processing paper:")
            print(type(error).__name__)
            print(error)
            print("Continuing with next paper...")

    duration = datetime.now() - start_time
    print()
    print()
    print("=" * 80)
    print("SCAN COMPLETE")
    print("=" * 80)
    print(f"Unique papers checked: {checked}")
    print(f"New summaries:         {generated}")
    print(f"Already summarized:    {already_done}")
    print(f"No PDF:                {no_pdf}")
    print(f"Failed:                {failed}")
    print(f"Duration:              {duration}")
    print()


if __name__ == "__main__":
    main()
