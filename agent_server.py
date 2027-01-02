import importlib.util
import json
import re
import sys
import threading
import traceback
import webbrowser
import os
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import hashlib
import shutil
import uuid
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from flask import Flask, jsonify, request, Response, send_from_directory, send_file

SERVER_VERSION = "2.5.0"

BASE_DIR = Path(__file__).resolve().parent
AGENT_SCRIPT = BASE_DIR / "literature_agent.py"
HOST = "127.0.0.1"
PORT = 8765
SERVICE_VERSION = "2.5.0"
SETTINGS_FILE = BASE_DIR / "agent_settings.json"
DEFAULT_CONFIG_FILE = BASE_DIR / "config" / "default.json"
USER_PROFILE_FILE = BASE_DIR / "user" / "profile.json"
LIBRARY_CACHE_FILE = BASE_DIR / "data" / "dashboard_cache.json"
WATCH_CANDIDATES_FILE = BASE_DIR / "data" / "watch_candidates.json"
WATCH_STATE_FILE = BASE_DIR / "data" / "watch_state.json"
SEARCH_PLAN_CACHE_FILE = BASE_DIR / "data" / "search_plan_cache.json"
SEARCH_PLANNER_SCHEMA_VERSION = "1.10.2-progressive-1"
PAPER_REGISTRY_FILE = BASE_DIR / "data" / "paper_registry.json"
COMPARISONS_FILE = BASE_DIR / "data" / "comparisons.json"
RELATED_RESULTS_FILE = BASE_DIR / "data" / "related_results.json"
KNOWLEDGE_SESSIONS_FILE = BASE_DIR / "data" / "knowledge_sessions.json"
DOWNLOAD_DIR = BASE_DIR / "data" / "pdfs"
STAGED_UPLOADS_DIR = BASE_DIR / "data" / "staged_uploads"

def _download_dir():
    raw=str((read_settings().get('automation') or {}).get('pdf_download_directory','data/pdfs')).strip() if 'read_settings' in globals() else 'data/pdfs'
    q=Path(raw).expanduser()
    return q if q.is_absolute() else (BASE_DIR/q)
PROMPTS_FILE = BASE_DIR / "user" / "prompts.json"
LOCAL_LLM_FILE = BASE_DIR / "user" / "local_llm.json"
PRIMARY_LLM_FILE = BASE_DIR / "user" / "llm.json"
_cache_lock = threading.Lock()
_cache_syncing = False
from core.local_store import usage_summary, usage_history, clear_usage_history, upsert_paper, record_usage, estimate_tokens
from core.local_mirror import LocalMirror
from core.bib_io import parse_references, export_bibtex, export_ris, export_apa
from core.local_library import (
    LocalLibrary,
    fetch_metadata_by_identifier,
    extract_pdf_metadata,
    inspect_pdf_document,
    check_pdf_match_for_item,
    parse_identifier,
    normalize_doi,
    normalize_arxiv,
    normalize_pmid,
    normalize_doc_type,
    safe_pdf_filename,
)
from core.embeddings import (
    index_paper,
    related_local,
    sync_cache_index,
    search_local_embeddings,
    score_texts_with_embeddings,
    ensure_scope_embeddings,
    compute_pairwise_cohesion,
)
from core.roadmap_service import (
    collect_roadmap_papers,
    build_roadmap_prompt,
    parse_and_validate_roadmap,
    compute_roadmap_id,
    save_roadmap_version,
    list_roadmaps,
    get_roadmap,
    rename_roadmap,
    delete_roadmap_version,
    delete_roadmap,
    scan_roadmap_milestones,
    ensure_roadmap_compat,
    roadmap_to_svg,
    roadmap_to_markdown,
)
from core.project_service import (
    VALID_ARTIFACT_TYPES as PROJECT_ARTIFACT_TYPES,
    VALID_PROJECT_ROLES,
    VALID_REVIEW_MODES,
    get_primary_project_root_key,
    is_project_collection,
    list_projects,
    collect_project_roster,
    get_project_brief,
    save_project_brief,
    set_project_paper_role,
    summarize_project_artifacts,
    save_project_artifact,
    get_project_artifact,
    delete_project_artifact_version,
    compute_prompt_budget,
    extract_manuscript_text,
    build_related_work_prompt,
    parse_and_validate_related_work,
    related_work_to_markdown,
    related_work_to_latex,
    build_citation_check_prompt,
    parse_and_validate_citation_check,
    citation_check_to_markdown,
    build_peer_review_prompt,
    parse_and_validate_peer_review,
    peer_review_to_markdown,
)
from core.task_queue import TaskQueueManager
from core.knowledge_service import (
    retrieve as knowledge_retrieve,
    find_papers as knowledge_find_papers,
    build_prompt as knowledge_build_prompt,
)
from core.metadata_enrichment import enrich_metadata
from core.research_card import research_card_for_item, strip_html, clear_card_cache, parse_filing_recommendations
from core.settings_service import configure as configure_settings, deep_merge as _deep_merge, read_settings, write_settings, read_profile, write_profile, read_prompts, write_prompts
from sources.common import http_text as _http_text, parse_iso as _parse_iso, source_search_plan as _source_search_plan
from sources.pubmed import search as _pubmed_search
from sources.europe_pmc import search as _europe_pmc_search
from sources.arxiv import search as _arxiv_search
from sources.openalex import (
    search as _openalex_search,
    resolve_author_identity as _openalex_resolve_author_identity,
    candidate_matches_identity as _openalex_candidate_matches_identity,
    fetch_citations as _openalex_fetch_citations,
    deduplicate_milestones as _openalex_deduplicate_milestones,
)
from sources.crossref import search as _crossref_search
from sources.semantic_scholar import search as _semantic_scholar_search, cooldown_remaining as _semantic_scholar_cooldown_remaining
from core.source_router import (
    route_sources as _route_sources,
    infer_milestone_year_and_anchor as _infer_milestone_year_and_anchor,
    smart_topic_clause as _smart_topic_clause,
)
from core.pdf_resolver import (
    safe_filename as _safe_filename,
    download_urls as pdf_download_urls,
    attach_local_pdf as pdf_attach_local,
    cleanup_temp_pdf as pdf_cleanup_temp,
    token_estimate as pdf_token_estimate,
    oa_candidates as pdf_oa_candidates,
    download_candidates as pdf_download_candidates,
    resolve_pmcid,
    normalize_pmcid,
    pmc_article_url,
)
from core.local_llm import LocalLLM, validate_watch_proposal
from core.llm_provider import PrimaryLLM, LLMRouter
from core.prompt_service import read_all as role_prompts_read, write_all as role_prompts_write, restore as role_prompts_restore, ensure as role_prompts_ensure, combined as role_prompts_combined
from core.person_resolver import resolve_person as _resolve_person, fetch_author_works as _fetch_author_works
from core.metadata_reconciliation import reconcile_records as _reconcile_metadata_records

APP_VERSION = "2.5.0"

WEB_DIR = BASE_DIR / 'web'
TEMPLATE_DIR = WEB_DIR / 'templates'
STATIC_DIR = WEB_DIR / 'static'
app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path='/static')
configure_settings(BASE_DIR, SETTINGS_FILE, DEFAULT_CONFIG_FILE, USER_PROFILE_FILE, PROMPTS_FILE)
_local_library = None
_local_library_lock = threading.Lock()


def _lib():
    global _local_library
    with _local_library_lock:
        if _local_library is None:
            _local_library = LocalLibrary(BASE_DIR, settings_reader=read_settings)
    return _local_library


def _llm_router():
    return LLMRouter(PRIMARY_LLM_FILE, LOCAL_LLM_FILE, BASE_DIR)


_local_mirror = None
_local_mirror_lock = threading.Lock()


def _mirror():
    global _local_mirror
    with _local_mirror_lock:
        if _local_mirror is None:
            _local_mirror = LocalMirror(BASE_DIR, _lib(), settings_reader=read_settings)
    return _local_mirror


def _sync_local_mirror_if_enabled(force=False):
    """Best-effort sync of the local disk mirror tree; never fails the primary library write."""
    try:
        cfg = _mirror().get_config(read_settings())
        if not force and (not cfg.get("enabled") or not cfg.get("auto_sync")):
            return None
        return _mirror().sync(read_settings(), force=force)
    except Exception:
        try:
            with open(BASE_DIR / "agent.log", "a", encoding="utf-8") as f:
                f.write("\nMIRROR SYNC ERROR\n" + traceback.format_exc() + "\n")
        except Exception:
            pass
        return None
_lock = threading.Lock()
_state = {
    "running": False, "mode": None, "item_key": None,
    "started_at": None, "finished_at": None,
    "last_result": None, "last_error": None,
    "stage": None, "stage_message": None,
}


def load_agent():
    if not AGENT_SCRIPT.exists():
        raise FileNotFoundError(f"Missing {AGENT_SCRIPT}")
    spec = importlib.util.spec_from_file_location("literature_agent_runtime", AGENT_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def set_state(**kwargs):
    with _lock:
        _state.update(kwargs)

def _item_to_agent_envelope(item):
    if not item:
        return None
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


_task_queue = TaskQueueManager(name="literature-agent-queue", recent_limit=25)


def _job_label(mode, item_key=None, force=False):
    if mode == "scan":
        return "Scan & analyze new papers"
    title = ""
    if item_key:
        try:
            item = _lib().get_item(item_key)
            if item:
                title = str(item.get("title") or "").strip()
        except Exception:
            title = ""
    prefix = {
        "abstract_process": "Abstract Card",
        "resummarize": "Re-analyze",
        "manual_process": "Analyze",
        "process": "Analyze",
    }.get(mode, mode or "Task")
    if title:
        short = title if len(title) <= 64 else (title[:61].rstrip() + "...")
        return f"{prefix}: {short}"
    return f"{prefix}: {item_key}" if item_key else prefix


def run_job(mode, item_key=None, force=False, progress_cb=None):
    set_state(running=True, mode=mode, item_key=item_key,
              started_at=datetime.now().isoformat(timespec="seconds"),
              finished_at=None, last_error=None, last_result=None,
              stage="starting", stage_message="Starting analysis...")
    if callable(progress_cb):
        progress_cb("starting", "Starting analysis...")
    try:
        agent = load_agent()
        lib = _lib()
        if mode == "scan":
            agent.main()
            _refresh_dashboard_snapshot()
            result = "Scan complete"
        else:
            local_item = lib.get_item(item_key)
            if not local_item:
                raise RuntimeError(f"Paper not found in local library: {item_key}")
            item = _item_to_agent_envelope(local_item)
            if force:
                lib.delete_research_card(item_key)
                try:
                    lib.remove_tag(item_key, agent.AI_TAG)
                except Exception:
                    pass
                clear_card_cache(item_key)
                local_item = lib.get_item(item_key)
                item = _item_to_agent_envelope(local_item)
            elif mode == "manual_process":
                clear_card_cache(item_key)
                existing_card = research_card_for_item(agent, item_key)
                if not existing_card:
                    lib.delete_research_card(item_key)
                    try:
                        lib.remove_tag(item_key, agent.AI_TAG)
                    except Exception:
                        pass
                    local_item = lib.get_item(item_key)
                    item = _item_to_agent_envelope(local_item)

            def progress(stage, message):
                set_state(stage=stage, stage_message=message)
                if callable(progress_cb):
                    progress_cb(stage, message)

            if mode == "abstract_process":
                data = item.get("data", {})
                abstract = str(data.get("abstractNote") or "").strip()
                if len(abstract) < 80:
                    raise RuntimeError("No usable abstract is available for this paper.")
                progress("abstract", "Analyzing title + abstract...")
                if hasattr(agent, "_summarize_abstract_with_model"):
                    summary, model_used = agent._summarize_abstract_with_model(data.get("title", "Untitled"), data.get("DOI", ""), abstract, progress=progress)
                else:
                    summary = agent.summarize_abstract(data.get("title", "Untitled"), data.get("DOI", ""), abstract, progress=progress)
                    model_used = getattr(agent, "MODEL", "")
                progress("writing_card", "Saving Abstract Card locally...")
                agent.write_summary(item_key, summary, model=model_used, evidence_level="abstract")
                try:
                    agent.add_ai_tag(item_key)
                except Exception:
                    pass
                status = "abstract_generated"
            else:
                status = agent.process_paper(item, progress=progress)
            if mode == "manual_process" and status == "already_done":
                clear_card_cache(item_key)
                if not research_card_for_item(agent, item_key):
                    raise RuntimeError("Manual analysis was skipped by legacy summary state; no parseable Research Card exists")
            clear_card_cache(item_key)
            _refresh_dashboard_snapshot()
            _schedule_local_index(only_keys=[item_key] if item_key else None)
            result = f"{mode}: {status}"
        set_state(last_result=result, stage="done", stage_message=result)
        return result
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        set_state(last_error=err, stage="error", stage_message=err)
        try:
            with open(BASE_DIR / "agent.log", "a", encoding="utf-8") as f:
                f.write("\nSERVER JOB ERROR\n" + traceback.format_exc() + "\n")
        except Exception:
            pass
        raise
    finally:
        set_state(running=False, finished_at=datetime.now().isoformat(timespec="seconds"))


def _enqueue_analysis_job(mode, item_key=None, force=False, label=None):
    lbl = label or _job_label(mode, item_key=item_key, force=force)
    dedupe = (str(mode), str(item_key or ""), bool(force))
    return _task_queue.enqueue(
        kind=str(mode),
        label=lbl,
        fn=lambda progress_cb: run_job(mode, item_key, force, progress_cb=progress_cb),
        item_key=item_key,
        force=force,
        dedupe_key=dedupe,
    )


def start_job(mode, item_key=None, force=False):
    _enqueue_analysis_job(mode, item_key=item_key, force=force)
    return True


def library_snapshot():
    snap = _lib().build_cache_payload(read_settings())
    items = list((snap.get("items") or {}).values())
    recent = [
        {
            "key": r["key"],
            "title": r.get("title", "Untitled"),
            "year": r.get("year", ""),
            "summarized": bool(r.get("summarized")),
            "has_pdf": bool(r.get("has_pdf")),
            "card": r.get("card"),
        }
        for r in items
    ]
    return {
        "total": snap["total"],
        "summarized": snap["summarized"],
        "pending": snap["pending"],
        "no_pdf": snap["no_pdf"],
        "items": recent[-30:][::-1],
    }


ZOTERO_ROLE_ORDER = ("inbox", "research", "methods", "review", "projects")
ZOTERO_ROLE_PREFIX = {"inbox": "00", "research": "01", "methods": "02", "review": "03", "projects": "04"}


def _zotero_role_sets(agent=None, collections=None):
    return _lib().get_role_sets(read_settings())


def _zotero_role_map(agent=None, collections=None):
    return _lib().get_role_map(read_settings())


def _zotero_integration_snapshot(agent=None):
    return _lib().get_integration_snapshot(read_settings())


def _managed_root_keys(agent=None, collections=None):
    sets = _lib().get_role_sets(read_settings())
    return {k for vals in sets.values() for k in vals}


def collection_catalog(agent=None):
    return _lib().collection_catalog(read_settings())


def collection_tree_snapshot(agent=None):
    return _lib().build_cache_payload(read_settings()).get("tree", [])


def _refresh_dashboard_snapshot(sync_mirror=True):
    """Rebuild and persist dashboard_cache.json snapshot directly from SQLite."""
    payload = _lib().build_cache_payload(read_settings())
    _write_dashboard_cache(payload)
    if sync_mirror:
        _sync_local_mirror_if_enabled(force=False)
    return payload


def _read_dashboard_cache():
    try:
        return _lib().build_cache_payload(read_settings())
    except Exception:
        try:
            if LIBRARY_CACHE_FILE.exists():
                return json.loads(LIBRARY_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"ready": True, "syncing": False, "tree": [], "items": {}, "aliases": {}, "total": 0, "summarized": 0, "pending": 0, "no_pdf": 0}


def _write_dashboard_cache(payload):
    LIBRARY_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = LIBRARY_CACHE_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    tmp.replace(LIBRARY_CACHE_FILE)


def _resolve_cached_key(cache, item_key, prefer_pdf=False):
    aliases = (cache or {}).get('aliases') or {}
    return aliases.get(item_key, item_key)


def _start_cache_sync():
    try:
        _refresh_dashboard_snapshot()
        return True
    except Exception:
        return False


def _cancel_scheduled_reconcile():
    return None


def _schedule_cache_reconcile(delay=0):
    return None


@app.get('/cache')
def cache_api():
    x = _read_dashboard_cache()
    x['syncing'] = False
    return jsonify(ok=True, **x)


@app.post('/cache/sync')
def cache_sync_api():
    global _cache_syncing
    with _cache_lock:
        _cache_syncing = True
    try:
        payload = _refresh_dashboard_snapshot()
        return jsonify(
            ok=True,
            started=True,
            total=payload.get('total', 0),
            message=f"Local index refreshed ({payload.get('total', 0)} papers)",
        )
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500
    finally:
        _cache_syncing = False


@app.get('/cache/item/<item_key>')
def cache_item_api(item_key):
    x = _read_dashboard_cache()
    row = (x.get('items') or {}).get(item_key)
    if not row:
        return jsonify(ok=False, message='Item not found'), 404
    return jsonify(ok=True, **row)


@app.get('/library/mirror/status')
def library_mirror_status():
    try:
        return jsonify(ok=True, **_mirror().status(read_settings()))
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.post('/library/mirror/sync')
def library_mirror_sync():
    try:
        res = _mirror().sync(read_settings(), force=True)
        st = res.get('stats') or {}
        msg = (
            f"Mirror synced to {res.get('directory')}: "
            f"{st.get('folders', 0)} folders, {st.get('papers_mirrored', 0)} papers "
            f"({st.get('pdfs_hardlinked', 0)} linked, {st.get('pdfs_copied', 0)} copied, {st.get('pdfs_reused', 0)} reused)"
        )
        return jsonify(ok=True, message=msg, **res)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.get('/library/backup/status')
def library_backup_status():
    try:
        return jsonify(ok=True, **_lib().backup_status(read_settings()))
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.post('/library/backup/run')
def library_backup_run():
    data = request.get_json(silent=True) or {}
    raw_dir = data.get('directory') if 'directory' in data else None
    try:
        res = _lib().backup_now(raw_dir=raw_dir, settings=read_settings())
        msg = (
            f"Backup complete: {res.get('pdf_count', 0)} PDF(s), "
            f"{res.get('items_count', 0)} item(s), "
            f"{res.get('cards_count', 0)} card(s) saved to {res.get('snapshot_dir')}"
        )
        return jsonify(ok=True, message=msg, **res)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc), error=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.get('/zotero/integration')
def zotero_integration_get():
    try:
        return jsonify(ok=True, **_zotero_integration_snapshot())
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.post('/zotero/integration')
def zotero_integration_set():
    data = request.get_json(silent=True) or {}
    role_sets = data.get('role_sets') or {}
    defaults = data.get('role_defaults') or {}
    try:
        lib = _lib()
        tops = {c['collection_key'] for c in lib.list_collections() if not c.get('parent_key')}
        inbox = str((role_sets.get('inbox') or [data.get('inbox_key') or ''])[0] or '').strip()
        if inbox and inbox not in tops:
            return jsonify(ok=False, message='Inbox must reference a top-level folder'), 400
        cleaned = {'inbox': [inbox] if inbox else []}
        clean_defaults = {}
        for role in ('research', 'methods', 'review', 'projects'):
            vals = list(dict.fromkeys(str(x).strip() for x in (role_sets.get(role) or []) if str(x).strip()))
            if any(k not in tops for k in vals):
                return jsonify(ok=False, message=f'{role} contains an invalid top-level folder'), 400
            cleaned[role] = vals
            d = str(defaults.get(role) or '').strip()
            if d and d not in vals:
                return jsonify(ok=False, message=f'{role} default destination must be selected in that role'), 400
            if vals:
                clean_defaults[role] = d or vals[0]
        payload = {
            'role_sets': cleaned,
            'role_defaults': clean_defaults,
            'inbox_key': inbox,
            'sync_status_tags': bool(data.get('sync_status_tags', True)),
        }
        write_settings({'library_roles': payload, 'zotero_integration': payload})
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message='Library folder roles saved', **_zotero_integration_snapshot())
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.get("/settings")
def get_settings():
    return jsonify(ok=True, **read_settings())

@app.post("/settings")
def set_settings():
    try:
        data = request.get_json(silent=True) or {}
        auto=data.get('automation') or {}
        if 'pdf_download_directory' in auto:
            raw=str(auto.get('pdf_download_directory') or 'data/pdfs').strip(); q=Path(raw).expanduser(); q=q if q.is_absolute() else BASE_DIR/q
            try: q.mkdir(parents=True,exist_ok=True); test=q/'.literature_agent_write_test'; test.write_text('ok',encoding='utf-8'); test.unlink()
            except Exception as exc: return jsonify(ok=False,error=f'PDF download directory is not writable: {exc}'),400
        mirror_cfg=data.get('mirror') or {}
        if 'directory' in mirror_cfg:
            try:
                mq=_mirror().resolve_mirror_dir(mirror_cfg.get('directory'))
                mq.mkdir(parents=True,exist_ok=True)
                test=mq/'.literature_agent_write_test'; test.write_text('ok',encoding='utf-8'); test.unlink()
            except ValueError as exc:
                return jsonify(ok=False,error=str(exc)),400
            except Exception as exc:
                return jsonify(ok=False,error=f'Mirror directory is not writable: {exc}'),400
        backup_cfg=data.get('backup') or {}
        if isinstance(backup_cfg, dict) and 'directory' in backup_cfg:
            raw_b=str(backup_cfg.get('directory') or '').strip()
            if raw_b:
                try:
                    merged=_deep_merge(read_settings(), data)
                    bq=_lib().resolve_backup_dir(raw_b, settings=merged)
                    if bq is not None:
                        bq.mkdir(parents=True,exist_ok=True)
                        test=bq/'.literature_agent_write_test'; test.write_text('ok',encoding='utf-8'); test.unlink()
                except ValueError as exc:
                    return jsonify(ok=False,error=str(exc)),400
                except Exception as exc:
                    return jsonify(ok=False,error=f'Backup directory is not writable: {exc}'),400
        return jsonify(ok=True, **write_settings(data))
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 400

@app.get('/analysis-instructions')
def analysis_instructions_get(): return jsonify(ok=True,instructions=role_prompts_read(BASE_DIR),folder=str((BASE_DIR/'user'/'prompts').resolve()))

@app.post('/analysis-instructions')
def analysis_instructions_set():
    return jsonify(ok=True,instructions=role_prompts_write(BASE_DIR,(request.get_json(silent=True) or {}).get('instructions') or {}),message='Analysis instructions saved')

@app.post('/analysis-instructions/restore')
def analysis_instructions_restore(): return jsonify(ok=True,instructions=role_prompts_restore(BASE_DIR),message='Defaults restored')

@app.post('/system/open-prompt-folder')
def open_prompt_folder():
    try:
        folder,_=role_prompts_ensure(BASE_DIR); folder=folder.resolve()
        if sys.platform.startswith('win'): os.startfile(str(folder))
        elif sys.platform=='darwin': import subprocess; subprocess.Popen(['open',str(folder)])
        else: import subprocess; subprocess.Popen(['xdg-open',str(folder)])
        return jsonify(ok=True,message='Prompt folder opened',path=str(folder))
    except Exception as exc:return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500

@app.post('/system/select-folder')
def system_select_folder():
    if request.remote_addr not in ('127.0.0.1','::1'):return jsonify(ok=False,message='Native folder picker is available only on the local machine'),403
    try:
        import tkinter as tk
        from tkinter import filedialog
        data=request.get_json(silent=True) or {}; initial=str(data.get('initial') or BASE_DIR)
        q=Path(initial).expanduser(); q=q if q.is_absolute() else BASE_DIR/q
        root=tk.Tk(); root.withdraw(); root.attributes('-topmost',True)
        chosen=filedialog.askdirectory(initialdir=str(q if q.exists() else BASE_DIR),title=str(data.get('title') or 'Choose directory')); root.destroy()
        return jsonify(ok=True,path=chosen or '')
    except Exception as exc:return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500

@app.get("/usage")
def usage():
    return jsonify(ok=True, **usage_summary())

@app.get("/usage/history")
def usage_history_api():
    return jsonify(ok=True, months=usage_history())

@app.post("/usage/clear")
def usage_clear_api():
    deleted = clear_usage_history()
    return jsonify(ok=True, deleted=deleted, message=f"Cleared {deleted} usage records")

def _slug_task_id(name, used=None):
    import re
    base=re.sub(r'[^a-z0-9]+','-',str(name or 'watch-task').lower()).strip('-') or 'watch-task'
    used=set(used or []); out=base; i=2
    while out in used: out=f'{base}-{i}'; i+=1
    return out

def _watch_tasks_from_config(cfg, persist=False):
    watch=cfg.get('watch') or {}; tasks=watch.get('tasks')
    if isinstance(tasks,list): return [dict(t) for t in tasks if isinstance(t,dict) and t.get('id')]
    out=[]; used=set()
    for kind in ('research','methods','review'):
        row=watch.get(kind)
        if not isinstance(row,dict): continue
        tid=_slug_task_id(kind+'-watch',used); used.add(tid)
        out.append({'id':tid,'name':kind.title()+' Watch','enabled':row.get('enabled',True),'frequency':row.get('frequency','daily'),'threshold':int(row.get('threshold',80)),'max_candidates':int(row.get('max_candidates',25)),'query':str(row.get('query') or ''),'instructions':'','sources':list(row.get('sources') or (['pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar'] if kind=='methods' else ['pubmed','europe_pmc'])),'migrated_from':kind})
    if persist and out: write_settings({'watch':{'tasks':out}})
    return out

def _watch_task_due(state, task, force=False):
    if force: return True
    last=_parse_iso(((state.get('tasks') or {}).get(task.get('id')) or {}).get('last_checked'))
    if not last: return True
    return datetime.now() >= last + timedelta(days=_frequency_days(task.get('frequency','daily')))

def _watch_task_log(state, task_id, row):
    logs=state.setdefault('logs',{}).setdefault(task_id,[]); logs.insert(0,row); del logs[30:]

@app.get('/watch/tasks')
def watch_tasks_api():
    cfg=read_settings(); tasks=_watch_tasks_from_config(cfg,persist=True); state=_json_read(WATCH_STATE_FILE,{})
    return jsonify(ok=True,tasks=tasks,state=state)

@app.post('/watch/tasks')
def save_watch_tasks_api():
    data=request.get_json(silent=True) or {}; tasks=data.get('tasks')
    if not isinstance(tasks,list): return jsonify(ok=False,message='tasks must be a list'),400
    clean=[]; used=set()
    for i,t in enumerate(tasks):
        if not isinstance(t,dict): continue
        name=str(t.get('name') or f'Watch Task {i+1}').strip()[:100]; tid=str(t.get('id') or _slug_task_id(name,used)).strip()
        if tid in used: tid=_slug_task_id(name,used)
        used.add(tid); freq=str(t.get('frequency') or 'daily').lower()
        if freq not in ('daily','weekly','biweekly','monthly'): freq='daily'
        clean.append({'id':tid,'name':name,'enabled':bool(t.get('enabled',True)),'frequency':freq,'threshold':max(0,min(100,int(t.get('threshold',80)))),'max_candidates':max(1,min(100,int(t.get('max_candidates',25)))),'query':str(t.get('query') or '').strip(),'instructions':str(t.get('instructions') or '').strip(),'sources':[x for x in (t.get('sources') or []) if x in ('pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar')]})
    write_settings({'watch':{'tasks':clean}}); return jsonify(ok=True,tasks=clean,message='Watch tasks saved')

@app.post('/watch/task/preview')
def preview_watch_task():
    data=request.get_json(silent=True) or {}; task=data.get('task') or {}; text=str(data.get('instructions') or '').strip()
    if not text:return jsonify(ok=False,message='instructions required'),400
    prompt="""You are a literal Watch Task configuration editor. Return JSON only for ONE task.
CURRENT TASK=%s
USER REQUEST=%s
Allowed editable fields: name, enabled, frequency, threshold, max_candidates, query, instructions, sources.
CRITICAL: change ONLY fields explicitly requested. Preserve all other values exactly. Query is the database retrieval expression; Special instructions are post-retrieval screening preferences and MUST NOT silently rewrite Query unless the user explicitly asks to change the search/query/topic. Allowed frequency: daily, weekly, biweekly, monthly. threshold 0-100. sources: pubmed,europe_pmc,arxiv,openalex,crossref,semantic_scholar. Source-routing preferences may be written in instructions; preserve them as natural language instead of forcing every source to run. Query may use AND OR NOT, parentheses, quoted phrases, author:"name", title:"phrase", year:YYYY or year:YYYY-YYYY. Return the complete task JSON and nothing else.""" % (json.dumps(task,ensure_ascii=False),text)
    router=_llm_router()
    try:
        raw,provider,model=router.generate_for_task('watch_planner',prompt,expect_json=True)
    except RuntimeError as exc:
        return jsonify(ok=False,message=str(exc),error=str(exc)),400
    proposed=json.loads(raw.strip().replace('```json','').replace('```','').strip()); out=dict(task)
    for k in ('name','enabled','frequency','threshold','max_candidates','query','instructions','sources'):
        if k in proposed: out[k]=proposed[k]
    out['id']=task.get('id'); return jsonify(ok=True,proposed=out,provider=provider,model=model)


def _extract_json_object(raw):
    """Parse one JSON object from local-model output without accepting arbitrary prose."""
    text=str(raw or '').strip()
    text=re.sub(r'^\s*```(?:json)?\s*', '', text, flags=re.I)
    text=re.sub(r'\s*```\s*$', '', text)
    try:
        obj=json.loads(text)
        if isinstance(obj,dict): return obj
    except Exception:
        pass
    start=text.find('{'); end=text.rfind('}')
    if start>=0 and end>start:
        obj=json.loads(text[start:end+1])
        if isinstance(obj,dict): return obj
    raise ValueError('Local planner did not return a valid JSON object')


def _local_json_with_one_repair(llm, prompt):
    """Local-only structured output with one repair attempt; never uses Primary LLM."""
    raw=llm.generate_json(prompt)
    try:
        return _extract_json_object(raw), 1
    except Exception as first_exc:
        repair_prompt=(
            'You are a JSON syntax repair tool. Return ONLY one valid JSON object.\n'
            'Do not add, remove, reinterpret, or invent facts. Preserve every field/value from the attempted output whenever possible.\n'
            'The required top-level object has target_type, target_description, and items.\n'
            f'PARSER ERROR: {type(first_exc).__name__}: {first_exc}\n'
            'ATTEMPTED OUTPUT:\n'+str(raw or '')
        )
        repaired=llm.generate_json(repair_prompt)
        return _extract_json_object(repaired), 2


def _uncertainty_for_evidence(user_text, value, source_text=''):
    """Conservative clause-level uncertainty guard.

    The LLM may understand an entity correctly but accidentally upgrade hedged user language
    ("maybe Lee Zhang", "好像叫Lee Zhang") into a hard fact.  This guard only downgrades
    certainty; it never invents or strengthens evidence.
    """
    raw=str(user_text or '')
    value=str(value or '').strip()
    src=str(source_text or '').strip()
    markers=(
        r'好像', r'可能', r'大概', r'似乎', r'也许', r'或许', r'不确定', r'记得(?:是|叫)?', r'应该(?:是|叫)?',
        r'(?i)\bmaybe\b', r'(?i)\bperhaps\b', r'(?i)\bprobably\b', r'(?i)\bpossibly\b',
        r'(?i)\bi\s+(?:think|believe|guess|remember)\b', r'(?i)\bmight\b', r'(?i)\bnot\s+sure\b',
        r'(?i)\broughly\b', r'(?i)\bapproximately\b'
    )
    probe=src
    # Prefer the model's shortest supporting phrase when it carries context.  If coverage repair
    # supplied only the bare value, recover the punctuation-bounded clause containing that value.
    if value and (not src or src.strip().lower()==value.lower()):
        low=raw.lower(); pos=low.find(value.lower())
        if pos>=0:
            left=max(0,pos-18); right=min(len(raw),pos+len(value)+18)
            probe=(src+' '+raw[left:right]).strip()
        else:
            probe=src
    if any(re.search(p,probe) for p in markers): return 'UNCERTAIN'
    return None

def _apply_uncertainty_guard(user_text, item):
    """Never let explicitly hedged user evidence become HARD/CERTAIN."""
    x=dict(item or {})
    u=_uncertainty_for_evidence(user_text,x.get('value'),x.get('source_text'))
    if not u: return x
    x['certainty']='UNCERTAIN'
    role=str(x.get('role') or '').lower()
    if role in ('identity','identity_support','research_profile','project_identity','topic','required_filter'):
        x['constraint']='SOFT' if role in ('identity','project_identity','required_filter') else 'CONTEXT'
    x['required']=False
    try:
        if x.get('importance') is not None: x['importance']=min(int(x['importance']),65)
    except Exception: pass
    reason=str(x.get('reason') or '').strip()
    x['reason']=(reason+' ' if reason else '')+'User wording is uncertain, so this clue is not treated as a hard fact.'
    return x

