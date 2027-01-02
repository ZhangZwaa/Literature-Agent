"""Disk mirror keeping a local category tree aligned with the web library view."""

import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from .local_library import ROLE_ORDER, UNFILED_KEY

MANIFEST_NAME = ".literature_agent_mirror.json"
DEFAULT_MIRROR_CONFIG = {
    "enabled": True,
    "directory": "mirrored_library",
    "auto_sync": True,
    "numeric_roots_only": True,
}
_RESERVED_WIN_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_FORBIDDEN_SUBDIRS = ("data", "downloads", "core", "web", "scripts", "sources", "config", "user")


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_segment(name, max_len=64, fallback="Untitled"):
    """Sanitize a folder or file segment for cross-platform safety including Windows."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or ""))
    text = re.sub(r"\s+", " ", text).strip().rstrip(". ")
    if not text:
        text = fallback
    if len(text) > max_len:
        text = text[:max_len].rstrip(". _-") or fallback
    stem = text.split(".", 1)[0].upper()
    if stem in _RESERVED_WIN_NAMES:
        text = "_" + text
    return text


def _paper_folder_name(item):
    year = str(item.get("year") or "").strip()[:4]
    if not year.isdigit():
        year = "0000"
    title_slug = _safe_segment(item.get("title") or "Untitled", max_len=65, fallback="Untitled")
    key = _safe_segment(item.get("key") or "unknown", max_len=24, fallback="unknown")
    return f"{year}_{title_slug}__{key}"


def _reorder_keywords_top(raw_text):
    """Move [Keywords] directly after [Quick Meta] when [Keywords] appears after [Problem]."""
    text = str(raw_text or "").strip()
    if not text:
        return text
    qm_m = re.search(r"(\[Quick Meta\]\s*.*?)(?=\n\s*\[[^\]]+\]|\Z)", text, re.S | re.I)
    kw_m = re.search(r"(\[Keywords\]\s*.*?)(?=\n\s*\[[^\]]+\]|\Z)", text, re.S | re.I)
    pr_m = re.search(r"\[Problem\]", text, re.I)
    if not (qm_m and kw_m and pr_m):
        return text
    if kw_m.start() < pr_m.start():
        return text
    kw_block = kw_m.group(1).strip()
    # Remove [Keywords] from its original position first, then insert right after [Quick Meta].
    without_kw = (text[: kw_m.start()].rstrip() + "\n\n" + text[kw_m.end() :].lstrip()).strip()
    qm_after = re.search(r"(\[Quick Meta\]\s*.*?)(?=\n\s*\[[^\]]+\]|\Z)", without_kw, re.S | re.I)
    if not qm_after:
        return text
    head = without_kw[: qm_after.end()].rstrip()
    tail = without_kw[qm_after.end() :].lstrip()
    if tail:
        return f"{head}\n\n{kw_block}\n\n{tail}"
    return f"{head}\n\n{kw_block}"


def _format_card_markdown(item, raw_text):
    lines = [
        f"# {item.get('title') or 'Untitled'}",
        "",
        f"- **Item Key**: `{item.get('key') or ''}`",
    ]
    if item.get("year"):
        lines.append(f"- **Year**: {item['year']}")
    if item.get("doi"):
        lines.append(f"- **DOI**: {item['doi']}")
    if item.get("arxiv_id"):
        lines.append(f"- **arXiv**: {item['arxiv_id']}")
    if item.get("pmid"):
        lines.append(f"- **PMID**: {item['pmid']}")
    if item.get("pmcid"):
        lines.append(f"- **PMCID**: {item['pmcid']}")
    card = item.get("card") or {}
    evidence = card.get("evidence_level") or "full_text"
    lines.append(f"- **Evidence Level**: {evidence}")
    lines.extend(["", "---", ""])

    body = _reorder_keywords_top(raw_text)
    if body:
        lines.append(body)
    else:
        for field, label in (
            ("quick_meta", "Quick Meta"),
            ("keywords", "Keywords"),
            ("recommended_collection", "Recommended Collection"),
            ("problem", "Problem"),
            ("approach", "Approach"),
            ("results", "Results"),
            ("limitations", "Limitations"),
            ("reproducibility", "Reproducibility"),
        ):
            val = str(card.get(field) or "").strip()
            if val:
                lines.extend([f"## {label}", "", val, ""])
    return "\n".join(lines).rstrip() + "\n"


def _write_if_changed(path, content_bytes):
    if path.is_file():
        try:
            if path.read_bytes() == content_bytes:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content_bytes)
    return True


class LocalMirror:
    """Mirror the SQLite-backed web category tree onto local disk safely and deterministically."""

    def __init__(self, base_dir, library, settings_reader=None):
        self.base_dir = Path(base_dir).resolve()
        self.library = library
        self._settings_reader = settings_reader
        self._lock = threading.Lock()

    def _read_settings(self, settings=None):
        if settings is not None:
            return settings
        if callable(self._settings_reader):
            try:
                return self._settings_reader() or {}
            except Exception:
                return {}
        return {}

    def get_config(self, settings=None):
        cfg = dict(DEFAULT_MIRROR_CONFIG)
        raw = (self._read_settings(settings) or {}).get("mirror")
        if isinstance(raw, dict):
            if "enabled" in raw:
                cfg["enabled"] = bool(raw["enabled"])
            if "auto_sync" in raw:
                cfg["auto_sync"] = bool(raw["auto_sync"])
            if "numeric_roots_only" in raw:
                cfg["numeric_roots_only"] = bool(raw["numeric_roots_only"])
            if raw.get("directory") is not None:
                val = str(raw.get("directory") or "").strip()
                cfg["directory"] = val or DEFAULT_MIRROR_CONFIG["directory"]
        return cfg

    def resolve_mirror_dir(self, raw_dir=None, settings=None):
        """Resolve and validate the mirror root path to prevent destructive misconfiguration."""
        raw = str(raw_dir if raw_dir is not None else self.get_config(settings)["directory"]).strip()
        if not raw:
            raw = DEFAULT_MIRROR_CONFIG["directory"]
        candidate = Path(raw).expanduser()
        resolved = (candidate if candidate.is_absolute() else (self.base_dir / candidate)).resolve()

        if resolved == self.base_dir:
            raise ValueError("Mirror directory cannot be the project root itself.")
        if resolved == resolved.parent:
            raise ValueError("Mirror directory cannot be a filesystem root.")
        for sub in _FORBIDDEN_SUBDIRS:
            forbidden = (self.base_dir / sub).resolve()
            if resolved == forbidden:
                raise ValueError(f"Mirror directory cannot be the reserved project directory: {sub}")
        data_root = (self.base_dir / "data").resolve()
        if resolved.is_relative_to(data_root):
            raise ValueError("Mirror directory cannot be inside the internal data directory.")
        return resolved

    def _read_manifest(self, mirror_dir):
        path = mirror_dir / MANIFEST_NAME
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _link_or_copy_pdf(self, src_pdf, dest_pdf, expected_sha=""):
        """Place paper.pdf using a hardlink first (zero extra disk on NTFS/POSIX), else copy."""
        dest_pdf.parent.mkdir(parents=True, exist_ok=True)
        if dest_pdf.is_file():
            try:
                if os.path.samefile(src_pdf, dest_pdf):
                    return "reused"
            except OSError:
                pass
            try:
                if dest_pdf.stat().st_size == src_pdf.stat().st_size and expected_sha:
                    import hashlib

                    h = hashlib.sha256()
                    with open(dest_pdf, "rb") as f:
                        for chunk in iter(lambda: f.read(1024 * 1024), b""):
                            h.update(chunk)
                    if h.hexdigest() == expected_sha:
                        return "reused"
            except OSError:
                pass
            try:
                dest_pdf.unlink()
            except OSError:
                pass

        try:
            os.link(src_pdf, dest_pdf)
            return "hardlinked"
        except OSError:
            shutil.copy2(src_pdf, dest_pdf)
            return "copied"

    def _select_roots(self, tree, numeric_roots_only=False):
        out = []
        for node in tree or []:
            key = node.get("key")
            name = str(node.get("name") or "")
            role = str(node.get("role") or "").strip().lower()
            if key == UNFILED_KEY:
                if node.get("items"):
                    out.append(node)
                continue
            if numeric_roots_only:
                if not (name[:1].isdigit() or role in ROLE_ORDER):
                    continue
            out.append(node)
        return out

    def _build_collection_path_map(self, tree):
        """Map collection_key -> (display_path, relative_dir_parts)."""
        final_map = {}

        def walk_clean(nodes, display_parts, disk_parts):
            used_segments = {}
            ordered = sorted(
                nodes or [],
                key=lambda n: (str(n.get("name") or "").lower(), str(n.get("key") or "")),
            )
            for node in ordered:
                key = str(node.get("key") or "")
                name = "Unfiled" if key == UNFILED_KEY else str(node.get("name") or "Folder")
                seg = "99_Unfiled" if key == UNFILED_KEY else _safe_segment(name, max_len=64, fallback="Folder")
                norm_seg = seg.lower()
                if norm_seg in used_segments:
                    seg = f"{seg}__{_safe_segment(key[:6], max_len=8, fallback='dup')}"
                    norm_seg = seg.lower()
                used_segments[norm_seg] = key
                next_display = [*display_parts, name]
                next_disk = [*disk_parts, seg]
                final_map[key] = (" -> ".join(next_display), next_disk)
                walk_clean(node.get("children") or [], next_display, next_disk)

        walk_clean(tree, [], [])
        return final_map

    def sync(self, settings=None, force=True):
        """Synchronize the local mirrored category tree with the SQLite library."""
        with self._lock:
            cfg = self.get_config(settings)
            if not force and not cfg["enabled"]:
                return {
                    "skipped": True,
                    "reason": "mirror disabled",
                    "directory": cfg["directory"],
                }
            mirror_dir = self.resolve_mirror_dir(cfg["directory"], settings=settings)
            mirror_dir.mkdir(parents=True, exist_ok=True)

            prev_manifest = self._read_manifest(mirror_dir) or {}
            prev_files = set(prev_manifest.get("managed_files") or [])
            prev_dirs = set(prev_manifest.get("managed_dirs") or [])

            cache = self.library.build_cache_payload(settings)
            selected_roots = self._select_roots(cache.get("tree") or [], cfg["numeric_roots_only"])
            col_map = self._build_collection_path_map(selected_roots)
            items_map = cache.get("items") or {}

            expected_files = set()
            expected_dirs = set()
            stats = {
                "folders": 0,
                "paper_folders": 0,
                "papers_mirrored": 0,
                "metadata_written": 0,
                "cards_written": 0,
                "notes_written": 0,
                "pdfs_hardlinked": 0,
                "pdfs_copied": 0,
                "pdfs_reused": 0,
                "pruned_files": 0,
                "pruned_dirs": 0,
            }

            # Ensure every mirrored category/subcategory folder exists even when empty.
            for _, (_, disk_parts) in sorted(col_map.items(), key=lambda kv: kv[1][1]):
                folder_path = mirror_dir.joinpath(*disk_parts)
                folder_path.mkdir(parents=True, exist_ok=True)
                rel = folder_path.relative_to(mirror_dir).as_posix()
                expected_dirs.add(rel)
                stats["folders"] += 1

            # Cache primary PDF lookup and raw card text per item key.
            pdf_cache = {}
            raw_card_cache = {}
            mirrored_item_keys = set()

            # Build deterministic folder membership map from selected tree nodes.
            memberships = {}

            def collect_members(nodes):
                for node in nodes or []:
                    ck = str(node.get("key") or "")
                    if ck in col_map:
                        for mini in node.get("items") or []:
                            ik = str(mini.get("key") or "")
                            if ik in items_map:
                                memberships.setdefault(ik, set()).add(ck)
                    collect_members(node.get("children") or [])

            collect_members(selected_roots)

            for ik in sorted(memberships.keys()):
                item = items_map[ik]
                col_keys = sorted(memberships[ik], key=lambda k: col_map[k][0].lower())
                all_locations = [col_map[k][0] for k in col_keys]
                primary_location = all_locations[0] if all_locations else ""
                mirrored_item_keys.add(ik)

                if ik not in pdf_cache:
                    pdf_cache[ik] = self.library.get_primary_pdf(ik)
                primary_pdf = pdf_cache[ik]
                pdf_exists = bool(primary_pdf and Path(primary_pdf["abs_path"]).is_file())

                card = item.get("card") or None
                card_bytes = None
                if card:
                    if ik not in raw_card_cache:
                        raw_card_cache[ik] = self.library.get_research_card_raw(ik)
                    card_bytes = _format_card_markdown(item, raw_card_cache[ik]).encode("utf-8")

                meta_obj = {
                    "item_key": ik,
                    "paper_id": item.get("paper_id", ""),
                    "title": item.get("title", "Untitled"),
                    "authors": item.get("authors") or [],
                    "year": item.get("year", ""),
                    "published": item.get("published", ""),
                    "journal": item.get("journal", ""),
                    "doi": item.get("doi", ""),
                    "pmid": item.get("pmid", ""),
                    "pmcid": item.get("pmcid", ""),
                    "arxiv_id": item.get("arxiv_id", ""),
                    "url": item.get("url", ""),
                    "abstract": item.get("abstract", ""),
                    "tags": [t.get("tag") if isinstance(t, dict) else str(t) for t in (item.get("tags") or [])],
                    "primary_location": primary_location,
                    "all_locations": all_locations,
                    "has_pdf": pdf_exists,
                    "pdf_filename": primary_pdf.get("filename", "") if pdf_exists else "",
                    "has_research_card": bool(card),
                    "card_evidence_level": (card or {}).get("evidence_level", "") if card else "",
                    "date_added": item.get("date_added", ""),
                    "updated_at": item.get("updated_at", ""),
                    "source_origin": item.get("source_origin", ""),
                    "doc_type": item.get("doc_type", "published"),
                    "user_notes": item.get("user_notes", ""),
                }
                user_notes_text = str(item.get("user_notes") or "").strip()
                notes_bytes = (
                    f"# Notes: {item.get('title') or 'Untitled'}\n\n{user_notes_text}\n".encode("utf-8")
                    if user_notes_text
                    else None
                )
                meta_bytes = (json.dumps(meta_obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
                paper_dir_name = _paper_folder_name(item)

                for ck in col_keys:
                    disk_parts = col_map[ck][1]
                    paper_dir = mirror_dir.joinpath(*disk_parts, paper_dir_name)
                    paper_dir.mkdir(parents=True, exist_ok=True)
                    expected_dirs.add(paper_dir.relative_to(mirror_dir).as_posix())
                    stats["paper_folders"] += 1

                    # metadata.json
                    meta_path = paper_dir / "metadata.json"
                    if _write_if_changed(meta_path, meta_bytes):
                        stats["metadata_written"] += 1
                    expected_files.add(meta_path.relative_to(mirror_dir).as_posix())

                    # research_card.md
                    card_path = paper_dir / "research_card.md"
                    if card_bytes is not None:
                        if _write_if_changed(card_path, card_bytes):
                            stats["cards_written"] += 1
                        expected_files.add(card_path.relative_to(mirror_dir).as_posix())
                    elif card_path.is_file():
                        try:
                            card_path.unlink()
                            stats["pruned_files"] += 1
                        except OSError:
                            pass

                    # notes.md (user notes)
                    notes_path = paper_dir / "notes.md"
                    if notes_bytes is not None:
                        if _write_if_changed(notes_path, notes_bytes):
                            stats["notes_written"] += 1
                        expected_files.add(notes_path.relative_to(mirror_dir).as_posix())
                    elif notes_path.is_file():
                        try:
                            notes_path.unlink()
                            stats["pruned_files"] += 1
                        except OSError:
                            pass

                    # paper.pdf (hardlink preferred, copy fallback)
                    pdf_path = paper_dir / "paper.pdf"
                    if pdf_exists:
                        mode = self._link_or_copy_pdf(
                            Path(primary_pdf["abs_path"]),
                            pdf_path,
                            expected_sha=str(primary_pdf.get("sha256") or ""),
                        )
                        if mode == "hardlinked":
                            stats["pdfs_hardlinked"] += 1
                        elif mode == "copied":
                            stats["pdfs_copied"] += 1
                        else:
                            stats["pdfs_reused"] += 1
                        expected_files.add(pdf_path.relative_to(mirror_dir).as_posix())
                    elif pdf_path.is_file():
                        try:
                            pdf_path.unlink()
                            stats["pruned_files"] += 1
                        except OSError:
                            pass

            stats["papers_mirrored"] = len(mirrored_item_keys)

            # Prune only previously managed files/folders no longer expected.
            stale_files = sorted(prev_files - expected_files)
            for rel in stale_files:
                fp = mirror_dir / rel
                if fp.is_file():
                    try:
                        fp.unlink()
                        stats["pruned_files"] += 1
                    except OSError:
                        pass

            stale_dirs = sorted(prev_dirs - expected_dirs, key=lambda s: len(Path(s).parts), reverse=True)
            for rel in stale_dirs:
                dp = mirror_dir / rel
                if dp.is_dir():
                    try:
                        dp.rmdir()
                        stats["pruned_dirs"] += 1
                    except OSError:
                        # Leave non-empty directories containing user-added files intact.
                        pass

            now = _now_iso()
            manifest = {
                "version": 1,
                "updated_at": now,
                "managed_files": sorted(expected_files),
                "managed_dirs": sorted(expected_dirs),
                "stats": stats,
            }
            manifest_path = mirror_dir / MANIFEST_NAME
            tmp = manifest_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(manifest_path)

            return {
                "skipped": False,
                "directory": cfg["directory"],
                "abs_path": str(mirror_dir),
                "last_sync": now,
                "stats": stats,
            }

    def status(self, settings=None):
        cfg = self.get_config(settings)
        error = ""
        abs_path = ""
        exists = False
        manifest = None
        try:
            resolved = self.resolve_mirror_dir(cfg["directory"], settings=settings)
            abs_path = str(resolved)
            exists = resolved.is_dir()
            if exists:
                manifest = self._read_manifest(resolved)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        return {
            "enabled": cfg["enabled"],
            "auto_sync": cfg["auto_sync"],
            "numeric_roots_only": cfg["numeric_roots_only"],
            "directory": cfg["directory"],
            "abs_path": abs_path,
            "exists": exists,
            "last_sync": (manifest or {}).get("updated_at") or "",
            "stats": (manifest or {}).get("stats") or {},
            "error": error,
        }
