"""Offline smoke test for the local-first SQLite library and disk mirror.

Uses a temporary directory and temporary SQLite database; never touches data/literature.db.
Run from the repository root:
    python3 scripts/local_library_smoke_test.py
"""

import gc
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Minimal valid single-page PDF (> 512 bytes) for offline attachment tests.
_MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R >> endobj\n"
    b"4 0 obj << /Length 44 >> stream\nBT /F1 12 Tf 10 200 Td (Smoke Test PDF) Tj ET\nendstream endobj\n"
    b"xref\n0 5\n0000000000 65535 f \n"
    b"0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000202 00000 n \n"
    b"trailer << /Size 5 /Root 1 0 R >>\nstartxref\n296\n%%EOF\n"
    + b" " * 300
)


def run():
    prev_db_env = os.environ.get("LITERATURE_AGENT_DB_PATH")
    try:
        with tempfile.TemporaryDirectory(prefix="lit_agent_smoke_", ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "literature.db"
            pdf_dir = tmp_path / "pdfs"
            mirror_dir = tmp_path / "mirrored_library"
            os.environ["LITERATURE_AGENT_DB_PATH"] = str(db_path)

            from core.local_store import conn, upsert_paper, usage_summary
            from core.local_library import LocalLibrary, UNFILED_KEY
            from core.local_mirror import LocalMirror
            from core.research_card import research_card_for_item, clear_card_cache
            from core.pdf_resolver import attach_local_pdf
            from core.knowledge_service import retrieve as knowledge_retrieve
            # 0. Verify Primary LLM default model and example config.
            try:
                from core import llm_provider
                default_model = llm_provider.DEFAULT["model"]
            except ModuleNotFoundError:
                import ast
                tree = ast.parse((ROOT / "core" / "llm_provider.py").read_text(encoding="utf-8"))
                default_model = None
                for node in tree.body:
                    if isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "DEFAULT" for t in node.targets
                    ):
                        default_model = ast.literal_eval(node.value)["model"]
                        break
            assert default_model == "gemini-4-hydrogen", (
                f"Expected default model gemini-4-hydrogen, got {default_model}"
            )
            example_cfg = json.loads((ROOT / "user" / "llm.example.json").read_text(encoding="utf-8"))
            assert example_cfg.get("model") == "gemini-4-hydrogen", (
                f"Expected llm.example.json model gemini-4-hydrogen, got {example_cfg.get('model')}"
            )

            # 1. Verify legacy & local tables exist and SQLite connections close on context exit.
            with conn(db_path) as c:
                tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            closed_ok = False
            try:
                c.execute("SELECT 1")
            except sqlite3.ProgrammingError:
                closed_ok = True
            assert closed_ok, "SQLite connection must close immediately when exiting the context manager"
            for required in (
                "papers",
                "usage",
                "kv",
                "items",
                "collections",
                "item_collections",
                "item_tags",
                "attachments",
                "research_cards",
            ):
                assert required in tables, f"Missing SQLite table: {required}"

            # 2. Initialize LocalLibrary with stale legacy Zotero keys in settings.
            stale_settings = {
                "zotero_integration": {
                    "inbox_key": "OLD_ZOTERO_INBOX_KEY",
                    "role_sets": {"research": ["OLD_ZOTERO_RESEARCH_KEY"]},
                    "role_defaults": {"research": "OLD_ZOTERO_RESEARCH_KEY"},
                    "sync_status_tags": True,
                },
                "automation": {"pdf_download_directory": str(pdf_dir)},
                "mirror": {
                    "enabled": True,
                    "directory": str(mirror_dir),
                    "auto_sync": True,
                    "numeric_roots_only": False,
                },
            }
            lib = LocalLibrary(base_dir=tmp_path, db_path=db_path, settings_reader=lambda: stale_settings)
            colls = lib.list_collections()
            assert len(colls) == 5, f"Expected 5 default collections, got {len(colls)}"
            roles = lib.get_role_map(stale_settings)
            assert roles.get("inbox") and roles["inbox"] != "OLD_ZOTERO_INBOX_KEY", "Stale inbox key must fall back to local role"
            assert roles.get("research") and roles["research"] != "OLD_ZOTERO_RESEARCH_KEY", "Stale research key must fall back to local role"
            inbox_key = lib.get_inbox_key(stale_settings)

            # 3. Non-numeric top-level folder creation, rename, and safe delete moving orphans to Inbox.
            custom = lib.create_collection("Reading List", parent_key=None)
            assert custom["name"] == "Reading List"
            lib.rename_collection(custom["key"], "Reading Queue")
            sub = lib.create_collection("Transformers", parent_key=custom["key"])

            # 4. Add items + deduplication by DOI/arXiv/PMID.
            item1, dup1 = lib.add_item(
                {
                    "title": "Attention Is All You Need",
                    "authors": ["Ashish Vaswani", "Noam Shazeer"],
                    "year": "2017",
                    "doi": "10.48550/arXiv.1706.03762",
                    "arxiv_id": "1706.03762",
                    "abstract": "We propose a new simple network architecture, the Transformer, based solely on attention mechanisms.",
                },
                collection_keys=[sub["key"]],
                tags=["transformer"],
                source_origin="manual",
                settings=stale_settings,
            )
            assert not dup1
            item1_dup, is_dup = lib.add_item(
                {"title": "Attention Is All You Need (Duplicate)", "doi": "https://doi.org/10.48550/arXiv.1706.03762"},
                collection_keys=[roles["methods"]],
                tags=["attention"],
                settings=stale_settings,
            )
            assert is_dup and item1_dup["key"] == item1["key"]

            orphan, _ = lib.add_item(
                {"title": "Standalone Orphan Test Paper", "year": "2026", "abstract": "Testing safe folder delete fallback to Inbox."},
                collection_keys=[sub["key"]],
                source_origin="manual",
                settings=stale_settings,
            )

            # 5. Local PDF attachment + Research Card before mirror test.
            sample_pdf = tmp_path / "sample.pdf"
            sample_pdf.write_bytes(_MINIMAL_PDF)

            class _AgentShim:
                library = lib

            ok, detail = attach_local_pdf(_AgentShim(), item1["key"], sample_pdf, source="upload", storage_dir=pdf_dir)
            assert ok, f"attach_local_pdf failed: {detail}"
            primary_pdf = lib.get_primary_pdf(item1["key"])
            assert primary_pdf and Path(primary_pdf["abs_path"]).is_file()

            raw_card = (
                "RESEARCH CARD\n\n"
                "[Quick Meta]\nMethods | NLP | Evidence: High\nTransformer · self-attention\nCitation: Methods\n\n"
                "[Recommended Collection]\n02_Methods\n\n"
                "[Problem]\nRecurrent models limit parallelization.\n\n"
                "[Approach]\nSelf-attention replaces recurrence.\n\n"
                "[Results]\nStrong BLEU scores with faster training.\n\n"
                "[Limitations]\nQuadratic memory in sequence length.\n\n"
                "[Reproducibility]\nCode: Public\n\n"
                "[Keywords]\ntransformer, attention, sequence modeling\n"
            )
            lib.save_research_card(item1["key"], raw_card, model="smoke-test")
            clear_card_cache(item1["key"])
            card = research_card_for_item(_AgentShim(), item1["key"])
            assert card and card["evidence_level"] == "full_text"
            assert "Recurrent models" in card["problem"]

            # 6. LocalMirror: safety guard, multi-collection mirroring, hardlink/copy, rename/delete pruning.
            mirror = LocalMirror(base_dir=tmp_path, library=lib, settings_reader=lambda: stale_settings)
            unsafe_ok = False
            try:
                mirror.resolve_mirror_dir(str(tmp_path), settings=stale_settings)
            except ValueError:
                unsafe_ok = True
            assert unsafe_ok, "LocalMirror must reject the project root as mirror directory"

            m1 = mirror.sync(stale_settings, force=True)
            assert not m1["skipped"]
            for root_name in ("00_Inbox", "01_Research", "02_Methods", "03_Review", "04_Projects"):
                assert (mirror_dir / root_name).is_dir(), f"Missing mirrored root folder: {root_name}"
            nested_dir = mirror_dir / "Reading Queue" / "Transformers"
            assert nested_dir.is_dir(), "Subcategory folder was not mirrored"

            item1_mirrors = list(mirror_dir.rglob(f"*__{item1['key']}"))
            assert len(item1_mirrors) == 2, f"Expected multi-collection paper mirrored in 2 folders, got {len(item1_mirrors)}"
            metas = [json.loads((d / "metadata.json").read_text(encoding="utf-8")) for d in item1_mirrors]
            assert metas[0]["all_locations"] == metas[1]["all_locations"]
            assert metas[0]["primary_location"] == metas[1]["primary_location"]
            assert len(metas[0]["all_locations"]) == 2
            for d in item1_mirrors:
                assert (d / "paper.pdf").is_file(), "Mirrored paper.pdf missing"
                assert (d / "research_card.md").is_file(), "Mirrored research_card.md missing"

            # Delete custom folder: papers survive, orphan moves to Inbox, stale mirrored folder is pruned.
            del_res = lib.delete_collection(custom["key"], settings=stale_settings)
            assert orphan["key"] in del_res["moved_to_inbox"], "Orphaned paper must move to Inbox on folder delete"
            assert inbox_key in lib.get_item(orphan["key"])["collection_keys"]
            assert lib.get_item(item1["key"]) is not None

            m2 = mirror.sync(stale_settings, force=True)
            assert not (mirror_dir / "Reading Queue").exists(), "Stale mirrored folder should be pruned after deletion"
            assert list((mirror_dir / "00_Inbox").glob(f"*__{orphan['key']}")), "Orphan paper should be mirrored in 00_Inbox"
            assert m2["stats"]["pruned_dirs"] >= 1

            # 7. Tags & metadata update.
            tags = lib.add_tag(item1["key"], "landmark")
            assert any(t["tag"] == "landmark" for t in tags)
            tags = lib.remove_tag(item1["key"], "landmark")
            assert not any(t["tag"] == "landmark" for t in tags)
            updated = lib.update_item(item1["key"], {"journal": "NeurIPS", "user_notes": "Must re-read"})
            assert updated["journal"] == "NeurIPS" and updated["user_notes"] == "Must re-read"

            # 8. Legacy papers/usage compatibility.
            upsert_paper(item1["key"], title=item1["title"], doi=item1["doi"], abstract=item1["abstract"], db_path=db_path)
            summary = usage_summary(db_path=db_path)
            assert summary["indexed_papers"] == 1

            # 9. /cache payload schema & knowledge_service compatibility.
            cache = lib.build_cache_payload(stale_settings)
            assert cache["ready"] is True and cache["syncing"] is False
            assert cache["total"] == 2
            assert cache["summarized"] == 1
            assert cache["no_pdf"] == 1
            rows, _ = knowledge_retrieve(cache, "transformer attention", limit=5)
            assert rows and rows[0]["key"] == item1["key"], f"Unexpected retrieval result: {rows}"

            # 10. Unfiled safeguard check if a paper has zero links directly in DB.
            with conn(db_path) as c:
                c.execute("DELETE FROM item_collections WHERE item_key=?", (orphan["key"],))
            cache_unfiled = lib.build_cache_payload(stale_settings)
            assert any(n["key"] == UNFILED_KEY for n in cache_unfiled["tree"]), "Unfiled safeguard node missing"

            # 11. Delete item cleanly.
            assert lib.delete_item(orphan["key"])
            assert lib.get_item(orphan["key"]) is None

            # Encourage Windows handle release before TemporaryDirectory cleanup.
            del mirror, lib
            gc.collect()
    finally:
        if prev_db_env is None:
            os.environ.pop("LITERATURE_AGENT_DB_PATH", None)
        else:
            os.environ["LITERATURE_AGENT_DB_PATH"] = prev_db_env

    print("Local library smoke test: ALL CHECKS PASSED")


if __name__ == "__main__":
    run()