def _normalized_search_request(text):
    """Stable cache key input. Whitespace changes do not create a new semantic request."""
    return re.sub(r'\s+',' ',str(text or '').strip())

def _search_plan_cache_key(text):
    raw=SEARCH_PLANNER_SCHEMA_VERSION+'|'+_normalized_search_request(text)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()

def _read_search_plan_cache():
    try:
        if SEARCH_PLAN_CACHE_FILE.exists():
            x=json.loads(SEARCH_PLAN_CACHE_FILE.read_text(encoding='utf-8'))
            return x if isinstance(x,dict) else {}
    except Exception: pass
    return {}

def _write_search_plan_cache(db):
    try:
        SEARCH_PLAN_CACHE_FILE.parent.mkdir(parents=True,exist_ok=True)
        tmp=SEARCH_PLAN_CACHE_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(db,ensure_ascii=False,indent=2),encoding='utf-8')
        tmp.replace(SEARCH_PLAN_CACHE_FILE)
    except Exception: pass

def _canonicalize_semantic_plan(user_text, plan):
    """Deterministic policy layer around stochastic planner output.

    The model decides ambiguous meaning/scope. Code owns operational facts and safety invariants.
    This function intentionally makes repeated equivalent planner outputs compile identically.
    """
    out=dict(plan or {}); items=[]
    raw=str(user_text or '')
    for src in (out.get('items') or []):
        if not isinstance(src,dict): continue
        x=_apply_uncertainty_guard(raw,dict(src))
        role=str(x.get('role') or 'context_only').lower(); scope=str(x.get('scope') or 'SEARCH').upper()
        certainty=str(x.get('certainty') or 'LIKELY').upper()
        # Operational directives are deterministic, never validity gates.
        if role=='output_limit':
            x['scope']='RESULT'; x['modifies']='RESULT'; x['constraint']='NONE'; x['required']=False
            x['certainty']='CERTAIN'; x['importance']=25
        elif role=='ranking':
            x['scope']='RESULT'; x['modifies']='RESULT'; x['constraint']='SOFT'; x['required']=False
            x['certainty']='CERTAIN'; x['importance']=40
        # Hedged evidence can never become hard downstream.
        elif certainty=='UNCERTAIN':
            x['required']=False
            if role in ('identity','project_identity','required_filter'): x['constraint']='SOFT'
            elif role in ('identity_support','research_profile','topic'): x['constraint']='CONTEXT'
            try:
                if x.get('importance') is not None: x['importance']=min(int(x['importance']),65)
            except Exception: pass
        # Research profile describes a person; it is supporting evidence, not an exact paper gate.
        if scope=='PERSON' and role=='research_profile' and certainty!='UNCERTAIN':
            x['constraint']='CONTEXT'; x['required']=False
            try:
                if x.get('importance') is not None: x['importance']=min(int(x['importance']),80)
            except Exception: pass
        items.append(x)
    out['items']=items
    # User-stated count and recency are parsed deterministically and override model drift.
    limit=None
    for pat in (r'(?i)\b(?:top|latest|newest|recent)\s*(\d{1,3})\b',r'(?i)\b(\d{1,3})\s*(?:papers?|articles?|publications?)\b',r'(\d{1,3})\s*篇'):
        m=re.search(pat,raw)
        if m: limit=max(1,min(100,int(m.group(1)))); break
    output=dict(out.get('output') or {})
    if limit is not None: output['limit']=limit
    if re.search(r'latest|newest|recent|最新|最近',raw,re.I): output['ranking']='newest'
    out['output']=output
    # Stable presentation order: semantic target first, then paper filters, then result operations.
    order={'PERSON':0,'PROJECT':1,'SEARCH':2,'PAPER':3,'RESULT':4}
    role_order={'identity':0,'exact_identifier':1,'identity_support':2,'research_profile':3,'topic':4,'required_filter':5,'preferred_filter':6,'ranking':7,'output_limit':8}
    out['items'].sort(key=lambda x:(order.get(str(x.get('scope') or '').upper(),9),role_order.get(str(x.get('role') or '').lower(),9),str(x.get('label') or '').lower(),str(x.get('value') or '').lower()))
    return out

def _quick_search_importance_debug(user_text, search_spec):
    """Diagnostic-only local search planner. It classifies strategy before scoring evidence."""
    text=str(user_text or '')
    cache_key=_search_plan_cache_key(text)
    cached=_read_search_plan_cache().get(cache_key)
    if isinstance(cached,dict) and cached.get('ok'):
        hit=dict(cached); hit['cache_hit']=True; hit['local_llm_calls']=0
        return hit
    detected=[]
    patterns=[
        ('orcid', r'(?<!\d)(\d{4}-\d{4}-\d{4}-\d{3}[\dXx])(?!\d)'),
        ('doi', r'\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)'),
        ('pmcid', r'\b(PMC\d+)\b'), ('pmid', r'\bPMID\s*[:#]?\s*(\d+)\b'),
        ('arxiv_id', r'\barXiv\s*[:#]?\s*([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)\b'),
        ('nih_grant', r'\b((?:R|P|U|K|T|F|DP|UH|UG|RM|RF)\d{2}[A-Z]{2}\d{5,7}(?:-[A-Z0-9]+)?)\b'),
    ]
    for kind,pat in patterns:
        for m in re.finditer(pat,text,re.I): detected.append({'type':kind,'value':m.group(1),'provenance':'user_explicit'})
    prompt="""You are the diagnostic search planner for a scientific literature agent. Return ENGLISH JSON only. Do not search. Do not invent facts.

STEP 1 - choose ONE primary search mode:
ENTITY_PUBLICATIONS = find publications belonging to one identifiable person. Name, affiliation, profession, department, research area, ORCID and similar clues may all describe the PERSON and help resolve identity. These clues are NOT paper-topic filters unless the wording explicitly describes the requested papers.
TOPIC_DISCOVERY = discover papers about a subject/concept; broad recall followed by relevance/recency ranking is appropriate.
PROJECT_PUBLICATIONS = identify a grant/project/trial first, then retrieve publications produced by it.
EXACT_PAPER = locate an already identifiable paper using DOI/PMID/PMCID/arXiv ID/exact title or equivalent evidence.
MIXED = ONLY when the request explicitly requires multiple sequential retrieval stages with different targets. Do NOT use MIXED merely because several clues describe the same person/project/paper.

Critical examples:
- Find the latest 10 papers by Li Zhang at UCSF => ENTITY_PUBLICATIONS, NOT MIXED. UCSF describes the person.
- Find the latest 10 papers by Li Zhang at UCSF; she works in biostatistics => ENTITY_PUBLICATIONS. biostatistics describes the PERSON, not paper content.
- Find Li Zhang's latest 10 biostatistics papers => ENTITY_PUBLICATIONS with biostatistics as a PAPER filter.
- Find the latest 10 papers about AI in biomedicine => TOPIC_DISCOVERY.
- Find publications from NIH grant R01CA123456 => PROJECT_PUBLICATIONS.
- Find Li Zhang at UCSF, then find papers similar to her AI work => MIXED because it has sequential entity-resolution and discovery stages.

STEP 2 - LOSSLESS CLAUSE DECOMPOSITION.
First decompose the request into distinct semantic clauses. Preserve repeated concepts when they modify different targets. NEVER merge two occurrences merely because their text/value is the same.
For every meaningful clause, return its value plus what it modifies. A clue describing a researcher belongs to PERSON even when the same word later describes requested papers.
Examples:
- "the UCSF biostatistician Li Zhang's latest papers" => Li Zhang=PERSON/identity; UCSF=PERSON/identity_support; biostatistics=PERSON/research_profile; newest=RESULT/ranking.
- "the UCSF biostatistician Li Zhang's latest biostatistics papers" => keep BOTH biostatistics clauses: one PERSON/research_profile and one PAPER/topic or required_filter.
- "latest AI methodology papers" => AI=SEARCH/topic; methodology papers=PAPER/required_filter; newest=RESULT/ranking. Do NOT collapse this to the literal retrieval phrase "AI methods".

Assign each clause a scope and role.
Allowed scope: PERSON, PAPER, PROJECT, RESULT, SEARCH.
Allowed role: identity, identity_support, research_profile, topic, exact_identifier, project_identity, required_filter, preferred_filter, seed, ranking, output_limit, execution_preference, context_only.
Each item MUST also contain source_text: the shortest phrase from the USER REQUEST that supports the item, and modifies: PERSON|PAPER|PROJECT|RESULT|SEARCH.

TERM EXPANSION FOR UNCERTAIN PAPER CONCEPTS:
For a PAPER topic/filter item, you may return an optional alternatives array. Each alternative is {"term":"...","kind":"EXACT_VARIANT|SYNONYM|RELATED_CONCEPT","confidence":0}.
If the user explicitly doubts the terminology, give at most 3 high-confidence alternatives. EXACT_VARIANT and SYNONYM must preserve meaning. RELATED_CONCEPT is broader/adjacent and will not be auto-searched. If the supplied term is precise/certain, alternatives may be empty.

CRITICAL ROUTING RULES:
- SEARCH/topic = broad retrieval concept. It MUST remain in the retrieval query. Example: in "latest AI papers, select 5 methodology papers", AI is SEARCH/topic and methodology is PAPER/required_filter. Never replace AI with methodology.
- Do NOT collapse broad natural-language topic intent into one long rigid quoted phrase. Keep SEARCH/topic concise (1-3 core academic words, e.g. "computer vision", "protein folding").
- When a starting year or milestone era is stated or implied (e.g. "starting from ResNet", "since 2015"), emit a separate item with scope="PAPER", role="required_filter", type="year_range", constraint="HARD", value="YYYY-YYYY" (e.g. "2015-2027").
- When a specific named landmark paper or method is referenced (e.g. ResNet, Transformer, BERT, ViT), emit a separate item with scope="SEARCH", role="seed", type="anchor_paper", value="<canonical paper title or method name>".
- PAPER/required_filter may be a semantic property rather than a literal database keyword. Terms such as methodology paper, clinical validation, real-world study, benchmark paper, review article, or high methodological quality should normally be screened AFTER broad retrieval unless the wording gives a literal topical phrase.
- PERSON/research_profile is evidence for resolving a person and MUST NOT become a paper-topic filter.
- PROJECT evidence resolves a project/grant first; it is not automatically a paper topic.
- RESULT/output_limit controls final output count only.
- RESULT or SEARCH/ranking controls ordering only.
- Preserve the user's requested count exactly when one is stated.

Think in stages: TARGET RESOLUTION -> RETRIEVAL -> SEMANTIC FILTERING -> RANKING -> OUTPUT LIMIT.

SOURCE ROUTING: infer preferences from free text when present. The user may request broad coverage, fewer requests, preprints, or particular sources. Do not choose database order yourself; deterministic code does that from task/domain capabilities. Return source_routing with coverage (normal|broad), cost_sensitivity (normal|high), preprints (normal|preferred|avoid), and strategy="adaptive".

STEP 3 - constraint and importance are DIFFERENT.
HARD = violating the clue makes the target/result wrong within that clue's scope.
SOFT = preference/ranking; violating it can still yield a valid result.
CONTEXT = useful for interpretation/disambiguation but not a result requirement.
NONE = operational/output instruction, not a validity constraint.
Importance 0-100 = how much misunderstanding or ignoring the clue would change the user's intended target/search. It is NOT a measure of how explicitly the user stated it.
Output count is normally NONE and modest importance. Ranking such as newest is normally SOFT. Never make an output quota more important than correct identity/relevance.
Uncertainty language such as maybe, I think, probably, approximate spelling, or an admitted possible typo lowers certainty and usually weakens the constraint.
Uncertainty is CLAUSE-LOCAL. If the user says "这个人好像叫 Lee Zhang，在UCSF做生物统计", Lee Zhang MUST be PERSON/identity + UNCERTAIN + SOFT, while UCSF and biostatistics may remain stronger evidence. Never upgrade hedged wording to CERTAIN/HARD.
- "I think the name is Lee Zhang, at UCSF" => Lee Zhang UNCERTAIN/SOFT; UCSF may be CERTAIN identity_support.
- "Her name is Li Zhang; I am not sure she is at UCSF" => Li Zhang CERTAIN/HARD; UCSF UNCERTAIN/CONTEXT.
A person's name is not a globally unique identifier. ORCID/DOI/PMID are strong identifiers but can still be cross-checked when other evidence conflicts.

Return exactly one JSON object with this shape:
{"mode":"ENTITY_PUBLICATIONS|TOPIC_DISCOVERY|PROJECT_PUBLICATIONS|EXACT_PAPER|MIXED","mode_confidence":0,"mode_reason":"...","target_type":"person|papers|project|paper|mixed","target_description":"...","verification_policy":"STRICT|BALANCED|DISCOVERY","strategy":"...","items":[{"label":"...","value":"...","source_text":"exact supporting phrase from user request","modifies":"PERSON|PAPER|PROJECT|RESULT|SEARCH","type":"...","scope":"PERSON|PAPER|PROJECT|RESULT|SEARCH","role":"...","importance":0,"constraint":"HARD|SOFT|CONTEXT|NONE","certainty":"CERTAIN|LIKELY|UNCERTAIN","reason":"...","alternatives":[{"term":"...","kind":"EXACT_VARIANT|SYNONYM|RELATED_CONCEPT","confidence":0}]}],"output":{"limit":10,"ranking":"newest|relevance|newest_then_relevance|none"},"source_routing":{"coverage":"normal|broad","cost_sensitivity":"normal|high","preprints":"normal|preferred|avoid","strategy":"adaptive"}}

USER REQUEST:
%s

DETERMINISTIC IDENTIFIERS DETECTED BY CODE:
%s

CURRENT COMPILED PREVIEW:
%s""" % (text, json.dumps(detected,ensure_ascii=False), json.dumps(search_spec,ensure_ascii=False))
    try:
        router=_llm_router()
        preferred=router.get_task_routing().get('watch_planner','local')
        other='online' if preferred=='local' else 'local'
        candidates=[]
        for side in (preferred,other):
            if side=='local' and router.is_local_configured(): candidates.append('local')
            elif side=='online' and router.is_online_configured(): candidates.append('online')
        if not candidates:
            raise RuntimeError(LLMRouter.EMPTY_MODELS_ERROR)
        obj=None; planner_provider=''; planner_model=''; local_calls=0; planner_llm_calls=0; last_exc=None
        for side in candidates:
            try:
                if side=='local':
                    llm=router.local
                    try:
                        obj, local_calls=_local_json_with_one_repair(llm,prompt)
                    except TimeoutError:
                        # One bounded retry handles transient local-model stalls; failure still falls back safely.
                        obj, local_calls=_local_json_with_one_repair(llm,prompt)
                        local_calls += 1
                    planner_provider='local'; planner_model=str(llm.config.get('model') or ''); planner_llm_calls=0
                else:
                    raw=router.primary.generate(prompt)
                    obj=_extract_json_object(raw)
                    planner_provider='primary'; planner_model=router.primary.model; local_calls=0; planner_llm_calls=1
                last_exc=None
                break
            except Exception as exc:
                last_exc=exc
                continue
        if last_exc is not None:
            raise last_exc
        rows=obj.get('items') if isinstance(obj,dict) else None
        if not isinstance(rows,list): raise ValueError('planner output has no items array')
        allowed_modes={'ENTITY_PUBLICATIONS','TOPIC_DISCOVERY','PROJECT_PUBLICATIONS','EXACT_PAPER','MIXED'}
        mode=str(obj.get('mode') or '').upper(); mode=mode if mode in allowed_modes else 'MIXED'
        conf=None
        if obj.get('mode_confidence') is not None:
            try: conf=max(0,min(100,int(round(float(obj.get('mode_confidence'))))))
            except Exception: conf=None
        allowed_roles={'identity','identity_support','research_profile','topic','exact_identifier','project_identity','required_filter','preferred_filter','seed','ranking','output_limit','execution_preference','context_only'}
        allowed_constraints={'HARD','SOFT','CONTEXT','NONE'}; allowed_scopes={'PERSON','PAPER','PROJECT','RESULT','SEARCH'}; allowed_certainty={'CERTAIN','LIKELY','UNCERTAIN'}
        clean=[]
        for x in rows[:24]:
            if not isinstance(x,dict): continue
            score=None
            if x.get('importance') is not None:
                try: score=max(0,min(100,int(round(float(x.get('importance'))))))
                except Exception: score=None
            role=str(x.get('role') or 'context_only').lower(); role=role if role in allowed_roles else 'context_only'
            constraint=str(x.get('constraint') or 'CONTEXT').upper(); constraint=constraint if constraint in allowed_constraints else 'CONTEXT'
            scope=str(x.get('scope') or 'SEARCH').upper(); scope=scope if scope in allowed_scopes else 'SEARCH'
            certainty=str(x.get('certainty') or 'LIKELY').upper(); certainty=certainty if certainty in allowed_certainty else 'LIKELY'
            alts=[]
            for a in (x.get('alternatives') or [])[:5]:
                if not isinstance(a,dict): continue
                term=str(a.get('term') or '').strip(); kind=str(a.get('kind') or '').upper()
                if not term or kind not in ('EXACT_VARIANT','SYNONYM','RELATED_CONCEPT'): continue
                try: ac=max(0,min(100,int(float(a.get('confidence',0) or 0))))
                except Exception: ac=0
                alts.append({'term':term[:160],'kind':kind,'confidence':ac})
            item={'label':str(x.get('label') or x.get('type') or 'Signal')[:80],'value':str(x.get('value') or '')[:240],'source_text':str(x.get('source_text') or '')[:240],'modifies':str(x.get('modifies') or scope).upper() if str(x.get('modifies') or scope).upper() in allowed_scopes else scope,'type':str(x.get('type') or 'other')[:40],'role':role,'importance':score,'constraint':constraint,'required':constraint=='HARD','scope':scope,'certainty':certainty,'reason':str(x.get('reason') or '')[:360],'alternatives':alts}
            clean.append(_apply_uncertainty_guard(text,item))
        output=obj.get('output') if isinstance(obj.get('output'),dict) else {}
        result={'ok':True,'mode':mode,'mode_confidence':conf,'mode_reason':str(obj.get('mode_reason') or '')[:500],'verification_policy':str(obj.get('verification_policy') or 'BALANCED').upper(),'strategy':str(obj.get('strategy') or '')[:700],'items':clean,'output':output,'target_type':str(obj.get('target_type') or 'mixed'),'target_description':str(obj.get('target_description') or ''),'source_routing':(obj.get('source_routing') if isinstance(obj.get('source_routing'),dict) else {}),'provider':planner_provider,'model':planner_model,'llm_calls':planner_llm_calls,'local_llm_calls':local_calls,'cache_hit':False}
        result=_canonicalize_semantic_plan(text,result)
        db=_read_search_plan_cache(); db[cache_key]=result
        if len(db)>200:
            for k in list(db)[:-200]: db.pop(k,None)
        _write_search_plan_cache(db)
        return result
    except Exception as exc:
        return {'ok':False,'items':[],'provider':'local','model':'','llm_calls':0,'local_llm_calls':0,'error':f'{type(exc).__name__}: {exc}'}

def _explicit_request_anchors(text):
    """Deterministic high-value anchors used to detect lossy planner output.

    This is intentionally conservative: it does not try to understand the whole request.
    It only protects explicit identifiers, obvious person names, institutions, and requested counts
    from disappearing between natural language and Structured Intent.
    """
    raw=str(text or '')
    anchors=[]
    def add(kind,value,scope,role):
        value=str(value or '').strip()
        if value and not any(a['kind']==kind and a['value'].lower()==value.lower() for a in anchors):
            anchors.append({'kind':kind,'value':value,'scope':scope,'role':role})
    for oid in re.findall(r'(?<!\d)(\d{4}-\d{4}-\d{4}-\d{3}[\dXx])(?!\d)',raw): add('orcid',oid,'PERSON','exact_identifier')
    for doi in re.findall(r'\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)',raw): add('doi',doi,'PAPER','exact_identifier')
    for grant in re.findall(r'\b((?:R|P|U|K|T|F|DP|UH|UG|RM|RF)\d{2}[A-Z]{2}\d{5,7}(?:-[A-Z0-9]+)?)\b',raw,re.I): add('nih_grant',grant,'PROJECT','project_identity')
    # Obvious Western-style names are protected only in person/publication contexts.
    if re.search(r'教授|professor|researcher|author|PI|论文|papers?|publications?',raw,re.I):
        for name in re.findall(r'(?<![A-Za-z])([A-Z][a-z]{1,30}\s+[A-Z][a-z]{1,30})(?![A-Za-z])',raw): add('person_name',name,'PERSON','identity')
    # Common explicit institution acronyms/names. The semantic planner may normalize later; the anchor prevents loss.
    for inst in re.findall(r'\b(UCSF|UCLA|USC|MIT|NIH|NCI)\b',raw,re.I): add('institution',inst,'PERSON','identity_support')
    m=None
    for pat in (r'(?i)\b(?:top|latest|newest|recent)\s*(\d{1,3})\b',r'(?i)\b(\d{1,3})\s*(?:papers?|articles?|publications?)\b',r'(\d{1,3})\s*篇'):
        m=re.search(pat,raw)
        if m: break
    if m: add('output_limit',m.group(1),'RESULT','output_limit')
    return anchors


def _planner_coverage_issues(text, plan):
    """Return explicit anchors that vanished from Structured Intent."""
    items=list((plan or {}).get('items') or [])
    blob='\n'.join(str(x.get('value') or '')+' '+str(x.get('source_text') or '') for x in items).lower()
    issues=[]
    for a in _explicit_request_anchors(text):
        if a['kind']=='output_limit':
            out=(plan or {}).get('output') if isinstance((plan or {}).get('output'),dict) else {}
            if str(out.get('limit') or '')==a['value'] or any(str(x.get('role') or '').lower()=='output_limit' and a['value'] in str(x.get('value') or '') for x in items): continue
        elif a['value'].lower() in blob:
            continue
        issues.append(a)
    # ENTITY_PUBLICATIONS without any person identity is structurally invalid even when regex cannot recover a name.
    if str((plan or {}).get('mode') or '').upper()=='ENTITY_PUBLICATIONS' and not any(str(x.get('scope') or '').upper()=='PERSON' and str(x.get('role') or '').lower() in ('identity','exact_identifier') for x in items):
        issues.append({'kind':'person_identity','value':'explicit target person','scope':'PERSON','role':'identity'})
    return issues


def _repair_plan_coverage(text, plan):
    """Deterministically restore only explicit anchors; never invent semantic filters."""
    out=dict(plan or {}); items=[dict(x) for x in (out.get('items') or [])]; issues=_planner_coverage_issues(text,out)
    for a in issues:
        if a['kind']=='person_identity': continue
        if a['kind']=='output_limit':
            output=dict(out.get('output') or {}); output['limit']=int(a['value']); out['output']=output
            if not any(str(x.get('role') or '').lower()=='output_limit' for x in items):
                items.append({'label':'Output Limit','value':a['value'],'source_text':a['value'],'modifies':'RESULT','type':'count','scope':'RESULT','role':'output_limit','importance':None,'constraint':'NONE','required':False,'certainty':'CERTAIN','reason':'Explicit output count preserved by deterministic coverage check.'})
            continue
        typ={'person_name':'name','institution':'institution'}.get(a['kind'],a['kind'])
        repaired={'label':a['kind'].replace('_',' ').title(),'value':a['value'],'source_text':a['value'],'modifies':a['scope'],'type':typ,'scope':a['scope'],'role':a['role'],'importance':None,'constraint':'HARD' if a['role'] in ('identity','exact_identifier','project_identity') else 'CONTEXT','required':a['role'] in ('identity','exact_identifier','project_identity'),'certainty':'CERTAIN','reason':'Explicit user information restored by deterministic coverage check.'}
        items.append(_apply_uncertainty_guard(text,repaired))
    out['items']=items
    remaining=_planner_coverage_issues(text,out)
    out['coverage_repaired']=bool(issues and not remaining); out['coverage_issues']=remaining
    return out


def _basic_quick_search_fallback(text, base):
    """Fail-soft deterministic interpretation used only when the local semantic planner is unavailable.

    It deliberately does less rather than guessing aggressively: preserve obvious identifiers,
    common institution/name clues, the requested count, and otherwise use the user's text as a
    broad retrieval query. It never calls the Primary LLM.
    """
    out=dict(base); raw=str(text or '').strip(); clauses=[]
    def add(x):
        x=str(x or '').strip()
        if x and x.lower() not in {q.lower() for q in clauses}: clauses.append(x)
    # Exact identifiers are safe anchors.
    for oid in re.findall(r'(?<!\d)(\d{4}-\d{4}-\d{4}-\d{3}[\dXx])(?!\d)',raw): add(f'orcid:"{oid}"')
    for doi in re.findall(r'\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)',raw): add(f'doi:"{doi}"')
    for pmid in re.findall(r'\bPMID\s*[:#]?\s*(\d+)\b',raw,re.I): add(f'pmid:"{pmid}"')
    # Conservative person/institution clues. Do not turn research-profile words into paper filters.
    m=re.search(r'\b([A-Z][a-z]+\s+[A-Z][a-z]+)\b',raw)
    if m and re.search(r'教授|professor|author|researcher|论文|papers?|publications?',raw,re.I): add(f'author:"{m.group(1)}"')
    inst=None
    if re.search(r'\bUCSF\b',raw,re.I): inst='UCSF'
    if inst: add(f'institution:"{inst}"')
    # If no safe structured anchor exists, broad retrieval is better than failing Preview.
    if not clauses:
        cleaned=re.sub(r'(?i)\b(?:find|search|latest|newest|recent|papers?|articles?|publications?|top)\b',' ',raw)
        cleaned=re.sub(r'搜一下|搜索|找一下|最新的?|文章|论文|篇',' ',cleaned)
        cleaned=re.sub(r'\s+',' ',cleaned).strip(' ,，。')
        add(cleaned or raw)
    limit=10
    for pat in (r'(?i)\b(?:top|latest|newest|recent)\s*(\d{1,3})\b',r'(?i)\b(\d{1,3})\s*(?:papers?|articles?|publications?)\b',r'(\d{1,3})\s*篇'):
        m=re.search(pat,raw)
        if m: limit=max(1,min(100,int(m.group(1)))); break
    newest=bool(re.search(r'latest|newest|recent|最新|最近',raw,re.I))
    out['query']=' AND '.join(clauses); out['max_candidates']=limit
    out['instructions']=('. '.join(x for x in [('Sort by newest first' if newest else ''),f'Return up to {limit} papers'] if x))
    out['semantic_mode']='BASIC_FALLBACK'; out['semantic_filters']=[]; out['identity_evidence']=[]; out['project_evidence']=[]
    out['semantic_plan']={'mode':'BASIC_FALLBACK','target_type':'unknown','target_description':'Planner unavailable; conservative basic interpretation','verification_policy':'BALANCED','strategy':'Fail-soft deterministic retrieval','items':[],'output':{'limit':limit,'ranking':'newest' if newest else 'relevance'}}
    return out

def _compile_quick_from_semantic_plan(text, plan, base):
    """Compile a staged search from one semantic plan.

    The planner decides meaning/scope. Deterministic code decides which stage may use it:
    identity evidence -> entity resolution; SEARCH topics -> retrieval; PAPER criteria ->
    semantic screening; RESULT instructions -> ranking/limit.
    """
    out=dict(base); items=list((plan or {}).get('items') or [])
    retrieval=[]; semantic_filters=[]; identity_evidence=[]; project_evidence=[]; seen=set()
    plan_anchors=[]; plan_year_from=None; plan_year_to=None
    def add_clause(x):
        x=str(x or '').strip()
        if x and x.lower() not in seen:
            seen.add(x.lower()); retrieval.append(x)

    mode=str((plan or {}).get('mode') or 'TOPIC_DISCOVERY').upper()
    # Exact identifiers are deterministic and may anchor retrieval in every mode.
    for x in items:
        val=str(x.get('value') or '').strip(); typ=str(x.get('type') or '').lower(); role=str(x.get('role') or '').lower()
        if not val: continue
        if typ=='orcid' or (role=='exact_identifier' and re.fullmatch(r'\d{4}-\d{4}-\d{4}-\d{3}[\dXx]',val)): add_clause(f'orcid:"{val}"')
        elif typ=='doi' or (role=='exact_identifier' and val.lower().startswith('10.')): add_clause(f'doi:"{val}"')
        elif typ in ('pmid','pmcid','arxiv_id'): add_clause(f'{typ}:"{val}"')
        elif typ=='nih_grant' or role=='project_identity': add_clause(f'grant:"{val}"')
        elif typ=='year_range' or re.fullmatch(r'(19\d{2}|20\d{2})\s*[-–]\s*(19\d{2}|20\d{2})', val):
            m_yr = re.search(r'(19\d{2}|20\d{2})\s*[-–]\s*(19\d{2}|20\d{2})', val)
            if m_yr:
                plan_year_from, plan_year_to = int(m_yr.group(1)), int(m_yr.group(2))
        elif role=='seed' or typ=='anchor_paper':
            if val not in plan_anchors:
                plan_anchors.append(val)

    for x in items:
        val=str(x.get('value') or '').strip(); role=str(x.get('role') or '').lower(); scope=str(x.get('scope') or '').upper(); label=str(x.get('label') or '').lower(); typ=str(x.get('type') or '').lower()
        if not val: continue
        if typ=='year_range' or (role=='seed' or typ=='anchor_paper'):
            continue
        if scope=='PERSON':
            identity_evidence.append({'value':val,'role':role,'type':typ,'certainty':x.get('certainty'),'constraint':x.get('constraint')})
            if mode in ('ENTITY_PUBLICATIONS','MIXED'):
                certainty=str(x.get('certainty') or 'LIKELY').upper(); constraint=str(x.get('constraint') or 'CONTEXT').upper()
                if role=='identity' and (typ in ('author','name','person') or 'name' in label or 'author' in label):
                    # A hedged/possibly misspelled name is candidate-generation evidence, not an exact author filter.
                    if certainty=='CERTAIN' and constraint=='HARD': add_clause(f'author:"{val}"')
                elif role in ('identity','identity_support') and (typ in ('institution','affiliation') or 'institution' in label or 'affiliation' in label):
                    # Affiliation can still provide broad recall while an uncertain name is resolved later.
                    add_clause(f'institution:"{val}"')
            continue
        if scope=='PROJECT':
            project_evidence.append({'value':val,'role':role,'type':typ,'certainty':x.get('certainty'),'constraint':x.get('constraint')})
            continue
        # SEARCH/topic is always retrieval material. This fixes topic loss when a PAPER filter exists.
        if scope=='SEARCH' and role=='topic':
            add_clause(_smart_topic_clause(val)); continue
        if scope=='PAPER':
            if role=='topic':
                add_clause(_smart_topic_clause(val))
            elif role in ('required_filter','preferred_filter'):
                semantic_filters.append({'value':val,'role':role,'constraint':x.get('constraint','SOFT'),'certainty':x.get('certainty','LIKELY')})

    # If TOPIC_DISCOVERY has no retrieval clause because the model scoped its core topic as PAPER,
    # promote PAPER/topic only (never PAPER semantic filters) to retrieval.
    if mode=='TOPIC_DISCOVERY' and not retrieval:
        for x in items:
            if str(x.get('scope') or '').upper()=='PAPER' and str(x.get('role') or '').lower()=='topic' and str(x.get('value') or '').strip():
                add_clause(_smart_topic_clause(x.get('value')))

    inf_from, inf_to, inf_anchors = _infer_milestone_year_and_anchor(text)
    year_from = plan_year_from if plan_year_from is not None else inf_from
    year_to = plan_year_to if plan_year_to is not None else inf_to
    anchor_queries = list(dict.fromkeys(inf_anchors + plan_anchors))
    if year_from is not None:
        yr_end = year_to if year_to is not None else datetime.now().year
        if not any(re.match(r'^year\s*:', c, re.I) for c in retrieval):
            add_clause(f'year:{year_from}-{yr_end}')
        year_to = yr_end

    # Output/ranking: prefer structured output, then evidence items, then deterministic text fallback.
    output=(plan or {}).get('output') if isinstance((plan or {}).get('output'),dict) else {}
    limit=None
    try:
        if output.get('limit') is not None: limit=max(1,min(100,int(output.get('limit'))))
    except Exception: limit=None
    ranking=str(output.get('ranking') or '').lower()
    for x in items:
        role=str(x.get('role') or '').lower(); val=str(x.get('value') or '')
        if limit is None and role=='output_limit':
            m=re.search(r'\d+',val)
            if m: limit=max(1,min(100,int(m.group())))
        if not ranking and role=='ranking':
            ranking='newest' if re.search(r'latest|newest|recent|date|最新|最近',val,re.I) else 'relevance'
    if limit is None:
        # Handles natural forms such as "5 papers", "5篇", "top 5" when the small model omits output_limit.
        pats=[r'(?i)\b(?:top|latest|newest|recent)\s*(\d{1,3})\b',r'(?i)\b(\d{1,3})\s*(?:papers?|articles?|publications?)\b',r'(\d{1,3})\s*篇']
        for pat in pats:
            m=re.search(pat,str(text or ''))
            if m: limit=max(1,min(100,int(m.group(1)))); break
    if limit is not None: out['max_candidates']=limit
    newest = ranking in ('newest','newest_then_relevance') or any(str(x.get('role') or '').lower()=='ranking' and re.search(r'latest|newest|recent|date|最新|最近',str(x.get('value') or ''),re.I) for x in items)
    instr=[]
    if newest: instr.append('Sort by newest first')
    if year_from is not None: instr.append(f'Publication year range (HARD): {year_from}-{year_to}')
    if semantic_filters:
        hard=[x['value'] for x in semantic_filters if str(x.get('constraint')).upper()=='HARD']
        soft=[x['value'] for x in semantic_filters if str(x.get('constraint')).upper()!='HARD']
        if hard: instr.append('Semantic filters (must satisfy intent): '+ '; '.join(hard))
        if soft: instr.append('Semantic preferences: '+ '; '.join(soft))
    if out.get('max_candidates'): instr.append(f'Return up to {out["max_candidates"]} papers')
    out['instructions']='. '.join(instr)
    out['query']=' AND '.join(retrieval)
    out['year_from']=year_from
    out['year_to']=year_to
    out['anchor_queries']=anchor_queries
    out['semantic_mode']=mode
    out['semantic_target']=(plan or {}).get('target_description','')
    out['semantic_filters']=semantic_filters
    out['identity_evidence']=identity_evidence
    out['project_evidence']=project_evidence
    expansions=[]
    for x in items:
        if str(x.get('scope') or '').upper()!='PAPER' or str(x.get('certainty') or '').upper()!='UNCERTAIN': continue
        if str(x.get('role') or '').lower() not in ('topic','required_filter','preferred_filter'): continue
        primary=str(x.get('value') or '').strip(); safe=[]; related=[]
        for a in (x.get('alternatives') or []):
            if not isinstance(a,dict): continue
            term=str(a.get('term') or '').strip(); kind=str(a.get('kind') or '').upper()
            try: conf=int(a.get('confidence') or 0)
            except Exception: conf=0
            if not term or term.lower()==primary.lower(): continue
            if kind in ('EXACT_VARIANT','SYNONYM') and conf>=70: safe.append(term)
            elif kind=='RELATED_CONCEPT' and conf>=70: related.append(term)
        if primary and re.fullmatch(r'[A-Za-z][A-Za-z -]{2,60}',primary):
            morph=primary[:-1] if primary.lower().endswith('s') else primary+'s'
            if morph and morph.lower()!=primary.lower() and morph.lower() not in {z.lower() for z in safe}: safe.insert(0,morph)
        expansions.append({'primary':primary,'safe_alternatives':safe[:3],'related_concepts':related[:3],'certainty':'UNCERTAIN'})
    out['term_expansions']=expansions
    rounds=[out['query']] if out.get('query') else []
    for ex in expansions:
        primary=ex.get('primary',''); alts=ex.get('safe_alternatives') or []; token='"'+primary.replace('"','')+'"'
        if primary and alts and token in out.get('query',''):
            expanded='('+' OR '.join('"'+z.replace('"','')+'"' for z in [primary]+alts)+')'
            q=out['query'].replace(token,expanded)
            if q not in rounds: rounds.append(q)
    out['query_rounds']=rounds[:3]
    out['semantic_plan']={'mode':mode,'target_type':(plan or {}).get('target_type'),'target_description':(plan or {}).get('target_description'),'verification_policy':(plan or {}).get('verification_policy'),'strategy':(plan or {}).get('strategy'),'items':items,'output':{'limit':out.get('max_candidates'),'ranking':ranking or ('newest' if newest else 'relevance')},'source_routing':(plan or {}).get('source_routing') or {},'year_from':year_from,'year_to':year_to,'anchor_queries':anchor_queries}
    return out

