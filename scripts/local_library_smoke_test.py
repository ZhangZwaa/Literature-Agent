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

            # 11. Unified LLMRouter routing modes and both-empty validation.
            from core.llm_provider import LLMRouter
            p_llm = tmp_path / "llm.json"
            l_llm = tmp_path / "local_llm.json"
            router = LLMRouter(p_llm, l_llm, base_dir=tmp_path)
            empty_rejected = False
            try:
                router.save_models({"model": ""}, {"model": "", "enabled": False})
            except ValueError as exc:
                empty_rejected = str(exc) == "Configure at least one model: Online LLM or Local LLM."
            assert empty_rejected, "LLMRouter must reject saving when both Online and Local models are empty"

            st_online = router.save_models({"provider": "gemini", "model": "gemini-4-hydrogen"}, {"model": "", "enabled": False})
            assert st_online["routing_mode"] == "online_only"
            assert st_online["active_heavy"]["route"] == "online"
            assert st_online["active_light"]["route"] == "online"

            st_local = router.save_models({"model": ""}, {"provider": "ollama", "model": "qwen2.5:7b", "enabled": True})
            assert st_local["routing_mode"] == "local_only"
            assert st_local["active_heavy"]["route"] == "local"
            assert st_local["active_light"]["route"] == "local"

            st_hybrid = router.save_models({"provider": "gemini", "model": "gemini-4-hydrogen"}, {"provider": "ollama", "model": "qwen2.5:7b", "enabled": True})
            assert st_hybrid["routing_mode"] == "hybrid"
            assert st_hybrid["active_heavy"]["route"] == "online"
            assert st_hybrid["active_light"]["route"] == "local"

            # 12. Optional backup directory: disabled when empty, unsafe path guard, consistent SQLite+PDF+notes snapshot.
            assert lib.backup_status({"backup": {"directory": ""}})["configured"] is False
            empty_backup_raised = False
            try:
                lib.backup_now(raw_dir="", settings=stale_settings)
            except ValueError:
                empty_backup_raised = True
            assert empty_backup_raised, "backup_now must refuse to run when backup directory is empty"

            for bad_dir in (tmp_path, tmp_path / "data" / "sub", mirror_dir):
                rejected = False
                try:
                    lib.resolve_backup_dir(str(bad_dir), settings=stale_settings)
                except ValueError:
                    rejected = True
                assert rejected, f"resolve_backup_dir must reject unsafe path: {bad_dir}"

            backup_dir = tmp_path / "backups"
            b_settings = dict(stale_settings, backup={"directory": str(backup_dir)})
            b_res = lib.backup_now(settings=b_settings)
            snap = Path(b_res["snapshot_dir"])
            assert (snap / "literature.db").is_file()
            assert (snap / "backup_manifest.json").is_file()
            assert (snap / "notes_and_cards.json").is_file()
            assert b_res["pdf_count"] >= 1
            assert list((snap / "pdfs").glob("*.pdf"))
            bconn = sqlite3.connect(str(snap / "literature.db"))
            try:
                b_items_count = bconn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            finally:
                bconn.close()
            assert b_items_count == 2
            b_status = lib.backup_status(b_settings)
            assert b_status["configured"] is True and b_status["last_backup"]["snapshot_dir"] == str(snap)

            # 13. BibTeX & RIS import (with Zotero local PDF path escaping & RIS L1), dedupe, and BibTeX/RIS/APA export.
            from core.bib_io import parse_bibtex, parse_ris, parse_references, export_bibtex, export_ris, export_apa

            win_parsed = parse_bibtex(
                r"""@article{zotwin,
                  title = {Windows Path Paper},
                  author = {Doe, Jane and Smith, John},
                  year = {2025},
                  file = {Full Text PDF:C\:/Users/Tester/Papers/win_paper.pdf:application/pdf}
                }"""
            )
            assert win_parsed and win_parsed[0]["local_files"] == ["C:/Users/Tester/Papers/win_paper.pdf"]

            bib_pdf = tmp_path / "bib_attached.pdf"
            bib_pdf.write_bytes(_MINIMAL_PDF)
            ris_pdf = tmp_path / "ris_attached.pdf"
            ris_pdf.write_bytes(_MINIMAL_PDF)

            bib_file_val = str(bib_pdf).replace("\\", "/").replace(":", "\\:")
            bib_text = (
                "@article{smith2024graph,\n"
                "  title = {{Graph Neural} Models for Spatial Omics},\n"
                "  author = {Smith, Alice and B\\\"{o}hm, Bob},\n"
                "  journal = {Nature Methods},\n"
                "  year = {2024},\n"
                "  doi = {10.1038/s41592-024-99999-1},\n"
                "  keywords = {spatial, gnn},\n"
                f"  file = {{PDF:{bib_file_val}:application/pdf}}\n"
                "}\n"
            )
            fmt_b, recs_b = parse_references(bib_text, "zotero_export.bib")
            assert fmt_b == "bibtex" and len(recs_b) == 1
            assert recs_b[0]["authors"][1]["name"] == "Bob Böhm"
            rec_b = dict(recs_b[0])
            b_local = rec_b.pop("local_files")
            b_tags = rec_b.pop("tags")
            b_item, b_dup = lib.add_item(rec_b, tags=b_tags, source_origin="import_bibtex", settings=stale_settings)
            assert not b_dup
            assert b_local and Path(b_local[0]).is_file()
            lib.attach_pdf(b_item["key"], b_local[0], source="zotero_import", storage_dir=pdf_dir, settings=stale_settings)
            assert lib.get_item(b_item["key"])["has_pdf"] is True
            # Duplicate BibTeX import must merge into existing item.
            b_item_dup, is_b_dup = lib.add_item(rec_b, tags=["extra"], source_origin="import_bibtex", settings=stale_settings)
            assert is_b_dup and b_item_dup["key"] == b_item["key"]

            ris_text = (
                "TY  - JOUR\n"
                "TI  - Single-Cell Atlas Benchmark\n"
                "AU  - Lee, Clara\n"
                "PY  - 2023\n"
                "JO  - Bioinformatics\n"
                "DO  - 10.1093/bioinformatics/btz999\n"
                "KW  - benchmark\n"
                f"L1  - {ris_pdf.as_uri()}\n"
                "ER  - \n"
            )
            fmt_r, recs_r = parse_references(ris_text, "export.ris")
            assert fmt_r == "ris" and len(recs_r) == 1
            rec_r = dict(recs_r[0])
            r_local = rec_r.pop("local_files")
            r_tags = rec_r.pop("tags")
            r_item, r_dup = lib.add_item(rec_r, tags=r_tags, source_origin="import_ris", settings=stale_settings)
            assert not r_dup and r_local and Path(r_local[0]).is_file()
            lib.attach_pdf(r_item["key"], r_local[0], source="zotero_import", storage_dir=pdf_dir, settings=stale_settings)
            assert lib.get_item(r_item["key"])["has_pdf"] is True

            bib_out = export_bibtex([lib.get_item(b_item["key"]), lib.get_item(r_item["key"])])
            assert "@article{" in bib_out and "10.1038/s41592-024-99999-1" in bib_out and "10.1093/bioinformatics/btz999" in bib_out
            ris_out = export_ris([lib.get_item(b_item["key"])])
            assert "TY  - JOUR" in ris_out and "DO  - 10.1038/s41592-024-99999-1" in ris_out and "ER  - " in ris_out
            apa_out = export_apa(lib.get_item(b_item["key"]))
            assert "Smith, A." in apa_out and "(2024)" in apa_out and "https://doi.org/10.1038/s41592-024-99999-1" in apa_out

            # 14. Mirror notes.md sync & pruning when user_notes are cleared.
            mirror_unsafe_data = False
            try:
                mirror.resolve_mirror_dir(str(tmp_path / "data" / "pdfs"), settings=stale_settings)
            except ValueError:
                mirror_unsafe_data = True
            assert mirror_unsafe_data, "LocalMirror must reject directories inside data/"

            m_notes = mirror.sync(stale_settings, force=True)
            item1_dirs_n = list(mirror_dir.rglob(f"*__{item1['key']}"))
            assert item1_dirs_n and (item1_dirs_n[0] / "notes.md").is_file(), "notes.md should be synced for non-empty user_notes"
            assert "Must re-read" in (item1_dirs_n[0] / "notes.md").read_text(encoding="utf-8")
            assert m_notes["stats"]["notes_written"] >= 1

            lib.update_item(item1["key"], {"user_notes": ""})
            mirror.sync(stale_settings, force=True)
            assert not (item1_dirs_n[0] / "notes.md").exists(), "notes.md should be pruned when user_notes are cleared"

            # 16. Stage 3 Scenario A: PDF mismatch guard + resolve flows (offline injected text).
            from core.local_library import (
                inspect_pdf_document,
                extract_pdf_metadata,
                check_pdf_match_for_item,
            )

            target_item, _ = lib.add_item(
                {
                    "title": "Alpha Protein Folding Benchmark",
                    "year": "2024",
                    "doi": "10.1000/alpha.target.001",
                    "abstract": "Original target paper.",
                },
                collection_keys=[inbox_key],
                source_origin="manual",
                settings=stale_settings,
            )
            orig_pdf = tmp_path / "orig_alpha.pdf"
            orig_pdf.write_bytes(_MINIMAL_PDF)
            orig_att = lib.attach_pdf(target_item["key"], orig_pdf, source="upload", storage_dir=pdf_dir, settings=stale_settings)

            other_with_pdf, _ = lib.add_item(
                {
                    "title": "Beta Diffusion Model for Molecules",
                    "year": "2025",
                    "doi": "10.1000/beta.match.002",
                },
                collection_keys=[inbox_key],
                source_origin="manual",
                settings=stale_settings,
            )
            other_pdf = tmp_path / "beta_existing.pdf"
            other_pdf.write_bytes(_MINIMAL_PDF + b"existing")
            lib.attach_pdf(other_with_pdf["key"], other_pdf, source="upload", storage_dir=pdf_dir, settings=stale_settings)

            other_no_pdf, _ = lib.add_item(
                {
                    "title": "Gamma Graph Transformer for Genomics",
                    "year": "2025",
                },
                collection_keys=[inbox_key],
                source_origin="manual",
                settings=stale_settings,
            )

            # Tie-breaker duplicate without PDF for title-similarity match test.
            other_no_pdf_twin, _ = lib.add_item(
                {
                    "title": "Gamma Graph Transformer for Genomics",
                    "year": "2025",
                },
                collection_keys=[inbox_key],
                source_origin="manual",
                deduplicate=False,
                settings=stale_settings,
            )

            mismatch_pdf_bytes = _MINIMAL_PDF + b"replacement-beta"
            mismatch_pdf = tmp_path / "wrong_beta.pdf"
            mismatch_pdf.write_bytes(mismatch_pdf_bytes)

            insp_doi_conflict = inspect_pdf_document(
                mismatch_pdf,
                fallback_filename="wrong_beta.pdf",
                injected_text="Beta Diffusion Model for Molecules\nDOI: 10.1000/beta.match.002\nAbstract: We study molecular diffusion.",
                injected_info={"title": "Beta Diffusion Model for Molecules"},
            )
            chk_doi = check_pdf_match_for_item(lib.get_item(target_item["key"]), insp_doi_conflict, library=lib)
            assert chk_doi["mismatch"] is True and "DOI mismatch" in chk_doi["reason"]
            assert chk_doi["matched_paper"] and chk_doi["matched_paper"]["key"] == other_with_pdf["key"]

            # Exact DOI match must pass guard.
            insp_doi_ok = inspect_pdf_document(
                orig_pdf,
                fallback_filename="orig_alpha.pdf",
                injected_text="Alpha Protein Folding Benchmark\nDOI: 10.1000/alpha.target.001\n",
                injected_info={"title": "Alpha Protein Folding Benchmark"},
            )
            chk_ok = check_pdf_match_for_item(lib.get_item(target_item["key"]), insp_doi_ok, library=lib)
            assert chk_ok["mismatch"] is False

            # Low title similarity (no IDs) must flag mismatch and locate PDF-less match.
            insp_title_conflict = inspect_pdf_document(
                mismatch_pdf,
                fallback_filename="gamma.pdf",
                injected_text="Gamma Graph Transformer for Genomics\nWe propose a graph transformer architecture for genomic sequences and variant calling.",
                injected_info={"title": "Gamma Graph Transformer for Genomics"},
            )
            chk_title = check_pdf_match_for_item(lib.get_item(target_item["key"]), insp_title_conflict, library=lib)
            assert chk_title["mismatch"] is True and "Title mismatch" in chk_title["reason"]
            assert chk_title["matched_paper"] and chk_title["matched_paper"]["key"] in (other_no_pdf["key"], other_no_pdf_twin["key"])
            assert chk_title["matched_paper"]["has_pdf"] is False

            # Tie-breaker: when one matching title already has a PDF and another does not, prefer has_pdf=False.
            gamma_pdf_dup = tmp_path / "gamma_dup.pdf"
            gamma_pdf_dup.write_bytes(_MINIMAL_PDF + b"gamma-dup")
            lib.attach_pdf(other_no_pdf["key"], gamma_pdf_dup, source="upload", storage_dir=pdf_dir, settings=stale_settings)
            chk_tie = check_pdf_match_for_item(lib.get_item(target_item["key"]), insp_title_conflict, library=lib)
            assert chk_tie["matched_paper"] and chk_tie["matched_paper"]["key"] == other_no_pdf_twin["key"]
            assert chk_tie["matched_paper"]["has_pdf"] is False

            # Resolve flow: import_new leaves target untouched.
            new_from_mismatch, _ = lib.add_item(
                {"title": "Delta Imported Separately", "year": "2026"},
                source_origin="pdf_upload",
                settings=stale_settings,
            )
            lib.attach_pdf(new_from_mismatch["key"], mismatch_pdf, source="upload", storage_dir=pdf_dir, settings=stale_settings)
            assert lib.get_primary_pdf(target_item["key"])["sha256"] == orig_att["sha256"]
            assert lib.get_item(new_from_mismatch["key"])["has_pdf"] is True

            # Resolve flow: attach_matched attaches to matched paper, target still untouched.
            lib.attach_pdf(other_no_pdf_twin["key"], mismatch_pdf, source="upload", storage_dir=pdf_dir, settings=stale_settings)
            assert lib.get_item(other_no_pdf_twin["key"])["has_pdf"] is True
            assert lib.get_primary_pdf(target_item["key"])["sha256"] == orig_att["sha256"]

            # Resolve flow: force_replace overrides target PDF.
            forced_pdf = tmp_path / "forced_alpha.pdf"
            forced_pdf.write_bytes(_MINIMAL_PDF + b"forced-override")
            forced_att = lib.attach_pdf(target_item["key"], forced_pdf, source="upload", storage_dir=pdf_dir, settings=stale_settings)
            assert forced_att["sha256"] != orig_att["sha256"]
            assert lib.get_primary_pdf(target_item["key"])["sha256"] == forced_att["sha256"]

            # 17. Stage 3 Scenario B: + Add Paper stray-DOI rejection and fallback.
            def _mock_fetcher(doi="", arxiv_id="", pmid=""):
                if doi == "10.9999/stray.ref.001":
                    return {"title": "Unrelated Quantum Chemistry Study", "doi": doi, "year": "2020"}
                if doi == "10.1109/cvpr.2016.90":
                    return {"title": "Deep Residual Learning for Image Recognition", "doi": doi, "year": "2016"}
                return None

            def _mock_enricher(title, doi):
                if "residual learning" in title.lower():
                    return {"title": "Deep Residual Learning for Image Recognition", "doi": "10.1109/cvpr.2016.90"}
                return None

            meta_fixed = extract_pdf_metadata(
                mismatch_pdf,
                fallback_filename="resnet.pdf",
                online_lookup=True,
                fetcher=_mock_fetcher,
                enricher=_mock_enricher,
                injected_text=(
                    "Deep Residual Learning for Image Recognition\n"
                    "See also prior work 10.9999/stray.ref.001 for unrelated chemistry background.\n"
                    "Deeper neural networks are more difficult to train."
                ),
                injected_info={"title": "Deep Residual Learning for Image Recognition"},
            )
            assert meta_fixed["doi"] == "10.1109/cvpr.2016.90", f"Expected fallback DOI, got {meta_fixed}"
            assert "10.9999/stray.ref.001" in meta_fixed["metadata_warning"]
            assert "Ignored mismatched identifier" in meta_fixed["metadata_warning"]

            meta_no_enrich = extract_pdf_metadata(
                mismatch_pdf,
                fallback_filename="resnet_offline.pdf",
                online_lookup=True,
                fetcher=_mock_fetcher,
                enricher=lambda t, d: None,
                injected_text=(
                    "Deep Residual Learning for Image Recognition\n"
                    "Cited unrelated DOI 10.9999/stray.ref.001 in header footnote.\n"
                ),
                injected_info={"title": "Deep Residual Learning for Image Recognition"},
            )
            assert meta_no_enrich["doi"] == "", "Stray DOI must be cleared even when title lookup finds nothing"
            assert meta_no_enrich["title"] == "Deep Residual Learning for Image Recognition"
            assert meta_no_enrich["metadata_warning"]

            # 18. Backup hygiene: data/staged_uploads/ must be excluded from Backup Now.
            staged_dir = tmp_path / "data" / "staged_uploads"
            staged_dir.mkdir(parents=True, exist_ok=True)
            staged_file = staged_dir / "tok12345.pdf"
            staged_file.write_bytes(_MINIMAL_PDF + b"staged-temp")
            with conn(db_path) as c:
                c.execute(
                    "INSERT INTO attachments (attachment_key, item_key, file_path, filename, sha256, source, page_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("STAGED_ATT_TEST", target_item["key"], str(staged_file), "tok12345.pdf", "0" * 64, "staged", 1, "2026-01-01T00:00:00"),
                )
            try:
                b_res_clean = lib.backup_now(settings=b_settings)
                snap_clean = Path(b_res_clean["snapshot_dir"])
                copied_names = {p.name for p in (snap_clean / "pdfs").glob("*.pdf")}
                assert "tok12345.pdf" not in copied_names, "Backup Now must exclude data/staged_uploads/"
            finally:
                with conn(db_path) as c:
                    c.execute("DELETE FROM attachments WHERE attachment_key='STAGED_ATT_TEST'")

            # 19. Smarter AI filing recommendation parsing & validation (depth >= 2 enforced).
            from core.research_card import parse_filing_recommendations, split_filing_folder_context

            sub_research = lib.create_collection("Transformers", parent_key=roles["research"])
            sub_methods_catchall = lib.create_collection("Fundamental", parent_key=roles["methods"])
            lib.create_collection("Temp_Staging", parent_key=inbox_key)
            # Leave 03_Review intentionally with NO subfolders.
            catalog = lib.collection_catalog()

            ctx = split_filing_folder_context(catalog, inbox_key=inbox_key)
            for root_name in ("01_Research", "02_Methods", "03_Review", "04_Projects"):
                assert root_name in ctx["roots"], f"Expected root {root_name} in {ctx['roots']}"
                assert root_name not in ctx["subfolders"], f"Depth-1 root {root_name} must not appear in subfolders"
            assert "00_Inbox" not in ctx["roots"] and "00_Inbox" not in ctx["subfolders"]
            assert "00_Inbox -> Temp_Staging" not in ctx["subfolders"]
            assert "01_Research -> Transformers" in ctx["subfolders"]
            assert "02_Methods -> Fundamental" in ctx["subfolders"]

            root_only_ctx = split_filing_folder_context(
                [r for r in catalog if len(r["parts"]) == 1],
                inbox_key=inbox_key,
            )
            assert root_only_ctx["subfolders"] == []

            # Bare depth-1 roots must never be accepted in existing or suggested_new (structured or legacy).
            for bare_root in ("01_Research", "02_Methods", "03_Review", "04_Projects"):
                rec_bare = parse_filing_recommendations(
                    f"Existing Folder: {bare_root}\nNew Folder Suggestion: NONE",
                    existing_catalog=catalog,
                )
                assert rec_bare["existing"] == [] and rec_bare["suggested_new"] == [], rec_bare
                rec_bare_new = parse_filing_recommendations(
                    f"Existing Folder: NONE\nNew Folder Suggestion: {bare_root}",
                    existing_catalog=catalog,
                )
                assert rec_bare_new["existing"] == [] and rec_bare_new["suggested_new"] == [], rec_bare_new
                rec_bare_nocat = parse_filing_recommendations(
                    f"Existing Folder: {bare_root}\nNew Folder Suggestion: {bare_root}",
                    existing_catalog=None,
                )
                assert rec_bare_nocat["existing"] == [] and rec_bare_nocat["suggested_new"] == [], rec_bare_nocat
                rec_bare_legacy = parse_filing_recommendations(bare_root, existing_catalog=catalog)
                assert rec_bare_legacy["existing"] == [] and rec_bare_legacy["suggested_new"] == [], rec_bare_legacy

            # Review paper when 03_Review has no subfolders yields empty existing + depth-2 suggestion.
            rec_review = parse_filing_recommendations(
                "Existing Folder: NONE\nNew Folder Suggestion: 03_Review -> LLM_Agents",
                existing_catalog=catalog,
            )
            assert rec_review["existing"] == []
            assert rec_review["suggested_new"] == ["03_Review -> LLM_Agents"]

            # Even if LLM mistakenly outputs bare 03_Review alongside a valid subfolder suggestion, strip bare root.
            rec_review_mixed = parse_filing_recommendations(
                "Existing Folder: 03_Review\nNew Folder Suggestion: 03_Review -> LLM_Agents",
                existing_catalog=catalog,
            )
            assert rec_review_mixed["existing"] == []
            assert rec_review_mixed["suggested_new"] == ["03_Review -> LLM_Agents"]

            # Broad catch-all existing subfolder + optional cleaner reusable topic subfolder both preserved.
            rec_both = parse_filing_recommendations(
                "Existing Folder: 02_Methods -> Fundamental\nNew Folder Suggestion: 02_Methods -> LLM_Evaluation",
                existing_catalog=catalog,
            )
            assert rec_both["existing"] == [{"key": sub_methods_catchall["key"], "path": "02_Methods -> Fundamental"}]
            assert rec_both["suggested_new"] == ["02_Methods -> LLM_Evaluation"]

            # Subfolder nested under 00_Inbox must never be accepted as existing.
            rec_inbox_sub = parse_filing_recommendations(
                "Existing Folder: 00_Inbox -> Temp_Staging\nNew Folder Suggestion: NONE",
                existing_catalog=catalog,
            )
            assert rec_inbox_sub["existing"] == []

            rec_valid = parse_filing_recommendations(
                "Existing Folder: 01_Research -> Transformers\nNew Folder Suggestion: NONE",
                existing_catalog=catalog,
            )
            assert rec_valid["is_legacy"] is False
            assert rec_valid["existing"] == [{"key": sub_research["key"], "path": "01_Research -> Transformers"}]
            assert rec_valid["suggested_new"] == []

            for none_token in ("NONE", "None", "N/A"):
                rec_none = parse_filing_recommendations(
                    f"Existing Folder: {none_token}\nNew Folder Suggestion: 02_Methods -> Evaluation",
                    existing_catalog=catalog,
                )
                assert rec_none["existing"] == [], f"Expected empty existing for {none_token!r}, got {rec_none}"
                assert rec_none["suggested_new"] == ["02_Methods -> Evaluation"]

            rec_hallucinated = parse_filing_recommendations(
                "Existing Folder: 01_Research -> Nonexistent Niche Topic\nNew Folder Suggestion: 01_Research -> Broad Area",
                existing_catalog=catalog,
            )
            assert rec_hallucinated["existing"] == [], "Hallucinated path must not appear in existing"
            assert rec_hallucinated["suggested_new"] == ["01_Research -> Broad Area"]

            rec_legacy = parse_filing_recommendations(
                "01_Research -> Transformers\n02_Methods -> Brand New Method",
                existing_catalog=catalog,
            )
            assert rec_legacy["is_legacy"] is True
            assert rec_legacy["existing"] == [{"key": sub_research["key"], "path": "01_Research -> Transformers"}]
            assert rec_legacy["suggested_new"] == ["02_Methods -> Brand New Method"]

            # 19b. Research Card [Keywords] top-placement parser & mirror ordering tests.
            from core.research_card import parse_research_card
            from core.local_mirror import _format_card_markdown

            new_order_raw = (
                "RESEARCH CARD\n\n"
                "[Quick Meta]\nMethods | NLP | Evidence: High\nTransformer\nCitation: Methods\n\n"
                "[Keywords]\ntransformer, attention, agents\n\n"
                "[Recommended Collection]\nExisting Folder: 01_Research -> Transformers\nNew Folder Suggestion: NONE\n\n"
                "[Problem]\nSequence modeling bottleneck.\n\n"
                "[Approach]\nSelf-attention layers.\n\n"
                "[Results]\nImproved BLEU.\n\n"
                "[Limitations]\n- Quadratic complexity.\n\n"
                "[Reproducibility]\nCode: https://github.com/example/repo\n"
            )
            legacy_order_raw = (
                "RESEARCH CARD\n\n"
                "[Quick Meta]\nMethods | NLP | Evidence: High\nTransformer\nCitation: Methods\n\n"
                "[Recommended Collection]\n01_Research -> Transformers\n\n"
                "[Problem]\nSequence modeling bottleneck.\n\n"
                "[Approach]\nSelf-attention layers.\n\n"
                "[Results]\nImproved BLEU.\n\n"
                "[Limitations]\n- Quadratic complexity.\n\n"
                "[Reproducibility]\nCode: https://github.com/example/repo\n\n"
                "[Keywords]\ntransformer, attention, agents\n"
            )
            parsed_new = parse_research_card(new_order_raw)
            parsed_old = parse_research_card(legacy_order_raw)
            assert parsed_new["keywords"] == "transformer, attention, agents"
            assert parsed_old["keywords"] == "transformer, attention, agents"
            assert parsed_new["problem"] == parsed_old["problem"] == "Sequence modeling bottleneck."
            assert parsed_new["reproducibility"] == parsed_old["reproducibility"] == "Code: https://github.com/example/repo"
            assert "Methods | NLP" in parsed_new["quick_meta"]

            md_new = _format_card_markdown({"key": "K1", "title": "Test"}, new_order_raw)
            md_old = _format_card_markdown({"key": "K1", "title": "Test"}, legacy_order_raw)
            md_struct = _format_card_markdown({"key": "K1", "title": "Test", "card": parsed_new}, "")
            assert md_new.index("[Keywords]") < md_new.index("[Problem]")
            assert md_old.index("[Keywords]") < md_old.index("[Problem]")
            assert md_struct.index("## Keywords") < md_struct.index("## Problem")

            # 20. Ollama num_ctx config persistence, clamping, and request payload forwarding.
            from core.local_llm import LocalLLM

            ctx_cfg = tmp_path / "local_llm_ctx.json"
            llm_local = LocalLLM(ctx_cfg)
            llm_local.save_config({"provider": "ollama", "model": "qwen2.5:14b", "enabled": True, "num_ctx": 32768})
            reloaded = LocalLLM(ctx_cfg)
            assert reloaded.public_config()["num_ctx"] == 32768

            llm_local.save_config({"num_ctx": 100})
            assert LocalLLM(ctx_cfg).public_config()["num_ctx"] == 2048
            llm_local.save_config({"num_ctx": 999999})
            assert LocalLLM(ctx_cfg).public_config()["num_ctx"] == 131072
            llm_local.save_config({"num_ctx": 32768})
            reloaded = LocalLLM(ctx_cfg)

            captured_payloads = []

            def _fake_request(path, payload=None, method="POST", timeout=None):
                captured_payloads.append((path, payload))
                return {"response": "ok"}

            reloaded._request = _fake_request
            assert reloaded.generate_text("hello world") == "ok"
            assert reloaded.generate_json("return json") == "ok"
            assert len(captured_payloads) == 2
            assert captured_payloads[0][1]["options"]["num_ctx"] == 32768
            assert captured_payloads[1][1]["options"]["num_ctx"] == 32768

            # 21. Per-task LLM routing persistence, single-side clamping, routing_mode, and silent failover.
            from unittest.mock import patch
            from core.llm_provider import TASK_ROUTING_DEFAULTS

            r_primary = tmp_path / "rt_llm.json"
            r_local = tmp_path / "rt_local.json"
            rt_router = LLMRouter(r_primary, r_local, tmp_path)
            custom_map = dict(TASK_ROUTING_DEFAULTS)
            custom_map["research_card"] = "local"
            custom_map["watch_planner"] = "online"
            rt_state = rt_router.save_models(
                online_data={"provider": "gemini", "model": "gemini-4-hydrogen", "api_key_env": "TEST_KEY_4A"},
                local_data={"provider": "ollama", "model": "qwen2.5:14b", "enabled": True},
                task_routing=custom_map,
            )
            assert rt_state["task_routing"]["research_card"] == "local"
            assert rt_state["task_routing"]["watch_planner"] == "online"
            assert rt_router.routing_mode(True, True) == "custom"
            assert rt_router.routing_mode(True, False) == "online_only"
            assert rt_router.routing_mode(False, True) == "local_only"
            assert rt_router.effective_task_routing(True, False)["research_card"] == "online"
            assert rt_router.effective_task_routing(False, True)["watch_planner"] == "local"

            # Temporarily disabling local must preserve saved task_routing choices.
            rt_router2 = LLMRouter(r_primary, r_local, tmp_path)
            rt_router2.save_models(
                online_data={"provider": "gemini", "model": "gemini-4-hydrogen"},
                local_data={"provider": "ollama", "model": "", "enabled": False},
            )
            rt_router3 = LLMRouter(r_primary, r_local, tmp_path)
            assert rt_router3.get_task_routing()["research_card"] == "local"
            assert rt_router3.get_task_routing()["watch_planner"] == "online"

            # Re-enable both and verify hybrid default detection + silent runtime failover.
            rt_router3.save_models(
                online_data={"provider": "gemini", "model": "gemini-4-hydrogen"},
                local_data={"provider": "ollama", "model": "qwen2.5:14b", "enabled": True},
                task_routing=dict(TASK_ROUTING_DEFAULTS),
            )
            assert rt_router3.routing_mode(True, True) == "hybrid"

            def _fail_online(*a, **kw):
                raise RuntimeError("online boom")

            def _ok_local(prompt, timeout=None):
                return "local-fallback-ok"

            rt_router3.primary.generate = _fail_online
            rt_router3.local.generate_text = _ok_local
            txt, used_side, _used_model = rt_router3.generate_for_task("research_card", "hello")
            assert txt == "local-fallback-ok" and used_side == "local"

            def _fail_local(*a, **kw):
                raise RuntimeError("local boom")

            rt_router3.local.generate_text = _fail_local
            both_failed = False
            try:
                rt_router3.generate_for_task("research_card", "hello")
            except RuntimeError:
                both_failed = True
            assert both_failed, "generate_for_task must raise when both sides fail"

            # 22. PMC ID conversion, AWS S3 version discovery, fail-fast Europe PMC fallback, JATS XML & PMCID CRUD.
            from core.pdf_resolver import (
                PMC_S3_BUCKET,
                fetch_pmc_fulltext_xml,
                oa_candidates,
                parse_jats_xml_to_text,
                pmc_aws_discover,
                resolve_pmcid,
            )

            def _mock_idconv(url, timeout=10, headers=None):
                if "idconv" in url:
                    return {"records": [{"pmcid": "PMC9876543"}]}
                return {}

            assert resolve_pmcid({"pmid": "12345678"}, http_json=_mock_idconv) == "PMC9876543"

            def _mock_epmc_id(url, timeout=10, headers=None):
                if "idconv" in url:
                    raise RuntimeError("idconv down")
                if "europepmc" in url:
                    return {"resultList": {"result": [{"pmcid": "PMC1122334"}]}}
                return {}

            assert resolve_pmcid({"doi": "10.1000/pmc-epmc"}, http_json=_mock_epmc_id) == "PMC1122334"

            s3_listing = (
                b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                b'<Contents><Key>PMC9876543.1/PMC9876543.1.pdf</Key></Contents>'
                b'<Contents><Key>PMC9876543.1/PMC9876543.1.xml</Key></Contents>'
                b'<Contents><Key>PMC9876543.2/PMC9876543.2.pdf</Key></Contents>'
                b'<Contents><Key>PMC9876543.2/PMC9876543.2.xml</Key></Contents>'
                b'<Contents><Key>PMC9876543.2/supp_table.pdf</Key></Contents>'
                b'</ListBucketResult>'
            )
            disc = pmc_aws_discover("PMC9876543", http_bytes=lambda u, **kw: s3_listing)
            assert disc["version"] == 2
            assert disc["pdf_urls"][0] == f"{PMC_S3_BUCKET}/PMC9876543.2/PMC9876543.2.pdf"
            assert disc["xml_urls"][0] == f"{PMC_S3_BUCKET}/PMC9876543.2/PMC9876543.2.xml"

            def _s3_fail(u, **kw):
                raise RuntimeError("404 not found")

            oa_list = oa_candidates(
                {"title": "PMC Paper"},
                pmcid="PMC9876543",
                http_json=lambda u, **kw: {},
                http_bytes=_s3_fail,
            )
            assert oa_list[0]["source"] == "Europe PMC"
            assert "PMC9876543/fullTextPDF" in oa_list[0]["url"]

            sample_jats = (
                b'<article><front><article-meta>'
                b'<title-group><article-title>Sample JATS Title</article-title></title-group>'
                b'<abstract><p>' + (b"Abstract sentence with evidence. " * 20) + b'</p></abstract>'
                b'</article-meta></front><body><sec><title>Methods</title>'
                b'<p>' + (b"Detailed methods paragraph describing the assay. " * 20) + b'</p>'
                b'</sec></body></article>'
            )
            jats_txt = parse_jats_xml_to_text(sample_jats)
            assert "Sample JATS Title" in jats_txt and "Methods" in jats_txt and len(jats_txt) >= 1000
            xml_txt, xml_src = fetch_pmc_fulltext_xml(
                "PMC9876543",
                http_bytes=lambda u, **kw: s3_listing if "list-type=2" in u else sample_jats,
            )
            assert xml_src == "PMC AWS S3 XML" and len(xml_txt) >= 1000

            pmc_item, _ = lib.add_item(
                {"title": "PMC Stored Paper", "year": "2026", "pmcid": "PMC9876543"},
                collection_keys=[inbox_key],
            )
            assert pmc_item["pmcid"] == "PMC9876543"
            assert pmc_item["pmc_url"] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC9876543/"
            cache_pmc = lib.build_cache_payload()
            assert cache_pmc["items"][pmc_item["key"]]["pmcid"] == "PMC9876543"
            assert cache_pmc["items"][pmc_item["key"]]["pmc_url"].endswith("/PMC9876543/")

            # 23. Local Ollama embeddings (/api/embed + /api/embeddings fallback), Card/Notes indexing, and Hybrid RRF.
            from core.embeddings import build_paper_index_text, sync_cache_index
            from core.knowledge_service import build_prompt as k_build_prompt, retrieve as k_retrieve

            emb_cfg_path = tmp_path / "local_llm_emb.json"
            emb_client = LocalLLM(emb_cfg_path)
            emb_client.save_config({"provider": "ollama", "model": "qwen2.5:14b", "embedding_model": "bge-m3", "enabled": True})
            assert LocalLLM(emb_cfg_path).public_config()["embedding_model"] == "bge-m3"

            emb_calls = []

            def _mock_embed_v1(path, payload=None, method="POST", timeout=None):
                emb_calls.append(path)
                return {"embeddings": [[3.0, 4.0]]}

            emb_client._request = _mock_embed_v1
            vec1 = emb_client.embed_text("hello")
            assert abs(vec1[0] - 0.6) < 1e-6 and abs(vec1[1] - 0.8) < 1e-6
            assert emb_calls == ["/api/embed"]

            def _mock_embed_legacy(path, payload=None, method="POST", timeout=None):
                if path == "/api/embed":
                    raise RuntimeError("not found")
                return {"embedding": [0.0, 5.0]}

            emb_client._request = _mock_embed_legacy
            vec2 = emb_client.embed_text("hello")
            assert abs(vec2[0]) < 1e-6 and abs(vec2[1] - 1.0) < 1e-6

            card_item = {
                "key": "RC_1",
                "title": "Alpha Paper",
                "year": "2026",
                "authors": [{"name": "Ada Lovelace"}],
                "abstract": "Abstract about computing.",
                "tags": [{"tag": "core"}],
                "user_notes": "Great baseline for my thesis.",
                "card": {
                    "keywords": "graph neural net",
                    "problem": "Protein folding energy bottleneck",
                    "approach": "Equivariant message passing",
                    "results": "Lower RMSD on benchmark",
                    "limitations": "Slow on long sequences",
                    "evidence_level": "full_text",
                },
            }
            idx_text = build_paper_index_text(card_item)
            assert "Protein folding energy bottleneck" in idx_text
            assert "Great baseline for my thesis." in idx_text

            fake_cache = {"items": {"RC_1": card_item}, "tree": []}
            with patch("core.embeddings._resolve_embedder", return_value=(None, None)):
                st_bm25 = sync_cache_index(fake_cache, db_path=db_path)
            assert st_bm25["backend"] == "bm25_only"

            with patch("core.embeddings._resolve_embedder", return_value=("ollama:bge-m3", lambda t: [1.0, 0.0])):
                st_first = sync_cache_index(fake_cache, db_path=db_path)
                st_second = sync_cache_index(fake_cache, db_path=db_path)
            assert st_first["indexed"] == 1 and st_second["unchanged"] == 1 and st_second["indexed"] == 0

            # Hybrid RRF must recall RC_1 even with zero lexical overlap against the query.
            rows_rrf, stats_rrf = k_retrieve(
                fake_cache,
                "completely unrelated crosslingual query",
                limit=5,
                vector_scores={"RC_1": 0.88},
            )
            assert stats_rrf["retrieval_mode"] == "hybrid_rrf"
            assert rows_rrf and rows_rrf[0]["key"] == "RC_1"
            assert rows_rrf[0]["evidence"] == "research_card"
            kp = k_build_prompt("question", rows_rrf, "english")
            assert "Evidence level: Research Card" in kp and "Protein folding energy bottleneck" in kp

            # 24. Search adapters (Crossref year/foundational, S2 header, OpenAlex citations & missing milestones).
            import io
            import urllib.request
            from sources import crossref as cr_mod
            from sources import openalex as oa_mod
            from sources import semantic_scholar as s2_mod

            cr_urls = []

            class _FakeResp:
                def __init__(self, body):
                    self._raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

                def read(self, *_a):
                    return self._raw

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

            def _mock_cr_open(req, timeout=20):
                u = req.full_url if hasattr(req, "full_url") else str(req)
                cr_urls.append(u)
                return _FakeResp({"message": {"items": [{"title": ["Milestone"], "DOI": "10.1/m", "is-referenced-by-count": 500, "issued": {"date-parts": [[2022]]}}]}})

            with patch.object(urllib.request, "urlopen", side_effect=_mock_cr_open):
                cr_rows = cr_mod.search("attention year:2021-2023", max_results=5, sort_mode="foundational")
            assert cr_rows and cr_rows[0]["cited_by_count"] == 500
            assert "from-pub-date%3A2021-01-01" in cr_urls[0] or "from-pub-date:2021-01-01" in cr_urls[0]
            assert "sort=is-referenced-by-count" in cr_urls[0]

            s2_seen = {}

            def _mock_s2_open(req, timeout=20):
                s2_seen["url"] = req.full_url if hasattr(req, "full_url") else str(req)
                hdrs = {k.lower(): v for k, v in req.header_items()}
                s2_seen["hdr"] = hdrs.get("x-api-key", "")
                return _FakeResp({"data": [{"paperId": "p1", "title": "S2 Paper", "year": 2022, "citationCount": 120, "externalIds": {"DOI": "10.1/s2"}}]})

            prev_s2_env = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
            os.environ["SEMANTIC_SCHOLAR_API_KEY"] = "test-s2-k1"
            try:
                with patch.object(urllib.request, "urlopen", side_effect=_mock_s2_open):
                    s2_rows = s2_mod.search("agents", max_results=5, sort_mode="foundational")
            finally:
                if prev_s2_env is None:
                    os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
                else:
                    os.environ["SEMANTIC_SCHOLAR_API_KEY"] = prev_s2_env
            assert s2_seen["hdr"] == "test-s2-k1"
            assert s2_rows and s2_rows[0]["cited_by_count"] == 120

            oa_calls = []

            def _mock_oa_get(path, params=None):
                oa_calls.append((path, dict(params or {})))
                if path.startswith("/works/https://doi.org/"):
                    doi_tail = path.split("doi.org/")[-1]
                    if "seed1" in doi_tail:
                        return {
                            "id": "https://openalex.org/W1",
                            "display_name": "Seed 1",
                            "publication_year": 2024,
                            "cited_by_count": 50,
                            "referenced_works": ["https://openalex.org/W99", "https://openalex.org/W100"],
                        }
                    return {
                        "id": "https://openalex.org/W2",
                        "display_name": "Seed 2",
                        "publication_year": 2025,
                        "cited_by_count": 30,
                        "referenced_works": ["https://openalex.org/W99"],
                    }
                filt = (params or {}).get("filter", "")
                if "openalex:" in filt:
                    wanted = {tok.strip() for tok in filt.split("openalex:", 1)[1].split("|") if tok.strip()}
                    pool = [
                        {"id": "https://openalex.org/W99", "display_name": "Foundational Ref", "publication_year": 2017, "doi": "https://doi.org/10.1/w99", "cited_by_count": 9000, "authorships": [], "primary_location": {}},
                        {"id": "https://openalex.org/W100", "display_name": "Secondary Ref", "publication_year": 2019, "doi": "https://doi.org/10.1/w100", "cited_by_count": 200, "authorships": [], "primary_location": {}},
                    ]
                    return {"results": [w for w in pool if w["id"].rsplit("/", 1)[-1] in wanted]}
                if "cites:" in filt:
                    return {
                        "results": [
                            {"id": "https://openalex.org/W200", "display_name": "Citing Paper", "publication_year": 2026, "doi": "https://doi.org/10.1/w200", "cited_by_count": 12, "authorships": [], "primary_location": {}},
                        ]
                    }
                return {"results": []}

            with patch.object(oa_mod, "_get", side_effect=_mock_oa_get):
                oa_found = oa_mod.search("transformer", max_results=5, sort_mode="foundational")
                oa_revs = oa_mod.search("transformer", max_results=5, sort_mode="reviews")
            assert any(p[1].get("sort") == "cited_by_count:desc" for p in oa_calls)
            assert any("type:review" in str(p[1].get("filter", "")) for p in oa_calls)

            cit_res = oa_mod.fetch_citations({"doi": "10.1/seed1"}, sort="citations", limit=10, http_get=_mock_oa_get)
            assert cit_res["resolved"] and len(cit_res["references"]) == 2 and cit_res["references"][0]["cited_by_count"] == 9000
            assert len(cit_res["cited_by"]) == 1 and cit_res["cited_by"][0]["title"] == "Citing Paper"

            milestones = oa_mod.find_missing_milestones(
                [{"doi": "10.1/seed1", "title": "Seed 1"}, {"doi": "10.1/seed2", "title": "Seed 2"}],
                min_overlap=2,
                http_get=_mock_oa_get,
            )
            assert len(milestones) == 1 and milestones[0]["doi"] == "10.1/w99"

            # 25. Research Roadmap service: collection, validation, versioning, milestones, SVG/Markdown export.
            import xml.etree.ElementTree as ET
            from core.roadmap_service import (
                collect_roadmap_papers,
                parse_and_validate_roadmap,
                compute_roadmap_id,
                save_roadmap_version,
                list_roadmaps,
                get_roadmap,
                delete_roadmap,
                scan_roadmap_milestones,
                roadmap_to_svg,
                roadmap_to_markdown,
            )

            rm_cache = {
                "tree": [{"key": "C_RM", "name": "Vision & AI", "children": [], "items": []}],
                "items": {
                    "RM_1": {
                        "key": "RM_1",
                        "title": "Deep Residuals & Skip Paths <Baseline>",
                        "year": "2015",
                        "doi": "10.1/seed1",
                        "collection_keys": ["C_RM"],
                        "card": {
                            "quick_meta": "Methods | CV | High",
                            "problem": "Degradation in deep CNNs",
                            "approach": "Residual identity skips",
                            "results": "Top-5 error 3.57%",
                            "limitations": "Large compute footprint",
                            "keywords": "resnet, cnn",
                        },
                    },
                    "RM_2": {
                        "key": "RM_2",
                        "title": "Attention Is All You Need",
                        "year": "2017",
                        "doi": "10.1/seed2",
                        "collection_keys": ["C_RM"],
                        "abstract": "Self-attention replaces recurrence for sequence transduction.",
                    },
                    "RM_3": {
                        "key": "RM_3",
                        "title": "Vision Transformers at Scale",
                        "year": "2020",
                        "doi": "10.1/rm3",
                        "collection_keys": ["C_RM"],
                    },
                },
            }
            rm_papers = collect_roadmap_papers(rm_cache, collection_key="C_RM")
            assert [p["key"] for p in rm_papers] == ["RM_1", "RM_2", "RM_3"]
            assert [p["evidence_level"] for p in rm_papers] == ["research_card", "abstract", "metadata"]
            rm_raw_json = json.dumps({
                "title": "Vision Evolution & Gaps <v1>",
                "summary": "From CNNs to ViT.",
                "tracks": [{"id": "t1", "name": "Backbones & Attention"}],
                "nodes": [
                    {"paper_index": 1, "key": "RM_1", "track_id": "t1", "short_label": "ResNet & Skips", "bottleneck_addressed": "Vanishing depth", "methodological_leap": "Skip connections", "key_result": "3.57%", "remaining_limitation": "Local receptive field"},
                    {"paper_index": 2, "key": "RM_2", "track_id": "t1", "short_label": "Transformer", "bottleneck_addressed": "Sequential RNN", "methodological_leap": "Self-attention", "key_result": "28.4 BLEU", "remaining_limitation": "Quadratic cost"},
                    {"paper_index": 3, "key": "RM_3", "track_id": "t1", "short_label": "ViT <Scale>", "bottleneck_addressed": "Inductive bias", "methodological_leap": "Image patches", "key_result": "88.5% Top-1", "remaining_limitation": "Data hungry"},
                ],
                "links": [
                    {"from_key": "RM_1", "to_key": "RM_2", "relation": "replaces", "bottleneck_addressed": "Sequential RNN", "leap": "Global context"},
                    {"from_key": "RM_2", "to_key": "RM_3", "relation": "extends", "bottleneck_addressed": "Inductive bias", "leap": "Applied to patches"},
                ],
                "research_gaps": [
                    {"title": "Data efficiency", "description": "ViTs need large pretraining.", "severity": "high", "paper_indices": [2, 3], "suggested_direction": "Hybrid inductive priors"},
                ],
            })
            rm_parsed = parse_and_validate_roadmap(rm_raw_json, rm_papers)
            assert len(rm_parsed["nodes"]) == 3 and len(rm_parsed["links"]) == 2 and len(rm_parsed["research_gaps"]) == 1
            rid = compute_roadmap_id([p["key"] for p in rm_papers], scope_key="col:C_RM")
            v1 = save_roadmap_version(rid, "col:C_RM", rm_parsed["title"], [p["key"] for p in rm_papers], {"result": rm_parsed, "sources": rm_papers}, db_path=db_path)
            v2 = save_roadmap_version(rid, "col:C_RM", rm_parsed["title"], [p["key"] for p in rm_papers], {"result": rm_parsed, "sources": rm_papers}, db_path=db_path)
            assert v1 == 1 and v2 == 2
            assert any(r["id"] == rid and r["version_count"] == 2 for r in list_roadmaps(db_path=db_path))
            rm_rec = get_roadmap(rid, db_path=db_path)
            rm_miles = scan_roadmap_milestones(rm_rec, rm_cache, min_overlap=2, http_get=_mock_oa_get, db_path=db_path)
            assert len(rm_miles) == 1 and rm_miles[0]["doi"] == "10.1/w99"
            svg_out = roadmap_to_svg(rm_parsed, rm_papers)
            ET.fromstring(svg_out)  # Must be strictly valid escaped XML.
            assert "<title>" in svg_out and 'data-paper-key="RM_1"' in svg_out and "onclick=" not in svg_out.lower()
            md_out = roadmap_to_markdown(rm_parsed, rm_papers, rm_miles)
            assert "Vision Evolution & Gaps <v1>" in md_out and "Data efficiency" in md_out and "Foundational Ref" in md_out
            assert delete_roadmap(rid, db_path=db_path)
            assert get_roadmap(rid, db_path=db_path) is None

            # 26. Vector index normalization, stale-model rebuild, lazy backfill, and cross-lingual recall.
            from core.local_llm import normalize_ollama_model_name
            from core.embeddings import normalize_embedding_model_id, ensure_scope_embeddings
            from core.local_store import conn as _db_conn

            assert normalize_ollama_model_name("bge-m3:latest") == "bge-m3"
            assert normalize_ollama_model_name("bge-m3") == "bge-m3"
            assert normalize_embedding_model_id("ollama", "bge-m3:latest") == "ollama:bge-m3"
            assert normalize_embedding_model_id("ollama", "bge-m3") == "ollama:bge-m3"
            with _db_conn(db_path) as _c:
                _c.execute(
                    "INSERT OR REPLACE INTO papers(item_key,title,abstract,record_text,embedding_model,embedding_json) VALUES(?,?,?,?,?,?)",
                    ("STALE_NULL", "Null Embed Paper", "Abstract", "Null Embed Paper", None, None),
                )
                _c.execute(
                    "INSERT OR REPLACE INTO papers(item_key,title,abstract,record_text,embedding_model,embedding_json) VALUES(?,?,?,?,?,?)",
                    ("STALE_OLD", "Old Embed Paper", "Abstract", "Old Embed Paper", "sentence-transformers/all-MiniLM-L6-v2", json.dumps([1.0, 0.0])),
                )
                _c.execute(
                    "INSERT OR REPLACE INTO papers(item_key,title,abstract,record_text,embedding_model,embedding_json) VALUES(?,?,?,?,?,?)",
                    ("CL_1", "Data Curation Pipelines", "Automated dataset quality control and filtering.", "Data Curation Pipelines", None, None),
                )
            cl_cache = {
                "tree": [],
                "items": {
                    "STALE_NULL": {"key": "STALE_NULL", "title": "Null Embed Paper", "abstract": "Abstract"},
                    "STALE_OLD": {"key": "STALE_OLD", "title": "Old Embed Paper", "abstract": "Abstract"},
                    "CL_1": {"key": "CL_1", "title": "Data Curation Pipelines", "abstract": "Automated dataset quality control and filtering."},
                },
            }
            with patch("core.embeddings._resolve_embedder", return_value=("ollama:bge-m3", lambda _t: [0.6, 0.8])):
                rebuilt = sync_cache_index(cl_cache, db_path=db_path, only_keys=["STALE_NULL", "STALE_OLD"])
            assert rebuilt["indexed"] == 2
            with _db_conn(db_path) as _c:
                models = dict(_c.execute("SELECT item_key, embedding_model FROM papers WHERE item_key IN ('STALE_NULL','STALE_OLD','CL_1')").fetchall())
            assert models["STALE_NULL"] == "ollama:bge-m3" and models["STALE_OLD"] == "ollama:bge-m3" and models["CL_1"] is None
            with patch("core.embeddings._resolve_embedder", return_value=("ollama:bge-m3", lambda _t: [0.6, 0.8])):
                bf = ensure_scope_embeddings(cl_cache, candidate_keys=["CL_1"], db_path=db_path)
            assert bf["backfilled"] == 1
            cl_rows, cl_stats = k_retrieve(
                cl_cache,
                "\u6570\u636e\u76d1\u62a4",
                limit=5,
                vector_scores={"CL_1": 0.72},
            )
            assert cl_stats["retrieval_mode"] == "hybrid_rrf"
            assert cl_rows and cl_rows[0]["key"] == "CL_1"

            # 27. PDF %PDF fast-fail, mirror metadata.json pmcid, and local Inbox fast write.
            from core.pdf_resolver import download_candidates

            read_sizes = []

            class _HtmlTrapResp:
                def read(self, n=-1):
                    read_sizes.append(n)
                    return b"<htm" if n == 4 else b"<html>blocked</html>"

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

            dl_dir = tmp_path / "fast_fail_dl"
            with patch.object(urllib.request, "urlopen", return_value=_HtmlTrapResp()):
                got_pdf, _got_prov = download_candidates({"title": "Trap Paper"}, [{"source": "test", "url": "https://example.org/trap.pdf"}], dl_dir, timeout=15)
            assert got_pdf is None and read_sizes == [4]

            pmc_item, _ = lib.add_item(
                {"title": "PMC Mirror Metadata Paper", "year": "2026", "pmcid": "PMC1234567"},
                collection_keys=[lib.get_inbox_key(stale_settings)],
                tags=["watch-agent"],
                source_origin="watch",
                deduplicate=True,
                settings=stale_settings,
            )
            mirror_res = mirror.sync(stale_settings, force=True)
            assert not mirror_res["skipped"]
            meta_files = list(mirror_dir.rglob("metadata.json"))
            assert any('"pmcid": "PMC1234567"' in mf.read_text(encoding="utf-8") for mf in meta_files)

            # 28. S2 Tier-1 demotion without API key, quiet 429, milestone inference & smart_topic_clause.
            import urllib.error
            from core.source_router import route_sources, infer_milestone_year_and_anchor, smart_topic_clause

            prev_s2_key = os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
            try:
                rt_nokey = route_sources({"mode": "TOPIC_DISCOVERY"}, "deep learning computer vision", "", ["openalex", "arxiv", "semantic_scholar", "crossref"])
                assert "semantic_scholar" not in rt_nokey["tier1"] and "semantic_scholar" in rt_nokey["tier2"]
                s2_mod._COOLDOWN_UNTIL = 0.0
                http_429 = urllib.error.HTTPError("https://api.semanticscholar.org/", 429, "Too Many Requests", {"Retry-After": "60"}, io.BytesIO(b""))
                with patch.object(urllib.request, "urlopen", side_effect=http_429):
                    quiet_rows = s2_mod.search("vision transformers", max_results=5)
                assert quiet_rows == [] and s2_mod.cooldown_remaining() > 0
                os.environ["SEMANTIC_SCHOLAR_API_KEY"] = "test-s2-k1"
                rt_key = route_sources({"mode": "TOPIC_DISCOVERY"}, "deep learning computer vision", "", ["openalex", "arxiv", "semantic_scholar", "crossref"])
                assert "semantic_scholar" in rt_key["tier1"]
            finally:
                s2_mod._COOLDOWN_UNTIL = 0.0
                if prev_s2_key is None:
                    os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
                else:
                    os.environ["SEMANTIC_SCHOLAR_API_KEY"] = prev_s2_key

            yf, yt, ancs = infer_milestone_year_and_anchor("\u4eceResNet\u5f00\u59cb\u7684\u8ba1\u7b97\u673a\u89c6\u89c9\u91cc\u7a0b\u7891")
            assert yf == 2015 and yt is not None and "Deep Residual Learning for Image Recognition" in ancs
            st_clause = smart_topic_clause("computer vision algorithm technology development")
            assert "computer vision" in st_clause.lower() and not st_clause.startswith('"computer vision algorithm')

            # 29. Percentage-scored multi-candidate filing recommendations + legacy compat.
            score_catalog = [
                {"key": "ROOT_REV", "path": "03_Review", "name": "03_Review", "parent": "", "role": "review"},
                {"key": "SUB_DC", "path": "02_Methods -> Data_Curation", "name": "Data_Curation", "parent": "ROOT_M", "role": ""},
                {"key": "SUB_BM", "path": "01_Research -> Biomarkers", "name": "Biomarkers", "parent": "ROOT_R", "role": ""},
                {"key": "SUB_ML", "path": "02_Methods -> ML_Models", "name": "ML_Models", "parent": "ROOT_M", "role": ""},
            ]
            scored_raw = (
                "Existing Folder: 01_Research -> Biomarkers (74%) ; 03_Review (99%) ; "
                "02_Methods -> Data_Curation (92%) ; 02_Methods -> ML_Models (81%)\n"
                "New Folder Suggestion: 03_Review -> LLM_Agents (65%) ; 02_Methods -> Quality_Control (88%)"
            )
            scored_rec = parse_filing_recommendations(scored_raw, existing_catalog=score_catalog)
            assert [e["key"] for e in scored_rec["existing"]] == ["SUB_DC", "SUB_ML", "SUB_BM"]
            assert [e["score"] for e in scored_rec["existing"]] == [92, 81, 74]
            assert [n["path"] for n in scored_rec["suggested_new_scored"]] == ["02_Methods -> Quality_Control", "03_Review -> LLM_Agents"]
            assert [n["score"] for n in scored_rec["suggested_new_scored"]] == [88, 65]
            unscored_rec = parse_filing_recommendations("Existing Folder: 02_Methods -> Data_Curation\nNew Folder Suggestion: NONE", existing_catalog=score_catalog)
            assert unscored_rec["existing"] == [{"key": "SUB_DC", "path": "02_Methods -> Data_Curation"}]

            # 30. JS math/emphasis rendering via node + zero '0 LLM' / 'LLM call' UI audit.
            import re
            import subprocess
            core_js_path = str(ROOT / "web" / "static" / "js" / "core.js")
            node_script = (
                "const fs=require('fs'),vm=require('vm');"
                "const ctx={console,setTimeout,clearTimeout,document:{getElementById:()=>null,querySelector:()=>null},fetch:()=>Promise.resolve({})};"
                "vm.createContext(ctx);"
                f"vm.runInContext(fs.readFileSync({json.dumps(core_js_path)},'utf8'),ctx);"
                "const sq1=ctx.mathEsc('\\\\sqrt{2/N}');"
                "const sq2=ctx.mathEsc('\\u221a{2/N}');"
                "const body=ctx.formatCardBody('*Ttr*, *Mbp*, *P* < 10^{-36}, Cortex_5, w_0, https://example.com/a*b*c');"
                "const ok=sq1.includes('math-sqrt')&&sq1.includes('math-radicand')&&!sq1.includes('{')"
                "&&sq2.includes('math-sqrt')&&sq2.includes('math-radicand')"
                "&&body.includes('<em>Ttr</em>')&&body.includes('<em>Mbp</em>')&&body.includes('<em>P</em>')"
                "&&body.includes('10<sup>-36</sup>')&&body.includes('Cortex_5')&&body.includes('w<sub>0</sub>')"
                "&&body.includes('href=\"https://example.com/a*b*c\"');"
                "if(!ok){console.error(JSON.stringify({sq1,sq2,body}));process.exit(1);}"
            )
            node_res = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
            assert node_res.returncode == 0, f"node math/emphasis test failed: {node_res.stderr}"

            for ui_rel in (
                "web/templates/dashboard.html",
                "web/static/js/knowledge.js",
                "web/static/js/comparison.js",
                "web/static/js/library-paper.js",
                "web/static/js/roadmap.js",
            ):
                ui_txt = (ROOT / ui_rel).read_text(encoding="utf-8")
                assert not re.search(r"\b0\s+LLM\b|\bLLM\s+calls?\b", ui_txt, re.I), f"Found quota label in {ui_rel}"

            # 31. TaskQueueManager: enqueue, snapshot, reorder, cancel, and running-job protection.
            import threading
            import time
            from core.task_queue import TaskQueueManager

            tq = TaskQueueManager(name="smoke-queue", recent_limit=10)
            gate_a = threading.Event()
            started_a = threading.Event()
            exec_order = []

            def _job_a(prog):
                started_a.set()
                prog("working", "Analyzing A")
                gate_a.wait(timeout=3.0)
                exec_order.append("A")
                return "A done"

            def _make_simple(tag):
                def _fn(prog):
                    prog("working", f"Running {tag}")
                    exec_order.append(tag)
                    return f"{tag} done"
                return _fn

            res_a = tq.enqueue("manual_process", "Job A", _job_a, item_key="K_A", dedupe_key=("m", "K_A", False))
            assert started_a.wait(timeout=2.0), "Job A did not start"
            assert not res_a["queued"] and res_a["position"] == 1
            res_dup = tq.enqueue("manual_process", "Job A dup", _job_a, item_key="K_A", dedupe_key=("m", "K_A", False))
            assert res_dup["already_queued"] and res_dup["job"]["id"] == res_a["job"]["id"]
            res_b = tq.enqueue("manual_process", "Job B", _make_simple("B"), item_key="K_B")
            res_c = tq.enqueue("manual_process", "Job C", _make_simple("C"), item_key="K_C")
            res_d = tq.enqueue("manual_process", "Job D", _make_simple("D"), item_key="K_D")
            assert res_b["queued"] and res_b["position"] == 2 and res_d["position"] == 4

            snap = tq.snapshot()
            assert snap["running"]["id"] == res_a["job"]["id"]
            assert snap["queued_count"] == 3 and snap["active_count"] == 4

            # Running job must be protected from reorder and cancel.
            ok_rr, _ = tq.reorder(job_id=res_a["job"]["id"], direction="down")
            ok_ro, _ = tq.reorder(ordered_ids=[res_c["job"]["id"], res_a["job"]["id"]])
            ok_cr, _ = tq.cancel(res_a["job"]["id"])
            assert not ok_rr and not ok_ro and not ok_cr

            # Reorder queued jobs: [B, C, D] -> top(D): [D, B, C] -> down(D): [B, D, C] -> up(C): [B, C, D] -> ordered([D, C, B]).
            assert tq.reorder(job_id=res_d["job"]["id"], direction="top")[0]
            assert [j["id"] for j in tq.snapshot()["queued"]] == [res_d["job"]["id"], res_b["job"]["id"], res_c["job"]["id"]]
            assert tq.reorder(job_id=res_d["job"]["id"], direction="down")[0]
            assert [j["id"] for j in tq.snapshot()["queued"]] == [res_b["job"]["id"], res_d["job"]["id"], res_c["job"]["id"]]
            assert tq.reorder(job_id=res_c["job"]["id"], direction="up")[0]
            assert [j["id"] for j in tq.snapshot()["queued"]] == [res_b["job"]["id"], res_c["job"]["id"], res_d["job"]["id"]]
            assert tq.reorder(ordered_ids=[res_d["job"]["id"], res_c["job"]["id"], res_b["job"]["id"]])[0]
            # Cancel C -> remaining queue order [D, B].
            assert tq.cancel(res_c["job"]["id"])[0]
            assert any(r["id"] == res_c["job"]["id"] and r["status"] == "cancelled" for r in tq.snapshot()["recent"])

            gate_a.set()
            assert tq.wait_idle(timeout=4.0)
            assert exec_order == ["A", "D", "B"], f"Unexpected execution order: {exec_order}"
            assert tq.summary()["active_count"] == 0 and tq.summary()["last_job_id"] == res_b["job"]["id"]

            # 32. arXiv abs->pdf rewrite, 10.48550/arXiv.*, exact-title fallback with author match, title guard, and temp PDF cleanup.
            from core.pdf_resolver import (
                cleanup_temp_pdf,
                extract_arxiv_id,
                oa_candidates,
                pdf_first_page_matches_title,
                search_arxiv_by_title,
            )

            assert extract_arxiv_id("10.48550/arXiv.1512.03385") == "1512.03385"
            assert extract_arxiv_id("https://arxiv.org/abs/1706.03762v5") == "1706.03762v5"
            assert extract_arxiv_id("https://arxiv.org/pdf/cs/0601001.pdf") == "cs/0601001"

            def _mock_oa_arxiv_json(url, timeout=9, headers=None):
                if "api.openalex.org" in url:
                    return {
                        "best_oa_location": {"landing_page_url": "https://arxiv.org/abs/1512.03385", "pdf_url": None, "version": "submittedVersion"},
                        "locations": [],
                    }
                return {}

            arx_cands = oa_candidates({"title": "Deep Residual Learning for Image Recognition", "doi": "10.1109/CVPR.2016.90"}, http_json=_mock_oa_arxiv_json)
            assert any(c["url"] == "https://arxiv.org/pdf/1512.03385.pdf" and c.get("arxiv_id") == "1512.03385" for c in arx_cands)
            assert any(c["url"] == "https://export.arxiv.org/pdf/1512.03385.pdf" for c in arx_cands)

            sample_atom = (
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<feed xmlns="http://www.w3.org/2005/Atom">'
                b'<entry><id>http://arxiv.org/abs/1512.03385v1</id>'
                b'<title>Deep Residual Learning for Image Recognition</title>'
                b'<author><name>Kaiming He</name></author></entry>'
                b'</feed>'
            )
            assert search_arxiv_by_title("Deep Residual Learning for Image Recognition", authors=["Kaiming He"], http_bytes=lambda *_a, **_kw: sample_atom) == "1512.03385v1"
            assert search_arxiv_by_title("Deep Residual Learning for Image Recognition", authors=["Wrong Author"], http_bytes=lambda *_a, **_kw: sample_atom) == ""
            assert search_arxiv_by_title("Unrelated Fault Diagnosis Network", authors=["Kaiming He"], http_bytes=lambda *_a, **_kw: sample_atom) == ""

            assert pdf_first_page_matches_title("Deep Residual Learning for Image Recognition", "Proceedings of CVPR. Deep Residual Learning for Image Recognition. Kaiming He et al. Microsoft Research.")
            assert pdf_first_page_matches_title("Deep Residual Learning for Image Recognition", "scanned blank page")  # < 40 chars passes
            assert not pdf_first_page_matches_title("Deep Residual Learning for Image Recognition", "Bearing Fault Diagnosis via Wavelet Packet Decomposition and Dance Classification in Industrial Turbines.")

            tmp_pdf = tmp_path / "TempTitle.pdf"
            canon_pdf = tmp_path / "K1_TempTitle.pdf"
            tmp_pdf.write_bytes(b"%PDF-1.4" + b"0" * 1024)
            canon_pdf.write_bytes(b"%PDF-1.4" + b"0" * 1024)
            assert not cleanup_temp_pdf(canon_pdf, canon_pdf) and canon_pdf.is_file()
            assert cleanup_temp_pdf(tmp_pdf, canon_pdf) and not tmp_pdf.exists() and canon_pdf.is_file()

            # 33. Find Papers absolute cosine floor drops unrelated items instead of padding to 12.
            floor_items = {}
            floor_vecs = {}
            for i in range(14):
                k = f"FL_{i}"
                floor_items[k] = {"key": k, "title": f"Topic Paper {i}", "abstract": "Unrelated body text about astronomy and telescopes."}
                floor_vecs[k] = 0.76 if i == 0 else (0.65 if i == 1 else (0.31 + i * 0.008))
            floor_cache = {"tree": [], "items": floor_items}
            fl_rows, _ = k_retrieve(floor_cache, "\u6570\u636e\u76d1\u62a4", limit=12, vector_scores=floor_vecs)
            assert [r["key"] for r in fl_rows] == ["FL_0", "FL_1"], f"Expected only 2 relevant items, got {[r['key'] for r in fl_rows]}"
            low_vecs = {f"FL_{i}": 0.35 for i in range(14)}
            fl_empty, _ = k_retrieve(floor_cache, "\u6570\u636e\u76d1\u62a4", limit=12, vector_scores=low_vecs)
            assert fl_empty == [], f"Expected empty list below cosine floor, got {fl_empty}"

            # 34. find_missing_milestones() normalized-title deduplication keeping highest-cited canonical record.
            def _mock_dedup_oa(path, params=None):
                if path.startswith("/works/https://doi.org/"):
                    tail = path.split("doi.org/")[-1]
                    if "s1" in tail:
                        return {"id": "https://openalex.org/WS1", "referenced_works": ["https://openalex.org/WALEX1"]}
                    if "s2" in tail:
                        return {"id": "https://openalex.org/WS2", "referenced_works": ["https://openalex.org/WALEX1", "https://openalex.org/WALEX2"]}
                    return {"id": "https://openalex.org/WS3", "referenced_works": ["https://openalex.org/WALEX2"]}
                filt = (params or {}).get("filter", "")
                if "openalex:" in filt:
                    return {
                        "results": [
                            {"id": "https://openalex.org/WALEX1", "display_name": "ImageNet Classification with Deep Convolutional Neural Networks", "publication_year": 2012, "cited_by_count": 120000, "doi": "https://doi.org/10.1/alex2012"},
                            {"id": "https://openalex.org/WALEX2", "display_name": "ImageNet classification with deep convolutional neural networks.", "publication_year": 2017, "cited_by_count": 45000, "doi": "https://doi.org/10.1/alex2017"},
                        ]
                    }
                return {"results": []}

            dedup_miles = oa_mod.find_missing_milestones(
                [{"doi": "10.1/s1", "title": "S1"}, {"doi": "10.1/s2", "title": "S2"}, {"doi": "10.1/s3", "title": "S3"}],
                min_overlap=2,
                http_get=_mock_dedup_oa,
            )
            assert len(dedup_miles) == 1, f"Expected 1 deduplicated milestone, got {dedup_miles}"
            assert dedup_miles[0]["cited_by_count"] == 120000 and dedup_miles[0]["overlap_count"] == 3

            # 35. Roadmap v2.4.1: 5 scientific roles, short tracks, horizontal year-ruler SVG, Guided Reading Path + fallback.
            from core.roadmap_service import ensure_roadmap_compat
            rm_v241 = parse_and_validate_roadmap(
                json.dumps({
                    "title": "CV Milestones v2.4.1",
                    "summary": "From ResNet to ViT.",
                    "tracks": [{"id": "t1", "name": "Deep Backbone Architectures And Scaling"}],
                    "nodes": [
                        {"paper_index": 1, "key": "RM_1", "track_id": "t1", "role": "foundational", "short_label": "ResNet", "methodological_leap": "Skip connections"},
                        {"paper_index": 2, "key": "RM_2", "track_id": "t1", "role": "method", "short_label": "Transformer", "methodological_leap": "Self-attention"},
                        {"paper_index": 3, "key": "RM_3", "track_id": "t1", "role": "application", "short_label": "ViT Apps", "methodological_leap": "Patch tokens"},
                    ],
                    "links": [{"from_key": "RM_1", "to_key": "RM_2", "relation": "extends", "leap": "Attention"}],
                    "research_gaps": [],
                }),
                rm_papers,
            )
            assert len(rm_v241["tracks"][0]["name"]) <= 20
            assert rm_v241["reading_path"] and sum(len(t["items"]) for t in rm_v241["reading_path"]) == 3
            legacy_compat = ensure_roadmap_compat({"title": "Legacy", "tracks": [{"id": "t", "name": "Main"}], "nodes": [{"paper_index": 1, "key": "RM_1", "title": "Survey on Agents", "year": "2023"}], "links": []})
            assert legacy_compat["nodes"][0]["role"] == "survey" and legacy_compat["reading_path"]
            svg_v241 = roadmap_to_svg(rm_v241, rm_papers)
            ET.fromstring(svg_v241)
            for lbl in ("Foundational", "Method", "Benchmark", "Application", "Survey", "YEAR"):
                assert lbl in svg_v241, f"Missing {lbl} in roadmap SVG"
            assert "Metadata only" not in svg_v241 and "rmLane" in svg_v241 and 'data-from-key="RM_1"' in svg_v241 and 'data-to-key="RM_2"' in svg_v241
            md_v241 = roadmap_to_markdown(rm_v241, rm_papers, dedup_miles)
            assert "## Guided Reading Path" in md_v241

            # 36. Research Card prompt bold/$...$/USD guidance + offline KaTeX assets + Node KaTeX rendering checks.
            la_src = (ROOT / "literature_agent.py").read_text(encoding="utf-8")
            assert "selectively bold (**...**) 2-4 key phrases" in la_src
            assert "Reserve $...$ LaTeX delimiters strictly" in la_src
            assert "write currency as USD instead of $" in la_src

            katex_dir = ROOT / "web" / "static" / "vendor" / "katex"
            katex_css = (katex_dir / "katex.min.css").read_text(encoding="utf-8")
            katex_urls = re.findall(r"url\(([^)]+)\)", katex_css)
            assert katex_urls and all((katex_dir / u.strip("\"'")).is_file() for u in katex_urls), "Missing KaTeX font file"
            assert all(u.strip("\"'").endswith(".woff2") for u in katex_urls), "Unexpected non-woff2 font URL in katex.min.css"
            assert not re.search(r"https?://", katex_css), "External URL found in katex.min.css"

            katex_js_path = str(katex_dir / "katex.min.js")
            node_katex_script = (
                "const fs=require('fs'),vm=require('vm');"
                f"const katex=require({json.dumps(katex_js_path)});"
                "const ctx={console,setTimeout,clearTimeout,globalThis:null,katex,document:{getElementById:()=>null,querySelector:()=>null},fetch:()=>Promise.resolve({})};"
                "ctx.globalThis=ctx;"
                "vm.createContext(ctx);"
                f"vm.runInContext(fs.readFileSync({json.dumps(core_js_path)},'utf8'),ctx);"
                "const b=ctx.formatCardBody('Set $w_0=10$, $\\\\sqrt{2/N}$, $P < 0.01$, $10^{-36}$, $a^* + b^*$, cost $100 to $200, *Ttr*, Cortex_5, https://example.com/a*b');"
                "const ok=b.includes('katex')&&!b.includes('<em>+</em>')&&!b.includes('<em>b</em>')&&b.includes('$100 to $200')&&b.includes('<em>Ttr</em>')&&b.includes('Cortex_5')&&b.includes('href=\"https://example.com/a*b\"');"
                "if(!ok){console.error(b);process.exit(1);}"
            )
            nk_res = subprocess.run(["node", "-e", node_katex_script], capture_output=True, text=True)
            assert nk_res.returncode == 0, f"node KaTeX test failed: {nk_res.stderr}"

            # 37. v2.4.2 Roadmap rename + version deletion (including deleting last version removes parent).
            from core.roadmap_service import build_roadmap_prompt, rename_roadmap, delete_roadmap_version, save_roadmap_version, get_roadmap, delete_roadmap
            test_rid = "rm_v242_test"
            save_roadmap_version(test_rid, "", "Initial Title", ["K1", "K2", "K3"], {"result": {"title": "Initial Title"}, "sources": []})
            save_roadmap_version(test_rid, "", "Initial Title", ["K1", "K2", "K3"], {"result": {"title": "Initial Title"}, "sources": []})
            renamed = rename_roadmap(test_rid, "Custom Evolution Map")
            assert renamed and renamed["title"] == "Custom Evolution Map"
            assert renamed["versions"][-1]["result"]["title"] == "Custom Evolution Map"
            vdel1 = delete_roadmap_version(test_rid, 1)
            assert vdel1 == {"deleted_roadmap": False, "remaining_versions": 1}
            vdel2 = delete_roadmap_version(test_rid, 1)
            assert vdel2 == {"deleted_roadmap": True, "remaining_versions": 0}
            assert get_roadmap(test_rid) is None

            # 38. v2.4.2 Topology-aware Roadmap: cohesion hint, outliers, single track, 0-edge & chronological drop, edge pill SVG.
            from core.embeddings import compute_pairwise_cohesion
            from core.local_store import conn as db_conn
            with db_conn() as c:
                for pk, vec in (
                    ("COH_1", [1.0, 0.0, 0.0, 0.0]),
                    ("COH_2", [0.95, 0.05, 0.0, 0.0]),
                    ("COH_3", [0.90, 0.10, 0.0, 0.0]),
                    ("COH_OUT", [0.0, 0.0, 0.0, 1.0]),
                ):
                    c.execute(
                        "INSERT INTO papers(item_key,doi,title,abstract,record_text,analyzed_at,analysis_version,embedding_model,embedding_json) "
                        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET embedding_model=excluded.embedding_model, embedding_json=excluded.embedding_json",
                        (pk, "", pk, "", pk, "", "2.4.2-local", "ollama:bge-m3:latest", json.dumps(vec)),
                    )
            coh = compute_pairwise_cohesion(["COH_1", "COH_2", "COH_3", "COH_OUT"])
            assert coh["available"] and "COH_OUT" in coh["low_overlap_keys"], f"Unexpected cohesion: {coh}"

            rm4 = [
                {"index": 1, "key": "COH_1", "title": "Deep Residual Learning", "year": "2015", "doi": "", "pmid": "", "arxiv_id": "", "authors": [], "has_pdf": True, "evidence_level": "research_card", "quick_meta": "", "keywords": "", "problem": "Degradation", "approach": "Skip connections for very deep nets", "results": "3.57% error", "limitations": "Fixed depth", "abstract": ""},
                {"index": 2, "key": "COH_2", "title": "Dense Convolutional Networks", "year": "2017", "doi": "", "pmid": "", "arxiv_id": "", "authors": [], "has_pdf": True, "evidence_level": "research_card", "quick_meta": "", "keywords": "", "problem": "Gradient flow", "approach": "All-to-all layer feature concatenation", "results": "Better efficiency", "limitations": "Memory growth", "abstract": ""},
                {"index": 3, "key": "COH_3", "title": "Vision Transformer", "year": "2020", "doi": "", "pmid": "", "arxiv_id": "", "authors": [], "has_pdf": True, "evidence_level": "research_card", "quick_meta": "", "keywords": "", "problem": "Inductive bias", "approach": "Pure self-attention over image patches", "results": "High accuracy", "limitations": "Data hungry", "abstract": ""},
                {"index": 4, "key": "COH_OUT", "title": "Pump Fault Diagnosis", "year": "2024", "doi": "", "pmid": "", "arxiv_id": "", "authors": [], "has_pdf": True, "evidence_level": "research_card", "quick_meta": "", "keywords": "", "problem": "Vibration", "approach": "Wavelet fault classifier", "results": "98%", "limitations": "Single pump", "abstract": ""},
            ]
            rm_prompt = build_roadmap_prompt(rm4, scope_label="Backbones", cohesion_hint=coh)
            assert "EMBEDDING COHESION HINT" in rm_prompt and "COH_OUT" in rm_prompt
            assert "0-5" in rm_prompt and "1 SINGLE track" in rm_prompt

            parsed_topo = parse_and_validate_roadmap(
                json.dumps({
                    "title": "Backbone Evolution",
                    "summary": "Core CNN to ViT progression.",
                    "cohesion": "mixed",
                    "cohesion_note": "One unrelated industrial paper isolated.",
                    "outliers": [{"paper_index": 4, "key": "COH_OUT", "reason": "Unrelated industrial fault diagnosis"}],
                    "tracks": [{"id": "t_main", "name": "Backbones"}],
                    "nodes": [
                        {"paper_index": 1, "key": "COH_1", "track_id": "t_main", "role": "foundational", "short_label": "ResNet", "methodological_leap": "Identity skip connections enable ultra-deep training"},
                        {"paper_index": 2, "key": "COH_2", "track_id": "t_main", "role": "method", "short_label": "DenseNet", "methodological_leap": "Dense feature reuse cuts parameter count"},
                        {"paper_index": 3, "key": "COH_3", "track_id": "t_main", "role": "method", "short_label": "ViT", "methodological_leap": "Patch self-attention replaces convolutions"},
                    ],
                    "links": [
                        {"from_key": "COH_1", "to_key": "COH_2", "relation": "extends", "leap": "Feature reuse"},
                        {"from_key": "COH_2", "to_key": "COH_3", "relation": "chronological", "leap": "Should be dropped"},
                    ],
                    "research_gaps": [],
                }),
                rm4,
            )
            assert len(parsed_topo["tracks"]) == 1
            assert [o["key"] for o in parsed_topo["outliers"]] == ["COH_OUT"]
            assert [n["key"] for n in parsed_topo["nodes"]] == ["COH_1", "COH_2", "COH_3"]
            assert len(parsed_topo["links"]) == 1 and parsed_topo["links"][0]["relation"] == "extends"
            assert parsed_topo["research_gaps"] == []
            svg_topo = roadmap_to_svg(parsed_topo, rm4)
            ET.fromstring(svg_topo)
            assert "COH_OUT" not in svg_topo and "rmEdgePill" in svg_topo and "extends" in svg_topo
            md_topo = roadmap_to_markdown(parsed_topo, rm4)
            assert "## Outliers / Weakly Related" in md_topo and "Pump Fault Diagnosis" in md_topo and "Cohesion (mixed)" in md_topo

            # Fallback roadmap must emit zero auto-chained links.
            fb_rm = parse_and_validate_roadmap("not json", rm4)
            assert fb_rm["links"] == []

            # 39. v2.4.2 OpenAlex AlexNet 2012/2017 edition dedup + local-library normalized-title exclusion.
            assert oa_mod.normalize_milestone_title("ImageNet Classification with Deep Convolutional Neural Networks (Communications of the ACM)") == oa_mod.normalize_milestone_title("ImageNet classification with deep convolutional neural networks.")
            deduped_cached = oa_mod.deduplicate_milestones(
                [
                    {"external_id": "W1", "title": "ImageNet Classification with Deep Convolutional Neural Networks", "year": "2012", "cited_by_count": 120000, "doi": "10.1/a1", "overlap_count": 4},
                    {"external_id": "W2", "title": "ImageNet classification with deep convolutional neural networks (reprint)", "year": "2017", "cited_by_count": 45000, "doi": "10.1/a2", "overlap_count": 3},
                    {"external_id": "W3", "title": "Deep Residual Learning for Image Recognition", "year": "2016", "cited_by_count": 180000, "doi": "10.1/other-doi", "overlap_count": 5},
                ],
                library_dois=set(),
                library_titles={"Deep Residual Learning for Image Recognition."},
                seed_count=6,
            )
            assert len(deduped_cached) == 1
            assert deduped_cached[0]["cited_by_count"] == 120000 and deduped_cached[0]["seed_count"] == 6
            assert abs(deduped_cached[0]["co_citation_ratio"] - round(4 / 6, 3)) < 1e-6

            # 40. v2.4.2 Find Papers strict >= 80.0 cutoff and strict descending final relevance sort.
            from core.knowledge_service import find_papers as k_find_papers
            fp_cache = {
                "tree": [],
                "items": {
                    "FP_A": {"key": "FP_A", "title": "Data Curation Pipeline", "abstract": "data curation quality filtering"},
                    "FP_B": {"key": "FP_B", "title": "Alpha Curation Benchmark", "abstract": "data curation benchmark dataset"},
                    "FP_C": {"key": "FP_C", "title": "Low Signal Study", "abstract": "unrelated physics topic"},
                },
            }
            fp_vecs = {"FP_A": 0.88, "FP_B": 0.94, "FP_C": 0.62}
            fp_rows, fp_stats = k_find_papers(fp_cache, "data curation", limit=10, threshold=28, vector_scores=fp_vecs)
            assert fp_stats["min_relevance"] == 80.0
            assert all(r["relevance"] >= 80.0 for r in fp_rows), f"Below-80 item leaked: {fp_rows}"
            scores_list = [r["relevance"] for r in fp_rows]
            assert scores_list == sorted(scores_list, reverse=True), f"Unsorted scores: {scores_list}"

            # 41. v2.4.2 TaskQueueManager default 25-item recent cap + exception-safe track_job().
            tq242 = TaskQueueManager(name="test-q-242", auto_start=False)
            assert tq242.snapshot()["recent_limit"] == 25
            for i in range(28):
                tq242.track_job("comparison", f"Comp {i}", lambda _p, idx=i: f"done {idx}")
            snap242 = tq242.snapshot()
            assert len(snap242["recent"]) == 25 and snap242["running_jobs"] == []
            try:
                tq242.track_job("roadmap", "Broken Roadmap", lambda _p: (_ for _ in ()).throw(RuntimeError("boom")))
                raise AssertionError("Expected RuntimeError")
            except RuntimeError as exc:
                assert "boom" in str(exc)
            snap_after_err = tq242.snapshot()
            assert snap_after_err["running_jobs"] == [] and snap_after_err["recent"][0]["status"] == "failed"
            dict_ret = tq242.track_job(
                "roadmap",
                "Dict Result",
                lambda _p: {"ok": True, "svg": "<svg>huge</svg>", "version": 2},
                result_summary=lambda p: f"Roadmap v{p['version']}",
            )
            assert dict_ret["ok"] is True and dict_ret["svg"] == "<svg>huge</svg>"
            assert tq242.snapshot()["recent"][0]["result"] == "Roadmap v2"

            # 42. v2.4.2 KaTeX paired-number fix ($60$, $650,000$, $0.9$, $4096$-D) + currency range preservation + README/.gitignore hygiene.
            node_paired_script = (
                "const fs=require('fs'),vm=require('vm');"
                f"const katex=require({json.dumps(katex_js_path)});"
                "const ctx={console,setTimeout,clearTimeout,globalThis:null,katex,document:{getElementById:()=>null,querySelector:()=>null},fetch:()=>Promise.resolve({})};"
                "ctx.globalThis=ctx;"
                "vm.createContext(ctx);"
                f"vm.runInContext(fs.readFileSync({json.dumps(core_js_path)},'utf8'),ctx);"
                "const out=ctx.formatCardBody('Params $60$M, $650,000$ neurons, top-5 $0.9$, dim $4096$-D, cost $100 to $200, range $50-$80, single $100 USD.');"
                "const ok=out.includes('katex')&&!out.includes('$60$')&&!out.includes('$650,000$')&&!out.includes('$0.9$')&&!out.includes('$4096$')&&out.includes('$100 to $200')&&out.includes('$50-$80')&&out.includes('$100 USD');"
                "if(!ok){console.error(out);process.exit(1);}"
            )
            np_res = subprocess.run(["node", "-e", node_paired_script], capture_output=True, text=True)
            assert np_res.returncode == 0, f"node paired-number KaTeX test failed: {np_res.stderr}"
            assert "60 million" in la_src and "4096-D" in la_src
            assert (ROOT / "README.md").is_file()
            gi_txt = (ROOT / ".gitignore").read_text(encoding="utf-8")
            for pat in ("*.db-wal", "*.db-shm", ".pytest_cache/", "*.bib", "*.ris", "backups/", "*.bak"):
                assert pat in gi_txt, f"Missing .gitignore rule: {pat}"
            as_txt = (ROOT / "agent_server.py").read_text(encoding="utf-8")
            assert "_comparison_card_excerpt" in as_txt
            assert "@app.patch('/library/comparison/<cid>')" in as_txt
            assert "@app.patch('/library/roadmap/<rid>')" in as_txt
            for route_sig in ("/library/comparison/<cid>", "/library/comparison/<cid>/version/<int:version>", "/library/roadmap/<rid>/version/<int:version>"):
                assert route_sig in as_txt, f"Missing route in agent_server.py: {route_sig}"

            # 43. v2.4.3 Cross-lingual CJK and mixed CJK+English Find Papers calibration.
            from core.knowledge_service import find_papers as ks_find_papers
            cl_cache = {
                "tree": [],
                "items": {
                    "CL_TOP": {"key": "CL_TOP", "title": "Automated Data Curation Pipelines", "year": "2024", "abstract": "Methods for filtering large training corpora.", "has_pdf": True, "collection_keys": []},
                    "CL_MID": {"key": "CL_MID", "title": "Quality Filtering for Pretraining Datasets", "year": "2023", "abstract": "Data curation and deduplication improve model accuracy.", "has_pdf": True, "collection_keys": []},
                    "CL_REL_DROP": {"key": "CL_REL_DROP", "title": "Weakly Related Corpus Note", "year": "2022", "abstract": "Minor dataset processing report.", "has_pdf": False, "collection_keys": []},
                    "CL_LOW": {"key": "CL_LOW", "title": "Unrelated Pump Fault Diagnosis", "year": "2021", "abstract": "Vibration signals in centrifugal pumps.", "has_pdf": True, "collection_keys": []},
                    "CL_MIX": {"key": "CL_MIX", "title": "SpatialDE: Identifying Spatially Variable Genes", "year": "2018", "abstract": "Gaussian process regression detects spatial expression patterns.", "has_pdf": True, "collection_keys": []},
                },
            }
            cjk_q = "\u6570\u636e\u76d1\u62a4"
            cl_vecs = {"CL_TOP": 0.71, "CL_MID": 0.62, "CL_REL_DROP": 0.49, "CL_LOW": 0.38, "CL_MIX": 0.30}
            cl_rows, cl_stats = ks_find_papers(cl_cache, cjk_q, limit=10, vector_scores=cl_vecs)
            assert cl_stats.get("cross_lingual_mode") is True, cl_stats
            assert [r["key"] for r in cl_rows] == ["CL_TOP", "CL_MID"], (cl_rows, cl_stats)
            assert all(r["relevance"] >= 80.0 for r in cl_rows)
            assert cl_rows[0]["relevance"] >= cl_rows[1]["relevance"]

            mixed_q = "\u7a7a\u95f4\u8f6c\u5f55\u7ec4 SpatialDE"
            mixed_vecs = {"CL_MIX": 0.66, "CL_TOP": 0.32, "CL_MID": 0.31, "CL_REL_DROP": 0.25, "CL_LOW": 0.20}
            mx_rows, mx_stats = ks_find_papers(cl_cache, mixed_q, limit=10, vector_scores=mixed_vecs)
            assert mx_stats.get("cross_lingual_mode") is True, mx_stats
            assert [r["key"] for r in mx_rows] == ["CL_MIX"], (mx_rows, mx_stats)
            pure_cjk_rows, _ = ks_find_papers(cl_cache, "\u7a7a\u95f4\u8f6c\u5f55\u7ec4", limit=10, vector_scores=mixed_vecs)
            assert mx_rows[0]["relevance"] >= pure_cjk_rows[0]["relevance"] >= 80.0

            en_rows, en_stats = ks_find_papers(cl_cache, "Automated Data Curation Pipelines", limit=10, vector_scores={"CL_TOP": 0.85, "CL_LOW": 0.20})
            assert en_stats.get("cross_lingual_mode") is False, en_stats
            assert en_rows and en_rows[0]["key"] == "CL_TOP"

            # 44. v2.4.3 DELETE /knowledge/sessions route, startup self-check, and UI wiring.
            assert "@app.delete('/knowledge/sessions')" in as_txt
            assert "def knowledge_sessions_clear_all():" in as_txt
            assert "'/knowledge/sessions'" in as_txt and "DELETE /knowledge/sessions" in as_txt
            dash_txt = (ROOT / "web" / "templates" / "dashboard.html").read_text(encoding="utf-8")
            ks_js_txt = (ROOT / "web" / "static" / "js" / "knowledge.js").read_text(encoding="utf-8")
            assert 'id="knowledgeHistoryTitle"' in dash_txt
            assert 'id="knowledgeClearAllBtn"' in dash_txt and 'onclick="clearAllKnowledgeSessions()"' in dash_txt
            assert 'id="knowledgeHistoryList"' in dash_txt
            assert "async function clearAllKnowledgeSessions()" in ks_js_txt
            assert "clearBtn.disabled=rows.length===0" in ks_js_txt

            # 45. v2.4.3 Unpublished manuscript / local document lifecycle, BibTeX/RIS, mirror, and version alignment.
            from core.local_library import normalize_doc_type, extract_pdf_metadata
            from core.bib_io import export_bibtex as bib_export_bibtex, export_ris as bib_export_ris
            assert normalize_doc_type("manuscript") == "manuscript"
            assert normalize_doc_type("local_doc") == "local_doc"
            assert normalize_doc_type("invalid") == "published"
            # Verify idempotent ALTER TABLE migration on an older DB lacking doc_type.
            legacy_db = tmp_path / "legacy_nodoc.db"
            raw_con = sqlite3.connect(str(legacy_db))
            try:
                raw_con.execute(
                    """CREATE TABLE items(
                        item_key TEXT PRIMARY KEY, paper_id TEXT UNIQUE NOT NULL, title TEXT NOT NULL DEFAULT 'Untitled',
                        authors_json TEXT NOT NULL DEFAULT '[]', year TEXT NOT NULL DEFAULT '', published TEXT NOT NULL DEFAULT '',
                        journal TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '', pmid TEXT NOT NULL DEFAULT '',
                        pmcid TEXT NOT NULL DEFAULT '', arxiv_id TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
                        abstract TEXT NOT NULL DEFAULT '', item_type TEXT NOT NULL DEFAULT 'journalArticle',
                        date_added TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '',
                        source_origin TEXT NOT NULL DEFAULT 'manual', user_notes TEXT NOT NULL DEFAULT ''
                    )"""
                )
                raw_con.execute("INSERT INTO items(item_key, paper_id, title) VALUES('OLD1', 'pid_old1', 'Legacy Paper')")
                raw_con.commit()
            finally:
                raw_con.close()
            legacy_lib = LocalLibrary(base_dir=tmp_path / "legacy_base", db_path=legacy_db)
            legacy_item = legacy_lib.get_item("OLD1")
            assert legacy_item is not None and legacy_item.get("doc_type") == "published"
            del legacy_lib
            # Graceful fallback when online lookup finds no match.
            fake_pdf = tmp_path / "working_draft.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4\n% minimal\n" + b"0" * 600)
            extracted_nomatch = extract_pdf_metadata(
                fake_pdf,
                fallback_filename="working_draft.pdf",
                online_lookup=True,
                fetcher=lambda **_k: None,
                enricher=lambda _t, _d: None,
                injected_text="Internal Technical Report on Cortex_5 Pipeline",
                injected_info={"title": "Internal Technical Report on Cortex_5 Pipeline", "page_count": 2},
            )
            assert extracted_nomatch["online_match_found"] is False
            assert extracted_nomatch["title"] == "Internal Technical Report on Cortex_5 Pipeline"
            # Insert manuscript and local_doc items with empty DOI/journal/year.
            ms_item, ms_dup = lib.add_item(
                {"title": "My Unpublished Draft", "authors": ["Alice Researcher"], "doc_type": "manuscript"},
                source_origin="manuscript_upload",
                deduplicate=False,
            )
            assert not ms_dup and ms_item["doc_type"] == "manuscript"
            ld_item, _ = lib.add_item(
                {"title": "Lab Protocol Memo", "doc_type": "local_doc"},
                source_origin="manuscript_upload",
                deduplicate=False,
            )
            assert ld_item["doc_type"] == "local_doc"
            lib.save_research_card(
                ms_item["key"],
                "[Problem]\nDraft problem",
                card_dict={"problem": "Draft problem", "keywords": "draft, notes"},
                evidence_level="full_text",
                model="ollama:test",
            )
            ms_bib = bib_export_bibtex(ms_item)
            assert "@unpublished{" in ms_bib and "note = {Unpublished manuscript}" in ms_bib
            ld_bib = bib_export_bibtex(ld_item)
            assert "@misc{" in ld_bib and "note = {Local document}" in ld_bib
            assert "TY  - UNPB" in bib_export_ris(ms_item)
            assert "TY  - GEN" in bib_export_ris(ld_item)
            ms_cache = lib.build_cache_payload()
            assert ms_cache["items"][ms_item["key"]]["doc_type"] == "manuscript"
            mini_ms = [p for n in ms_cache["tree"] for p in n["items"] if p["key"] == ms_item["key"]]
            assert mini_ms and mini_ms[0]["doc_type"] == "manuscript"
            # Sync mirror and check metadata.json has doc_type.
            mirror_dir_243 = tmp_path / "mirror_243"
            mirror_243 = LocalMirror(tmp_path, lib)
            mirror_243.sync(settings={"mirror": {"enabled": True, "directory": str(mirror_dir_243)}}, force=True)
            found_ms_meta = False
            for mp in mirror_dir_243.rglob("metadata.json"):
                obj = json.loads(mp.read_text(encoding="utf-8"))
                if obj.get("item_key") == ms_item["key"]:
                    assert obj.get("doc_type") == "manuscript"
                    found_ms_meta = True
            assert found_ms_meta
            # Switch doc_type via update_item.
            lib.update_item(ms_item["key"], {"doc_type": "published", "doi": "10.1000/test-ms"})
            assert lib.get_item(ms_item["key"])["doc_type"] == "published"
            assert lib.delete_item(ms_item["key"]) and lib.delete_item(ld_item["key"])
            del mirror_243
            # Server skip & version checks.
            assert "skipped_reason='manuscript'" in as_txt
            assert "skipped_local=skipped_local" in as_txt
            assert "source_origin = 'manuscript_upload'" in as_txt
            assert re.search(r'SERVER_VERSION = "\d+\.\d+\.\d+"', as_txt)
            assert re.search(r'SERVICE_VERSION = "\d+\.\d+\.\d+"', as_txt)
            assert re.search(r'APP_VERSION = "\d+\.\d+\.\d+"', as_txt)
            assert re.search(r'\d+\.\d+\.\d+-local', (ROOT / "core" / "embeddings.py").read_text(encoding="utf-8"))
            assert re.search(r'Literature-Agent/\d+\.\d+\.\d+', (ROOT / "core" / "pdf_resolver.py").read_text(encoding="utf-8"))
            assert re.search(r'Literature-Agent/\d+\.\d+\.\d+', (ROOT / "sources" / "semantic_scholar.py").read_text(encoding="utf-8"))
            assert re.search(r'v\d+\.\d+\.\d+', dash_txt) and re.search(r'\?v=\d+\.\d+\.\d+', dash_txt) and "?v=2.4.2" not in dash_txt
            assert re.search(r'v\d+\.\d+\.\d+', (ROOT / "web" / "templates" / "settings.html").read_text(encoding="utf-8"))
            assert 'id="addPdfManuscript"' in dash_txt and 'id="editDocType"' in dash_txt

            # 46. v2.4.3 Inline code rendering with KaTeX, Cortex_5, XSS escaping, bold/link nesting, and URL protection.
            node_code_script = (
                "const fs=require('fs'),vm=require('vm');"
                f"const katex=require({json.dumps(katex_js_path)});"
                "const ctx={console,setTimeout,clearTimeout,globalThis:null,katex,document:{getElementById:()=>null,querySelector:()=>null},fetch:()=>Promise.resolve({})};"
                "ctx.globalThis=ctx;"
                "vm.createContext(ctx);"
                f"vm.runInContext(fs.readFileSync({json.dumps(core_js_path)},'utf8'),ctx);"
                "const out=ctx.formatCardBody('Split `val` and `val1+train1k` on `pool5`/`fc6`, guard `$HOME` and `a*b*c` and `foo<bar>` and `https://example.com`, bold **`ok`**, link [`repo`](https://github.com/a/b), id Cortex_5, math $x^2$, bare https://openai.com.');"
                "const checks=["
                "out.includes('<code class=\"inlineCode\">val</code>'),"
                "out.includes('<code class=\"inlineCode\">val1+train1k</code>'),"
                "out.includes('<code class=\"inlineCode\">pool5</code>'),"
                "out.includes('<code class=\"inlineCode\">fc6</code>'),"
                "out.includes('<code class=\"inlineCode\">$HOME</code>'),"
                "out.includes('<code class=\"inlineCode\">a*b*c</code>'),"
                "out.includes('<code class=\"inlineCode\">foo&lt;bar&gt;</code>'),"
                "out.includes('<code class=\"inlineCode\">https://example.com</code>'),"
                "out.includes('<strong><code class=\"inlineCode\">ok</code></strong>'),"
                "out.includes('<a href=\"https://github.com/a/b\" target=\"_blank\" rel=\"noopener noreferrer\"><code class=\"inlineCode\">repo</code></a>'),"
                "out.includes('Cortex_5'),"
                "out.includes('katex'),"
                "out.includes('<a href=\"https://openai.com\"'),"
                "!out.includes('`val`')"
                "];"
                "if(checks.some(c=>!c)){console.error(checks,out);process.exit(1);}"
            )
            nc_res = subprocess.run(["node", "-e", node_code_script], capture_output=True, text=True)
            assert nc_res.returncode == 0, f"node inline code test failed: {nc_res.stderr}"

            # 47. v2.5.0 (PR 5A) Project Workbench schema, multi-project roles, brief CRUD, versioning, and cascades.
            from core.project_service import (
                is_project_collection,
                list_projects,
                collect_project_roster,
                get_project_brief,
                save_project_brief,
                set_project_paper_role,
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
            from core.bib_io import assign_bibtex_keys

            with conn(db_path) as fk_con:
                assert fk_con.execute("PRAGMA foreign_keys").fetchone()[0] == 1

            proj_root_key = lib.get_role_map()["projects"]
            ok_root, _ = is_project_collection(lib, proj_root_key)
            assert ok_root is False, "Bare 04_Projects root must not be a project workbench folder"
            proj_a = lib.create_collection("Proj_Alpha", parent_key=proj_root_key)
            proj_b = lib.create_collection("Proj_Beta", parent_key=proj_root_key)
            pa_key = proj_a["key"]
            pb_key = proj_b["key"]
            ok_a, _ = is_project_collection(lib, pa_key)
            assert ok_a is True

            shared_ref1, _ = lib.add_item(
                {"title": "Deep Learning Survey", "authors": ["Jane Smith"], "year": "2024", "doi": "10.1000/p5a-1", "abstract": "Broad survey of neural methods."},
                collection_keys=[pa_key, pb_key],
                deduplicate=False,
            )
            shared_ref2, _ = lib.add_item(
                {"title": "Deep Networks Revisited", "authors": ["Jane Smith"], "year": "2024", "doi": "10.1000/p5a-2", "abstract": "Follow-up analysis with ablations."},
                collection_keys=[pa_key],
                deduplicate=False,
            )
            ms_proj, _ = lib.add_item(
                {"title": "Our Unpublished Spatial Draft", "authors": ["Alex Author"], "doc_type": "manuscript", "abstract": "Draft proposing a fast spatial graph model."},
                collection_keys=[pa_key],
                source_origin="manuscript_upload",
                deduplicate=False,
            )
            temp_ref, _ = lib.add_item(
                {"title": "Temporary Baseline Paper", "authors": ["Bob Lee"], "year": "2023"},
                collection_keys=[pa_key],
                deduplicate=False,
            )
            # Same paper holds different roles in Project A vs Project B.
            set_project_paper_role(pa_key, shared_ref1["key"], "baseline", note="Main comparator", db_path=db_path)
            set_project_paper_role(pb_key, shared_ref1["key"], "core_citation", db_path=db_path)
            set_project_paper_role(pa_key, temp_ref["key"], "baseline", db_path=db_path)

            brief_a = save_project_brief(
                pa_key,
                {
                    "research_question": "How can spatial graph models scale cleanly?",
                    "core_hypothesis": "Sparse message passing reduces memory while preserving accuracy.",
                    "target_venue": "NeurIPS 2027",
                    "deadline": "2027-05-15",
                    "notes": "Focus on ablation clarity.",
                },
                db_path=db_path,
            )
            assert brief_a["target_venue"] == "NeurIPS 2027"
            assert get_project_brief(pa_key, db_path=db_path)["core_hypothesis"].startswith("Sparse")

            proj_list = list_projects(lib, db_path=db_path)
            pa_summary = next(p for p in proj_list if p["key"] == pa_key)
            assert pa_summary["paper_count"] == 4 and pa_summary["manuscript_count"] == 1 and pa_summary["has_brief"] is True

            _pa_entry, roster_a = collect_project_roster(lib, pa_key, db_path=db_path)
            _pb_entry, roster_b = collect_project_roster(lib, pb_key, db_path=db_path)
            by_k_a = {r["key"]: r for r in roster_a}
            by_k_b = {r["key"]: r for r in roster_b}
            assert by_k_a[shared_ref1["key"]]["role"] == "baseline"
            assert by_k_b[shared_ref1["key"]]["role"] == "core_citation"
            assert by_k_a[ms_proj["key"]]["role"] == "my_manuscript" and by_k_a[ms_proj["key"]]["role_explicit"] is False
            assert by_k_a[shared_ref2["key"]]["role"] == "background"

            # Versioned artifact CRUD + strict scope delete fallback.
            sv1 = save_project_artifact(pa_key, "related_work", {"title": "RW v1"}, "# RW v1", title="RW v1", db_path=db_path)
            sv2 = save_project_artifact(pa_key, "related_work", {"title": "RW v2"}, "# RW v2", title="RW v2", db_path=db_path)
            assert sv1["artifact"]["version"] == 1 and sv2["artifact"]["version"] == 2
            save_project_artifact(pb_key, "related_work", {"title": "Beta v1"}, "# Beta v1", title="Beta v1", db_path=db_path)
            del_v2 = delete_project_artifact_version(pa_key, "related_work", 2, db_path=db_path)
            assert del_v2["deleted"] is True and del_v2["latest_version"] == 1 and del_v2["remaining_count"] == 1
            assert get_project_artifact(pa_key, "related_work", db_path=db_path)["artifact"]["title"] == "RW v1"
            assert get_project_artifact(pb_key, "related_work", db_path=db_path)["version_count"] == 1
            del_v1 = delete_project_artifact_version(pa_key, "related_work", 1, db_path=db_path)
            assert del_v1["remaining_count"] == 0 and del_v1["latest_version"] is None

            # Defensive cleanup on delete_item().
            assert lib.delete_item(temp_ref["key"])
            with conn(db_path) as c_chk:
                assert c_chk.execute("SELECT COUNT(*) FROM project_paper_roles WHERE item_key=?", (temp_ref["key"],)).fetchone()[0] == 0

            # 48. v2.5.0 (PR 5A) BibTeX key parity + Related Work hallucinated-citation stripping + .md/.tex export.
            raw_for_bib = [
                {"key": shared_ref1["key"], "title": shared_ref1["title"], "authors": shared_ref1["authors"], "year": "2024"},
                {"key": shared_ref2["key"], "title": shared_ref2["title"], "authors": shared_ref2["authors"], "year": "2024"},
            ]
            raw_for_bib.sort(key=lambda r: (str(r.get("year") or ""), str(r.get("title") or "").lower()))
            kmap = assign_bibtex_keys(raw_for_bib)
            bib_txt = bib_export_bibtex(raw_for_bib)
            assert kmap[shared_ref1["key"]] == "Smith2024deep" and kmap[shared_ref2["key"]] == "Smith2024deep2", kmap
            assert "@article{Smith2024deep," in bib_txt and "@article{Smith2024deep2," in bib_txt

            _pa_entry, roster_a = collect_project_roster(lib, pa_key, db_path=db_path)
            ref1_key = next(r["bibtex_key"] for r in roster_a if r["key"] == shared_ref1["key"])
            ref2_key = next(r["bibtex_key"] for r in roster_a if r["key"] == shared_ref2["key"])
            rw_prompt = build_related_work_prompt("Proj_Alpha", brief_a, roster_a, focus="efficiency")
            assert ref1_key in rw_prompt and "efficiency" in rw_prompt
            mock_rw = json.dumps({
                "title": "Related Work",
                "overview": f"Prior work improves scaling by 20% on set_A & set_B #1 \\cite{{{ref1_key}, hallucinated2099}}.",
                "themes": [{
                    "heading": "Graph Scaling",
                    "summary": "Methods reduce memory.",
                    "narrative": f"Both \\cite{{{ref1_key}}} and \\cite{{{ref2_key}, fakekey99}} study efficiency.",
                    "cited_keys": [ref1_key, "fakekey99"],
                    "contrast_with_project": "Our draft adopts sparse passing.",
                }],
                "positioning_paragraph": f"Unlike \\cite{{{ref1_key}}}, we target sparse graphs.",
            })
            rw_parsed = parse_and_validate_related_work(mock_rw, roster_a)
            assert set(rw_parsed["used_keys"]) == {ref1_key, ref2_key}
            assert "hallucinated2099" in rw_parsed["stripped_citations"] and "fakekey99" in rw_parsed["stripped_citations"]
            assert "hallucinated2099" not in json.dumps(rw_parsed["themes"])
            rw_md = related_work_to_markdown(rw_parsed, roster_a)
            rw_tex = related_work_to_latex(rw_parsed, roster_a)
            assert f"[{ref1_key}]" in rw_md and "hallucinated2099" not in rw_md
            assert f"\\cite{{{ref1_key}}}" in rw_tex and "20\\%" in rw_tex and "set\\_A" in rw_tex and "\\&" in rw_tex and "\\#1" in rw_tex
            assert "hallucinated2099" not in rw_tex

            # 49. v2.5.0 (PR 5A) Citation Check, Mock Peer Review (strict + compare_prior), and context budgeting.
            ms_rec = next(r for r in roster_a if r["key"] == ms_proj["key"])
            refs_only = [r for r in roster_a if r["key"] != ms_proj["key"]]
            b_local = compute_prompt_budget("local", 8192)
            b_online = compute_prompt_budget("online")
            assert b_local["total_chars"] < b_online["total_chars"] and b_local["manuscript_chars"] > 2000
            long_ms = ("Intro section. " * 200) + ("MIDDLE_MARKER " * 80) + ("Conclusion section. " * 120)
            ext_ms = extract_manuscript_text(lib, ms_proj["key"], max_chars=1200, injected_text=long_ms)
            assert ext_ms["truncated"] is True and "middle section omitted" in ext_ms["text"]
            assert ext_ms["text"].startswith("Intro") and "Conclusion" in ext_ms["text"]

            cc_prompt = build_citation_check_prompt("Proj_Alpha", brief_a, ms_rec, ext_ms["text"], refs_only, budget=b_local)
            assert ref1_key in cc_prompt
            mock_cc = json.dumps({
                "summary": "Found minor gaps.",
                "unsupported_claims": [{"claim_excerpt": "GNNs always OOM.", "issue": "Uncited claim", "suggested_keys": [ref1_key, "bogus99"], "recommendation": "Cite survey."}],
                "missing_project_citations": [
                    {"bibtex_key": ref2_key, "role": "Background", "reason": "Relevant ablations.", "where_to_cite": "Section 2"},
                    {"bibtex_key": "external2025ghost", "role": "Other", "reason": "Should be dropped", "where_to_cite": "Intro"},
                ],
                "potential_discrepancies": [
                    {"manuscript_claim": "Claims 99% speedup.", "project_key": ref1_key, "source_evidence": "Survey notes 2x-4x.", "severity": "high", "explanation": "Verify baseline."},
                    {"manuscript_claim": "Ghost conflict", "project_key": "ghost99", "source_evidence": "n/a", "severity": "low", "explanation": "Drop"},
                ],
            })
            cc_parsed = parse_and_validate_citation_check(mock_cc, roster_a, ms_proj["key"])
            assert cc_parsed["unsupported_claims"][0]["suggested_keys"] == [ref1_key]
            assert [m["bibtex_key"] for m in cc_parsed["missing_project_citations"]] == [ref2_key]
            assert len(cc_parsed["potential_discrepancies"]) == 1 and cc_parsed["potential_discrepancies"][0]["severity"] == "high"
            cc_md = citation_check_to_markdown(cc_parsed, roster_a, ms_rec)
            assert "external2025ghost" not in cc_md and f"`[{ref2_key}]`" in cc_md

            prior_pr = {
                "major_weaknesses": {"experiments_baselines": ["Missing ablation against baseline."]},
                "revision_checklist": [{"priority": "high", "item": "Add scaling ablation"}],
            }
            pr_prompt = build_peer_review_prompt("Proj_Alpha", brief_a, ms_rec, ext_ms["text"], refs_only, mode="strict", prior_review=prior_pr, budget=b_local)
            assert "Strict Top-Venue" in pr_prompt and "PRIOR REVIEW CONCERNS" in pr_prompt
            mock_pr = json.dumps({
                "summary": "Promising draft.",
                "strengths": ["Clear hypothesis"],
                "major_weaknesses": {
                    "novelty_positioning": ["Clarify delta vs \\cite{" + ref1_key + ", fake_pr}."],
                    "methodology_rigor": [],
                    "experiments_baselines": ["Add runtime table."],
                    "limitations_reproducibility": ["Specify seeds."],
                },
                "minor_issues": ["Typo in Section 3."],
                "revision_checklist": [{"priority": "high", "item": "Run runtime benchmark", "target_section": "Sec 4"}],
                "readiness_verdict": {"rating": "Borderline / Revise", "rationale": "Strong idea pending ablations."},
                "prior_review_comparison": {"summary": "Partial progress.", "addressed": ["Added scaling ablation"], "still_open": ["Runtime table"]},
            })
            pr_parsed = parse_and_validate_peer_review(mock_pr, roster_a, mode="strict", has_prior=True)
            assert pr_parsed["mode"] == "strict" and pr_parsed["prior_review_comparison"]["addressed"] == ["Added scaling ablation"]
            assert "fake_pr" in pr_parsed["stripped_citations"]
            pr_md = peer_review_to_markdown(pr_parsed, roster_a, ms_rec)
            assert "Comparison Against Prior Review" in pr_md and "fake_pr" not in pr_md

            # Cascade/defensive cleanup on delete_collection().
            save_project_artifact(pa_key, "peer_review", pr_parsed, pr_md, title="PR v1", manuscript_key=ms_proj["key"], db_path=db_path)
            lib.delete_collection(pa_key)
            with conn(db_path) as c_chk:
                assert c_chk.execute("SELECT COUNT(*) FROM project_briefs WHERE collection_key=?", (pa_key,)).fetchone()[0] == 0
                assert c_chk.execute("SELECT COUNT(*) FROM project_paper_roles WHERE collection_key=?", (pa_key,)).fetchone()[0] == 0
                assert c_chk.execute("SELECT COUNT(*) FROM project_artifacts WHERE collection_key=?", (pa_key,)).fetchone()[0] == 0
                # Project B rows remain untouched.
                assert c_chk.execute("SELECT COUNT(*) FROM project_paper_roles WHERE collection_key=?", (pb_key,)).fetchone()[0] == 1
            lib.delete_collection(pb_key)
            assert lib.delete_item(shared_ref1["key"]) and lib.delete_item(shared_ref2["key"]) and lib.delete_item(ms_proj["key"])

            # 50. v2.5.0 (PR 5A) project_workbench routing, TaskQueueManager track_job, routes, UI, and versions.
            from core.llm_provider import TASK_ROUTING_SPEC, TASK_ROUTING_DEFAULTS
            assert len(TASK_ROUTING_SPEC) == 8 and TASK_ROUTING_DEFAULTS.get("project_workbench") == "online"
            rt_router.save_models(
                online_data={"model": "gemini-4-hydrogen"},
                local_data={"enabled": True, "model": "qwen3:8b"},
                task_routing={"project_workbench": "local"},
            )
            assert rt_router.get_task_routing()["project_workbench"] == "local"
            rt_res = tq242.track_job(
                "project",
                "Related Work · TestProj",
                lambda _p: {"ok": True, "artifact": {"version": 1}},
                result_summary=lambda p: f"Related Work v{p['artifact']['version']}",
            )
            assert rt_res["ok"] is True and tq242.snapshot()["recent"][0]["kind"] == "project"
            assert tq242.snapshot()["recent"][0]["result"] == "Related Work v1"

            as_txt_250 = (ROOT / "agent_server.py").read_text(encoding="utf-8")
            dash_txt_250 = (ROOT / "web" / "templates" / "dashboard.html").read_text(encoding="utf-8")
            set_txt_250 = (ROOT / "web" / "templates" / "settings.html").read_text(encoding="utf-8")
            proj_js_txt = (ROOT / "web" / "static" / "js" / "projects.js").read_text(encoding="utf-8")
            for p_route in (
                "'/projects'",
                "'/projects/<collection_key>'",
                "'/projects/<collection_key>/brief'",
                "'/projects/<collection_key>/role'",
                "'/projects/<collection_key>/related-work'",
                "'/projects/<collection_key>/citation-check'",
                "'/projects/<collection_key>/peer-review'",
                "'/projects/<collection_key>/artifacts/<artifact_type>'",
                "'/projects/<collection_key>/artifacts/<artifact_type>/<int:version>'",
            ):
                assert p_route in as_txt_250, f"Missing project route: {p_route}"
            assert 'id="projectWorkbenchPanel"' in dash_txt_250 and "projects.js?v=2.5.0" in dash_txt_250
            assert "project_workbench" in set_txt_250 and "v2.5.0" in set_txt_250
            assert "function openProjectWorkbench(" in proj_js_txt and "function deleteCurrentProjectArtifactVersion(" in proj_js_txt
            assert 'SERVER_VERSION = "2.5.0"' in as_txt_250 and 'SERVICE_VERSION = "2.5.0"' in as_txt_250 and 'APP_VERSION = "2.5.0"' in as_txt_250
            assert "2.5.0-local" in (ROOT / "core" / "embeddings.py").read_text(encoding="utf-8")
            assert "Literature-Agent/2.5.0" in (ROOT / "core" / "pdf_resolver.py").read_text(encoding="utf-8")
            assert "Literature-Agent/2.5.0" in (ROOT / "core" / "local_library.py").read_text(encoding="utf-8")
            assert "Literature-Agent/2.5.0" in (ROOT / "sources" / "semantic_scholar.py").read_text(encoding="utf-8")
            assert "v2.5.0" in dash_txt_250 and "?v=2.5.0" in dash_txt_250 and "?v=2.4.3" not in dash_txt_250

            # 15. Delete item cleanly.
            assert lib.delete_item(orphan["key"])
            assert lib.get_item(orphan["key"]) is None

            # Encourage Windows handle release before TemporaryDirectory cleanup.
            del mirror, lib, router, rt_router, rt_router2, rt_router3, llm_local, reloaded, emb_client
            gc.collect()
    finally:
        if prev_db_env is None:
            os.environ.pop("LITERATURE_AGENT_DB_PATH", None)
        else:
            os.environ["LITERATURE_AGENT_DB_PATH"] = prev_db_env

    print("Local library smoke test: ALL CHECKS PASSED")


if __name__ == "__main__":
    run()