@app.post('/watch/quick/preview')
def preview_quick_watch():
    data=request.get_json(silent=True) or {}; text=str(data.get('instructions') or '').strip()
    if not text:return jsonify(ok=False,message='Describe what you want to search'),400
    search_mode=str(data.get('search_mode') or 'latest').strip().lower()
    if search_mode not in ('latest','foundational','reviews'): search_mode='latest'
    base={'id':'quick-search','name':'Quick Search','enabled':True,'frequency':'daily','threshold':0,'max_candidates':10,'query':'','instructions':'','search_mode':search_mode,'sources':['pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar']}
    # One semantic interpretation only. The deterministic compiler below must obey its scopes.
    semantic=_quick_search_importance_debug(text,base)
    planner_fallback=not semantic.get('ok')
    if not planner_fallback:
        semantic=_repair_plan_coverage(text,semantic)
        semantic=_canonicalize_semantic_plan(text,semantic)
        if semantic.get('coverage_issues'):
            semantic['ok']=False
            semantic['error']='Planner coverage validation failed: '+json.dumps(semantic.get('coverage_issues'),ensure_ascii=False)
            planner_fallback=True
    out=_basic_quick_search_fallback(text,base) if planner_fallback else _compile_quick_from_semantic_plan(text,semantic,base)
    out['search_mode']=search_mode
    if planner_fallback:
        inf_from, inf_to, inf_anchors = _infer_milestone_year_and_anchor(text)
        out['year_from'] = inf_from
        out['year_to'] = inf_to
        out['anchor_queries'] = inf_anchors
        if inf_from is not None and not re.search(r'\byear\s*:', out.get('query', ''), re.I):
            out['query'] = (out['query'] + ' AND ' if out.get('query') else '') + f'year:{inf_from}-{inf_to}'
    # Deterministic identifiers survive even if the model omits them.
    for oid in re.findall(r'(?<!\d)(\d{4}-\d{4}-\d{4}-\d{3}[\dXx])(?!\d)',text):
        if not re.search(r'orcid\s*:',out['query'],re.I): out['query']=(out['query']+' AND ' if out['query'] else '')+f'orcid:"{oid}"'
    plans,runnable=_source_search_plan(out.get('query',''),out.get('sources',[])); out['sources']=runnable
    out['source_routing_preview']=_route_sources(out.get('semantic_plan') or semantic,out.get('query',''),str(out.get('instructions') or ''),runnable,{})
    return jsonify(ok=True,search=out,plan=plans,provider=semantic.get('provider','local'),model=semantic.get('model',''),importance_debug=semantic,importance_debug_enabled=True,semantic_planner=not planner_fallback,planner_fallback=planner_fallback,planner_warning=(semantic.get('error','') if planner_fallback else ''))

@app.post('/watch/quick/plan')
def plan_quick_watch():
    data=request.get_json(silent=True) or {}
    query=str(data.get('query') or '').strip()
    sources=[x for x in (data.get('sources') or []) if x in ('pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar')]
    plans,runnable=_source_search_plan(query,sources)
    return jsonify(ok=True,plan=plans,runnable_sources=runnable)

@app.post('/watch/quick/run')
def run_quick_watch():
    data=request.get_json(silent=True) or {}; task=data.get('search') or {}
    query=str(task.get('query') or '').strip()
    if not query:return jsonify(ok=False,message='Preview a search first'),400
    search_mode=str(task.get('search_mode') or data.get('search_mode') or 'latest').strip().lower()
    if search_mode not in ('latest','foundational','reviews'): search_mode='latest'
    requested_sources=[x for x in (task.get('sources') or ['pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar']) if x in ('pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar')]
    plans,runnable=_source_search_plan(query,requested_sources)
    clean={'id':'quick-search','name':str(task.get('name') or 'Quick Search')[:100],'enabled':True,'frequency':'daily','threshold':max(0,min(100,int(task.get('threshold',0)))),'max_candidates':max(1,min(100,int(task.get('max_candidates',10)))),'query':query,'instructions':str(task.get('instructions') or '').strip(),'search_mode':search_mode,'sources':runnable,'year_from':task.get('year_from'),'year_to':task.get('year_to'),'anchor_queries':list(task.get('anchor_queries') or []),'semantic_mode':str(task.get('semantic_mode') or ''),'semantic_filters':list(task.get('semantic_filters') or []),'identity_evidence':list(task.get('identity_evidence') or []),'project_evidence':list(task.get('project_evidence') or []),'term_expansions':list(task.get('term_expansions') or []),'query_rounds':list(task.get('query_rounds') or []),'semantic_plan':task.get('semantic_plan') if isinstance(task.get('semantic_plan'),dict) else {},'auto_source_routing':bool(task.get('auto_source_routing',True))}
    try:
        r=run_watch_once(force=True,adhoc_task=clean)
        ex=(r.get('execution') or [{}])[0]; attempted=ex.get('attempted_sources') or []
        clean['source_routing_preview']=ex.get('source_routing') or clean.get('source_routing_preview') or {}
        if not attempted:
            return jsonify(ok=False,message='Search failed before retrieval: no sources were executed',**r),422
        filtered_out = int(ex.get('filtered_out_by_constraints') or 0)
        if r['new_candidates'] == 0 and filtered_out > 0:
            msg = f"Quick Search complete: 0 candidates passed constraints ({filtered_out} filtered out)"
        else:
            msg = f"Quick Search complete: {r['new_candidates']} new candidates"
        return jsonify(ok=True,message=msg,search=clean,plan=plans,**r)
    except Exception as exc:return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500

@app.post('/watch/task/<task_id>/run')
def run_one_watch_task_api(task_id):
    try:
        r=run_watch_once(force=True,only_task_id=task_id); return jsonify(ok=True,message=f"Task complete: {r['new_candidates']} new candidates",**r)
    except Exception as exc:return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500

@app.get("/watch/settings")
def watch_settings():
    st=read_settings(); tasks=_watch_tasks_from_config(st,persist=True)
    return jsonify(ok=True, watch={"tasks":tasks}, limits=st.get("limits",{}), inbox_retention_days=st.get("inbox_retention_days",14), profile=read_profile())

@app.post("/watch/settings")
def save_watch_settings():
    data=request.get_json(silent=True) or {}
    st=write_settings({k:v for k,v in data.items() if k in ("watch","limits","inbox_retention_days","source_policy")})
    if isinstance(data.get("profile"),dict): write_profile(data["profile"])
    return jsonify(ok=True, watch=st.get("watch",{}), limits=st.get("limits",{}), profile=read_profile())

@app.get('/prompts')
def prompts_get(): return jsonify(ok=True,prompts=read_prompts())

@app.post('/prompts')
def prompts_set():
    return jsonify(ok=True,prompts=write_prompts((request.get_json(silent=True) or {}).get('prompts') or {}))

@app.post('/watch/clear-search')
def clear_search_conditions():
    st=read_settings(); tasks=_watch_tasks_from_config(st,persist=False)
    for t in tasks: t['query']=''; t['instructions']=''
    write_settings({'watch':{'tasks':tasks}})
    prof=read_profile(); prof['watch_instructions']=''; write_profile(prof)
    return jsonify(ok=True,message='Search conditions cleared')

@app.get("/models/settings")
def models_settings_get():
    try:
        return jsonify(ok=True, **_llm_router().public_state())
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500

@app.post("/models/settings")
def models_settings_set():
    data = request.get_json(silent=True) or {}
    try:
        router = _llm_router()
        prev_emb = str(router.local.config.get("embedding_model") or "").strip()
        prev_prov = str(router.local.config.get("provider") or "").strip().lower()
        state = router.save_models(
            data.get("online") or {},
            data.get("local") or {},
            task_routing=data.get("task_routing"),
        )
        next_local = state.get("local") or {}
        next_emb = str(next_local.get("embedding_model") or "").strip()
        next_prov = str(next_local.get("provider") or "").strip().lower()
        reindex_started = False
        if (prev_emb, prev_prov) != (next_emb, next_prov):
            reindex_started = _schedule_local_index(only_keys=None)
        mode = state.get("routing_mode")
        mode_label = {
            "hybrid": "Hybrid routing",
            "custom": "Custom task routing",
            "online_only": "Online-only routing (all tasks use Online LLM)",
            "local_only": "Local-only routing (all tasks use Local LLM)",
        }.get(mode, mode)
        msg = f"Models saved. {mode_label}."
        if (prev_emb, prev_prov) != (next_emb, next_prov):
            msg += " Local vector index rebuild scheduled."
        return jsonify(ok=True, **state, reindex_started=reindex_started, message=msg)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc), error=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 400

@app.get("/llm/settings")
def primary_llm_settings_get():
    llm=PrimaryLLM(PRIMARY_LLM_FILE,BASE_DIR)
    return jsonify(ok=True,**llm.public_config(),status=llm.health(False))

@app.post("/llm/settings")
def primary_llm_settings_set():
    try:
        data = request.get_json(silent=True) or {}
        router = _llm_router()
        next_online_model = str(data.get("model", router.primary.config.get("model", "")) or "").strip()
        LLMRouter.validate_models(
            next_online_model,
            bool(router.local.config.get("enabled")),
            router.local.config.get("model"),
        )
        cfg = router.primary.save_config(data, allow_empty_model=True)
        return jsonify(ok=True, **cfg, status=router.primary.health(False), routing_mode=router.routing_mode(), message="Online LLM settings saved.")
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc), error=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 400

@app.post("/llm/test")
def primary_llm_test():
    llm=PrimaryLLM(PRIMARY_LLM_FILE,BASE_DIR); h=llm.health(True); h["service_version"]=SERVICE_VERSION
    return jsonify(h),200

@app.get("/local-llm/settings")
def local_llm_settings_get():
    llm=LocalLLM(LOCAL_LLM_FILE)
    payload={'ok':True, **llm.public_config(), 'status':llm.health()}; return jsonify(payload)

@app.post("/local-llm/settings")
def local_llm_settings_set():
    try:
        data = request.get_json(silent=True) or {}
        router = _llm_router()
        prev_emb = str(router.local.config.get("embedding_model") or "").strip()
        prev_prov = str(router.local.config.get("provider") or "").strip().lower()
        next_local_model = str(data.get("model", router.local.config.get("model", "")) or "").strip()
        next_enabled = False if not next_local_model else bool(data.get("enabled", True))
        LLMRouter.validate_models(
            router.primary.config.get("model"),
            next_enabled,
            next_local_model,
        )
        data = dict(data)
        data["model"] = next_local_model
        data["enabled"] = next_enabled
        router.local.save_config(data)
        next_emb = str(router.local.config.get("embedding_model") or "").strip()
        next_prov = str(router.local.config.get("provider") or "").strip().lower()
        if (prev_emb, prev_prov) != (next_emb, next_prov):
            _schedule_local_index(only_keys=None)
        payload={'ok':True, **router.local.public_config(), 'status':router.local.health(), 'routing_mode':router.routing_mode()}
        return jsonify(payload)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc), error=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 400

@app.post("/local-llm/test")
def local_llm_test():
    """Test the saved local-LLM configuration even when it is disabled. Always return JSON."""
    try:
        llm=LocalLLM(LOCAL_LLM_FILE)
        health=llm.health(ignore_enabled=True, probe_generate=True)
        payload=dict(health); payload['service_version']=SERVICE_VERSION; return jsonify(payload), 200
    except Exception as exc:
        try:
            with open(BASE_DIR/"agent.log","a",encoding="utf-8") as f:
                f.write("\nLOCAL LLM TEST ERROR\n"+traceback.format_exc()+"\n")
        except Exception:
            pass
        return jsonify(ok=False,service_version=SERVICE_VERSION,model='',error=f"{type(exc).__name__}: {exc}"),200

@app.get("/local-llm/status")
def local_llm_status():
    llm=LocalLLM(LOCAL_LLM_FILE)
    health=llm.health()
    return jsonify(ok=True, route_ok=True, service_version=SERVICE_VERSION, config=llm.public_config(), health=health)


@app.route("/local-llm/models", methods=["GET", "POST"])
def local_llm_models():
    """Return available local models from Ollama (/api/tags) or an OpenAI-compatible endpoint."""
    data = (request.get_json(silent=True) or {}) if request.method == "POST" else {}
    endpoint = str(data.get("endpoint") or request.args.get("endpoint") or "").strip() or None
    provider = str(data.get("provider") or request.args.get("provider") or "").strip() or None
    llm = LocalLLM(LOCAL_LLM_FILE)
    res = llm.list_models(endpoint=endpoint, provider=provider)
    res["service_version"] = SERVICE_VERSION
    return jsonify(res), 200

@app.post("/watch/compile")
def compile_watch_instructions():
    data=request.get_json(silent=True) or {}; text=str(data.get("instructions","")).strip()
    if not text: return jsonify(ok=False,message="instructions required"),400
    current=read_settings(); profile=read_profile()
    base={k:current.get(k) for k in ('watch','limits','inbox_retention_days')}
    prompt=f"""{read_prompts()['watch_compile']}

Convert the user's natural-language literature watch instructions into a SAFE proposed configuration change. Do not execute searches. Return JSON only with keys watch, limits, inbox_retention_days, profile. Each watch.research/methods/review object may include a query string containing the actual topical search terms to send to literature APIs. Convert topical interests into concise Boolean-style keyword queries suitable for the configured literature sources.

CRITICAL CONFIG EDITING RULES:
1. Modify ONLY fields explicitly requested by the user.
2. NEVER infer, optimize, simplify, remove, add, or replace settings that the user did not explicitly ask to change.
3. Preserve every unspecified field EXACTLY as it currently appears in CURRENT and PROFILE.
4. In particular, NEVER change sources, query, threshold, frequency, max_candidates, or enabled unless the user explicitly requests that specific field.
5. "Keep unchanged", "do not change", "不变", "保持原样", and equivalent wording means copy the CURRENT value exactly.
6. An empty current value must remain empty unless the user explicitly asks to set it.
7. Do not restore previously cleared search conditions, queries, or watch instructions.
8. Do not remove fields merely because their current value is empty.
9. Do not make recommendations or optimize the configuration. You are a literal configuration editor, not a configuration advisor.
10. Return the COMPLETE proposed configuration after applying ONLY the explicitly requested edits. Unmentioned fields must be copied unchanged.
11. If the user explicitly supplies a new research topic/search topic, you may rewrite that topic into a concise Boolean query. Otherwise preserve the existing query exactly, including an empty query.
12. If the user explicitly changes one field within a category, preserve all other fields in that category exactly.

EXAMPLE:
CURRENT methods.sources=["pubmed","europe_pmc","arxiv"], methods.threshold=78.
USER: "Methods threshold 改成75"
CORRECT: methods.sources remains ["pubmed","europe_pmc","arxiv"] and methods.threshold becomes 75.
WRONG: removing europe_pmc, changing the query, frequency, max_candidates, or any other unrequested field.

Use the following user-editable shared taxonomy when interpreting Research / Methods / Review:
{role_prompts_combined(BASE_DIR)}

Research/Methods/Review meanings come from that taxonomy. Allowed frequencies: daily, weekly, biweekly, monthly. thresholds 0-100. Allowed sources: pubmed,europe_pmc,arxiv,biorxiv,medrxiv. When the user names an author to watch, encode it inside the query as author:"Full or abbreviated name" plus the topical terms. Example: author:"Z Zhang" AND spatial transcriptomics. Source adapters translate this author clause into native author-field syntax. Never increase max_source_requests_per_day above 500 or max_llm_screenings_per_day above 100.
CURRENT={json.dumps(base,ensure_ascii=False)}
PROFILE={json.dumps(profile,ensure_ascii=False)}
USER INSTRUCTIONS={text}"""

    # Low-risk parser task: local LLM first when configured; otherwise use Online LLM.
    router = _llm_router()
    local_error = ''
    if router.is_local_configured() and router.local.config.get('use_for_watch_compile', True):
        try:
            raw = router.local.generate_json(prompt)
            proposed = json.loads(raw)
            proposed = validate_watch_proposal(proposed, current, profile)
            return jsonify(ok=True, proposed=proposed, provider='local', model=router.local.config.get('model', ''), fallback=False, gemini_calls=0)
        except Exception as exc:
            local_error = f"{type(exc).__name__}: {exc}"
            if not router.local.config.get('fallback_to_primary', True) or not router.is_online_configured():
                return jsonify(ok=False, message='Local LLM validation failed', error=local_error, provider='local'), 422

    if router.is_online_configured():
        raw = (router.primary.generate(prompt) or '').strip().replace('```json', '').replace('```', '').strip()
        proposed = validate_watch_proposal(json.loads(raw), current, profile)
        return jsonify(ok=True, proposed=proposed, provider='primary', model=router.primary.model, fallback=bool(local_error), local_error=local_error, gemini_calls=1)

    if router.is_local_configured():
        try:
            raw = router.local.generate_json(prompt)
            proposed = validate_watch_proposal(json.loads(raw), current, profile)
            return jsonify(ok=True, proposed=proposed, provider='local', model=router.local.config.get('model', ''), fallback=False, gemini_calls=0)
        except Exception as exc:
            return jsonify(ok=False, message='Local LLM validation failed', error=f"{type(exc).__name__}: {exc}", provider='local'), 422

    return jsonify(ok=False, message=LLMRouter.EMPTY_MODELS_ERROR, error=LLMRouter.EMPTY_MODELS_ERROR), 400

@app.post("/watch/apply")
def apply_watch_proposal():
    data=request.get_json(silent=True) or {}; proposed=data.get("proposed") or {}
    st=write_settings({k:v for k,v in proposed.items() if k in ("watch","limits","inbox_retention_days","source_policy")})
    if isinstance(proposed.get("profile"),dict): write_profile(proposed["profile"])
    return jsonify(ok=True, watch=st.get("watch",{}), limits=st.get("limits",{}), profile=read_profile())

def _local_llm_cfg():
    try:
        return LocalLLM(LOCAL_LLM_FILE).public_config()
    except Exception:
        return None


@app.post("/local/index")
def build_local_index():
    """Incremental local semantic index."""
    try:
        stats=sync_cache_index(_read_dashboard_cache(),local_llm_cfg=_local_llm_cfg())
        msg=f"Local search index updated: {stats['indexed']} changed · {stats['unchanged']} unchanged · {stats['removed']} removed"
        if stats.get('errors'):
            msg+=f" · {stats['errors']} error(s)"
        return jsonify(ok=True,gemini_calls=0,**stats,message=msg)
    except Exception as exc:return jsonify(ok=False,error=f"{type(exc).__name__}: {exc}"),500

_local_index_lock=threading.Lock()
_local_index_state_lock=threading.Lock()
_local_index_running=False
_local_index_pending_full=False
_local_index_pending_keys=set()

def _run_scheduled_local_index():
    global _local_index_running, _local_index_pending_full
    try:
        while True:
            with _local_index_state_lock:
                if _local_index_pending_full:
                    run_full=True
                    keys=None
                    _local_index_pending_full=False
                    _local_index_pending_keys.clear()
                elif _local_index_pending_keys:
                    run_full=False
                    keys=list(_local_index_pending_keys)
                    _local_index_pending_keys.clear()
                else:
                    _local_index_running=False
                    return
            try:
                with _local_index_lock:
                    sync_cache_index(_read_dashboard_cache(),local_llm_cfg=_local_llm_cfg(),only_keys=(None if run_full else keys))
            except Exception:
                try:
                    with open(BASE_DIR/'agent.log','a',encoding='utf-8') as f:f.write('\nLOCAL INDEX ERROR\n'+traceback.format_exc()+'\n')
                except Exception: pass
    finally:
        with _local_index_state_lock:
            _local_index_running=False

def _schedule_local_index(only_keys=None):
    """Coalesce background embedding updates so concurrent saves never spawn duplicate rebuilds."""
    global _local_index_running, _local_index_pending_full
    with _local_index_state_lock:
        if only_keys is None:
            _local_index_pending_full=True
            _local_index_pending_keys.clear()
        elif not _local_index_pending_full:
            for k in only_keys:
                ks=str(k or '').strip()
                if ks: _local_index_pending_keys.add(ks)
        if _local_index_running:
            return False
        _local_index_running=True
    threading.Thread(target=_run_scheduled_local_index,daemon=True).start()
    return True

@app.post('/local/index/auto')
def auto_local_index():
    started=_schedule_local_index(only_keys=None)
    return jsonify(ok=True,started=started,message=('Local index update scheduled' if started else 'Local index update already running'))

@app.get("/local/related/<item_key>")
def local_related(item_key):
    try: return jsonify(ok=True,related=related_local(item_key,20))
    except Exception as exc: return jsonify(ok=False,error=f"{type(exc).__name__}: {exc}"),500



def _knowledge_sessions_read():
    try:
        if KNOWLEDGE_SESSIONS_FILE.exists():
            x=json.loads(KNOWLEDGE_SESSIONS_FILE.read_text(encoding="utf-8"))
            return x if isinstance(x,dict) else {}
    except Exception: pass
    return {}

def _knowledge_sessions_write(x):
    KNOWLEDGE_SESSIONS_FILE.parent.mkdir(parents=True,exist_ok=True)
    tmp=KNOWLEDGE_SESSIONS_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8'); tmp.replace(KNOWLEDGE_SESSIONS_FILE)

def _new_knowledge_session(title='New conversation'):
    import uuid
    sid=uuid.uuid4().hex[:12]; now=datetime.now().isoformat(timespec='seconds')
    return sid, {'id':sid,'title':title[:80] or 'New conversation','created_at':now,'updated_at':now,'turns':[]}

@app.get('/knowledge/sessions')
def knowledge_sessions_list():
    db=_knowledge_sessions_read(); rows=[]
    for sid,v in db.items(): rows.append({'id':sid,'title':v.get('title','Conversation'),'updated_at':v.get('updated_at',''),'turns':len(v.get('turns') or [])})
    rows.sort(key=lambda x:x['updated_at'],reverse=True); return jsonify(ok=True,sessions=rows)

@app.post('/knowledge/sessions')
def knowledge_sessions_create():
    data=request.get_json(silent=True) or {}; sid,row=_new_knowledge_session(str(data.get('title') or 'New conversation'))
    db=_knowledge_sessions_read(); db[sid]=row; _knowledge_sessions_write(db); return jsonify(ok=True,session=row)

@app.get('/knowledge/session/<sid>')
def knowledge_session_get(sid):
    row=_knowledge_sessions_read().get(sid)
    return (jsonify(ok=True,session=row) if row else (jsonify(ok=False,message='Conversation not found'),404))

@app.delete('/knowledge/sessions')
def knowledge_sessions_clear_all():
    db=_knowledge_sessions_read()
    cleared=len(db)
    _knowledge_sessions_write({})
    return jsonify(ok=True,cleared=cleared,message=f'Cleared {cleared} conversation(s)' if cleared else 'No saved conversations to clear')

@app.delete('/knowledge/session/<sid>')
def knowledge_session_delete(sid):
    db=_knowledge_sessions_read(); existed=sid in db; db.pop(sid,None); _knowledge_sessions_write(db)
    return jsonify(ok=existed,message='Conversation deleted' if existed else 'Conversation not found'), (200 if existed else 404)

@app.post('/knowledge/find')
def knowledge_find():
    data=request.get_json(silent=True) or {}; question=str(data.get('question') or '').strip()
    if not question:return jsonify(ok=False,message='Question is required'),400
    cache=_read_dashboard_cache(); top_k=min(20,max(1,int(data.get('top_k',10) or 10)))
    vec_scores={}
    try:
        _lcfg=_local_llm_cfg()
        _cand_keys=list((cache.get('items') or {}).keys())
        ensure_scope_embeddings(cache,candidate_keys=_cand_keys,local_llm_cfg=_lcfg)
        vec_scores=search_local_embeddings(question,candidate_keys=_cand_keys,limit=max(40,top_k*4),local_llm_cfg=_lcfg)
    except Exception:
        vec_scores={}
    req_thr=data.get('threshold')
    rows,stats=knowledge_find_papers(cache,question,limit=top_k,collection_key=str(data.get('collection_key') or '').strip() or None,include_subcollections=bool(data.get('include_subcollections',True)),threshold=float(req_thr) if req_thr is not None else 80.0,vector_scores=vec_scores)
    sources=[{'n':i+1,'key':r.get('key'),'title':r.get('title'),'year':r.get('year'),'evidence':r.get('evidence'),'relevance':r.get('relevance'),'has_pdf':r.get('has_pdf')} for i,r in enumerate(rows)]
    return jsonify(ok=True,sources=sources,retrieved=len(rows),gemini_calls=0,**stats)

@app.post("/knowledge/enrich-metadata")
def knowledge_enrich_metadata():
    """Fill missing abstract/DOI/PMID using metadata APIs only. Never uses an LLM or PDF text."""
    data = request.get_json(silent=True) or {}
    collection_key = str(data.get("collection_key") or "").strip() or None
    include_subcollections = bool(data.get("include_subcollections", True))
    try:
        cache = _read_dashboard_cache()
        items = list((cache.get("items") or {}).values())
        if collection_key:
            wanted = set()
            def walk(nodes, active=False):
                for n in nodes or []:
                    here = active or n.get("key") == collection_key
                    if here:
                        wanted.add(n.get("key"))
                    walk(n.get("children") or [], here if include_subcollections else False)
            if include_subcollections:
                walk(cache.get("tree") or [])
            else:
                wanted = {collection_key}
            items = [r for r in items if wanted.intersection(set(r.get("collection_keys") or []))]

        skipped_local_items = [
            r for r in items if normalize_doc_type(r.get("doc_type") or "published") in ("manuscript", "local_doc")
        ]
        eligible_items = [
            r for r in items if normalize_doc_type(r.get("doc_type") or "published") not in ("manuscript", "local_doc")
        ]
        targets = [
            r for r in eligible_items if not str(r.get("abstract") or "").strip() or not str(r.get("doi") or "").strip()
        ]
        lib = _lib()
        updated = []
        unchanged = []
        failed = []

        for r in targets:
            key = str(r.get("key") or "").strip()
            title = str(r.get("title") or "").strip()
            if not key or not title:
                continue
            try:
                found = enrich_metadata(title, str(r.get("doi") or "").strip())
                if not found:
                    unchanged.append({"key": key, "title": title, "reason": "No confident metadata match"})
                    continue
                cur = lib.get_item(key)
                if not cur:
                    failed.append({"key": key, "title": title, "reason": "Item not found in local library"})
                    continue
                patch = {}
                changed = []
                if not str(cur.get("abstract") or "").strip() and found.get("abstract"):
                    patch["abstract"] = found["abstract"]
                    changed.append("abstract")
                if not str(cur.get("doi") or "").strip() and found.get("doi"):
                    patch["doi"] = found["doi"]
                    changed.append("DOI")
                if not str(cur.get("pmid") or "").strip() and found.get("pmid"):
                    patch["pmid"] = found["pmid"]
                    changed.append("PMID")
                if not changed:
                    unchanged.append({"key": key, "title": title, "reason": "Already complete or nothing missing was available"})
                    continue
                lib.update_item(key, patch)
                updated.append({
                    "key": key,
                    "title": title,
                    "fields": changed,
                    "source": found.get("source"),
                    "match": round(float(found.get("match", 0)) * 100, 1),
                })
            except Exception as exc:
                failed.append({"key": key, "title": title, "reason": f"{type(exc).__name__}: {exc}"})
                try:
                    with open(BASE_DIR / "agent.log", "a", encoding="utf-8") as f:
                        f.write("\nMETADATA ENRICHMENT ITEM ERROR " + key + "\n" + traceback.format_exc() + "\n")
                except Exception:
                    pass

        if updated:
            _refresh_dashboard_snapshot()
            _schedule_local_index(only_keys=[u['key'] for u in updated if u.get('key')])
        already_complete = max(0, len(eligible_items) - len(targets))
        skipped_local = len(skipped_local_items)
        msg = (
            f"Metadata enrichment: {len(items)} papers scanned · {already_complete} complete · "
            f"{len(targets)} searched · {len(updated)} enriched · {len(failed)} failed"
        )
        if skipped_local:
            msg += f" · {skipped_local} local/manuscript skipped"
        return jsonify(
            ok=True,
            checked=len(targets),
            updated=len(updated),
            already_complete=already_complete,
            skipped_local=skipped_local,
            conflict_retried=0,
            conflict_resolved=0,
            failed=len(failed),
            items=updated,
            unchanged=unchanged,
            failures=failed,
            message=msg,
        )
    except Exception as exc:
        try:
            with open(BASE_DIR / "agent.log", "a", encoding="utf-8") as f:
                f.write("\nMETADATA ENRICHMENT ERROR\n" + traceback.format_exc() + "\n")
        except Exception:
            pass
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


def _norm_title(v):
    """Canonical title normalization shared by Watch dedupe and paper identity helpers."""
    import re
    return re.sub(r'[^a-z0-9]+', ' ', str(v or '').lower()).strip()

def _norm_doi(v):
    x=str(v or '').strip().lower()
    for p in ('https://doi.org/','http://doi.org/','doi:'):
        if x.startswith(p): x=x[len(p):]
    return x.strip()

def _paper_identity(row):
    """Stable internal identity. Zotero key is a locator, not the scholarly identity."""
    import re
    doi=_norm_doi(row.get('doi'))
    if doi: return 'doi:'+doi
    blob=' '.join(str(row.get(k) or '') for k in ('url','extra'))
    m=re.search(r'arxiv(?:\.org/(?:abs|pdf)/|:)\s*([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?)',blob,re.I)
    if m: return 'arxiv:'+re.sub(r'v\d+$','',m.group(1).lower())
    m=re.search(r'pmcid?\s*[:=]?\s*(PMC\d+|\d+)',blob,re.I)
    if m: return 'pmid:'+m.group(1).lower()
    title=_norm_title(row.get('title'))
    year=str(row.get('year') or '')
    return 'fp:'+hashlib.sha256((title+'|'+year).encode('utf-8')).hexdigest()[:24]

def _sync_paper_registry(cache=None):
    cache=cache or _read_dashboard_cache(); old=_json_read(PAPER_REGISTRY_FILE,{})
    reg={}
    for key,row in (cache.get('items') or {}).items():
        pid=row.get('paper_id') or _paper_identity(row); prev=old.get(pid,{}); analyses=dict(prev.get('analyses') or {})
        if row.get('card'): analyses['research_card']={'status':'available','evidence_level':(row.get('card') or {}).get('evidence_level','full_text')}
        else: analyses.pop('research_card',None)
        card=row.get('card') or {}; classifications={k:card.get(k) for k in ('paper_type','research_area','methodology','citation_role') if card.get(k)}
        reg[pid]={'paper_id':pid,'zotero_key':key,'zotero_keys':row.get('zotero_keys') or [key],
                  'duplicate_count':int(row.get('duplicate_count') or 1),'action_key':row.get('action_key') or key,
                  'title':row.get('title',''),'year':row.get('year',''),'doi':_norm_doi(row.get('doi')),
                  'has_pdf':bool(row.get('has_pdf')),'has_card':bool(row.get('card')),'collection_keys':row.get('collection_keys') or [],
                  'authors':row.get('authors') or [],'tags':row.get('tags') or [],
                  'classifications':classifications,'analyses':analyses,'updated_at':datetime.now().isoformat(timespec='seconds')}
    _json_write(PAPER_REGISTRY_FILE,reg); return reg

def _comparison_set_id(paper_ids):
    raw='|'.join(sorted(set(paper_ids)))
    return 'cmp_'+hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]

def _clean_compare_text(v):
    import re, html as _html
    x=str(v or '')
    x=re.sub(r'<br\s*/?>','\n',x,flags=re.I)
    x=x.replace('\\<','<').replace('\\>','>')
    x=re.sub(r'^\s*---+\s*$','',x,flags=re.M)
    x=re.sub(r'\n{3,}','\n\n',x)
    return _html.unescape(x).strip()

def _comparison_card_excerpt(card):
    if not isinstance(card, dict):
        return ''
    lines = []
    for field, lbl in (
        ('quick_meta', 'Quick Meta'),
        ('keywords', 'Keywords'),
        ('problem', 'Problem'),
        ('approach', 'Approach'),
        ('results', 'Results'),
        ('limitations', 'Limitations'),
    ):
        val = str(card.get(field) or '').strip()
        if val:
            lines.append(f'{lbl}: {val[:1000]}')
    return '\n'.join(lines)


def _comparison_evidence_level(row):
    if _comparison_card_excerpt(row.get('card')):
        return 'research_card'
    if str(row.get('abstract') or '').strip():
        return 'abstract'
    return 'metadata'


def _comparison_sources(rows):
    return [
        {
            'n': i + 1,
            'key': r['key'],
            'paper_id': r['paper_id'],
            'title': r['title'],
            'year': r['year'],
            'evidence': r.get('evidence') or ('abstract' if r.get('abstract') else 'metadata'),
        }
        for i, r in enumerate(rows)
    ]


def _serialize_comparison_response(cid, rec, version_num=None, cached=True):
    versions = rec.get('versions') or []
    if not versions:
        return None
    if version_num is None:
        v_idx = len(versions) - 1
    else:
        try:
            v_idx = max(0, min(len(versions) - 1, int(version_num) - 1))
        except Exception:
            v_idx = len(versions) - 1
    v = versions[v_idx]
    version_meta = [
        {
            'version': i + 1,
            'created_at': ver.get('created_at', ''),
            'model': ver.get('model', ''),
            'provider': ver.get('provider', ''),
            'evidence_mode': ver.get('evidence_mode', 'abstract'),
        }
        for i, ver in enumerate(versions)
    ]
    label = rec.get('label') or (v.get('result') or {}).get('label') or 'Paper comparison'
    result = dict(v.get('result') or {})
    if label:
        result['label'] = label
    return {
        'ok': True,
        'id': cid,
        'label': label,
        'cached': cached,
        'version': v_idx + 1,
        'version_count': len(versions),
        'versions': version_meta,
        'created_at': v.get('created_at', ''),
        'evidence_mode': v.get('evidence_mode', 'abstract'),
        'llm_provider': v.get('provider', ''),
        'llm_model': v.get('model', ''),
        'result': result,
        'sources': v.get('sources') or [],
        'gemini_calls': 0,
    }


def _cleanup_comparison_registry_refs(cid):
    try:
        reg = _json_read(PAPER_REGISTRY_FILE, {})
        changed = False
        for p in reg.values():
            comps = ((p.get('analyses') or {}).get('comparisons')) if isinstance(p, dict) else None
            if isinstance(comps, list) and cid in comps:
                p['analyses']['comparisons'] = [x for x in comps if x != cid]
                changed = True
        if changed:
            _json_write(PAPER_REGISTRY_FILE, reg)
    except Exception:
        pass


@app.get('/library/comparisons')
def comparison_history():
    db = _json_read(COMPARISONS_FILE, {})
    rows = []
    for cid, c in db.items():
        versions = c.get('versions') or []
        rows.append({
            'id': cid,
            'label': c.get('label') or 'Paper comparison',
            'paper_count': len(c.get('paper_ids') or []),
            'updated_at': c.get('updated_at'),
            'version_count': len(versions),
            'latest_version': len(versions),
        })
    rows.sort(key=lambda x: x.get('updated_at') or '', reverse=True)
    return jsonify(ok=True, comparisons=rows)


@app.post('/library/comparison-match')
def comparison_match():
    """Check whether a selected paper set already has a saved comparison. Never calls the Primary LLM."""
    data = request.get_json(silent=True) or {}
    keys = list(dict.fromkeys(str(k) for k in (data.get('item_keys') or []) if str(k)))
    if len(keys) < 2 or len(keys) > 5:
        return jsonify(ok=True, matched=False)
    cache = _read_dashboard_cache()
    _sync_paper_registry(cache)
    paper_ids = []
    for key in keys:
        row = (cache.get('items') or {}).get(key)
        if not row:
            return jsonify(ok=True, matched=False)
        paper_ids.append(_paper_identity(row))
    cid = _comparison_set_id(paper_ids)
    c = _json_read(COMPARISONS_FILE, {}).get(cid)
    if not c or not (c.get('versions') or []):
        return jsonify(ok=True, matched=False, id=cid)
    return jsonify(ok=True, matched=True, id=cid, label=c.get('label') or 'Paper comparison', version=len(c.get('versions') or []))


@app.get('/library/comparison/<cid>')
def comparison_get(cid):
    c = _json_read(COMPARISONS_FILE, {}).get(cid)
    if not c:
        return jsonify(ok=False, message='Comparison not found'), 404
    ver_arg = request.args.get('version')
    payload = _serialize_comparison_response(cid, c, version_num=ver_arg, cached=True)
    if not payload:
        return jsonify(ok=False, message='Comparison has no saved result'), 404
    return jsonify(payload)


@app.patch('/library/comparison/<cid>')
def comparison_rename(cid):
    data = request.get_json(silent=True) or {}
    new_label = re.sub(r'\s+', ' ', str(data.get('label') or data.get('title') or '')).strip()[:120]
    if not new_label:
        return jsonify(ok=False, message='Title is required'), 400
    db = _json_read(COMPARISONS_FILE, {})
    rec = db.get(cid)
    if not rec:
        return jsonify(ok=False, message='Comparison not found'), 404
    rec['label'] = new_label
    rec['updated_at'] = datetime.now().isoformat(timespec='seconds')
    for ver in rec.get('versions') or []:
        if isinstance(ver, dict) and isinstance(ver.get('result'), dict):
            ver['result']['label'] = new_label
    db[cid] = rec
    _json_write(COMPARISONS_FILE, db)
    return jsonify(ok=True, id=cid, label=new_label, message='Comparison renamed')


@app.delete('/library/comparison/<cid>')
def comparison_delete(cid):
    db = _json_read(COMPARISONS_FILE, {})
    if cid not in db:
        return jsonify(ok=False, message='Comparison not found'), 404
    db.pop(cid, None)
    _json_write(COMPARISONS_FILE, db)
    _cleanup_comparison_registry_refs(cid)
    return jsonify(ok=True, id=cid, message='Comparison deleted')


@app.delete('/library/comparison/<cid>/version/<int:version>')
def comparison_delete_version(cid, version):
    db = _json_read(COMPARISONS_FILE, {})
    rec = db.get(cid)
    if not rec:
        return jsonify(ok=False, message='Comparison not found'), 404
    versions = list(rec.get('versions') or [])
    idx = int(version) - 1
    if idx < 0 or idx >= len(versions):
        return jsonify(ok=False, message='Version not found'), 404
    versions.pop(idx)
    if not versions:
        db.pop(cid, None)
        _json_write(COMPARISONS_FILE, db)
        _cleanup_comparison_registry_refs(cid)
        return jsonify(ok=True, id=cid, deleted_comparison=True, remaining_versions=0, message='Comparison deleted')
    rec['versions'] = versions
    rec['updated_at'] = datetime.now().isoformat(timespec='seconds')
    db[cid] = rec
    _json_write(COMPARISONS_FILE, db)
    return jsonify(ok=True, id=cid, deleted_comparison=False, remaining_versions=len(versions), message=f'Deleted v{version}')


def _roadmap_sources(papers):
    return [
        {
            'index': p['index'],
            'key': p['key'],
            'title': p['title'],
            'year': p.get('year', ''),
            'doi': p.get('doi', ''),
            'evidence_level': p.get('evidence_level', 'metadata'),
            'has_pdf': bool(p.get('has_pdf')),
        }
        for p in papers
    ]


def _serialize_roadmap_response(rec, version_num=None, cached=True, cache=None):
    versions = rec.get('versions') or []
    if not versions:
        return None
    if version_num is None:
        v_idx = len(versions) - 1
    else:
        try:
            v_idx = max(0, min(len(versions) - 1, int(version_num) - 1))
        except Exception:
            v_idx = len(versions) - 1
    v = versions[v_idx]
    sources = v.get('sources') or []
    result = ensure_roadmap_compat(v.get('result') or {}, sources)
    # Apply canonical title from DB record if user renamed it.
    if rec.get('title'):
        result['title'] = rec['title']
    raw_miles = rec.get('milestones') or []
    try:
        lib_cache = cache if isinstance(cache, dict) else _read_dashboard_cache()
        items_map = (lib_cache.get('items') or {}) if isinstance(lib_cache, dict) else {}
        lib_dois = {str(r.get('doi') or '').strip().lower() for r in items_map.values() if r.get('doi')}
        lib_titles = {str(r.get('title') or '').strip() for r in items_map.values() if r.get('title')}
        milestones = _openalex_deduplicate_milestones(
            raw_miles,
            library_dois=lib_dois,
            library_titles=lib_titles,
            seed_count=len(rec.get('paper_keys') or []) or None,
        )
    except Exception:
        milestones = _openalex_deduplicate_milestones(raw_miles, seed_count=len(rec.get('paper_keys') or []) or None)
    version_meta = [
        {
            'version': i + 1,
            'created_at': ver.get('created_at', ''),
            'model': ver.get('model', ''),
            'provider': ver.get('provider', ''),
        }
        for i, ver in enumerate(versions)
    ]
    return {
        'ok': True,
        'id': rec['id'],
        'scope_key': rec.get('scope_key', ''),
        'title': rec.get('title') or result.get('title') or 'Research Roadmap',
        'paper_keys': rec.get('paper_keys') or [],
        'cached': cached,
        'version': v_idx + 1,
        'version_count': len(versions),
        'versions': version_meta,
        'created_at': v.get('created_at', ''),
        'model': v.get('model', ''),
        'provider': v.get('provider', ''),
        'result': result,
        'sources': sources,
        'milestones': milestones,
        'svg': roadmap_to_svg(result, sources),
        'markdown': roadmap_to_markdown(result, sources, milestones),
    }


@app.get('/library/roadmaps')
def roadmap_history():
    try:
        return jsonify(ok=True, roadmaps=list_roadmaps())
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.post('/library/roadmap')
def roadmap_create():
    data = request.get_json(silent=True) or {}
    item_keys = data.get('item_keys') or None
    collection_key = str(data.get('collection_key') or '').strip() or None
    include_sub = bool(data.get('include_subcollections', True))
    force = bool(data.get('force', False))
    custom_title = str(data.get('title') or '').strip()
    cache = _read_dashboard_cache()
    try:
        papers = collect_roadmap_papers(
            cache,
            item_keys=item_keys,
            collection_key=collection_key,
            include_subcollections=include_sub,
        )
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    scope_key = f'col:{collection_key}' if (collection_key and not item_keys) else ''
    paper_keys = [p['key'] for p in papers if p.get('key')]
    rid = compute_roadmap_id(paper_keys, scope_key=scope_key)
    existing = get_roadmap(rid)
    if existing and existing.get('versions') and not force:
        payload = _serialize_roadmap_response(existing, cached=True, cache=cache)
        return jsonify(payload)

    scope_label = custom_title
    if not scope_label and collection_key:
        def _find_col_name(nodes):
            for n in nodes or []:
                if n.get('key') == collection_key:
                    return str(n.get('name') or '')
                hit = _find_col_name(n.get('children') or [])
                if hit:
                    return hit
            return ''
        scope_label = _find_col_name(cache.get('tree') or [])
    fallback_title = custom_title or scope_label or 'Research Roadmap'
    lang = read_settings().get('output_language', 'english')

    def _run_roadmap(progress):
        progress('cohesion', f'Analyzing cohesion across {len(papers)} papers...')
        cohesion_hint = None
        try:
            cohesion_hint = compute_pairwise_cohesion(paper_keys)
        except Exception:
            cohesion_hint = None
        progress('synthesizing', f'Synthesizing roadmap ({len(papers)} papers)...')
        prompt = build_roadmap_prompt(papers, scope_label=fallback_title, output_language=lang, cohesion_hint=cohesion_hint)
        raw_out, used_side, used_model = _llm_router().generate_for_task('roadmap', prompt, expect_json=True)
        result = parse_and_validate_roadmap(raw_out, papers, fallback_title=fallback_title)
        sources = _roadmap_sources(papers)
        now = datetime.now().isoformat(timespec='seconds')
        entry = {
            'created_at': now,
            'provider': used_side,
            'model': used_model,
            'result': result,
            'sources': sources,
        }
        save_roadmap_version(rid, scope_key, result.get('title') or fallback_title, paper_keys, entry)
        rec = get_roadmap(rid)
        return _serialize_roadmap_response(rec, cached=False, cache=cache)

    try:
        payload = _task_queue.track_job(
            'roadmap',
            f'Roadmap: {fallback_title[:48]} ({len(papers)} papers)',
            _run_roadmap,
            meta={'roadmap_id': rid, 'paper_count': len(papers)},
            result_summary=lambda p: f"Roadmap v{p.get('version', 1)} ({len(p.get('sources') or [])} papers)",
        )
        return jsonify(payload)
    except Exception as exc:
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nROADMAP ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}', message=f'Roadmap generation failed: {exc}'), 500


@app.get('/library/roadmap/<rid>')
def roadmap_get(rid):
    rec = get_roadmap(rid)
    if not rec:
        return jsonify(ok=False, message='Roadmap not found'), 404
    ver_arg = request.args.get('version')
    payload = _serialize_roadmap_response(rec, version_num=ver_arg, cached=True)
    if not payload:
        return jsonify(ok=False, message='Roadmap has no saved versions'), 404
    return jsonify(payload)


@app.patch('/library/roadmap/<rid>')
def roadmap_rename(rid):
    data = request.get_json(silent=True) or {}
    new_title = re.sub(r'\s+', ' ', str(data.get('title') or data.get('label') or '')).strip()[:120]
    if not new_title:
        return jsonify(ok=False, message='Title is required'), 400
    rec = rename_roadmap(rid, new_title)
    if not rec:
        return jsonify(ok=False, message='Roadmap not found'), 404
    return jsonify(ok=True, id=rid, title=rec['title'], message='Roadmap renamed')


@app.delete('/library/roadmap/<rid>')
def roadmap_delete(rid):
    ok = delete_roadmap(rid)
    if not ok:
        return jsonify(ok=False, message='Roadmap not found'), 404
    return jsonify(ok=True, id=rid, message='Roadmap deleted')


@app.delete('/library/roadmap/<rid>/version/<int:version>')
def roadmap_delete_version(rid, version):
    res = delete_roadmap_version(rid, version)
    if res is None:
        return jsonify(ok=False, message='Roadmap not found'), 404
    if res.get('error'):
        return jsonify(ok=False, message=res['error']), 404
    return jsonify(
        ok=True,
        id=rid,
        deleted_roadmap=bool(res.get('deleted_roadmap')),
        remaining_versions=int(res.get('remaining_versions') or 0),
        message='Roadmap deleted' if res.get('deleted_roadmap') else f'Deleted v{version}',
    )


@app.post('/library/roadmap/<rid>/milestones')
def roadmap_milestones_scan(rid):
    rec = get_roadmap(rid)
    if not rec:
        return jsonify(ok=False, message='Roadmap not found'), 404
    data = request.get_json(silent=True) or {}
    min_overlap = max(2, min(10, int(data.get('min_overlap', 2) or 2)))
    limit = max(1, min(25, int(data.get('limit', 12) or 12)))
    try:
        cache = _read_dashboard_cache()
        found = scan_roadmap_milestones(rec, cache, min_overlap=min_overlap, limit=limit)
        rec = get_roadmap(rid)
        payload = _serialize_roadmap_response(rec, cached=True, cache=cache) or {}
        return jsonify(
            ok=True,
            id=rid,
            milestones=payload.get('milestones', found),
            markdown=payload.get('markdown', ''),
            message=f'Found {len(payload.get("milestones", found))} missing milestone(s)',
        )
    except Exception as exc:
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nROADMAP MILESTONES ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.post("/knowledge/ask")
def knowledge_ask():
    data=request.get_json(silent=True) or {}; question=str(data.get("question") or "").strip()
    if not question:return jsonify(ok=False,message="Question is required"),400
    try:
        cache=_read_dashboard_cache(); top_k=min(8,max(1,int(data.get("top_k",6) or 6)))
        collection_key=str(data.get("collection_key") or "").strip() or None; include_subcollections=bool(data.get("include_subcollections",True))
        selected_keys=[str(k) for k in (data.get('item_keys') or []) if str(k)]
        work_cache=cache
        if selected_keys:
            keep=set(selected_keys); work_cache=dict(cache); work_cache['items']={k:v for k,v in (cache.get('items') or {}).items() if k in keep}; collection_key=None
        vec_scores={}
        try:
            _lcfg=_local_llm_cfg()
            _cand_keys=list((work_cache.get('items') or {}).keys())
            ensure_scope_embeddings(work_cache,candidate_keys=_cand_keys,local_llm_cfg=_lcfg)
            vec_scores=search_local_embeddings(question,candidate_keys=_cand_keys,limit=max(40,top_k*5),local_llm_cfg=_lcfg)
        except Exception:
            vec_scores={}
        rows,stats=knowledge_retrieve(work_cache,question,limit=top_k,collection_key=collection_key,include_subcollections=include_subcollections,vector_scores=vec_scores)
        if not rows:return jsonify(ok=True,answer="I could not find sufficiently relevant title/abstract evidence in the selected library scope.",sources=[],retrieved=0,gemini_calls=0,**stats)
        # Explicit author-only lookups are structured metadata queries. Do not ask the LLM to re-judge authorship.
        if stats.get('structured_only') and stats.get('author_filter'):
            def _anames(r):
                return [str(a.get('name') or ' '.join(x for x in (a.get('first',''),a.get('last','')) if x)).strip() for a in (r.get('authors') or []) if isinstance(a,dict)]
            lang=read_settings().get('output_language','english')
            who=stats.get('author_filter'); lines=[]
            for i,r in enumerate(rows,1):
                names='; '.join(x for x in _anames(r) if x)
                lines.append(f"[{i}] **{r.get('title','Untitled')}** ({r.get('year','')})" + (f" — {names}" if names else ''))
            if lang=='chinese': answer=f"在当前本地文献库范围内，按作者元数据匹配到 **{len(rows)}** 篇 {who} 的论文：\n\n"+'\n'.join(lines)
            else: answer=f"I found **{len(rows)}** paper(s) by {who} in the current library scope using author metadata:\n\n"+'\n'.join(lines)
            sources=[{"n":i+1,"key":r.get("key"),"title":r.get("title"),"year":r.get("year"),"evidence":"author metadata","relevance":100,"has_pdf":r.get("has_pdf"),"authors":r.get('authors') or []} for i,r in enumerate(rows)]
            return jsonify(ok=True,answer=answer,sources=sources,retrieved=len(rows),gemini_calls=0,**stats)
        # Conversation memory is deliberately compact: prior Q/A excerpts + cited keys/titles only.
        db=_knowledge_sessions_read(); sid=str(data.get('session_id') or '').strip(); session=db.get(sid)
        if not session:
            sid,session=_new_knowledge_session(question); db[sid]=session
        history=[]
        for t in (session.get('turns') or [])[-4:]:
            history.append({'question':str(t.get('question') or '')[:500],'answer':str(t.get('answer') or '')[:900],'cited_titles':t.get('cited_titles') or [],'cited_keys':t.get('cited_keys') or []})
        prompt=knowledge_build_prompt(question,rows,read_settings().get("output_language","english"),history=history)
        raw_answer,used_side,used_model=_llm_router().generate_for_task("knowledge_ask",prompt)
        answer=(raw_answer or "").strip()
        sources=[{"n":i+1,"key":r.get("key"),"title":r.get("title"),"year":r.get("year"),"evidence":r.get("evidence"),"relevance":r.get("relevance"),"has_pdf":r.get("has_pdf"),"authors":r.get("authors") or []} for i,r in enumerate(rows)]
        session['turns'].append({'ts':datetime.now().isoformat(timespec='seconds'),'question':question,'answer':answer,'cited_keys':[r['key'] for r in sources],'cited_titles':[r['title'] for r in sources],'scope':collection_key or 'library'})
        session['turns']=session['turns'][-30:]; session['updated_at']=datetime.now().isoformat(timespec='seconds')
        if len(session['turns'])==1:session['title']=question[:80]
        db[sid]=session; _knowledge_sessions_write(db)
        return jsonify(ok=True,answer=answer,sources=sources,retrieved=len(rows),session_id=sid,gemini_calls=(1 if used_side=='online' else 0),llm_provider=used_side,llm_model=used_model,**stats)
    except Exception as exc:
        try:
            with open(BASE_DIR/"agent.log","a",encoding="utf-8") as f:f.write("\\nKNOWLEDGE AGENT ERROR\\n"+traceback.format_exc()+"\\n")
        except Exception:pass
        return jsonify(ok=False,error=f"{type(exc).__name__}: {exc}"),500


@app.post('/library/compare')
def library_compare():
    data = request.get_json(silent=True) or {}
    keys = list(dict.fromkeys(str(k) for k in (data.get('item_keys') or []) if str(k)))
    force = bool(data.get('force', False))
    if len(keys) < 2 or len(keys) > 5:
        return jsonify(ok=False, message='Select 2 to 5 papers'), 400
    cache = _read_dashboard_cache()
    reg = _sync_paper_registry(cache)
    rows = []
    missing = []
    for key in keys:
        r = (cache.get('items') or {}).get(key)
        if not r:
            missing.append(key)
            continue
        card_ex = _comparison_card_excerpt(r.get('card'))
        ev = 'research_card' if card_ex else ('abstract' if str(r.get('abstract') or '').strip() else 'metadata')
        rows.append({
            'key': key,
            'paper_id': _paper_identity(r),
            'title': r.get('title', 'Untitled'),
            'year': r.get('year', ''),
            'doi': r.get('doi', ''),
            'has_pdf': bool(r.get('has_pdf')),
            'has_card': bool(card_ex),
            'evidence': ev,
            'research_card': card_ex if card_ex else '',
            'abstract': '' if card_ex else str(r.get('abstract') or '')[:5000],
        })
    if len(rows) < 2:
        return jsonify(
            ok=False,
            message=f'Only {len(rows)} of {len(keys)} selected papers are available in the Library cache',
            selected=len(keys),
            available=len(rows),
            missing_keys=missing,
            can_sync=True,
        ), 409
    cid = _comparison_set_id([r['paper_id'] for r in rows])
    db = _json_read(COMPARISONS_FILE, {})
    existing = db.get(cid)
    if existing and existing.get('versions') and not force:
        return jsonify(_serialize_comparison_response(cid, existing, cached=True))

    card_count = sum(1 for r in rows if r['evidence'] == 'research_card')
    if card_count == len(rows):
        evidence_mode = 'research_card'
    elif card_count > 0:
        evidence_mode = 'mixed'
    elif any(r['evidence'] == 'abstract' for r in rows):
        evidence_mode = 'abstract'
    else:
        evidence_mode = 'metadata'

    lang = read_settings().get('output_language', 'english')
    schema = {
        'label': '3-8 word memorable topic label',
        'overview': '2-4 sentence synthesis',
        'dimensions': [{'name': 'Research question', 'values': ['one value per paper']}],
        'methods': ['one concise paragraph per paper'],
        'results': ['one concise paragraph per paper'],
        'limitations': ['one concise paragraph per paper'],
        'takeaway': 'short practical takeaway',
    }
    instruction = (
        'Compare the supplied papers using ONLY the provided evidence for each paper '
        '(preferring structured Research Card excerpts when present, falling back to Abstract or Metadata-only). '
        'Respect each paper\'s stated evidence field and never imply full-text reading for Abstract or Metadata-only papers. '
        'Return JSON ONLY matching the supplied schema. '
        'The label must be a short memorable description of WHAT is being compared, never a date, folder name, or concatenation of titles. '
        'Keep prose compact. Do not emit Markdown headings, Markdown tables, HTML, <br>, horizontal rules, or raw LaTeX delimiters. '
        'Preserve ordinary scientific symbols such as %, <, >, ±, Greek letters, superscripts where possible. '
        'If evidence is absent say "Not stated in supplied evidence". '
        'dimensions must contain these names in order: Research question, Data / population, Method, Reported findings, Strengths, Limitations, Best use. '
        'Each dimensions.values array must have exactly one string per paper in input order.'
    )

    def _run_comparison(progress):
        progress('comparing', f'Comparing {len(rows)} papers ({evidence_mode.replace("_", " ")})...')
        prompt = (
            instruction
            + '\nOutput language: ' + str(lang)
            + '\nSCHEMA=' + json.dumps(schema, ensure_ascii=False)
            + '\nPAPERS=' + json.dumps(rows, ensure_ascii=False)
        )
        raw_out, used_side, used_model = _llm_router().generate_for_task('comparison', prompt, expect_json=True)
        raw = (raw_out or '').strip().replace('```json', '').replace('```', '').strip()
        try:
            result = json.loads(raw)
        except Exception:
            result = {
                'label': 'Focused paper comparison',
                'overview': _clean_compare_text(raw),
                'dimensions': [],
                'methods': [],
                'results': [],
                'limitations': [],
                'takeaway': '',
            }

        def clean(x):
            if isinstance(x, str):
                return _clean_compare_text(x)
            if isinstance(x, list):
                return [clean(v) for v in x]
            if isinstance(x, dict):
                return {k: clean(v) for k, v in x.items()}
            return x

        result = clean(result)
        label = (result.get('label') or 'Focused paper comparison')[:100]
        sources = _comparison_sources(rows)
        now = datetime.now().isoformat(timespec='seconds')
        rec = existing or {'id': cid, 'paper_ids': sorted(r['paper_id'] for r in rows), 'versions': []}
        rec['label'] = label
        rec['updated_at'] = now
        rec['versions'].append({
            'created_at': now,
            'provider': used_side,
            'model': used_model,
            'evidence_mode': evidence_mode,
            'result': result,
            'sources': sources,
        })
        db_latest = _json_read(COMPARISONS_FILE, {})
        db_latest[cid] = rec
        _json_write(COMPARISONS_FILE, db_latest)
        for r in rows:
            p = reg.get(r['paper_id'])
            if not p:
                p = {
                    'paper_id': r['paper_id'],
                    'zotero_key': r['key'],
                    'title': r['title'],
                    'year': r['year'],
                    'doi': _norm_doi(r.get('doi')),
                    'has_pdf': bool(r.get('has_pdf')),
                    'has_card': bool(r.get('has_card')),
                    'collection_keys': [],
                    'analyses': {},
                    'updated_at': now,
                }
                reg[r['paper_id']] = p
            p.setdefault('analyses', {}).setdefault('comparisons', [])
            if cid not in p['analyses']['comparisons']:
                p['analyses']['comparisons'].append(cid)
        _json_write(PAPER_REGISTRY_FILE, reg)
        payload = _serialize_comparison_response(cid, rec, cached=False)
        payload['gemini_calls'] = 1 if used_side == 'online' else 0
        return payload

    try:
        payload = _task_queue.track_job(
            'comparison',
            f'Comparison ({len(rows)} papers)',
            _run_comparison,
            meta={'comparison_id': cid, 'paper_count': len(rows)},
            result_summary=lambda p: f"Comparison v{p.get('version', 1)} ({len(p.get('sources') or [])} papers)",
        )
        return jsonify(payload)
    except Exception as exc:
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nCOMPARISON ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}', message=f'Comparison failed: {exc}'), 500

@app.get("/status")
def status():
    # Dashboard health check must be local-only. Never import the agent or call Zotero here.
    with _lock:
        s = dict(_state)
    router = _llm_router()
    heavy = router.active_heavy_info()
    return jsonify(ok=True, service="Literature Agent", version=SERVICE_VERSION, model=heavy["model"], provider=heavy["provider"], routing_mode=router.routing_mode(), roots=[], output_language=read_settings()["output_language"], accept_enrichment=_accept_bg_snapshot(), queue_summary=_task_queue.summary(), **s)


@app.get("/jobs/queue")
def jobs_queue():
    return jsonify(ok=True, **_task_queue.snapshot())


@app.post("/jobs/reorder")
def jobs_reorder():
    data = request.get_json(silent=True) or {}
    ordered_ids = data.get("ordered_ids")
    job_id = data.get("job_id")
    direction = data.get("direction")
    ok, msg = _task_queue.reorder(job_id=job_id, direction=direction, ordered_ids=ordered_ids)
    status_code = 200 if ok else (409 if "running" in msg.lower() else 400)
    return jsonify(ok=ok, message=msg, **_task_queue.snapshot()), status_code


@app.post("/jobs/cancel")
def jobs_cancel():
    data = request.get_json(silent=True) or {}
    job_id = str(data.get("job_id") or "").strip()
    if not job_id:
        return jsonify(ok=False, message="job_id is required", **_task_queue.snapshot()), 400
    ok, msg = _task_queue.cancel(job_id)
    status_code = 200 if ok else (409 if "running" in msg.lower() else 404)
    return jsonify(ok=ok, message=msg, **_task_queue.snapshot()), status_code


def _queue_response_payload(enq, started_msg, extra=None):
    job = enq.get("job") or {}
    queued = bool(enq.get("queued"))
    already = bool(enq.get("already_queued"))
    pos = int(enq.get("position") or 1)
    if already:
        msg = f"Already queued (#{pos})" if pos > 1 else "Already running"
    elif queued:
        msg = f"Queued (#{pos})"
    else:
        msg = started_msg
    payload = {
        "ok": True,
        "message": msg,
        "job_id": job.get("id", ""),
        "queued": queued,
        "already_queued": already,
        "position": pos,
    }
    if extra:
        payload.update(extra)
    return payload


@app.get("/library")
def library():
    x=_read_dashboard_cache()
    return jsonify(ok=True,total=x.get('total',0),summarized=x.get('summarized',0),pending=x.get('pending',0),no_pdf=x.get('no_pdf',0),cached=True,syncing=_cache_syncing)

@app.post("/scan")
def scan():
    enq = _enqueue_analysis_job("scan")
    return jsonify(_queue_response_payload(enq, "Full library scan started"))

@app.post("/process")
def process():
    data = request.get_json(silent=True) or {}
    key = data.get("item_key")
    force = bool(data.get("force", False))
    if not key:
        return jsonify(ok=False, message="item_key is required"), 400
    cache=_read_dashboard_cache(); key=_resolve_cached_key(cache,key,prefer_pdf=True)
    mode = "resummarize" if force else "process"
    enq = _enqueue_analysis_job(mode, key, force)
    return jsonify(_queue_response_payload(enq, f"{mode} started", {"item_key": key}))

@app.post("/process/manual")
def process_manual():
    """Explicit Paper View analysis using the local SQLite library and PDF storage."""
    data = request.get_json(silent=True) or {}
    requested = str(data.get("item_key") or "").strip()
    force = bool(data.get("force", False))
    if not requested:
        return jsonify(ok=False, message="item_key is required"), 400
    lib = _lib()
    item = lib.get_item(requested)
    if not item:
        return jsonify(ok=False, message="Paper is not available in the local library."), 404
    pdf = lib.get_primary_pdf(requested)
    if not pdf and not str(item.get("pmcid") or "").strip():
        return jsonify(ok=False, message="No local PDF attachment or PMCID is available for this paper."), 409
    mode = 'resummarize' if force else 'manual_process'
    enq = _enqueue_analysis_job(mode, requested, force)
    return jsonify(_queue_response_payload(enq, "Manual analysis started", {"item_key": requested, "requested_key": requested, "force": force}))


@app.post("/process/abstract")
def process_abstract():
    """Create an explicitly abstract-based Research Card. PDF and filing are not prerequisites."""
    data=request.get_json(silent=True) or {}
    requested=str(data.get("item_key") or "").strip()
    if not requested: return jsonify(ok=False,message="item_key is required"),400
    cache=_read_dashboard_cache(); canonical=(cache.get('aliases') or {}).get(requested,requested); row=(cache.get('items') or {}).get(canonical)
    if not row: return jsonify(ok=False,message="Paper is not available in the Library cache. Sync Library and retry."),404
    if len(str(row.get('abstract') or '').strip()) < 80: return jsonify(ok=False,message="No usable abstract is available for this paper."),409
    key=_resolve_cached_key(cache,canonical,prefer_pdf=False)
    enq = _enqueue_analysis_job('abstract_process', key, False)
    return jsonify(_queue_response_payload(enq, "Abstract analysis started", {"item_key": key}))

@app.get("/item/<item_key>/card")
def item_card(item_key):
    x=_read_dashboard_cache(); row=(x.get('items') or {}).get(item_key)
    if row: return jsonify(ok=True,item_key=item_key,title=row.get('title','Untitled'),year=row.get('year',''),published=row.get('published',''),date_added=row.get('date_added',''),card=row.get('card'),cached=True)
    return jsonify(ok=False,message='Item not cached yet'),404

@app.get("/item/<item_key>/details")
def item_details(item_key):
    x=_read_dashboard_cache(); row=(x.get('items') or {}).get(item_key)
    if not row: return jsonify(ok=False,message='Item not cached yet'),404
    paths={}
    def walk(nodes,prefix=[]):
        for n in nodes or []:
            pp=prefix+[n.get('name','')]; paths[n.get('key')]=' -> '.join(pp); walk(n.get('children') or [],pp)
    walk(x.get('tree') or [])
    locs=[paths.get(k,k) for k in row.get('collection_keys',[]) if k in paths]
    fields=('key','title','year','published','date_added','journal','doi','pmid','pmcid','pmc_url','arxiv_id','url','abstract','doc_type','user_notes','summarized','has_pdf','authors','tags')
    return jsonify(ok=True,item={k:row.get(k) for k in fields},locations=locs,has_card=bool(row.get('card')))

@app.get('/item/<item_key>/memory')
def item_memory(item_key):
    """One simple Paper view over local library facts + Agent memory. No LLM calls."""
    x=_read_dashboard_cache(); row=(x.get('items') or {}).get(item_key)
    if not row:return jsonify(ok=False,message='Item not cached yet'),404
    reg=_sync_paper_registry(x); pid=_paper_identity(row); mem=reg.get(pid,{})
    paths={}
    def walk(nodes,prefix=[]):
        for n in nodes or []:
            pp=prefix+[n.get('name','')]; paths[n.get('key')]=' -> '.join(pp); walk(n.get('children') or [],pp)
    walk(x.get('tree') or [])
    locs=[paths.get(k,k) for k in row.get('collection_keys',[]) if k in paths]
    try: inbox_key=_lib().get_inbox_key(read_settings())
    except Exception: inbox_key=None
    in_inbox=bool(inbox_key and inbox_key in set(row.get('collection_keys') or []))
    comparisons=[]; cdb=_json_read(COMPARISONS_FILE,{})
    for cid in (mem.get('analyses') or {}).get('comparisons',[]) or []:
        c=cdb.get(cid)
        if c: comparisons.append({'id':cid,'label':c.get('label') or 'Paper comparison','versions':len(c.get('versions') or [])})
    related_count=0
    try:
        rdb=_json_read(RELATED_RESULTS_FILE,{})
        for rec in rdb.values() if isinstance(rdb,dict) else []:
            if str(rec.get('paper_id') or '')==pid or str(rec.get('item_key') or '')==item_key:
                related_count=max(related_count,len(rec.get('related') or []))
    except Exception: pass
    has_pdf=bool(row.get('has_pdf')); card=row.get('card') or {}; has_card=bool(card); abstract_ok=len(str(row.get('abstract') or '').strip())>=80
    pmcid_val=normalize_pmcid(row.get('pmcid') or '')
    pmc_url_val=str(row.get('pmc_url') or pmc_article_url(pmcid_val))
    evidence_level=str(card.get('evidence_level') or ('full_text' if has_card else 'none'))
    abstract_card=has_card and evidence_level=='abstract'
    if abstract_card and has_pdf: next_action={'kind':'upgrade','label':'Upgrade Card','reason':'Full PDF is available. Upgrade the Abstract Card when you want full-text evidence.'}
    elif not has_card and has_pdf: next_action={'kind':'analyze','label':'Analyze','reason':'PDF is ready for a full Research Card.'}
    elif not has_card and pmcid_val: next_action={'kind':'analyze','label':'Analyze (PMC XML)','reason':'No PDF attached yet; PMC full-text XML can be fetched for a Research Card.'}
    elif not has_card and abstract_ok: next_action={'kind':'analyze_abstract','label':'Analyze Abstract','reason':'No PDF yet. You can still make an Abstract Card.'}
    elif not has_pdf: next_action={'kind':'find_pdf','label':'Find PDF','reason':'Source PDF is missing.'}
    elif in_inbox: next_action={'kind':'file','label':'File paper','reason':'Analysis is ready; choose where this paper belongs.'}
    else: next_action={'kind':'ready','label':'Ready','reason':'This paper is ready.'}
    # Filing stays a useful next step even after a card exists.
    if has_card and in_inbox and not (abstract_card and has_pdf): next_action={'kind':'file','label':'File paper','reason':'Card is ready. Choose where this paper belongs.'}
    activity=[]
    if has_card: activity.append({'type':'research_card','label':('Abstract Card' if abstract_card else ('PMC XML Research Card' if evidence_level=='full_text_xml' else 'Full Research Card'))})
    if related_count: activity.append({'type':'related','label':f'Related Papers · {related_count} found'})
    if comparisons: activity.append({'type':'comparison','label':f'Used in {len(comparisons)} saved comparison'+('s' if len(comparisons)!=1 else '')})
    if not has_pdf: activity.append({'type':'pdf','label':'PDF still needed'})
    if in_inbox: activity.append({'type':'filing','label':'Needs filing'})
    if not in_inbox and locs: activity.append({'type':'filing','label':'Filed · '+ ' · '.join(locs[:2])})
    filing_recs = parse_filing_recommendations(
        (row.get('card') or {}).get('recommended_collection') or '',
        existing_catalog=_lib().collection_catalog(read_settings()),
    )
    return jsonify(ok=True,paper_id=pid,item={
        'key':item_key,'title':row.get('title','Untitled'),'year':row.get('year',''),'published':row.get('published',''),
        'date_added':row.get('date_added',''),'doi':row.get('doi',''),'url':row.get('url',''),'abstract':row.get('abstract',''),
        'authors':row.get('authors') or [],'tags':row.get('tags') or [],'journal':row.get('journal',''),'pmid':row.get('pmid',''),'pmcid':pmcid_val,'pmc_url':pmc_url_val,'arxiv_id':row.get('arxiv_id',''),'doc_type':normalize_doc_type(row.get('doc_type') or 'published'),'user_notes':row.get('user_notes',''),
        'has_pdf':has_pdf,'has_card':has_card,'card_evidence':evidence_level,'locations':locs,'in_inbox':in_inbox,
        'classifications':mem.get('classifications') or {},'card':row.get('card'),'zotero_keys':row.get('zotero_keys') or [item_key],'duplicate_count':int(row.get('duplicate_count') or 1)
    },activity=activity,comparisons=comparisons,related_count=related_count,next_action=next_action,filing_recommendations=filing_recs)

@app.get('/library/tags')
def library_tags():
    """All Zotero tags currently visible in the managed Library. No LLM calls."""
    cache=_read_dashboard_cache(); vals=set()
    for row in (cache.get('items') or {}).values():
        for t in row.get('tags') or []:
            v=str(t.get('tag') if isinstance(t,dict) else t or '').strip()
            if v: vals.add(v)
    return jsonify(ok=True,tags=sorted(vals,key=str.lower))

@app.post('/item/<item_key>/tag')
def item_tag_update(item_key):
    """Add or remove a local tag in SQLite item_tags."""
    data = request.get_json(silent=True) or {}
    tag = str(data.get('tag') or '').strip()
    action = str(data.get('action') or 'add').lower()
    if not tag:
        return jsonify(ok=False, message='Tag is required'), 400
    if action not in ('add', 'remove'):
        return jsonify(ok=False, message='Action must be add or remove'), 400
    try:
        lib = _lib()
        tags = lib.add_tag(item_key, tag) if action == 'add' else lib.remove_tag(item_key, tag)
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, action=action, tag=tag, tags=tags, updated_records=1)
    except KeyError:
        return jsonify(ok=False, message='Paper not found in local library'), 404
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.get('/library/needs-attention')
def library_needs_attention():
    """Small actionable queue. Each paper appears under its single next step."""
    x = _read_dashboard_cache()
    try:
        inbox_key = _lib().get_inbox_key(read_settings())
    except Exception:
        inbox_key = None
    groups = {'pdf': [], 'analysis': [], 'filing': [], 'upgrade': []}
    for key, r in (x.get('items') or {}).items():
        card = r.get('card') or {}
        has_card = bool(card)
        has_pdf = bool(r.get('has_pdf'))
        base = {'key': key, 'title': r.get('title', 'Untitled'), 'year': r.get('year', ''), 'has_pdf': has_pdf, 'has_card': has_card}
        if not has_pdf:
            groups['pdf'].append(base)
        elif has_card and str(card.get('evidence_level') or '') == 'abstract':
            groups['upgrade'].append(base)
        elif not has_card:
            groups['analysis'].append(base)
        elif inbox_key and inbox_key in set(r.get('collection_keys') or []):
            groups['filing'].append(base)
    for rows in groups.values():
        rows.sort(key=lambda z: z['title'].lower())
    unique = set()
    for rows in groups.values():
        for r in rows:
            unique.add(r['key'])
    return jsonify(ok=True, count=len(unique), groups=groups, counts={k: len(v) for k, v in groups.items()})


@app.get('/library/needs-filing')
def library_needs_filing():
    x = library_needs_attention().get_json()
    rows = (x.get('groups') or {}).get('filing') or []
    return jsonify(ok=True, count=len(rows), items=rows)


@app.get("/collections")
def collections():
    try:
        return jsonify(ok=True, collections=_lib().collection_catalog(read_settings()))
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.get("/library/tree")
def library_tree():
    x = _read_dashboard_cache()
    return jsonify(ok=True, tree=x.get('tree', []), cached=True, syncing=False, updated_at=x.get('updated_at'))


@app.get("/item/<item_key>/locations")
def item_locations(item_key):
    x = _read_dashboard_cache()
    row = (x.get('items') or {}).get(item_key)
    if not row:
        return jsonify(ok=False, message='Item not found'), 404
    keys = row.get('collection_keys', [])
    try:
        inbox_key = _lib().get_inbox_key(read_settings())
    except Exception:
        inbox_key = None
    return jsonify(ok=True, item_key=item_key, collection_keys=keys, in_inbox=bool(inbox_key and inbox_key in keys), cached=True)


@app.post("/filing")
def filing():
    data = request.get_json(silent=True) or {}
    item_key = data.get("item_key")
    selected = list(dict.fromkeys(data.get("collection_keys") or []))
    remove_inbox = bool(data.get("remove_inbox", False))
    if not item_key:
        return jsonify(ok=False, message="item_key is required"), 400
    try:
        final_cols = _lib().set_item_collections(item_key, selected, remove_inbox=remove_inbox, settings=read_settings())
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message="Paper locations updated", collection_keys=final_cols, updated_records=1, cache_updated=True)
    except KeyError:
        return jsonify(ok=False, message="Item not found"), 404
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/collections/create")
def create_collection():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()
    parent = data.get("parent_key") or None
    role = str(data.get("role") or "").strip()
    if not name:
        return jsonify(ok=False, message="Folder name is required"), 400
    try:
        created = _lib().create_collection(name, parent_key=parent, role=role)
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message=f"Created folder: {name}", key=created["key"], collection=created)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/collections/create-path")
def create_collection_path():
    data = request.get_json(silent=True) or {}
    raw = str(data.get("path") or "").strip()
    if not raw:
        return jsonify(ok=False, message="Folder path is required"), 400
    try:
        res = _lib().create_collection_path(raw, settings=read_settings())
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message=f"Ready: {res['path']}", key=res['key'], path=res['path'])
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f"{type(exc).__name__}: {exc}"), 500


@app.post('/collections/rename')
def rename_collection():
    data = request.get_json(silent=True) or {}
    key = str(data.get('key') or '')
    name = str(data.get('name') or '').strip()
    if not key or not name:
        return jsonify(ok=False, message='Folder key and new name are required'), 400
    try:
        _lib().rename_collection(key, name)
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message=f'Renamed to {name}')
    except KeyError:
        return jsonify(ok=False, message='Folder not found'), 404
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.delete('/collections/<collection_key>')
def delete_collection_api(collection_key):
    """Safely delete a folder without deleting papers; orphaned papers move to Inbox."""
    try:
        res = _lib().delete_collection(collection_key, settings=read_settings())
        _refresh_dashboard_snapshot()
        moved = len(res.get('moved_to_inbox') or [])
        msg = f"Deleted folder ({len(res['deleted_keys'])} removed)"
        if moved:
            msg += f" · moved {moved} paper(s) to Inbox"
        return jsonify(ok=True, message=msg, **res)
    except KeyError:
        return jsonify(ok=False, message='Folder not found'), 404
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


# ============================================================
# LOCAL-FIRST LIBRARY CRUD & PDF ENDPOINTS
# ============================================================

@app.post('/library/add')
def library_add_item():
    """Add a paper via DOI / arXiv ID / PMCID / PMID lookup or manual fields, with optional OA PDF fetch."""
    data = request.get_json(silent=True) or {}
    raw_id = str(data.get('identifier') or '').strip()
    doi = normalize_doi(data.get('doi') or '')
    arxiv_id = normalize_arxiv(data.get('arxiv_id') or '')
    pmid = normalize_pmid(data.get('pmid') or '')
    pmcid = normalize_pmcid(data.get('pmcid') or '')
    if raw_id:
        parsed = parse_identifier(raw_id)
        doi = doi or parsed.get('doi', '')
        arxiv_id = arxiv_id or parsed.get('arxiv_id', '')
        pmid = pmid or parsed.get('pmid', '')
        pmcid = pmcid or parsed.get('pmcid', '')

    fetch_meta = bool(data.get('fetch_metadata', bool(doi or arxiv_id or pmid or pmcid)))
    auto_pdf = bool(data.get('fetch_pdf', False))
    collection_keys = data.get('collection_keys') or []
    tags = data.get('tags') or []

    meta = {
        'title': str(data.get('title') or '').strip(),
        'authors': data.get('authors') or [],
        'year': str(data.get('year') or '').strip(),
        'published': str(data.get('published') or '').strip(),
        'journal': str(data.get('journal') or '').strip(),
        'doi': doi,
        'arxiv_id': arxiv_id,
        'pmid': pmid,
        'pmcid': pmcid,
        'url': str(data.get('url') or '').strip(),
        'abstract': str(data.get('abstract') or '').strip(),
        'user_notes': str(data.get('user_notes') or '').strip(),
        'item_type': str(data.get('item_type') or 'journalArticle').strip() or 'journalArticle',
        'doc_type': normalize_doc_type(data.get('doc_type') or 'published'),
    }
    source_origin = 'manual'
    if doi:
        source_origin = 'doi'
    elif arxiv_id:
        source_origin = 'arxiv'
    elif pmid:
        source_origin = 'pmid'
    elif pmcid:
        source_origin = 'pmcid'

    if fetch_meta and (doi or arxiv_id or pmid or pmcid):
        fetched = fetch_metadata_by_identifier(doi=doi, arxiv_id=arxiv_id, pmid=pmid, pmcid=pmcid)
        if fetched:
            for k in ('title', 'authors', 'year', 'published', 'journal', 'doi', 'pmid', 'pmcid', 'arxiv_id', 'url', 'abstract'):
                val = fetched.get(k)
                if val and not meta.get(k):
                    meta[k] = val
        elif not meta['title']:
            return jsonify(ok=False, message='Could not fetch metadata for the provided identifier. Please enter a title manually.'), 404

    if not meta['title']:
        return jsonify(ok=False, message='Title or a resolvable DOI / arXiv ID / PMID is required'), 400

    try:
        lib = _lib()
        item, is_dup = lib.add_item(
            meta,
            collection_keys=collection_keys,
            tags=tags,
            source_origin=source_origin,
            deduplicate=True,
            settings=read_settings(),
        )
        pdf_attached = False
        pdf_source = ''
        if auto_pdf and not item.get('has_pdf'):
            try:
                contact = str((read_settings().get('pdf_recovery') or {}).get('unpaywall_email') or '').strip()
                cands = pdf_oa_candidates(item, contact)
                path, prov = pdf_download_candidates(item, cands, _download_dir(), timeout=15)
                if path:
                    found_aid = str((prov or {}).get('arxiv_id') or '').strip()
                    if found_aid and not str(item.get('arxiv_id') or '').strip():
                        try:
                            lib.update_item(item['key'], {'arxiv_id': found_aid})
                        except Exception:
                            pass
                    att = lib.attach_pdf(item['key'], path, source=(prov or {}).get('source', 'oa_recovery'), original_filename=path.name, settings=read_settings())
                    pdf_cleanup_temp(path, (att or {}).get('abs_path'))
                    pdf_attached = True
                    pdf_source = (prov or {}).get('source', 'OA')
                    item = lib.get_item(item['key'])
            except Exception:
                pass
        _refresh_dashboard_snapshot()
        _schedule_local_index(only_keys=[item['key']])
        msg = 'Duplicate paper detected; merged into existing record' if is_dup else f"Added: {item['title']}"
        if pdf_attached:
            msg += f" · PDF attached ({pdf_source})"
        return jsonify(ok=True, message=msg, item=item, item_key=item['key'], duplicate=is_dup, pdf_attached=pdf_attached)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.post('/library/upload-pdf')
def library_upload_pdf():
    """Upload one or more PDF files, extract metadata from pages 1-2, enrich online, and add to local library."""
    files = request.files.getlist('files') or request.files.getlist('file')
    if not files:
        return jsonify(ok=False, message='Please select at least one PDF file'), 400
    raw_cols = request.form.get('collection_keys', '').strip()
    collection_keys = [x.strip() for x in raw_cols.split(',') if x.strip()] if raw_cols else []
    is_manuscript = str(request.form.get('is_manuscript', '')).strip().lower() in ('1', 'true', 'yes', 'on')
    req_doc_type = normalize_doc_type(request.form.get('doc_type') or ('manuscript' if is_manuscript else 'published'))
    if is_manuscript and req_doc_type == 'published':
        req_doc_type = 'manuscript'
    is_local_doc = req_doc_type in ('manuscript', 'local_doc')
    online_lookup = (not is_local_doc) and (str(request.form.get('online_lookup', 'true')).lower() not in ('0', 'false', 'no'))
    title_override = str(request.form.get('title_override') or '').strip() if len(files) == 1 else ''
    source_origin = 'manuscript_upload' if is_local_doc else 'pdf_upload'

    lib = _lib()
    storage_dir = lib.get_pdf_storage_dir(read_settings())
    results = []
    errors = []

    for f in files:
        fname = str(f.filename or 'paper.pdf').strip() or 'paper.pdf'
        if not fname.lower().endswith('.pdf'):
            errors.append({'filename': fname, 'error': 'Only PDF files are supported'})
            continue
        tmp_path = storage_dir / f".upload_{int(time.time() * 1000)}_{safe_pdf_filename(fname)}"
        try:
            f.save(str(tmp_path))
            if tmp_path.stat().st_size < 512:
                tmp_path.unlink(missing_ok=True)
                errors.append({'filename': fname, 'error': 'Uploaded file is empty or too small'})
                continue
            with open(tmp_path, 'rb') as fp:
                if fp.read(4) != b'%PDF':
                    tmp_path.unlink(missing_ok=True)
                    errors.append({'filename': fname, 'error': 'File is not a valid PDF'})
                    continue
            meta = extract_pdf_metadata(tmp_path, fallback_filename=fname, online_lookup=online_lookup)
            meta['doc_type'] = req_doc_type
            if title_override:
                meta['title'] = title_override
            note = ''
            if is_local_doc:
                note = 'Imported as unpublished manuscript / local document (online lookup skipped).'
            elif online_lookup and not meta.get('online_match_found'):
                note = 'No online publication record found; imported from PDF metadata/filename.'
            item, is_dup = lib.add_item(
                meta,
                collection_keys=collection_keys,
                source_origin=source_origin,
                deduplicate=True,
                settings=read_settings(),
            )
            att = lib.attach_pdf(
                item['key'],
                tmp_path,
                source='upload',
                original_filename=fname,
                storage_dir=storage_dir,
                settings=read_settings(),
            )
            results.append({
                'item_key': item['key'],
                'title': item['title'],
                'filename': fname,
                'duplicate': is_dup,
                'doi': item.get('doi', ''),
                'doc_type': item.get('doc_type', req_doc_type),
                'page_count': att.get('page_count', 0),
                'metadata_warning': str(meta.get('metadata_warning') or ''),
                'note': note,
            })
        except Exception as exc:
            errors.append({'filename': fname, 'error': f'{type(exc).__name__}: {exc}'})
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass

    if results:
        _refresh_dashboard_snapshot()
        _schedule_local_index(only_keys=[r['item_key'] for r in results if r.get('item_key')])
    if not results and errors:
        return jsonify(ok=False, message=errors[0]['error'], errors=errors, results=[]), 400
    warnings = [r['metadata_warning'] for r in results if r.get('metadata_warning')]
    notes = [r['note'] for r in results if r.get('note')]
    msg = f"Uploaded {len(results)} PDF(s)"
    if warnings:
        msg += f" · {len(warnings)} metadata warning(s)"
    if errors:
        msg += f" · {len(errors)} failed"
    return jsonify(ok=True, message=msg, results=results, warnings=warnings, notes=notes, errors=errors)


def _validate_upload_token(token):
    tok = str(token or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', tok):
        return ''
    return tok


def _staged_paths_for_token(token):
    tok = _validate_upload_token(token)
    if not tok:
        return None, None
    root = STAGED_UPLOADS_DIR.resolve()
    pdf_path = (root / f'{tok}.pdf').resolve()
    meta_path = (root / f'{tok}.json').resolve()
    if pdf_path.parent != root or meta_path.parent != root:
        return None, None
    return pdf_path, meta_path


def _cleanup_expired_staged_uploads(max_age_seconds=1800):
    try:
        if not STAGED_UPLOADS_DIR.is_dir():
            return
        cutoff = time.time() - max_age_seconds
        for p in STAGED_UPLOADS_DIR.iterdir():
            if not p.is_file():
                continue
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass


def _stage_pdf_upload(src_path, target_item_key, filename, detected_meta, matched_paper):
    _cleanup_expired_staged_uploads()
    STAGED_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    pdf_dest, meta_dest = _staged_paths_for_token(token)
    shutil.copy2(str(src_path), str(pdf_dest))
    sidecar = {
        'token': token,
        'target_item_key': str(target_item_key),
        'filename': str(filename or 'paper.pdf'),
        'created_at': datetime.now().isoformat(timespec='seconds'),
        'detected_pdf': detected_meta,
        'matched_paper': matched_paper,
    }
    meta_dest.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2), encoding='utf-8')
    return token


def _remove_staged_upload(token):
    pdf_path, meta_path = _staged_paths_for_token(token)
    for p in (pdf_path, meta_path):
        if p is not None:
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass


@app.get('/item/<item_key>/pdf')
def item_pdf_get(item_key):
    """Serve the primary local PDF for inline browser viewing."""
    pdf = _lib().get_primary_pdf(item_key)
    if not pdf:
        return jsonify(ok=False, message='No local PDF found for this paper'), 404
    return send_file(pdf['abs_path'], mimetype='application/pdf', as_attachment=False, download_name=pdf.get('filename') or 'paper.pdf')


@app.post('/item/<item_key>/pdf')
def item_pdf_upload(item_key):
    """Upload or replace the local PDF attached to an existing paper, with mismatch guard."""
    lib = _lib()
    item = lib.get_item(item_key)
    if not item:
        return jsonify(ok=False, message='Paper not found'), 404
    f = request.files.get('file')
    if not f:
        return jsonify(ok=False, message='PDF file is required'), 400
    force = str(request.form.get('force') or request.args.get('force') or '').lower() in ('1', 'true', 'yes')
    fname = str(f.filename or 'paper.pdf').strip() or 'paper.pdf'
    settings = read_settings()
    storage_dir = lib.get_pdf_storage_dir(settings)
    tmp_path = storage_dir / f".replace_{int(time.time() * 1000)}_{safe_pdf_filename(fname)}"
    try:
        f.save(str(tmp_path))
        if tmp_path.stat().st_size < 512:
            return jsonify(ok=False, message='Uploaded file is empty or too small'), 400
        with open(tmp_path, 'rb') as fp:
            if fp.read(4) != b'%PDF':
                return jsonify(ok=False, message='File is not a valid PDF document'), 400

        if not force:
            inspected = inspect_pdf_document(tmp_path, fallback_filename=fname)
            check = check_pdf_match_for_item(item, inspected, library=lib)
            if check['mismatch']:
                detected_summary = {
                    'title': inspected.get('detected_title') or 'Untitled',
                    'doi': inspected.get('doi') or '',
                    'arxiv_id': inspected.get('arxiv_id') or '',
                    'pmid': inspected.get('pmid') or '',
                    'page_count': int(inspected.get('page_count') or 0),
                    'filename': fname,
                }
                current_summary = {
                    'key': item['key'],
                    'title': item.get('title') or 'Untitled',
                    'year': item.get('year') or '',
                    'doi': item.get('doi') or '',
                    'arxiv_id': item.get('arxiv_id') or '',
                    'pmid': item.get('pmid') or '',
                    'has_pdf': bool(item.get('has_pdf')),
                }
                token = _stage_pdf_upload(
                    tmp_path,
                    item_key,
                    fname,
                    detected_summary,
                    check.get('matched_paper'),
                )
                return jsonify(
                    ok=False,
                    mismatch=True,
                    upload_token=token,
                    reason=check['reason'],
                    similarity=check['similarity'],
                    current_paper=current_summary,
                    detected_pdf=detected_summary,
                    matched_paper=check.get('matched_paper'),
                    message='Uploaded PDF does not appear to match the current paper.',
                ), 409

        att = lib.attach_pdf(
            item_key,
            tmp_path,
            source='upload',
            original_filename=fname,
            storage_dir=storage_dir,
            settings=settings,
        )
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message=f"PDF attached: {att['filename']}", attachment=att)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass


@app.post('/item/<item_key>/pdf/resolve')
def item_pdf_resolve(item_key):
    """Resolve a staged PDF mismatch upload (cancel, import_new, attach_matched, force_replace)."""
    data = request.get_json(silent=True) or {}
    tok = _validate_upload_token(data.get('upload_token') or '')
    action = str(data.get('action') or '').strip().lower()
    if not tok:
        return jsonify(ok=False, message='Invalid upload token.'), 400
    if action not in ('cancel', 'import_new', 'attach_matched', 'force_replace'):
        return jsonify(ok=False, message='Invalid resolution action.'), 400

    staged_pdf, staged_meta = _staged_paths_for_token(tok)
    if not staged_pdf or not staged_meta or not staged_meta.is_file():
        return jsonify(ok=False, message='Staged upload expired or was not found.'), 404

    try:
        sidecar = json.loads(staged_meta.read_text(encoding='utf-8'))
    except Exception:
        _remove_staged_upload(tok)
        return jsonify(ok=False, message='Staged upload metadata is corrupted.'), 400

    if str(sidecar.get('target_item_key') or '') != str(item_key):
        return jsonify(ok=False, message='Upload token does not match the target paper.'), 403

    if action == 'cancel':
        _remove_staged_upload(tok)
        return jsonify(ok=True, action='cancel', message='PDF replacement cancelled.')

    if not staged_pdf.is_file():
        _remove_staged_upload(tok)
        return jsonify(ok=False, message='Staged PDF file is missing.'), 404

    lib = _lib()
    settings = read_settings()
    storage_dir = lib.get_pdf_storage_dir(settings)
    orig_name = str(sidecar.get('filename') or 'paper.pdf')

    try:
        if action == 'force_replace':
            if not lib.get_item(item_key):
                return jsonify(ok=False, message='Target paper not found.'), 404
            att = lib.attach_pdf(
                item_key,
                staged_pdf,
                source='upload',
                original_filename=orig_name,
                storage_dir=storage_dir,
                settings=settings,
            )
            _refresh_dashboard_snapshot()
            return jsonify(ok=True, action='force_replace', item_key=item_key, attachment=att, message=f"PDF replaced: {att['filename']}")

        if action == 'attach_matched':
            matched_key = str(data.get('matched_item_key') or ((sidecar.get('matched_paper') or {}).get('key') or '')).strip()
            if not matched_key:
                return jsonify(ok=False, message='No matched paper available for attachment.'), 400
            matched_item = lib.get_item(matched_key)
            if not matched_item:
                return jsonify(ok=False, message='Matched paper was not found in the library.'), 404
            att = lib.attach_pdf(
                matched_key,
                staged_pdf,
                source='upload',
                original_filename=orig_name,
                storage_dir=storage_dir,
                settings=settings,
            )
            _refresh_dashboard_snapshot()
            return jsonify(
                ok=True,
                action='attach_matched',
                item_key=matched_key,
                attachment=att,
                message=f"PDF attached to matched paper: {matched_item.get('title') or matched_key}",
            )

        # action == 'import_new': exact same ingestion pipeline as + Add Paper PDF upload.
        online_lookup = bool(data.get('online_lookup', True))
        meta = extract_pdf_metadata(staged_pdf, fallback_filename=orig_name, online_lookup=online_lookup)
        new_item, is_dup = lib.add_item(
            meta,
            source_origin='pdf_upload',
            deduplicate=True,
            settings=settings,
        )
        att = lib.attach_pdf(
            new_item['key'],
            staged_pdf,
            source='upload',
            original_filename=orig_name,
            storage_dir=storage_dir,
            settings=settings,
        )
        _refresh_dashboard_snapshot()
        warning = str(meta.get('metadata_warning') or '')
        msg = (
            f"Merged into existing paper: {new_item['title']}"
            if is_dup
            else f"Imported as new paper: {new_item['title']}"
        )
        return jsonify(
            ok=True,
            action='import_new',
            item_key=new_item['key'],
            item=new_item,
            duplicate=is_dup,
            attachment=att,
            metadata_warning=warning,
            message=msg,
        )
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500
    finally:
        _remove_staged_upload(tok)


@app.put('/item/<item_key>')
def item_update_api(item_key):
    """Edit metadata for a local paper."""
    data = request.get_json(silent=True) or {}
    try:
        updated = _lib().update_item(item_key, data)
        _refresh_dashboard_snapshot()
        _schedule_local_index(only_keys=[item_key])
        return jsonify(ok=True, message='Paper updated', item=updated)
    except KeyError:
        return jsonify(ok=False, message='Paper not found'), 404
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.delete('/item/<item_key>')
def item_delete_api(item_key):
    """Delete a local paper and its SQLite relations/cards/embeddings."""
    delete_files = str(request.args.get('delete_files') or '').lower() in ('1', 'true', 'yes')
    try:
        removed = _lib().delete_item(item_key, delete_files=delete_files)
        if not removed:
            return jsonify(ok=False, message='Paper not found'), 404
        clear_card_cache(item_key)
        _refresh_dashboard_snapshot()
        return jsonify(ok=True, message='Paper deleted')
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.post('/library/import-bib')
def library_import_bib():
    """Batch import .bib / .ris files (including Zotero local PDF paths) with deduplication."""
    uploads = []
    if request.files:
        files = request.files.getlist('files') or request.files.getlist('file')
        for f in files:
            raw_bytes = f.read()
            try:
                text = raw_bytes.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = raw_bytes.decode('latin-1', errors='replace')
            uploads.append((str(f.filename or 'references.bib'), text))
        raw_cols = request.form.get('collection_keys', '').strip()
        collection_keys = [x.strip() for x in raw_cols.split(',') if x.strip()] if raw_cols else []
        auto_oa_pdf = str(request.form.get('auto_oa_pdf', 'false')).lower() in ('1', 'true', 'yes')
        import_local_pdfs = str(request.form.get('import_local_pdfs', 'true')).lower() not in ('0', 'false', 'no')
    else:
        data = request.get_json(silent=True) or {}
        text = str(data.get('text') or '')
        if not text.strip():
            return jsonify(ok=False, message='Upload a .bib/.ris file or provide reference text.'), 400
        uploads.append((str(data.get('filename') or 'references.bib'), text))
        raw_cols = data.get('collection_keys') or []
        collection_keys = [str(x).strip() for x in (raw_cols if isinstance(raw_cols, list) else str(raw_cols).split(',')) if str(x).strip()]
        auto_oa_pdf = bool(data.get('auto_oa_pdf', False))
        import_local_pdfs = bool(data.get('import_local_pdfs', True))

    if not uploads:
        return jsonify(ok=False, message='Please select at least one .bib or .ris file.'), 400

    lib = _lib()
    settings = read_settings()
    storage_dir = lib.get_pdf_storage_dir(settings)
    contact = str((settings.get('pdf_recovery') or {}).get('unpaywall_email') or '').strip()

    imported = 0
    duplicates = 0
    pdfs_attached = 0
    oa_recovered = 0
    results = []
    errors = []
    formats_seen = []

    for fname, content in uploads:
        try:
            fmt, recs = parse_references(content, filename=fname)
            if fmt not in formats_seen:
                formats_seen.append(fmt)
            if not recs:
                errors.append({'filename': fname, 'error': 'No valid BibTeX/RIS records found.'})
                continue
            for rec in recs:
                try:
                    local_files = list(rec.pop('local_files', []) or [])
                    tags = rec.pop('tags', []) or []
                    item, is_dup = lib.add_item(
                        rec,
                        collection_keys=collection_keys,
                        tags=tags,
                        source_origin=f'import_{fmt}',
                        deduplicate=True,
                        settings=settings,
                    )
                    if is_dup:
                        duplicates += 1
                    else:
                        imported += 1

                    pdf_ok = bool(item.get('has_pdf'))
                    pdf_note = ''
                    if import_local_pdfs and not pdf_ok and local_files:
                        for raw_fp in local_files:
                            p = Path(raw_fp).expanduser()
                            if p.is_file() and p.suffix.lower() == '.pdf':
                                try:
                                    lib.attach_pdf(
                                        item['key'],
                                        p,
                                        source='zotero_import',
                                        original_filename=p.name,
                                        storage_dir=storage_dir,
                                        settings=settings,
                                    )
                                    pdf_ok = True
                                    pdfs_attached += 1
                                    pdf_note = 'local PDF imported'
                                    break
                                except Exception:
                                    continue

                    if auto_oa_pdf and not pdf_ok:
                        try:
                            cands = pdf_oa_candidates(item, contact)
                            dl_path, prov = pdf_download_candidates(item, cands, storage_dir, timeout=15)
                            if dl_path:
                                found_aid = str((prov or {}).get('arxiv_id') or '').strip()
                                if found_aid and not str(item.get('arxiv_id') or '').strip():
                                    try:
                                        lib.update_item(item['key'], {'arxiv_id': found_aid})
                                    except Exception:
                                        pass
                                att = lib.attach_pdf(
                                    item['key'],
                                    dl_path,
                                    source=(prov or {}).get('source', 'oa_recovery'),
                                    original_filename=dl_path.name,
                                    storage_dir=storage_dir,
                                    settings=settings,
                                )
                                pdf_cleanup_temp(dl_path, (att or {}).get('abs_path'))
                                pdf_ok = True
                                oa_recovered += 1
                                pdf_note = f"OA PDF ({(prov or {}).get('source', 'OA')})"
                        except Exception:
                            pass

                    results.append({
                        'item_key': item['key'],
                        'title': item.get('title') or 'Untitled',
                        'duplicate': is_dup,
                        'has_pdf': pdf_ok,
                        'pdf_note': pdf_note,
                    })
                except Exception as exc:
                    errors.append({'filename': fname, 'title': rec.get('title', ''), 'error': f'{type(exc).__name__}: {exc}'})
        except Exception as exc:
            errors.append({'filename': fname, 'error': f'{type(exc).__name__}: {exc}'})

    if results:
        _refresh_dashboard_snapshot()
        _schedule_local_index(only_keys=[r['item_key'] for r in results if r.get('item_key')])
    if not results and errors:
        return jsonify(ok=False, message=errors[0]['error'], errors=errors, results=[]), 400

    msg = f"Imported {imported} new, {duplicates} duplicate(s)"
    if pdfs_attached:
        msg += f" · {pdfs_attached} local PDF(s) archived"
    if oa_recovered:
        msg += f" · {oa_recovered} OA PDF(s) downloaded"
    if errors:
        msg += f" · {len(errors)} error(s)"
    return jsonify(
        ok=True,
        message=msg,
        formats=formats_seen,
        imported=imported,
        duplicates=duplicates,
        pdfs_attached=pdfs_attached,
        oa_recovered=oa_recovered,
        results=results,
        errors=errors,
    )


def _collect_collection_subtree_keys(lib, root_key, include_subcollections=True):
    colls = lib.list_collections()
    keys = {root_key}
    if not include_subcollections:
        return keys
    children = {}
    for c in colls:
        pk = c.get('parent_key')
        if pk:
            children.setdefault(pk, []).append(c['collection_key'])
    stack = [root_key]
    while stack:
        cur = stack.pop()
        for ch in children.get(cur, []):
            if ch not in keys:
                keys.add(ch)
                stack.append(ch)
    return keys


@app.get('/item/<item_key>/export')
def item_export_api(item_key):
    """Export a single paper in BibTeX, RIS, or APA format."""
    fmt = str(request.args.get('format') or 'bibtex').strip().lower()
    if fmt == 'bib':
        fmt = 'bibtex'
    if fmt not in ('bibtex', 'ris', 'apa'):
        return jsonify(ok=False, message='format must be bibtex, ris, or apa'), 400
    item = _lib().get_item(item_key)
    if not item:
        return jsonify(ok=False, message='Paper not found'), 404
    if fmt == 'bibtex':
        content = export_bibtex(item)
        ext, mime = 'bib', 'application/x-bibtex; charset=utf-8'
    elif fmt == 'ris':
        content = export_ris(item)
        ext, mime = 'ris', 'application/x-research-info-systems; charset=utf-8'
    else:
        content = export_apa(item)
        ext, mime = 'txt', 'text/plain; charset=utf-8'
    filename = f"{item_key}.{ext}"
    if str(request.args.get('download') or '').lower() in ('1', 'true', 'yes'):
        return Response(content, mimetype=mime, headers={'Content-Disposition': f'attachment; filename="{filename}"'})
    return jsonify(ok=True, item_key=item_key, format=fmt, filename=filename, content=content)


@app.post('/library/export')
def library_export_api():
    """Export selected papers, a folder (with optional subfolders), or the entire library."""
    data = request.get_json(silent=True) or {}
    fmt = str(data.get('format') or 'bibtex').strip().lower()
    if fmt == 'bib':
        fmt = 'bibtex'
    if fmt not in ('bibtex', 'ris'):
        return jsonify(ok=False, message='format must be bibtex or ris'), 400
    as_json = bool(data.get('as_json', False))
    lib = _lib()
    cache = lib.build_cache_payload(read_settings())
    items_map = cache.get('items') or {}

    selected_keys = [str(k).strip() for k in (data.get('item_keys') or []) if str(k).strip()]
    collection_key = str(data.get('collection_key') or '').strip()
    include_sub = bool(data.get('include_subcollections', True))

    if selected_keys:
        items = [items_map[k] for k in dict.fromkeys(selected_keys) if k in items_map]
        label = 'selected_papers'
    elif collection_key:
        if collection_key == '__unfiled__':
            items = [row for row in items_map.values() if not (row.get('collection_keys') or [])]
            label = 'unfiled'
        else:
            col_keys = _collect_collection_subtree_keys(lib, collection_key, include_subcollections=include_sub)
            items = [row for row in items_map.values() if any(ck in col_keys for ck in (row.get('collection_keys') or []))]
            col_row = next((c for c in lib.list_collections() if c['collection_key'] == collection_key), None)
            slug = re.sub(r'[^A-Za-z0-9_-]+', '_', (col_row or {}).get('name') or 'folder').strip('_') or 'folder'
            label = slug
    else:
        items = list(items_map.values())
        label = 'literature_library'

    items.sort(key=lambda r: (str(r.get('year') or ''), str(r.get('title') or '').lower()))
    if fmt == 'bibtex':
        content = export_bibtex(items)
        ext, mime = 'bib', 'application/x-bibtex; charset=utf-8'
    else:
        content = export_ris(items)
        ext, mime = 'ris', 'application/x-research-info-systems; charset=utf-8'
    filename = f"{label}.{ext}"
    if as_json:
        return jsonify(ok=True, format=fmt, count=len(items), filename=filename, content=content)
    return Response(content, mimetype=mime, headers={'Content-Disposition': f'attachment; filename="{filename}"'})


@app.put('/item/<item_key>/notes')
def item_notes_update_api(item_key):
    """Update editable user_notes for a paper and refresh the local mirror tree."""
    data = request.get_json(silent=True) or {}
    notes = str(data.get('user_notes') if 'user_notes' in data else data.get('notes', '') or '')
    try:
        updated = _lib().update_item(item_key, {'user_notes': notes})
        _refresh_dashboard_snapshot()
        _schedule_local_index(only_keys=[item_key])
        return jsonify(ok=True, item_key=item_key, user_notes=updated.get('user_notes', ''), message='Notes saved')
    except KeyError:
        return jsonify(ok=False, message='Paper not found'), 404
    except Exception as exc:
        return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500


@app.get('/library/quick-add')
def library_quick_add_page():
    """Lightweight standalone popup for saving a webpage/paper via browser bookmarklet."""
    import html as _html
    url = str(request.args.get('url') or '').strip()
    title = str(request.args.get('title') or '').strip()
    doi = normalize_doi(request.args.get('doi') or '')
    arxiv_id = normalize_arxiv(request.args.get('arxiv_id') or '')
    pmid = normalize_pmid(request.args.get('pmid') or '')
    abstract = str(request.args.get('abstract') or '').strip()

    if url and not (doi or arxiv_id or pmid):
        m_doi = re.search(r'(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)', url)
        if m_doi:
            doi = normalize_doi(m_doi.group(1))
        m_arxiv = re.search(r'arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+/[0-9]{7}(?:v\d+)?)', url, re.I)
        if m_arxiv:
            arxiv_id = normalize_arxiv(m_arxiv.group(1))
        m_pmid = re.search(r'pubmed\.ncbi\.nlm\.nih\.gov/(\d{4,10})', url, re.I)
        if m_pmid:
            pmid = normalize_pmid(m_pmid.group(1))

    e = lambda v: _html.escape(str(v or ''), quote=True)
    page = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Quick Save - Literature Agent</title>
<style>
:root{{font-family:Segoe UI,Arial,sans-serif;color:#202124;background:#f5f6f8}}
*{{box-sizing:border-box}}
body{{margin:0;padding:16px}}
.card{{background:#fff;border:1px solid #e0e4e8;border-radius:12px;padding:16px;max-width:520px;margin:0 auto}}
h1{{margin:0 0 4px;font-size:18px}}
.muted{{color:#69727b;font-size:12px}}
.field{{margin:10px 0}}
.field label{{display:block;font-size:12px;font-weight:600;color:#455a64;margin-bottom:3px}}
input,select,textarea{{font:inherit;font-size:13px;width:100%;padding:7px 9px;border:1px solid #cfd6dd;border-radius:7px}}
input[type=checkbox]{{width:auto}}
.row2{{display:grid;grid-template-columns:1fr 1fr;gap:8px}}
.actions{{display:flex;gap:8px;align-items:center;margin-top:12px;flex-wrap:wrap}}
button{{border:0;border-radius:8px;padding:8px 14px;font-weight:600;cursor:pointer;background:#1769e0;color:#fff}}
button.secondary{{background:#edf1f5;color:#263238}}
.ok{{color:#137333;font-size:13px}}
.err{{color:#b42318;font-size:13px}}
</style>
</head>
<body>
<div class="card">
  <h1>Save to Literature Agent</h1>
  <div class="muted">Confirm metadata before adding to your local SQLite library.</div>
  <div class="field"><label for="qaTitle">Title</label><input id="qaTitle" value="{e(title)}" placeholder="Paper title"></div>
  <div class="field"><label for="qaUrl">URL</label><input id="qaUrl" value="{e(url)}" placeholder="https://..."></div>
  <div class="row2">
    <div class="field"><label for="qaDoi">DOI</label><input id="qaDoi" value="{e(doi)}" placeholder="10.xxxx/..."></div>
    <div class="field"><label for="qaArxiv">arXiv ID</label><input id="qaArxiv" value="{e(arxiv_id)}" placeholder="2401.12345"></div>
  </div>
  <div class="row2">
    <div class="field"><label for="qaPmid">PMID</label><input id="qaPmid" value="{e(pmid)}" placeholder="12345678"></div>
    <div class="field"><label for="qaFolder">Target folder</label><select id="qaFolder"><option value="">00_Inbox (default)</option></select></div>
  </div>
  <div class="field"><label for="qaAbstract">Abstract (optional)</label><textarea id="qaAbstract" rows="3">{e(abstract)}</textarea></div>
  <div class="field"><label style="display:flex;gap:6px;align-items:center;font-weight:500"><input id="qaFetchMeta" type="checkbox" checked> Enrich metadata from DOI / arXiv / PMID</label></div>
  <div class="field"><label style="display:flex;gap:6px;align-items:center;font-weight:500"><input id="qaFetchPdf" type="checkbox" checked> Try fetching open-access PDF</label></div>
  <div class="actions">
    <button id="qaSaveBtn" onclick="saveQuickPaper()">Save Paper</button>
    <button class="secondary" onclick="window.close()">Close</button>
    <span id="qaMsg" class="muted"></span>
  </div>
</div>
<script>
async function loadFolders() {{
  try {{
    const r = await fetch('/library/tree');
    const x = await r.json();
    const sel = document.getElementById('qaFolder');
    const rows = [];
    function walk(nodes, parts) {{
      for (const n of (nodes || [])) {{
        if (n.key === '__unfiled__') continue;
        const p = [...parts, n.name];
        rows.push({{ key: n.key, label: p.join(' -> ') }});
        walk(n.children || [], p);
      }}
    }}
    walk(x.tree || [], []);
    for (const row of rows) {{
      const opt = document.createElement('option');
      opt.value = row.key;
      opt.textContent = row.label;
      sel.appendChild(opt);
    }}
  }} catch (e) {{}}
}}
async function saveQuickPaper() {{
  const btn = document.getElementById('qaSaveBtn');
  const msg = document.getElementById('qaMsg');
  const folder = document.getElementById('qaFolder').value;
  const payload = {{
    title: document.getElementById('qaTitle').value.trim(),
    url: document.getElementById('qaUrl').value.trim(),
    doi: document.getElementById('qaDoi').value.trim(),
    arxiv_id: document.getElementById('qaArxiv').value.trim(),
    pmid: document.getElementById('qaPmid').value.trim(),
    abstract: document.getElementById('qaAbstract').value.trim(),
    fetch_metadata: document.getElementById('qaFetchMeta').checked,
    fetch_pdf: document.getElementById('qaFetchPdf').checked,
    collection_keys: folder ? [folder] : [],
  }};
  if (!payload.title && !payload.doi && !payload.arxiv_id && !payload.pmid) {{
    msg.className = 'err';
    msg.textContent = 'Provide a title or a DOI / arXiv ID / PMID.';
    return;
  }}
  btn.disabled = true;
  msg.className = 'muted';
  msg.textContent = 'Saving...';
  try {{
    const r = await fetch('/library/add', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify(payload),
    }});
    const x = await r.json();
    if (!r.ok || x.ok === false) throw Error(x.message || x.error || ('HTTP ' + r.status));
    msg.className = 'ok';
    msg.textContent = (x.message || 'Saved!') + ' You can close this window.';
  }} catch (err) {{
    msg.className = 'err';
    msg.textContent = err.message;
  }} finally {{
    btn.disabled = false;
  }}
}}
loadFolders();
</script>
</body>
</html>"""
    return Response(page, mimetype='text/html', headers={'Cache-Control': 'no-store, max-age=0'})


# ============================================================
# MANUAL PDF RECOVERY
# ============================================================

def _download_pdf_urls(meta, urls):
    return pdf_download_urls(meta, urls, _download_dir())

def _recover_one_pdf(item_key):
    cache = _read_dashboard_cache()
    meta = (cache.get('items') or {}).get(item_key)
    if not meta:
        return {'key': item_key, 'ok': False, 'status': 'not-cached', 'message': 'Item is not in the local library'}
    if meta.get('has_pdf'):
        return {'key': item_key, 'ok': True, 'status': 'already-has-pdf', 'message': 'PDF already attached'}
    existing_pmc = normalize_pmcid(meta.get('pmcid') or '')
    pmcid = existing_pmc or resolve_pmcid(meta)
    if pmcid and pmcid != existing_pmc:
        try:
            _lib().update_item(item_key, {'pmcid': pmcid})
        except Exception:
            pass
    pmc_url = pmc_article_url(pmcid)
    contact = str((read_settings().get('pdf_recovery') or {}).get('unpaywall_email') or '').strip()
    candidates = pdf_oa_candidates(meta, contact, pmcid=pmcid)
    path, provenance = pdf_download_candidates(meta, candidates, _download_dir())
    source = provenance.get('source', '') if provenance else ''
    found_aid = str((provenance or {}).get('arxiv_id') or '').strip()
    if found_aid and not str(meta.get('arxiv_id') or '').strip():
        try:
            _lib().update_item(item_key, {'arxiv_id': found_aid})
        except Exception:
            pass
    if not path:
        return {
            'key': item_key,
            'title': meta.get('title'),
            'ok': False,
            'status': 'not-found',
            'message': 'No validated legal open-access PDF found',
            'doi_url': ('https://doi.org/' + str(meta.get('doi') or '')) if meta.get('doi') else '',
            'pmcid': pmcid,
            'pmc_url': pmc_url,
            'checked_sources': list(dict.fromkeys(c.get('source') for c in candidates)),
        }
    try:
        attached, attach_detail = pdf_attach_local(_lib(), item_key, path, BASE_DIR / 'agent.log', source=source or 'oa_recovery', cleanup_source=True)
        if not attached:
            return {'key': item_key, 'title': meta.get('title'), 'ok': False, 'status': 'attach-failed', 'message': f'PDF available from {source}, but local attachment failed: {attach_detail}', 'path': str(path), 'pmcid': pmcid, 'pmc_url': pmc_url}
        auto_cfg = read_settings().get('automation') or {}
        _refresh_dashboard_snapshot()
        if auto_cfg.get('auto_summary_after_accept', True):
            _auto_analyze_after_accept(item_key)
        return {
            'key': item_key,
            'title': meta.get('title'),
            'ok': True,
            'status': 'recovered',
            'message': f'Recovered via {source}',
            'path': str(path),
            'pdf_source': source,
            'pdf_version': (provenance or {}).get('version', ''),
            'pdf_license': (provenance or {}).get('license', ''),
            'arxiv_id': found_aid or str(meta.get('arxiv_id') or ''),
            'pmcid': pmcid,
            'pmc_url': pmc_url,
            'summary_queued': bool(auto_cfg.get('auto_summary_after_accept', True)),
        }
    except Exception as exc:
        return {'key': item_key, 'title': meta.get('title'), 'ok': False, 'status': 'error', 'message': f'{type(exc).__name__}: {exc}', 'path': str(path), 'pmcid': pmcid, 'pmc_url': pmc_url}


@app.get('/pdf-recovery/missing')
def pdf_recovery_missing():
    x=_read_dashboard_cache(); items=x.get('items') or {}; rows=[]
    paths={}
    def walk(nodes,prefix=[]):
        for n in nodes:
            pp=prefix+[n.get('name','')]; paths[n.get('key')]=' -> '.join(pp); walk(n.get('children') or [],pp)
    walk(x.get('tree') or [])
    for key,r in items.items():
        if r.get('has_pdf'): continue
        locs=[paths.get(k,k) for k in r.get('collection_keys',[]) if k in paths]
        pmcid_val=normalize_pmcid(r.get('pmcid') or '')
        rows.append({'key':key,'title':r.get('title','Untitled'),'year':r.get('year',''),'doi':r.get('doi',''),'pmcid':pmcid_val,'pmc_url':str(r.get('pmc_url') or pmc_article_url(pmcid_val)),'summarized':bool(r.get('summarized')),'has_card':bool(r.get('card')),'locations':locs})
    rows.sort(key=lambda z:(z['locations'][0] if z['locations'] else '',z['title'].lower()))
    return jsonify(ok=True,items=rows,count=len(rows))

@app.post('/pdf-recovery/run')
def pdf_recovery_run():
    data=request.get_json(silent=True) or {}; keys=list(dict.fromkeys(data.get('item_keys') or []))
    if not keys: return jsonify(ok=False,message='Select at least one paper'),400
    results=[_recover_one_pdf(k) for k in keys]
    _schedule_cache_reconcile()
    return jsonify(ok=True,results=results,recovered=sum(1 for r in results if r.get('status')=='recovered'),total=len(results))

# ============================================================
# WATCH AGENT V1 - official APIs only, low-frequency/batched
# ============================================================

def _json_read(path, default):
    try:
        if path.exists(): return json.loads(path.read_text(encoding='utf-8'))
    except Exception: pass
    return default

def _json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8'); tmp.replace(path)

def _candidate_id(source, external_id, title):
    return hashlib.sha1(f'{source}|{external_id}|{_norm_title(title)}'.encode()).hexdigest()[:16]

DEFAULT_SOURCE_POLICY = {
    "scope": "balanced",
    "preferred_journals": [],
    "excluded_journals": [],
    "allow_preprints": True,
    "require_open_access": False,
    "pubmed": {"use_title_abstract": True, "use_mesh": True, "publication_types": [], "date_window_days": 0},
    "europe_pmc": {"date_window_days": 0},
    "arxiv": {"categories": ["cs.AI", "cs.LG", "q-bio"], "date_window_days": 0},
    "ranking": {"preferred_journal_bonus": 6, "library_affinity_weight": 12}
}

def _source_policy(cfg=None):
    cfg=cfg or read_settings(); return _deep_merge(DEFAULT_SOURCE_POLICY, cfg.get('source_policy') or {})

def _iso_date_only(value):
    dt=_parse_iso(value) if value else None
    return dt.strftime('%Y/%m/%d') if dt else ''

def _journal_adjust(row, policy):
    j=(row.get('journal') or '').strip().lower()
    excluded={x.strip().lower() for x in policy.get('excluded_journals',[]) if str(x).strip()}
    preferred={x.strip().lower() for x in policy.get('preferred_journals',[]) if str(x).strip()}
    if j and j in excluded: return None
    bonus=int((policy.get('ranking') or {}).get('preferred_journal_bonus',6)) if j and j in preferred else 0
    return bonus

def _library_affinity(row, cache):
    import re, math
    stop={'the','and','for','with','from','using','into','this','that','are','was','were','study','paper','method','methods'}
    def toks(x): return {w for w in re.findall(r'[a-z][a-z0-9-]{2,}',(x or '').lower()) if w not in stop}
    a=toks((row.get('title') or '')+' '+(row.get('abstract') or '')[:1500])
    if not a:return 0.0
    best=0.0
    for x in list((cache.get('items') or {}).values())[:500]:
        b=toks(x.get('title',''))
        if not b:continue
        best=max(best,len(a&b)/math.sqrt(len(a)*len(b)))
    return best

def _watch_query(cfg, category):
    row=(cfg.get('watch') or {}).get(category) or {}
    q=str(row.get('query') or '').strip()
    if q: return q
    return ''

def _local_keyword_score(candidate, query):
    import re
    words={w for w in re.findall(r'[A-Za-z][A-Za-z0-9_-]{2,}',query.lower()) if w not in {'and','the','with','from','that','this','papers','research','methods','review'}}
    if not words: return 50
    text=(candidate.get('title','')+' '+candidate.get('abstract','')).lower(); hit=sum(1 for w in words if w in text)
    return min(100, int(35+65*hit/max(1,min(len(words),8))))

def _screen_candidates_with_llm(rows, category, threshold, instructions='', search_mode='latest'):
    if not rows: return []
    payload=[{'id':r['id'],'title':r['title'],'abstract':r.get('abstract','')[:2500],'year':r.get('year'),'source':r.get('source'),'cited_by_count':int(r.get('cited_by_count') or 0)} for r in rows]
    mode_rule = (
        "\nFOUNDATIONAL MODE: Do NOT penalize classic high-citation landmark papers solely because their abstract is missing or short."
        if str(search_mode or 'latest').lower() == 'foundational'
        else ""
    )
    prompt=f'''{read_prompts()['watch_screen']}
{read_prompts()['light_analysis']}

Score literature candidates for a researcher's personal library. Category: {category}.\nSHARED USER-EDITABLE TAXONOMY:\n{role_prompts_combined(BASE_DIR)}\nUser instructions: {instructions}{mode_rule}\nEvaluate every HARD user constraint (such as year range, starting milestone paper/era, required study type, or exact topic). Set passes_constraints=false for any paper that violates a hard constraint (for example, published before a requested starting year or completely off-topic).\nScore 0-100 primarily for RELEVANCE to the user's requested topic, then evidence/methodological value/novelty/reproducibility/recency (or landmark impact in foundational mode). Do not reward prestige if irrelevant. Return JSON only: array of objects {{id,score,passes_constraints,reason,classification,recommended_collections}}. passes_constraints must be a JSON boolean. classification must be one of research, methods, review. recommended_collections is an array of 0-2 concise suggested collection paths based ONLY on title/abstract/metadata; do not read or assume full text. One concise reason.\nCANDIDATES={json.dumps(payload,ensure_ascii=False)}'''
    raw_out,_side,_model=_llm_router().generate_for_task('watch_screening',prompt,expect_json=True)
    raw=(raw_out or '').strip().replace('```json','').replace('```','').strip(); scored=json.loads(raw)
    by={x['id']:x for x in rows}; out=[]
    for s in scored if isinstance(scored,list) else []:
        cid=str(s.get('id',''))
        if cid not in by: continue
        pc = s.get('passes_constraints', True)
        if pc is False or (isinstance(pc, str) and pc.strip().lower() in ('false', 'no', '0')):
            continue
        r=dict(by[cid]); r['score']=int(float(s.get('score',0) or 0)); r['passes_constraints']=True; r['reason']=str(s.get('reason','')); r['light_classification']=str(s.get('classification') or category); r['recommended_collections']=[str(x) for x in (s.get('recommended_collections') or [])[:2]]
        if r['score']>=threshold: out.append(r)
    return sorted(out,key=lambda x:x['score'],reverse=True)

def _frequency_days(freq):
    return {'daily':1,'weekly':7,'biweekly':14,'monthly':30}.get(str(freq or 'daily').lower(),1)

def _category_due(state, category, cfg, force=False):
    if force: return True
    last=_parse_iso(((state.get('categories') or {}).get(category) or {}).get('last_checked'))
    if not last: return True
    days=_frequency_days(((cfg.get('watch') or {}).get(category) or {}).get('frequency','daily'))
    return datetime.now() >= last + timedelta(days=days)

def _next_check(last_checked, frequency):
    last=_parse_iso(last_checked)
    if not last: return 'due now'
    return (last+timedelta(days=_frequency_days(frequency))).isoformat(timespec='seconds')

def run_watch_once(force=False, only_task_id=None, adhoc_task=None):
    cfg=read_settings(); tasks=([dict(adhoc_task)] if isinstance(adhoc_task,dict) else _watch_tasks_from_config(cfg,persist=True)); policy=_source_policy(cfg); saved=_json_read(WATCH_CANDIDATES_FILE,[]); state=_json_read(WATCH_STATE_FILE,{})
    state.setdefault('tasks',{}); state.setdefault('logs',{})
    existing_dois={(x.get('doi') or '').lower() for x in saved if x.get('doi')}; existing_titles={_norm_title(x.get('title')) for x in saved if x.get('title')}; rejected_titles={_norm_title(x.get('title')) for x in saved if x.get('status')=='rejected'}
    try:
        cache=_read_dashboard_cache(); library_dois={(x.get('doi') or '').lower() for x in (cache.get('items') or {}).values() if x.get('doi')}; library_titles={_norm_title(x.get('title')) for x in (cache.get('items') or {}).values()}
    except Exception: cache={}; library_dois=set(); library_titles=set()
    all_new=[]; source_calls=0; ran=[]; skipped=[]; execution=[]
    for task in tasks:
        tid=task.get('id'); name=task.get('name') or tid
        if only_task_id and tid!=only_task_id: continue
        if not task.get('enabled',True): skipped.append(tid); continue
        if not _watch_task_due(state,task,force): skipped.append(tid); continue
        query=str(task.get('query') or '').strip()
        if not query: skipped.append(tid); continue
        search_mode=str(task.get('search_mode') or 'latest').strip().lower()
        if search_mode not in ('latest','foundational','reviews'): search_mode='latest'
        src_category='review' if search_mode=='reviews' else 'mixed'
        raw=[]; cat_calls=0; source_counts={}; source_errors={}; attempted=[]; last_checked=None if isinstance(adhoc_task,dict) else (state.get('tasks',{}).get(tid) or {}).get('last_checked')
        # Parse explicit or compiled year bounds for deterministic hard gating.
        year_from = task.get('year_from')
        year_to = task.get('year_to')
        if year_from is None or year_to is None:
            m_yr = re.search(r'\byear\s*:\s*(\d{4})\s*-\s*(\d{4})\b', query, re.I)
            if m_yr:
                if year_from is None: year_from = int(m_yr.group(1))
                if year_to is None: year_to = int(m_yr.group(2))
        try: year_from = int(year_from) if year_from not in (None, '') else None
        except Exception: year_from = None
        try: year_to = int(year_to) if year_to not in (None, '') else None
        except Exception: year_to = None
        anchor_queries = [str(a).strip() for a in (task.get('anchor_queries') or []) if str(a).strip()]
        has_constraints = bool(year_from or year_to or task.get('semantic_filters') or search_mode == 'foundational' or anchor_queries)
        s2_has_key = bool(os.getenv('SEMANTIC_SCHOLAR_API_KEY', '').strip())
        # Source Router: free text/semantic intent decides needs; deterministic capability profiles decide order.
        # The task's source list is a hard allow-list, so manual Advanced overrides are always respected.
        allowed_sources=list(task.get('sources') or [])
        health=(state.get('source_health') or {})
        routing=_route_sources(task.get('semantic_plan') or {},query,str(task.get('instructions') or ''),allowed_sources,health)
        routed_sources=(routing.get('tier1') or [])
        tier2_sources=(routing.get('tier2') or [])
        if not routed_sources: routed_sources=allowed_sources; tier2_sources=[]
        task['_source_routing']=routing
        # If an explicit ORCID is present, resolve the target person once. This locks
        # identity at the entity level; individual paper records need not repeat ORCID.
        identity=None
        try:
            if re.search(r'orcid\s*:',query,re.I): identity=_openalex_resolve_author_identity(query)
        except Exception as _identity_exc:
            source_errors['identity']=f'{type(_identity_exc).__name__}: {_identity_exc}'
        entity_resolution=None
        entity_direct=False
        if isinstance(adhoc_task,dict) and str(task.get('semantic_mode') or '').upper()=='ENTITY_PUBLICATIONS':
            try:
                entity_resolution=_resolve_person(task.get('semantic_plan') or {})
                if entity_resolution.get('resolved') and entity_resolution.get('openalex_author_id'):
                    requested=max(int(task.get('max_candidates',10))*5,30)
                    raw=_fetch_author_works(entity_resolution.get('openalex_author_id'),min(requested,80))
                    source_counts['openalex_entity']=len(raw); attempted.append('openalex_entity'); cat_calls+=2
                    identity=entity_resolution; entity_direct=True
                else:
                    source_errors['identity_resolution']=entity_resolution.get('reason','Researcher identity unresolved')
            except Exception as exc:
                source_errors['identity_resolution']=f'{type(exc).__name__}: {exc}'
        requested_n=max(1,int(task.get('max_candidates',25)))
        fetch_n = min(60, max(requested_n * 4, 40)) if (isinstance(adhoc_task, dict) and has_constraints) else (min(max(requested_n * 2, 12), 30) if isinstance(adhoc_task, dict) else min(requested_n, 30))
        target_raw = max(fetch_n, 40) if has_constraints else max(requested_n * 3, 20)
        query_rounds=[str(q).strip() for q in (task.get('query_rounds') or [query]) if str(q).strip()] or [query]
        round_log=[]
        entity_unresolved=bool(isinstance(adhoc_task,dict) and str(task.get('semantic_mode') or '').upper()=='ENTITY_PUBLICATIONS' and not entity_direct)
        # Always run explicit milestone anchor sub-queries first so landmark papers are never skipped.
        if not entity_direct and not entity_unresolved and anchor_queries:
            anc_before=len(raw); anc_counts={}; anc_errors={}
            for aq in anchor_queries[:2]:
                for src in ('openalex', 'arxiv'):
                    if src not in allowed_sources: continue
                    if src=='arxiv' and not policy.get('allow_preprints',True): continue
                    before=len(raw)
                    if src not in attempted: attempted.append(src)
                    try:
                        if src=='openalex': raw+=_openalex_search(aq,12,policy,last_checked,'mixed',sort_mode='foundational'); cat_calls+=1
                        elif src=='arxiv': raw+=_arxiv_search(aq,10,policy,last_checked,'mixed'); cat_calls+=1
                    except Exception as source_exc:
                        anc_errors[src]=f'{type(source_exc).__name__}: {source_exc}'
                    got=len(raw)-before; anc_counts[src]=anc_counts.get(src,0)+got; source_counts[src]=source_counts.get(src,0)+got
            round_log.append({'round':'anchor','query':' | '.join(anchor_queries[:2]),'sources':anc_counts,'errors':anc_errors,'raw_added':len(raw)-anc_before})
        for round_idx,round_query in enumerate(query_rounds[:3],1):
            if entity_direct or entity_unresolved: break
            round_before=len(raw); round_counts={}; round_errors={}
            for src in routed_sources:
                before=len(raw)
                if src not in attempted: attempted.append(src)
                try:
                    n=fetch_n
                    if src=='pubmed': raw+=_pubmed_search(round_query,n,policy,last_checked,src_category); cat_calls+=2
                    elif src=='europe_pmc': raw+=_europe_pmc_search(round_query,n,policy,last_checked,src_category); cat_calls+=1
                    elif src=='arxiv' and policy.get('allow_preprints',True): raw+=_arxiv_search(round_query,n,policy,last_checked,src_category); cat_calls+=1
                    elif src=='openalex': raw+=_openalex_search(round_query,min(max(n*2,20),50),policy,last_checked,src_category,sort_mode=search_mode); cat_calls+=1
                    elif src=='crossref': raw+=_crossref_search(round_query,n,policy,last_checked,src_category,sort_mode=search_mode); cat_calls+=1
                    elif src=='semantic_scholar':
                        if _semantic_scholar_cooldown_remaining()>0:
                            if s2_has_key:
                                raise RuntimeError(f'rate-limit cooldown active ({_semantic_scholar_cooldown_remaining()}s remaining)')
                            continue
                        raw+=_semantic_scholar_search(round_query,n,policy,last_checked,src_category,sort_mode=search_mode); cat_calls+=1
                except Exception as source_exc:
                    key=src if round_idx==1 else f'{src}@round{round_idx}'
                    source_errors[key]=f'{type(source_exc).__name__}: {source_exc}'; round_errors[src]=source_errors[key]
                    try:
                        with open(BASE_DIR/'agent.log','a',encoding='utf-8') as f:f.write('\nWATCH SOURCE ERROR '+src+' ROUND '+str(round_idx)+'\n'+traceback.format_exc()+'\n')
                    except Exception: pass
                got=len(raw)-before; round_counts[src]=got; source_counts[src]=source_counts.get(src,0)+got
                sh=state.setdefault('source_health',{}).setdefault(src,{})
                if src in round_errors:
                    sh['consecutive_failures']=int(sh.get('consecutive_failures') or 0)+1; sh['last_error']=round_errors[src]; sh['last_error_at']=datetime.now().isoformat(timespec='seconds')
                else:
                    sh['consecutive_failures']=0; sh['last_ok_at']=datetime.now().isoformat(timespec='seconds'); sh['last_results']=got
            round_log.append({'round':round_idx,'query':round_query,'sources':round_counts,'errors':round_errors,'raw_added':len(raw)-round_before})
            # Primary wording wins. Expand only when recall is still clearly thin.
            if len(raw) >= target_raw: break
        # Tier 2 is marginal-coverage fallback: only call it when Tier 1 did not produce enough raw evidence.
        if not entity_direct and not entity_unresolved and len(raw)<target_raw and tier2_sources:
            fallback_query=query_rounds[min(len(round_log),len(query_rounds))-1] if query_rounds else query
            wave_before=len(raw); wave_counts={}; wave_errors={}
            for src in tier2_sources:
                before=len(raw); attempted.append(src)
                try:
                    n=fetch_n
                    if src=='pubmed': raw+=_pubmed_search(fallback_query,n,policy,last_checked,src_category); cat_calls+=2
                    elif src=='europe_pmc': raw+=_europe_pmc_search(fallback_query,n,policy,last_checked,src_category); cat_calls+=1
                    elif src=='arxiv' and policy.get('allow_preprints',True): raw+=_arxiv_search(fallback_query,n,policy,last_checked,src_category); cat_calls+=1
                    elif src=='openalex': raw+=_openalex_search(fallback_query,min(max(n*2,20),50),policy,last_checked,src_category,sort_mode=search_mode); cat_calls+=1
                    elif src=='crossref': raw+=_crossref_search(fallback_query,n,policy,last_checked,src_category,sort_mode=search_mode); cat_calls+=1
                    elif src=='semantic_scholar':
                        if _semantic_scholar_cooldown_remaining()>0:
                            if s2_has_key:
                                raise RuntimeError(f'rate-limit cooldown active ({_semantic_scholar_cooldown_remaining()}s remaining)')
                            continue
                        raw+=_semantic_scholar_search(fallback_query,n,policy,last_checked,src_category,sort_mode=search_mode); cat_calls+=1
                except Exception as source_exc:
                    source_errors[src]=f'{type(source_exc).__name__}: {source_exc}'; wave_errors[src]=source_errors[src]
                got=len(raw)-before; wave_counts[src]=got; source_counts[src]=source_counts.get(src,0)+got
                sh=state.setdefault('source_health',{}).setdefault(src,{})
                if src in wave_errors: sh['consecutive_failures']=int(sh.get('consecutive_failures') or 0)+1; sh['last_error']=wave_errors[src]
                else: sh['consecutive_failures']=0; sh['last_ok_at']=datetime.now().isoformat(timespec='seconds'); sh['last_results']=got
                if len(raw)>=target_raw: break
            round_log.append({'round':'source-tier-2','query':fallback_query,'sources':wave_counts,'errors':wave_errors,'raw_added':len(raw)-wave_before})
        source_calls+=cat_calls
        # Cross-source evidence fusion: merge duplicate observations field-by-field while preserving provenance/conflicts.
        raw=_reconcile_metadata_records(raw)
        # Exact-person gate: once ORCID resolves to an OpenAlex author entity, reject
        # same-name papers that cannot be linked to that author's work set. Missing
        # ORCID on a paper is allowed; DOI/title-year linkage is sufficient.
        identity_rejected=0
        if identity and identity.get('resolved') and not entity_direct:
            _kept=[]
            for _r in raw:
                if _openalex_candidate_matches_identity(_r,identity): _kept.append(_r)
                else: identity_rejected+=1
            raw=_kept
        ded=[]; seen=set(); year_rejected=0
        for r in raw:
            doi=(r.get('doi') or '').lower(); nt=_norm_title(r.get('title')); ext=str(r.get('openalex_id') or r.get('external_id') or ''); yr=str(r.get('year') or ''); key=('doi',doi) if doi else (('title',nt) if nt else ('id',r.get('source'),ext))
            # One-off Quick Search is a retrieval tool, not only a new-paper detector.
            # Previously seen Watch history must not make a valid search appear empty.
            # Saved/scheduled Watch Tasks still suppress previously seen candidates.
            seen_before = (doi in existing_dois or nt in existing_titles)
            if not nt or key in seen or doi in library_dois or nt in library_titles or (seen_before and not isinstance(adhoc_task,dict)): continue
            # Hard deterministic year gating when year bounds are present.
            if year_from is not None or year_to is not None:
                m_y = re.search(r'(\d{4})', yr)
                if m_y:
                    y_int = int(m_y.group(1))
                    if (year_from is not None and y_int < year_from) or (year_to is not None and y_int > year_to):
                        year_rejected += 1
                        continue
            seen.add(key); r['id']=_candidate_id(r['source'],r.get('external_id',''),r['title']); r['watch_task_id']=tid; r['watch_task_name']=name; r['local_score']=_local_keyword_score(r,query)
            jb=_journal_adjust(r,policy)
            if jb is None: continue
            affinity=0.0 if isinstance(adhoc_task,dict) else _library_affinity(r,cache)
            r['library_affinity']=round(affinity,3); r['journal_bonus']=jb; r['local_score']=min(100,int(r['local_score']+jb+affinity*int((policy.get('ranking') or {}).get('library_affinity_weight',12))))
            if rejected_titles:
                words=set(nt.split()); overlap=max((len(words & set(t.split()))/max(1,len(words)) for t in rejected_titles),default=0); r['local_score']=max(0,int(r['local_score']-20*overlap))
            try:
                _yr=int(str(r.get('year') or '')[:4]); _far_future=_yr>datetime.now().year+2
            except Exception: _far_future=False
            _corroborated=int(r.get('metadata_source_count') or 1)>=2
            r['date_plausibility']='low' if (_far_future and not _corroborated) else 'normal'
            if r['date_plausibility']=='low': r['date_warning']='far-future date is not cross-source corroborated'
            ded.append(r)
        # 0-cost local embedding semantic rerank before LLM screening.
        sem_scores=None
        try:
            if ded:
                cand_texts=[f"{r.get('title','')}. {r.get('abstract','')[:1200]}" for r in ded]
                sem_scores=score_texts_with_embeddings(query,cand_texts,local_llm_cfg=_local_llm_cfg())
        except Exception:
            sem_scores=None
        if sem_scores and len(sem_scores)==len(ded):
            for i,r in enumerate(ded):
                s01=max(0.0,min(1.0,float(sem_scores[i])))
                r['semantic_score']=round(s01*100.0,1)
                r['local_score']=min(100,int(round(0.65*r['local_score']+0.35*(s01*100.0))))
        if search_mode=='foundational':
            for r in ded:
                cites=int(r.get('cited_by_count') or 0)
                boost=min(20,int(round(math.log1p(max(0,cites))*3.0)))
                r['local_score']=min(100,int(r['local_score'])+boost)
            ded.sort(key=lambda x:(x['local_score'],int(x.get('cited_by_count') or 0)),reverse=True)
        else:
            ded.sort(key=lambda x:x['local_score'],reverse=True)
        unique_count=len(ded)
        configured_llm_cap = int((cfg.get('limits') or {}).get('max_llm_screenings_per_day',30))
        effective_llm_cap = max(configured_llm_cap, 40) if (isinstance(adhoc_task, dict) and has_constraints) else configured_llm_cap
        max_llm=min(effective_llm_cap,len(ded)); ded=ded[:max_llm]
        threshold=int(task.get('threshold',80)); instructions=str(task.get('instructions') or '').strip(); semantic_plan=task.get('semantic_plan') if isinstance(task.get('semantic_plan'),dict) else {}; screen_instruction=('Search query: '+query)+(('\nSelection instructions: '+instructions) if instructions else '')+(('\nStructured search intent: '+json.dumps(semantic_plan,ensure_ascii=False)) if semantic_plan else '')
        if year_from is not None or year_to is not None:
            screen_instruction += f"\nHARD YEAR CONSTRAINT: {year_from or ''}-{year_to or ''}"
        try:
            scored=_screen_candidates_with_llm(ded,'mixed',threshold,screen_instruction,search_mode=search_mode)
        except Exception as screen_exc:
            source_errors['screening']=f'{type(screen_exc).__name__}: {screen_exc}'
            # Retrieval remains usable when the screening model is unavailable. Preserve local order.
            scored=[]
            for r in ded:
                q=dict(r); q['score']=int(q.get('local_score',50)); q['reason']='Fallback ranking: semantic screening unavailable'; q['light_classification']='other'; q['recommended_collections']=[]
                if q['score']>=threshold: scored.append(q)
        ranking=str(((task.get('semantic_plan') or {}).get('output') or {}).get('ranking') or '').lower()
        if search_mode=='foundational':
            scored.sort(key=lambda x:(int(x.get('score',0)),int(x.get('cited_by_count') or 0)),reverse=True)
        elif ranking in ('newest','newest_then_relevance'):
            scored.sort(key=lambda x:(0 if x.get('date_plausibility')=='low' else 1,str(x.get('published') or x.get('year') or ''),int(x.get('score',0))),reverse=True)
        # Final invariant after semantic screening: never expose the same DOI/title twice.
        _final=[]; _final_seen=set()
        for _r in scored:
            _doi=str(_r.get('doi') or '').strip().lower(); _nt=_norm_title(_r.get('title'))
            _k=('doi',_doi) if _doi else ('title',_nt)
            if not _nt or _k in _final_seen: continue
            _final_seen.add(_k); _final.append(_r)
        scored=_final
        filtered_out_count = max(0, len(ded) - len(scored)) + year_rejected
        found=scored[:int(task.get('max_candidates',25))]
        for x in found: x['watch_task_id']=tid; x['watch_task_name']=name; x['category']=x.get('light_classification') or 'other'
        all_new+=found; now=datetime.now().isoformat(timespec='seconds')
        logrow={'ts':now,'mode':'quick' if isinstance(adhoc_task,dict) else ('manual' if force else 'scheduled'),'query':query,'sources':source_counts,'source_errors':source_errors,'attempted_sources':attempted,'raw':len(raw),'identity_confirmed':len(raw),'unique':unique_count,'screened':len(ded),'recommended':len(found),'filtered_out_by_constraints':filtered_out_count,'year_rejected':year_rejected,'source_requests':cat_calls,'query_rounds':round_log,'identity_rejected':identity_rejected,'resolved_author':((identity or {}).get('author') or {}).get('display_name',''),'openalex_author_id':(identity or {}).get('openalex_author_id',''),'entity_resolution':entity_resolution or {},'entity_direct':entity_direct,'metadata_reconciled':sum(1 for _r in raw if int(_r.get('metadata_source_count') or 1)>1),'metadata_conflicts':sum(1 for _r in raw if _r.get('metadata_conflicts')),'source_routing':routing}
        if not isinstance(adhoc_task,dict):
            state['tasks'][tid]={'name':name,'last_checked':now,'next_check':_next_check(now,task.get('frequency','daily')),'frequency':task.get('frequency','daily'),'new_candidates':len(found),'source_requests':cat_calls,'query_rounds':round_log,'identity_rejected':identity_rejected,'resolved_author':((identity or {}).get('author') or {}).get('display_name',''),'openalex_author_id':(identity or {}).get('openalex_author_id',''),'entity_resolution':entity_resolution or {},'entity_direct':entity_direct,'metadata_reconciled':sum(1 for _r in raw if int(_r.get('metadata_source_count') or 1)>1),'metadata_conflicts':sum(1 for _r in raw if _r.get('metadata_conflicts')),'source_routing':routing}
            _watch_task_log(state,tid,logrow)
        execution.append({'task_id':tid,'task_name':name,**logrow})
        ran.append(tid)
    byid={x.get('id'):x for x in saved if x.get('id')}
    for x in all_new: x['status']='candidate'; x['found_at']=datetime.now().isoformat(timespec='seconds'); byid[x['id']]=x
    result=list(byid.values()); result.sort(key=lambda x:(x.get('status')=='candidate',x.get('score',0),x.get('found_at','')),reverse=True); _json_write(WATCH_CANDIDATES_FILE,result)
    state.update({'last_run':datetime.now().isoformat(timespec='seconds'),'source_requests':source_calls,'new_candidates':len(all_new),'ran_tasks':ran,'skipped_tasks':skipped}); _json_write(WATCH_STATE_FILE,state)
    return {'candidates':[x for x in result if x.get('status')=='candidate'],'new_candidates':len(all_new),'source_requests':source_calls,'ran_tasks':ran,'skipped_tasks':skipped,'execution':execution,'state':state}

def _find_inbox_key(agent=None):
    """Resolve the active Inbox folder key from the local SQLite library."""
    return _lib().get_inbox_key(read_settings())

def _creator_from_name(name):
    parts=(name or '').strip().split()
    if not parts:return None
    if len(parts)==1:return {'creatorType':'author','lastName':parts[0],'firstName':''}
    return {'creatorType':'author','lastName':parts[-1],'firstName':' '.join(parts[:-1])}

@app.post('/watch/run')
def watch_run_api():
    try:
        data=request.get_json(silent=True) or {}; r=run_watch_once(force=bool(data.get('force',False))); return jsonify(ok=True,message=f"Watch complete: {r['new_candidates']} new candidates; {r['source_requests']} source requests",**r)
    except Exception as exc:
        return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500

@app.get('/watch/candidates')
def watch_candidates_api():
    rows=_json_read(WATCH_CANDIDATES_FILE,[])
    return jsonify(ok=True,candidates=[x for x in rows if x.get('status','candidate')=='candidate'],maybe=[x for x in rows if x.get('status')=='maybe'],history=[x for x in rows if x.get('status') in ('accepted','rejected')],state=_json_read(WATCH_STATE_FILE,{}))

@app.post('/watch/history/clear')
def watch_history_clear_api():
    """Delete Watch candidate history only. Never touches Zotero, Tasks, run logs, Candidates, or Maybe."""
    data=request.get_json(silent=True) or {}
    ids={str(x) for x in (data.get('ids') or []) if str(x)}
    rows=_json_read(WATCH_CANDIDATES_FILE,[])
    history_status={'accepted','rejected'}
    before=len(rows)
    if ids:
        rows=[x for x in rows if not (x.get('status') in history_status and str(x.get('id')) in ids)]
    else:
        rows=[x for x in rows if x.get('status') not in history_status]
    deleted=before-len(rows)
    _json_write(WATCH_CANDIDATES_FILE,rows)
    return jsonify(ok=True,deleted=deleted,message=f'Deleted {deleted} Watch history record'+('' if deleted==1 else 's'))

@app.post('/watch/candidate/<cid>/reject')
def watch_reject_api(cid):
    rows=_json_read(WATCH_CANDIDATES_FILE,[]); found=False
    for x in rows:
        if x.get('id')==cid: x['status']='rejected'; found=True
    _json_write(WATCH_CANDIDATES_FILE,rows)
    return jsonify(ok=found,message='Candidate rejected' if found else 'Candidate not found'), (200 if found else 404)

@app.post('/watch/candidate/<cid>/restore')
def watch_restore_api(cid):
    rows=_json_read(WATCH_CANDIDATES_FILE,[]); found=False
    for x in rows:
        if x.get('id')==cid: x['status']='candidate'; x['restored_at']=datetime.now().isoformat(timespec='seconds'); found=True
    _json_write(WATCH_CANDIDATES_FILE,rows)
    return jsonify(ok=found,message='Candidate restored' if found else 'Candidate not found'), (200 if found else 404)

@app.post('/watch/candidate/<cid>/maybe')
def watch_maybe_api(cid):
    rows=_json_read(WATCH_CANDIDATES_FILE,[]); found=False
    for x in rows:
        if x.get('id')==cid: x['status']='maybe'; x['maybe_at']=datetime.now().isoformat(timespec='seconds'); found=True
    _json_write(WATCH_CANDIDATES_FILE,rows)
    return jsonify(ok=found,message='Candidate saved for later' if found else 'Candidate not found'), (200 if found else 404)

def _candidate_pdf_urls(cand):
    """Only deterministic/public PDF endpoints. No HTML scraping."""
    urls=[]; src=cand.get('source'); eid=str(cand.get('external_id') or '')
    if src=='arxiv' and eid:
        urls.append('https://export.arxiv.org/pdf/'+eid+'.pdf')
    # Europe PMC OA: PMCID can be fetched from its public REST full-text endpoint.
    if src=='europe_pmc' and eid.upper().startswith('PMC'):
        urls.append('https://www.ebi.ac.uk/europepmc/webservices/rest/'+eid+'/fullTextPDF')
    return urls

def _download_candidate_pdf(cand):
    meta={'title':cand.get('title',''),'authors':cand.get('authors',[]),'doi':cand.get('doi',''),'arxiv_id':cand.get('arxiv_id',''),'url':cand.get('url',''),'extra':cand.get('extra','')}
    contact=str((read_settings().get('pdf_recovery') or {}).get('unpaywall_email') or '').strip()
    candidates=[]
    for u in _candidate_pdf_urls(cand): candidates.append({'source':str(cand.get('source') or 'source API'),'url':u,'version':'','license':''})
    candidates += pdf_oa_candidates(meta,contact)
    path,prov=pdf_download_candidates(meta,candidates,_download_dir(),timeout=15)
    return path, (prov or {})

def _attach_local_pdf_best_effort(agent,parent_key,path):
    return pdf_attach_local(_lib(),parent_key,path,BASE_DIR/'agent.log',source='watch',cleanup_source=True)

def _pdf_text_token_estimate(path):
    return pdf_token_estimate(path)

def _long_paper_threshold():
    """80th percentile of known accepted PDF token estimates; conservative fallback until enough history exists."""
    rows=_json_read(WATCH_CANDIDATES_FILE,[])
    vals=sorted(int(x.get('pdf_token_estimate') or 0) for x in rows if int(x.get('pdf_token_estimate') or 0)>0)
    if len(vals)>=5:
        pct=float((read_settings().get('automation') or {}).get('long_paper_percentile',80))/100.0
        i=min(len(vals)-1, max(0, int((len(vals)-1)*pct)))
        return max(30000, vals[i])
    return 60000

def _auto_analyze_after_accept(item_key):
    """Queue full analysis immediately after a PDF is attached; TaskQueueManager handles serialization."""
    if not item_key:
        return
    try:
        _enqueue_analysis_job('process', item_key, False)
    except Exception:
        pass


_accept_bg_lock = threading.Lock()
_watch_file_lock = threading.Lock()
_accept_bg_state = {
    'active': False,
    'batch_id': '',
    'total': 0,
    'done': 0,
    'recovered_pdfs': 0,
    'enriched': 0,
    'message': '',
    'finished_at': '',
}


def _accept_bg_snapshot():
    with _accept_bg_lock:
        return dict(_accept_bg_state)


def _accept_candidate_fast(cand, lib, settings=None):
    """Commit an accepted Watch candidate straight into local SQLite (00_Inbox) without network I/O."""
    st = settings if isinstance(settings, dict) else read_settings()
    inbox = lib.get_inbox_key(st)
    tags = ['watch-agent', 'watch-' + str(cand.get('category', 'candidate'))]
    for rp in (cand.get('recommended_collections') or [])[:3]:
        tags.append('agent-rec:' + str(rp)[:80])
    meta = {
        'title': cand.get('title', 'Untitled'),
        'year': cand.get('year', ''),
        'published': cand.get('year', ''),
        'journal': cand.get('journal', ''),
        'doi': cand.get('doi', ''),
        'url': cand.get('url', ''),
        'abstract': cand.get('abstract', ''),
        'authors': cand.get('authors', []),
    }
    item, is_dup = lib.add_item(
        meta,
        collection_keys=[inbox] if inbox else [],
        tags=tags,
        source_origin='watch',
        deduplicate=True,
        settings=st,
    )
    cand['status'] = 'accepted'
    cand['accepted_at'] = datetime.now().isoformat(timespec='seconds')
    cand['item_key'] = item['key']
    for _k in ('score', 'local_score', 'library_affinity', 'journal_bonus', 'reason'):
        cand.pop(_k, None)
    return item['key'], is_dup


def _process_one_accept_enrichment(pair, auto_download_pdf, settings):
    """Network worker task for one accepted paper (metadata enrichment + OA PDF download)."""
    cid = pair.get('cid', '')
    item_key = pair.get('item_key', '')
    cand = dict(pair.get('cand') or {})
    enriched_patch = {}
    pdf_path = None
    pdf_prov = {}
    try:
        if not str(cand.get('abstract') or '').strip() or not str(cand.get('doi') or '').strip():
            found = enrich_metadata(str(cand.get('title') or ''), str(cand.get('doi') or ''))
            if isinstance(found, dict):
                if not str(cand.get('abstract') or '').strip() and found.get('abstract'):
                    enriched_patch['abstract'] = str(found['abstract'])
                if not str(cand.get('doi') or '').strip() and found.get('doi'):
                    enriched_patch['doi'] = str(found['doi'])
                if not str(cand.get('pmid') or '').strip() and found.get('pmid'):
                    enriched_patch['pmid'] = str(found['pmid'])
                if not str(cand.get('journal') or '').strip() and found.get('journal'):
                    enriched_patch['journal'] = str(found['journal'])
                if enriched_patch:
                    cand.update(enriched_patch)
    except Exception:
        pass
    if auto_download_pdf:
        try:
            pdf_path, pdf_prov = _download_candidate_pdf(cand)
            found_aid = str((pdf_prov or {}).get('arxiv_id') or '').strip()
            if found_aid and not str(cand.get('arxiv_id') or '').strip():
                enriched_patch['arxiv_id'] = found_aid
        except Exception:
            pdf_path = None
            pdf_prov = {}
    token_est = _pdf_text_token_estimate(pdf_path) if pdf_path else 0
    return {
        'cid': cid,
        'item_key': item_key,
        'enriched_patch': enriched_patch,
        'pdf_path': str(pdf_path) if pdf_path else '',
        'token_est': token_est,
    }


def _run_accept_enrichment_batch(batch, progress_cb=None):
    batch_id = uuid.uuid4().hex[:10]
    total = len(batch)
    start_msg = f"Enriching & fetching PDFs 0/{total}..."
    with _accept_bg_lock:
        _accept_bg_state.update({
            'active': True,
            'batch_id': batch_id,
            'total': total,
            'done': 0,
            'recovered_pdfs': 0,
            'enriched': 0,
            'message': start_msg,
        })
    if callable(progress_cb):
        progress_cb('enriching', start_msg)
    try:
        settings = read_settings()
        auto_cfg = settings.get('automation') or {}
        auto_download_pdf = bool(auto_cfg.get('auto_download_pdf', True))
        auto_summary = bool(auto_cfg.get('auto_summary_after_accept', True))
        lib = _lib()
        threshold = _long_paper_threshold()
        attached_keys = []
        touched_keys = []
        cand_updates = {}
        done_count = 0
        pdf_count = 0
        enrich_count = 0

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(_process_one_accept_enrichment, pair, auto_download_pdf, settings) for pair in batch]
            for fut in futures:
                try:
                    res = fut.result()
                except Exception:
                    res = None
                done_count += 1
                if res:
                    cid = res['cid']
                    item_key = res['item_key']
                    touched_keys.append(item_key)
                    patch = res.get('enriched_patch') or {}
                    attached = False
                    pdf_str = res.get('pdf_path') or ''
                    token_est = int(res.get('token_est') or 0)
                    if patch:
                        try:
                            cur = lib.get_item(item_key)
                            if cur:
                                safe_patch = {k: v for k, v in patch.items() if v and not str(cur.get(k) or '').strip()}
                                if safe_patch:
                                    lib.update_item(item_key, safe_patch)
                                    enrich_count += 1
                        except Exception:
                            pass
                    if pdf_str:
                        try:
                            cur = lib.get_item(item_key)
                            if cur and not cur.get('has_pdf'):
                                attached, _ = _attach_local_pdf_best_effort(lib, item_key, Path(pdf_str))
                                if attached:
                                    pdf_count += 1
                                    if auto_summary and token_est < threshold:
                                        attached_keys.append(item_key)
                        except Exception:
                            attached = False
                    cand_updates[cid] = {
                        'local_pdf': pdf_str,
                        'pdf_attached': bool(attached),
                        'pdf_token_estimate': token_est,
                        'long_paper_threshold': threshold,
                    }
                    if patch.get('abstract'):
                        cand_updates[cid]['abstract'] = patch['abstract']
                    if patch.get('doi'):
                        cand_updates[cid]['doi'] = patch['doi']
                    if patch.get('arxiv_id'):
                        cand_updates[cid]['arxiv_id'] = patch['arxiv_id']
                prog_msg = f"Enriching & fetching PDFs {done_count}/{total}..."
                with _accept_bg_lock:
                    _accept_bg_state.update({
                        'done': done_count,
                        'recovered_pdfs': pdf_count,
                        'enriched': enrich_count,
                        'message': prog_msg,
                    })
                if callable(progress_cb):
                    progress_cb('enriching', prog_msg)

        if cand_updates:
            with _watch_file_lock:
                rows = _json_read(WATCH_CANDIDATES_FILE, [])
                for row in rows:
                    upd = cand_updates.get(row.get('id'))
                    if upd:
                        row.update(upd)
                _json_write(WATCH_CANDIDATES_FILE, rows)

        try:
            _refresh_dashboard_snapshot(sync_mirror=True)
        except Exception:
            pass
        unique_touched = list(dict.fromkeys(k for k in touched_keys if k))
        if unique_touched:
            _schedule_local_index(only_keys=unique_touched)
        if auto_summary and attached_keys:
            for ak in dict.fromkeys(attached_keys):
                _auto_analyze_after_accept(ak)

        summary = f"Accepted batch ready: {enrich_count} enriched, {pdf_count} PDF(s) attached."
        with _accept_bg_lock:
            _accept_bg_state.update({
                'active': False,
                'done': done_count,
                'recovered_pdfs': pdf_count,
                'enriched': enrich_count,
                'message': summary,
                'finished_at': datetime.now().isoformat(timespec='seconds'),
            })
        return summary
    except Exception:
        with _accept_bg_lock:
            _accept_bg_state.update({
                'active': False,
                'message': 'Background enrichment encountered an error.',
                'finished_at': datetime.now().isoformat(timespec='seconds'),
            })
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nACCEPT ENRICHMENT ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        raise


def _enqueue_post_accept_enrichment(accepted_pairs):
    if not accepted_pairs:
        return None
    batch = list(accepted_pairs)
    n = len(batch)
    label = f"Enrich & fetch PDFs ({n} paper{'s' if n != 1 else ''})"
    return _task_queue.enqueue(
        kind='accept_enrichment',
        label=label,
        fn=lambda progress_cb: _run_accept_enrichment_batch(batch, progress_cb=progress_cb),
        meta={'count': n},
    )


@app.post('/watch/candidate/<cid>/accept')
def watch_accept_api(cid):
    with _watch_file_lock:
        rows = _json_read(WATCH_CANDIDATES_FILE, [])
        cand = next((x for x in rows if x.get('id') == cid), None)
        if not cand:
            return jsonify(ok=False, message='Candidate not found'), 404
        try:
            lib = _lib()
            settings = read_settings()
            parent_key, is_dup = _accept_candidate_fast(cand, lib, settings=settings)
            _json_write(WATCH_CANDIDATES_FILE, rows)
            cand_copy = dict(cand)
        except Exception as exc:
            return jsonify(ok=False, error=f'{type(exc).__name__}: {exc}'), 500
    _refresh_dashboard_snapshot(sync_mirror=False)
    _enqueue_post_accept_enrichment([{'cid': cid, 'item_key': parent_key, 'cand': cand_copy}])
    suffix = ' (merged with existing paper)' if is_dup else ''
    return jsonify(
        ok=True,
        message='Accepted to Inbox' + suffix + ' · enriching metadata & PDFs in background',
        item_key=parent_key,
        duplicate=is_dup,
        enrichment_queued=True,
    )


@app.post('/watch/batch')
def watch_batch_api():
    data=request.get_json(silent=True) or {}; ids=list(dict.fromkeys(data.get('ids') or [])); action=str(data.get('action') or '')
    if action not in ('accept','maybe','reject') or not ids:return jsonify(ok=False,message='ids and valid action required'),400
    if action == 'accept':
        accepted_pairs = []
        errors = []
        lib = _lib()
        settings = read_settings()
        with _watch_file_lock:
            rows = _json_read(WATCH_CANDIDATES_FILE, [])
            by_id = {x.get('id'): x for x in rows if x.get('id')}
            for cid in ids:
                cand = by_id.get(cid)
                if not cand:
                    errors.append({'id': cid, 'error': 'Candidate not found'})
                    continue
                try:
                    parent_key, _is_dup = _accept_candidate_fast(cand, lib, settings=settings)
                    accepted_pairs.append({'cid': cid, 'item_key': parent_key, 'cand': dict(cand)})
                except Exception as exc:
                    errors.append({'id': cid, 'error': str(exc)})
            if accepted_pairs:
                _json_write(WATCH_CANDIDATES_FILE, rows)
        if accepted_pairs:
            _refresh_dashboard_snapshot(sync_mirror=False)
            _enqueue_post_accept_enrichment(accepted_pairs)
        msg = f'Accepted {len(accepted_pairs)} paper(s) to Inbox · enriching metadata & PDFs in background' if accepted_pairs else 'No candidates accepted'
        return jsonify(ok=not errors, processed=len(accepted_pairs), errors=errors, enrichment_queued=bool(accepted_pairs), message=msg)

    done=[]; errors=[]
    for cid in ids:
        try:
            if action=='maybe':
                with app.test_request_context(): watch_maybe_api(cid)
            else:
                with app.test_request_context(): watch_reject_api(cid)
            done.append(cid)
        except Exception as e: errors.append({'id':cid,'error':str(e)})
    return jsonify(ok=not errors,processed=len(done),errors=errors,message=f'{action.title()}: {len(done)} processed')

@app.post("/shutdown")
def shutdown_server():
    def _exit_later():
        time.sleep(0.35)
        os._exit(0)
    threading.Thread(target=_exit_later, daemon=True).start()
    return jsonify(ok=True, message="Literature Agent server shutting down")

def _summary_text_for_item(agent, item_key):
    raw = _lib().get_research_card_raw(item_key)
    return strip_html(raw) if raw else ""


@app.get("/related/<item_key>")
def related_papers(item_key):
    """Entire-Library related-paper retrieval: local recall first, one Primary-LLM relation pass second.

    Never requires PDF or Research Card. Saved results are reused while the library evidence
    fingerprint is unchanged; ?refresh=1 forces a fresh relation pass.
    """
    try:
        cache=_read_dashboard_cache(); items=cache.get('items') or {}; aliases=cache.get('aliases') or {}
        canonical=aliases.get(item_key,item_key); target=items.get(canonical)
        if not target:return jsonify(ok=False,message='Item not cached'),404
        force=str(request.args.get('refresh') or '').lower() in ('1','true','yes')

        # Fingerprint evidence, not folders/timestamps. Filing a paper does not invalidate Related;
        # adding/changing title or abstract does.
        evidence_rows=[]
        for k,r in sorted(items.items()):
            if aliases.get(k,k)!=k: continue
            pid=_paper_identity(r)
            evidence_rows.append((pid,_norm_title(str(r.get('title') or '')),hashlib.sha1(str(r.get('abstract') or '').encode('utf-8')).hexdigest()[:12]))
        library_fp=hashlib.sha1(json.dumps(evidence_rows,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()[:20]
        target_pid=_paper_identity(target)
        db=_json_read(RELATED_RESULTS_FILE,{})
        saved=db.get(target_pid) if isinstance(db,dict) else None
        if saved and saved.get('library_fingerprint')==library_fp and not force:
            out=dict(saved)
            out.update({'ok':True,'cached':True,'gemini_calls':0})
            return jsonify(out)

        query=(str(target.get('title') or '')+'\n'+str(target.get('abstract') or '')[:3500]).strip()
        # Local recall is intentionally permissive; the LLM is the precision stage.
        vec_scores={}
        try:
            _lcfg=_local_llm_cfg()
            ensure_scope_embeddings(cache,candidate_keys=list(items.keys()),local_llm_cfg=_lcfg)
            vec_scores=search_local_embeddings(query,candidate_keys=list(items.keys()),limit=40,local_llm_cfg=_lcfg)
        except Exception:
            vec_scores={}
        rows,stats=knowledge_retrieve(cache,query,limit=18,threshold=0,vector_scores=vec_scores)
        ded=[]; seen=set()
        for r in rows:
            k=aliases.get(r.get('key'),r.get('key'))
            if not k or k==canonical or k in seen or k not in items: continue
            seen.add(k); src=items[k]
            ded.append({'key':k,'title':src.get('title','Untitled'),'year':src.get('year',''),
                        'abstract':str(src.get('abstract') or '')[:3500],
                        'local_relevance':r.get('relevance',0),
                        'evidence':'abstract' if str(src.get('abstract') or '').strip() else 'metadata'})
            if len(ded)>=12: break
        # Defensive lexical fallback in case the embedding/local retrieval index is sparse/stale.
        if len(ded)<5:
            import re, math as _math
            stop={'the','and','for','with','from','using','into','this','that','are','was','were','study','paper','method','methods','model','models'}
            def toks(x): return {w for w in re.findall(r'[a-z][a-z0-9-]{2,}',str(x or '').lower()) if w not in stop}
            a=toks(str(target.get('title') or '')+' '+str(target.get('abstract') or ''))
            extra=[]
            for k,src in items.items():
                if aliases.get(k,k)!=k or k==canonical or k in seen: continue
                b=toks(str(src.get('title') or '')+' '+str(src.get('abstract') or '')[:2500])
                score=(len(a&b)/_math.sqrt(max(1,len(a))*max(1,len(b)))) if a and b else 0
                extra.append((score,k,src))
            for score,k,src in sorted(extra,reverse=True)[:max(0,12-len(ded))]:
                if score<=0: continue
                seen.add(k); ded.append({'key':k,'title':src.get('title','Untitled'),'year':src.get('year',''),
                    'abstract':str(src.get('abstract') or '')[:3500],'local_relevance':round(score*100,1),
                    'evidence':'abstract' if str(src.get('abstract') or '').strip() else 'metadata'})
        if not ded:
            payload={'item_key':canonical,'paper_id':target_pid,'title':target.get('title','Untitled'),'related':[],
                     'library_fingerprint':library_fp,'screened_locally':len(items),'candidates':0,
                     'message':'No plausible local candidates were found.','saved_at':datetime.now().isoformat(timespec='seconds')}
            db[target_pid]=payload; _json_write(RELATED_RESULTS_FILE,db)
            return jsonify(ok=True,cached=False,gemini_calls=0,**payload)

        # The LLM is an optional relation-labeling enhancement, never a hard dependency.
        # The local candidate list is already useful, so a slow/failed model must degrade gracefully.
        def local_fallback(reason='Local similarity ranking'):
            out=[]
            for r in sorted(ded,key=lambda z:float(z.get('local_relevance') or 0),reverse=True)[:8]:
                score=max(1,min(100,int(round(float(r.get('local_relevance') or 0)))))
                out.append({'key':r['key'],'title':r['title'],'year':r['year'],'score':score,
                            'relationship':'local-similarity','reason':reason,'evidence':r['evidence']})
            return out

        prompt="""Rank scientifically related papers from ONE personal literature library. Use ONLY the supplied title/abstract/metadata. Do not infer full-text facts.\n\nRelationship must be one of: same-problem, same-method, extension, validation, contrast, supporting-evidence, background, technical-comparison.\nReturn JSON only: an array of at most 8 objects {key, score, relationship, reason}. score is 0-100. reason is one concise sentence explaining the scientific relationship. Exclude weak/unrelated candidates rather than filling the quota.\n\nTARGET=%s\n\nCANDIDATES=%s""" % (
            json.dumps({'title':target.get('title'),'year':target.get('year'),'abstract':str(target.get('abstract') or '')[:4500]},ensure_ascii=False),
            json.dumps([{k:v for k,v in r.items() if k in ('key','title','year','abstract','evidence')} for r in ded],ensure_ascii=False))

        timeout_s=max(8,min(30,int((read_settings().get('related') or {}).get('gemini_timeout_seconds',20))))
        box={}
        def gemini_worker():
            try:
                raw_out,used_side,used_model=_llm_router().generate_for_task('related_papers',prompt,expect_json=True,timeout=timeout_s)
                box['raw']=(raw_out or '').strip()
                box['side']=used_side
                box['model']=used_model
            except Exception as e:
                box['error']=f'{type(e).__name__}: {e}'
        th=threading.Thread(target=gemini_worker,daemon=True); th.start()
        th.join(timeout_s)

        by={r['key']:r for r in ded}; result=[]; degraded=False; degradation_reason=''
        if th.is_alive():
            degraded=True; degradation_reason=f'LLM timed out after {timeout_s}s; showing local similarity results.'
            result=local_fallback('Local similarity; LLM relation labeling timed out')
        elif box.get('error'):
            degraded=True; degradation_reason='LLM relation labeling failed; showing local similarity results.'
            result=local_fallback('Local similarity; LLM relation labeling unavailable')
        else:
            try:
                raw=str(box.get('raw') or '').replace('```json','').replace('```','').strip(); ranked=json.loads(raw)
                for x in ranked if isinstance(ranked,list) else []:
                    k=aliases.get(str(x.get('key') or ''),str(x.get('key') or ''))
                    if k not in by: continue
                    r=by[k]; score=max(0,min(100,int(float(x.get('score',0) or 0))))
                    if score<35: continue
                    result.append({'key':k,'title':r['title'],'year':r['year'],'score':score,
                                   'relationship':str(x.get('relationship') or 'background'),
                                   'reason':str(x.get('reason') or ''),'evidence':r['evidence']})
                result=sorted(result,key=lambda z:z['score'],reverse=True)[:8]
            except Exception:
                degraded=True; degradation_reason='LLM returned an unusable response; showing local similarity results.'
                result=local_fallback('Local similarity; LLM response could not be parsed')
        gemini_calls=1 if (not degraded and box.get('side')=='online') else 0

        payload={'item_key':canonical,'paper_id':target_pid,'title':target.get('title','Untitled'),'related':result,
                 'library_fingerprint':library_fp,'screened_locally':len(items),'candidates':len(ded),
                 'degraded':degraded,'degradation_reason':degradation_reason,
                 'saved_at':datetime.now().isoformat(timespec='seconds')}
        db[target_pid]=payload; _json_write(RELATED_RESULTS_FILE,db)
        return jsonify(ok=True,cached=False,gemini_calls=gemini_calls,llm_provider=box.get('side',''),llm_model=box.get('model',''),**payload)
    except Exception as exc:
        try:
            with open(BASE_DIR/'agent.log','a',encoding='utf-8') as f:f.write('\nRELATED PAPERS ERROR\n'+traceback.format_exc()+'\n')
        except Exception: pass
        return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500


@app.get('/item/<item_key>/citations')
def item_citations(item_key):
    """Fetch OpenAlex References and Cited-by papers for snowballing. Zero LLM calls."""
    try:
        cache=_read_dashboard_cache(); items=cache.get('items') or {}; aliases=cache.get('aliases') or {}
        canonical=aliases.get(item_key,item_key); target=items.get(canonical)
        if not target:return jsonify(ok=False,message='Item not cached'),404
        sort_by=str(request.args.get('sort') or 'citations').strip().lower()
        if sort_by not in ('citations','year'): sort_by='citations'
        limit=max(1,min(50,int(request.args.get('limit') or 30)))
        doc_type = normalize_doc_type(target.get('doc_type') or 'published')
        has_pub_id = bool(
            normalize_doi(target.get('doi') or '')
            or normalize_pmid(target.get('pmid') or '')
            or normalize_arxiv(target.get('arxiv_id') or '')
        )
        if doc_type in ('manuscript', 'local_doc') and not has_pub_id:
            return jsonify(
                ok=True,
                item_key=canonical,
                resolved=False,
                skipped_reason='manuscript',
                work=None,
                references=[],
                cited_by=[],
                sort=sort_by,
                gemini_calls=0,
            )
        data=_openalex_fetch_citations(target,sort=sort_by,limit=limit)
        doi_map={}; title_map={}
        for k,r in items.items():
            ck=aliases.get(k,k)
            d=normalize_doi(r.get('doi') or '')
            if d and d not in doi_map: doi_map[d]=ck
            nt=_norm_title(r.get('title') or '')
            if nt and nt not in title_map: title_map[nt]=ck
        def annotate(rows):
            out=[]
            for row in rows or []:
                c=dict(row)
                d=normalize_doi(c.get('doi') or '')
                nt=_norm_title(c.get('title') or '')
                mk=doi_map.get(d) if d else ''
                if not mk and nt: mk=title_map.get(nt,'')
                c['in_library']=bool(mk)
                c['library_key']=mk or ''
                out.append(c)
            return out
        return jsonify(
            ok=True,
            item_key=canonical,
            resolved=bool(data.get('resolved')),
            work=data.get('work'),
            references=annotate(data.get('references') or []),
            cited_by=annotate(data.get('cited_by') or []),
            sort=sort_by,
            gemini_calls=0,
        )
    except Exception as exc:
        try:
            with open(BASE_DIR/'agent.log','a',encoding='utf-8') as f:f.write('\nCITATIONS ERROR\n'+traceback.format_exc()+'\n')
        except Exception: pass
        return jsonify(ok=False,error=f'{type(exc).__name__}: {exc}'),500


# ------------------------------------------------------------------
# 04_Projects Research Workbench API (PR 5A)
# ------------------------------------------------------------------

def _project_ctx_budget():
    router = _llm_router()
    eff_side = router.effective_task_routing().get('project_workbench', 'online')
    lcfg = _local_llm_cfg() or {}
    return router, eff_side, compute_prompt_budget(eff_side, lcfg.get('num_ctx', 16384))


def _project_llm_json(prompt, operation, item_key):
    router, _eff_side, _budget = _project_ctx_budget()
    raw_out, used_side, used_model = router.generate_for_task(
        'project_workbench', prompt, expect_json=True, timeout=180
    )
    try:
        record_usage(operation, used_model, item_key, estimate_tokens(prompt), estimate_tokens(raw_out), 0.0)
    except Exception:
        pass
    return raw_out, used_side, used_model


@app.get('/projects')
def projects_list_api():
    """List all depth >= 2 project folders under 04_Projects with counts."""
    try:
        settings = read_settings()
        lib = _lib()
        cache = _read_dashboard_cache()
        rows = list_projects(lib, cache=cache, settings=settings, db_path=lib.db_path)
        return jsonify(ok=True, projects=rows, project_root_key=get_primary_project_root_key(lib, settings))
    except Exception as exc:
        return jsonify(ok=False, message=f'Could not list projects: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.get('/projects/<collection_key>')
def project_detail_api(collection_key):
    """Return project metadata, brief, paper roster with roles/BibTeX keys, and artifact summary."""
    try:
        settings = read_settings()
        lib = _lib()
        cache = _read_dashboard_cache()
        entry, roster = collect_project_roster(lib, collection_key, cache=cache, settings=settings, db_path=lib.db_path)
        brief = get_project_brief(collection_key, db_path=lib.db_path)
        summary = summarize_project_artifacts(collection_key, db_path=lib.db_path)
        return jsonify(ok=True, project=entry, brief=brief, roster=roster, artifacts_summary=summary)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, message=f'Could not load project: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.put('/projects/<collection_key>/brief')
def project_brief_update_api(collection_key):
    """Save or update a project brief for a 04_Projects subfolder."""
    data = request.get_json(silent=True) or {}
    try:
        settings = read_settings()
        lib = _lib()
        ok, _entry = is_project_collection(lib, collection_key, settings)
        if not ok:
            return jsonify(ok=False, message='Selected folder must be a project subfolder under 04_Projects.'), 400
        brief = save_project_brief(collection_key, data, db_path=lib.db_path)
        return jsonify(ok=True, brief=brief, message='Project brief saved')
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, message=f'Could not save brief: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.put('/projects/<collection_key>/role')
def project_role_update_api(collection_key):
    """Assign a paper role strictly scoped to (collection_key, item_key)."""
    data = request.get_json(silent=True) or {}
    item_key = str(data.get('item_key') or '').strip()
    role = str(data.get('role') or '').strip().lower()
    note = str(data.get('note') or '').strip()
    if not item_key:
        return jsonify(ok=False, message='item_key is required'), 400
    if role not in VALID_PROJECT_ROLES:
        return jsonify(ok=False, message=f"role must be one of: {', '.join(VALID_PROJECT_ROLES)}"), 400
    try:
        settings = read_settings()
        lib = _lib()
        ok, _entry = is_project_collection(lib, collection_key, settings)
        if not ok:
            return jsonify(ok=False, message='Selected folder must be a project subfolder under 04_Projects.'), 400
        if not lib.get_item(item_key):
            return jsonify(ok=False, message='Paper not found'), 404
        rec = set_project_paper_role(collection_key, item_key, role, note=note, db_path=lib.db_path)
        return jsonify(ok=True, role_record=rec, message='Paper role updated')
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, message=f'Could not update role: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.post('/projects/<collection_key>/related-work')
def project_related_work_api(collection_key):
    """Generate a versioned Related Work skeleton grounded strictly in project BibTeX keys."""
    data = request.get_json(silent=True) or {}
    focus = str(data.get('focus') or '').strip()
    subset_keys = {str(k).strip() for k in (data.get('item_keys') or []) if str(k).strip()}
    try:
        settings = read_settings()
        lib = _lib()
        cache = _read_dashboard_cache()
        entry, roster = collect_project_roster(lib, collection_key, cache=cache, settings=settings, db_path=lib.db_path)
        if subset_keys:
            roster_use = [p for p in roster if p['key'] in subset_keys]
            if not roster_use:
                return jsonify(ok=False, message='No selected papers belong to this project.'), 400
        else:
            roster_use = roster
        brief = get_project_brief(collection_key, db_path=lib.db_path)
        _router, _eff_side, budget = _project_ctx_budget()
        lang = settings.get('output_language', 'english')

        def _run(_progress):
            prompt = build_related_work_prompt(entry['name'], brief, roster_use, focus=focus, language=lang, budget=budget)
            raw_out, used_side, used_model = _project_llm_json(prompt, 'project_related_work', collection_key)
            content = parse_and_validate_related_work(raw_out, roster_use)
            md = related_work_to_markdown(content, roster_use)
            latex = related_work_to_latex(content, roster_use)
            saved = save_project_artifact(
                collection_key,
                'related_work',
                content,
                md,
                title=content.get('title') or f"Related Work - {entry['name']}",
                model=used_model,
                input_summary={'focus': focus, 'paper_count': len(roster_use)},
                db_path=lib.db_path,
            )
            return {
                'ok': True,
                'artifact': saved['artifact'],
                'latex': latex,
                'versions': saved['versions'],
                'version_count': saved['version_count'],
                'model': used_model,
                'side': used_side,
                'stripped_citations': content.get('stripped_citations') or [],
            }

        payload = _task_queue.track_job(
            'project',
            f"Related Work · {entry['name']}",
            _run,
            meta={'collection_key': collection_key, 'artifact_type': 'related_work'},
            result_summary=lambda p: f"Related Work v{(p.get('artifact') or {}).get('version', 1)}",
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nPROJECT RELATED WORK ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        return jsonify(ok=False, message=f'Related Work failed: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.post('/projects/<collection_key>/citation-check')
def project_citation_check_api(collection_key):
    """Cross-check a project manuscript against project references for missing/unsupported/conflicting claims."""
    data = request.get_json(silent=True) or {}
    req_ms_key = str(data.get('manuscript_key') or '').strip()
    try:
        settings = read_settings()
        lib = _lib()
        cache = _read_dashboard_cache()
        entry, roster = collect_project_roster(lib, collection_key, cache=cache, settings=settings, db_path=lib.db_path)
        ms_candidates = [p for p in roster if p['role'] == 'my_manuscript']
        manuscript = None
        if req_ms_key:
            manuscript = next((p for p in roster if p['key'] == req_ms_key), None)
            if not manuscript:
                return jsonify(ok=False, message='Selected manuscript is not in this project.'), 400
        elif len(ms_candidates) >= 1:
            manuscript = ms_candidates[0]
        else:
            return jsonify(ok=False, message='Assign a paper the "My Manuscript" role or select a manuscript first.'), 400

        refs = [p for p in roster if p['key'] != manuscript['key']]
        if not refs:
            return jsonify(ok=False, message='Add at least one reference paper to this project before running Citation Check.'), 400

        brief = get_project_brief(collection_key, db_path=lib.db_path)
        _router, _eff_side, budget = _project_ctx_budget()
        lang = settings.get('output_language', 'english')

        def _run(_progress):
            extracted = extract_manuscript_text(lib, manuscript['key'], max_chars=budget['manuscript_chars'])
            prompt = build_citation_check_prompt(entry['name'], brief, manuscript, extracted['text'], refs, language=lang, budget=budget)
            raw_out, used_side, used_model = _project_llm_json(prompt, 'project_citation_check', collection_key)
            content = parse_and_validate_citation_check(raw_out, roster, manuscript['key'])
            md = citation_check_to_markdown(content, roster, manuscript)
            saved = save_project_artifact(
                collection_key,
                'citation_check',
                content,
                md,
                title=f"Citation Check - {manuscript.get('title') or entry['name']}",
                manuscript_key=manuscript['key'],
                model=used_model,
                input_summary={
                    'manuscript_key': manuscript['key'],
                    'text_source': extracted['source_kind'],
                    'truncated': extracted['truncated'],
                    'ref_count': len(refs),
                },
                db_path=lib.db_path,
            )
            return {
                'ok': True,
                'artifact': saved['artifact'],
                'versions': saved['versions'],
                'version_count': saved['version_count'],
                'model': used_model,
                'side': used_side,
                'text_source': extracted['source_kind'],
            }

        payload = _task_queue.track_job(
            'project',
            f"Citation Check · {entry['name']}",
            _run,
            meta={'collection_key': collection_key, 'artifact_type': 'citation_check'},
            result_summary=lambda p: f"Citation Check v{(p.get('artifact') or {}).get('version', 1)}",
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nPROJECT CITATION CHECK ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        return jsonify(ok=False, message=f'Citation Check failed: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.post('/projects/<collection_key>/peer-review')
def project_peer_review_api(collection_key):
    """Run a domain-aware mock peer review against project baselines and optional prior review."""
    data = request.get_json(silent=True) or {}
    req_ms_key = str(data.get('manuscript_key') or '').strip()
    mode = str(data.get('mode') or 'constructive').strip().lower()
    if mode not in VALID_REVIEW_MODES:
        mode = 'constructive'
    compare_prior = bool(data.get('compare_prior', False))
    try:
        settings = read_settings()
        lib = _lib()
        cache = _read_dashboard_cache()
        entry, roster = collect_project_roster(lib, collection_key, cache=cache, settings=settings, db_path=lib.db_path)
        ms_candidates = [p for p in roster if p['role'] == 'my_manuscript']
        manuscript = None
        if req_ms_key:
            manuscript = next((p for p in roster if p['key'] == req_ms_key), None)
            if not manuscript:
                return jsonify(ok=False, message='Selected manuscript is not in this project.'), 400
        elif len(ms_candidates) >= 1:
            manuscript = ms_candidates[0]
        else:
            return jsonify(ok=False, message='Assign a paper the "My Manuscript" role or select a manuscript first.'), 400

        refs = [p for p in roster if p['key'] != manuscript['key']]
        prior_review = None
        if compare_prior:
            prev = get_project_artifact(collection_key, 'peer_review', db_path=lib.db_path)
            if prev.get('found') and isinstance((prev.get('artifact') or {}).get('content'), dict):
                prior_review = prev['artifact']['content']

        brief = get_project_brief(collection_key, db_path=lib.db_path)
        _router, _eff_side, budget = _project_ctx_budget()
        lang = settings.get('output_language', 'english')

        def _run(_progress):
            extracted = extract_manuscript_text(lib, manuscript['key'], max_chars=budget['manuscript_chars'])
            prompt = build_peer_review_prompt(
                entry['name'],
                brief,
                manuscript,
                extracted['text'],
                refs,
                mode=mode,
                prior_review=prior_review,
                language=lang,
                budget=budget,
            )
            raw_out, used_side, used_model = _project_llm_json(prompt, 'project_peer_review', collection_key)
            content = parse_and_validate_peer_review(raw_out, roster, mode=mode, has_prior=(prior_review is not None))
            md = peer_review_to_markdown(content, roster, manuscript)
            saved = save_project_artifact(
                collection_key,
                'peer_review',
                content,
                md,
                title=f"Mock Peer Review - {manuscript.get('title') or entry['name']}",
                manuscript_key=manuscript['key'],
                model=used_model,
                input_summary={
                    'manuscript_key': manuscript['key'],
                    'mode': mode,
                    'compare_prior': bool(prior_review is not None),
                    'text_source': extracted['source_kind'],
                    'truncated': extracted['truncated'],
                },
                db_path=lib.db_path,
            )
            return {
                'ok': True,
                'artifact': saved['artifact'],
                'versions': saved['versions'],
                'version_count': saved['version_count'],
                'model': used_model,
                'side': used_side,
                'text_source': extracted['source_kind'],
            }

        payload = _task_queue.track_job(
            'project',
            f"Mock Peer Review · {entry['name']}",
            _run,
            meta={'collection_key': collection_key, 'artifact_type': 'peer_review'},
            result_summary=lambda p: f"Mock Peer Review v{(p.get('artifact') or {}).get('version', 1)}",
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        try:
            with open(BASE_DIR / 'agent.log', 'a', encoding='utf-8') as f:
                f.write('\nPROJECT PEER REVIEW ERROR\n' + traceback.format_exc() + '\n')
        except Exception:
            pass
        return jsonify(ok=False, message=f'Mock Peer Review failed: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.get('/projects/<collection_key>/artifacts/<artifact_type>')
def project_artifact_get_api(collection_key, artifact_type):
    """Fetch latest or specific version of a project artifact scoped to (collection_key, artifact_type)."""
    at = str(artifact_type or '').strip().lower()
    if at not in PROJECT_ARTIFACT_TYPES:
        return jsonify(ok=False, message=f"Unsupported artifact_type: {at}"), 400
    raw_ver = request.args.get('version')
    version = None
    if raw_ver is not None and str(raw_ver).strip() != '':
        try:
            version = int(raw_ver)
        except ValueError:
            return jsonify(ok=False, message='version must be an integer'), 400
    try:
        settings = read_settings()
        lib = _lib()
        ok, _entry = is_project_collection(lib, collection_key, settings)
        if not ok:
            return jsonify(ok=False, message='Selected folder must be a project subfolder under 04_Projects.'), 400
        res = get_project_artifact(collection_key, at, version=version, db_path=lib.db_path)
        latex = ''
        if at == 'related_work' and res.get('found') and res.get('artifact'):
            try:
                _e, roster = collect_project_roster(lib, collection_key, cache=_read_dashboard_cache(), settings=settings, db_path=lib.db_path)
                latex = related_work_to_latex(res['artifact'].get('content') or {}, roster)
            except Exception:
                latex = ''
        return jsonify(ok=True, latex=latex, **res)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, message=f'Could not load artifact: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.delete('/projects/<collection_key>/artifacts/<artifact_type>/<int:version>')
def project_artifact_delete_api(collection_key, artifact_type, version):
    """Delete a single artifact version and fall back cleanly to the latest remaining version."""
    at = str(artifact_type or '').strip().lower()
    if at not in PROJECT_ARTIFACT_TYPES:
        return jsonify(ok=False, message=f"Unsupported artifact_type: {at}"), 400
    try:
        settings = read_settings()
        lib = _lib()
        ok, _entry = is_project_collection(lib, collection_key, settings)
        if not ok:
            return jsonify(ok=False, message='Selected folder must be a project subfolder under 04_Projects.'), 400
        del_res = delete_project_artifact_version(collection_key, at, version, db_path=lib.db_path)
        if not del_res.get('deleted'):
            return jsonify(ok=False, message=f'Version v{version} not found'), 404
        latest = get_project_artifact(collection_key, at, db_path=lib.db_path)
        latex = ''
        if at == 'related_work' and latest.get('found') and latest.get('artifact'):
            try:
                _e, roster = collect_project_roster(lib, collection_key, cache=_read_dashboard_cache(), settings=settings, db_path=lib.db_path)
                latex = related_work_to_latex(latest['artifact'].get('content') or {}, roster)
            except Exception:
                latex = ''
        return jsonify(
            ok=True,
            deleted=True,
            remaining_count=del_res['remaining_count'],
            latest_version=del_res['latest_version'],
            artifact=latest.get('artifact'),
            latex=latex,
            versions=latest.get('versions') or [],
            message=f'Deleted v{version}',
        )
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception as exc:
        return jsonify(ok=False, message=f'Could not delete version: {exc}', error=f'{type(exc).__name__}: {exc}'), 500


@app.get('/')
def home():
    from flask import redirect
    return redirect('/dashboard')

@app.get('/settings-page')
def settings_page():
    html = (TEMPLATE_DIR / 'settings.html').read_text(encoding='utf-8')
    html = re.sub(
        r'(<span[^>]*id="settingsAppVersion"[^>]*>)v\d+\.\d+\.\d+(</span>)',
        lambda m: m.group(1) + 'v' + SERVICE_VERSION + m.group(2),
        html,
        count=1,
        flags=re.I,
    )
    return Response(html, mimetype='text/html', headers={'Cache-Control': 'no-store, max-age=0'})

@app.get("/history")
def history_page():
    return Response((TEMPLATE_DIR/'history.html').read_text(encoding='utf-8'), mimetype='text/html')

@app.get("/dashboard")
def dashboard():
    # The backend is the single source of truth for the application version.
    # Older dashboard.html files may contain a hard-coded version (for example v1.1.0);
    # replace that display value at response time so partial upgrades cannot show a stale version.
    import re
    html=(TEMPLATE_DIR/'dashboard.html').read_text(encoding='utf-8')
    html=re.sub(r'(Literature\s+Agent\s*(?:<[^>]+>\s*)?)v\d+\.\d+\.\d+',
                lambda m: m.group(1)+'v'+SERVICE_VERSION, html, count=1, flags=re.I)
    return Response(html, mimetype='text/html', headers={'Cache-Control':'no-store, max-age=0'})

def _startup_self_check():
    required = [
        TEMPLATE_DIR / 'dashboard.html', TEMPLATE_DIR / 'settings.html', TEMPLATE_DIR / 'history.html',
        STATIC_DIR / 'app.css', STATIC_DIR / 'js' / 'core.js', STATIC_DIR / 'js' / 'roadmap.js',
        STATIC_DIR / 'js' / 'projects.js',
        STATIC_DIR / 'vendor' / 'katex' / 'katex.min.js', STATIC_DIR / 'vendor' / 'katex' / 'katex.min.css',
        BASE_DIR / 'core' / 'research_card.py', BASE_DIR / 'core' / 'local_library.py',
        BASE_DIR / 'core' / 'local_mirror.py', BASE_DIR / 'core' / 'bib_io.py',
        BASE_DIR / 'core' / 'local_llm.py', BASE_DIR / 'core' / 'roadmap_service.py',
        BASE_DIR / 'core' / 'project_service.py', BASE_DIR / 'core' / 'task_queue.py',
    ]
    missing = [str(x.relative_to(BASE_DIR)) for x in required if not x.is_file()]
    if missing:
        raise RuntimeError('Incomplete Literature Agent installation; missing: ' + ', '.join(missing))
    required_routes={
        '/models/settings','/llm/settings','/llm/test','/local-llm/settings','/local-llm/test','/local-llm/status','/local-llm/models',
        '/library/mirror/status','/library/mirror/sync','/library/backup/status','/library/backup/run','/library/import-bib','/library/export','/library/quick-add',
        '/library/comparison/<cid>','/library/comparison/<cid>/version/<int:version>',
        '/library/roadmap','/library/roadmaps','/library/roadmap/<rid>','/library/roadmap/<rid>/version/<int:version>','/library/roadmap/<rid>/milestones',
        '/projects','/projects/<collection_key>','/projects/<collection_key>/brief','/projects/<collection_key>/role',
        '/projects/<collection_key>/related-work','/projects/<collection_key>/citation-check','/projects/<collection_key>/peer-review',
        '/projects/<collection_key>/artifacts/<artifact_type>','/projects/<collection_key>/artifacts/<artifact_type>/<int:version>',
        '/item/<item_key>/pdf/resolve','/item/<item_key>/citations','/knowledge/sessions','/watch/compile','/jobs/queue','/jobs/reorder','/jobs/cancel',
    }
    actual={r.rule for r in app.url_map.iter_rules()}
    missing_routes=sorted(required_routes-actual)
    if missing_routes:
        raise RuntimeError('Local LLM routes missing: '+', '.join(missing_routes))
    if not any(r.rule=='/knowledge/sessions' and 'DELETE' in (r.methods or set()) for r in app.url_map.iter_rules()):
        raise RuntimeError('Local LLM routes missing: DELETE /knowledge/sessions')
    # Guard against frontend regression: Watch Agent is required because Local LLM watch_compile
    # has no useful UI without these controls.
    dashboard_text=(TEMPLATE_DIR / 'dashboard.html').read_text(encoding='utf-8')
    required_ui=('id="watchAgentPanel"','id="candidates"')
    missing_ui=[x for x in required_ui if x not in dashboard_text]
    if missing_ui:
        raise RuntimeError('Watch Agent UI incomplete; missing markers: '+', '.join(missing_ui))
    print('Frontend self-check: OK (templates + CSS + JS + Research Card + Watch Agent UI + Local LLM routes)')

def main():
    _startup_self_check()
    print(f"Literature Agent V{SERVICE_VERSION}: http://{HOST}:{PORT}/dashboard")
    app.run(host=HOST, port=PORT, debug=False, threaded=True, use_reloader=False)

if __name__ == "__main__":
    main()
