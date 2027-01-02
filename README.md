# Literature Agent (v2.4.2)

A **local-first research literature manager and AI synthesis workspace** powered by SQLite, local PDF storage, optional Ollama models, and zero external CDN dependencies. It replaces external reference-manager web APIs with an independent library vault, structured Research Cards, hybrid semantic search, multi-source paper discovery, paper comparison, and interactive tech-evolution roadmaps.

## Key Features

- **Independent Local Library (SQLite + Canonical PDF Vault)**
  - Stores items, hierarchical collections, tags, attachments, Research Cards, comparisons, and roadmaps in `data/literature.db` (WAL mode).
  - Canonical PDFs are stored under `data/pdfs/`, with an optional mirrored category tree on disk (`mirrored_library/`) using hard links when on the same volume.
  - Safe optional online SQLite backups (`Backup Now`) excluding staged uploads.
- **Ingestion, Import & Export**
  - Add papers by **DOI / arXiv ID / PMID**, manual entry, **single/batch PDF upload** (with stray-DOI & wrong-PDF mismatch guards), or the **Browser Quick-Save Bookmarklet**.
  - Import and export **`.bib` / `.ris`** (including Zotero local PDF `file` paths) and copy formatted citations (BibTeX / RIS / APA).
  - Automatic open-access PDF recovery via **NCBI PMC AWS S3**, **Europe PMC** (plus JATS XML full-text fallback), **arXiv** (ID and exact-title fallback with author verification), **Unpaywall**, **OpenAlex**, and **Crossref**.
- **Research Cards & Smart Filing**
  - Extracts full PDF text via PyMuPDF (or falls back to OA JATS XML / abstract) and builds structured Research Cards (`Keywords`, `Problem`, `Approach`, `Results`, `Limitations`, `Reproducibility`).
  - Offline **KaTeX** math rendering (`web/static/vendor/katex/`) with legacy Unicode/HTML math fallback.
  - AI filing recommendations prioritize existing depth-2+ subfolders with fit percentages and prohibit bare top-level roots (`01_Research`–`04_Projects`).
- **Unified Models & Per-Task LLM Routing**
  - Configure an **Online LLM** (Gemini, OpenAI-compatible endpoints, Groq, etc.), a **Local LLM** (Ollama with selectable `num_ctx`, default `16384`), or both.
  - Route 7 tasks independently between Online and Local (`Research Card`, `Knowledge Agent`, `Paper Comparison`, `Research Roadmap & Gaps`, `Related Papers`, `Watch Query Planner`, `Watch Candidate Screening`).
  - Live **Task Queue Manager** tracking active and queued paper analyses, comparisons, roadmaps, and Watch post-accept enrichment jobs.
- **Hybrid Search, Watch Discovery & Citation Snowballing**
  - **Knowledge Agent** (`Find Papers` & `Ask / Synthesize`) combines BM25 lexical matching with local embeddings (Ollama `bge-m3` / `nomic-embed-text` / `qwen3-embedding` or `sentence-transformers`) via Reciprocal Rank Fusion.
  - **Watch Agent & Quick Search** supports `Latest`, `Foundational`, and `Reviews` modes across 6 adapters (OpenAlex, arXiv, Crossref, PubMed, Europe PMC, Semantic Scholar), semantic reranking, and fast non-blocking accept with background enrichment.
  - **Citations** panel provides OpenAlex-backed `References` and `Cited by` snowballing with one-click `+ Add to Inbox`.
- **Comparisons & Tech Evolution Roadmaps**
  - **Paper Comparison** synthesizes side-by-side matrices prioritizing generated Research Cards.
  - **Research Roadmap & Gaps** builds topology-aware chronological swimlanes (SVG + Timeline view), isolates off-topic outliers with pairwise embedding cohesion hints, extracts precise recurring research gaps with one-click `Find in Library` / `Search Papers` actions, includes a 3-tier **Guided Reading Path**, and scans OpenAlex co-citations for deduplicated **Missing Milestones**.
  - Version-scoped History with rename/delete and one-click export to **HD `.png`**, **`.svg`**, and **`.md`**.

## Requirements

- **Python 3.10+** (tested on Python 3.12)
- Dependencies in `requirements.txt`:
  - `flask`
  - `python-dotenv`
  - `pymupdf`
  - `google-genai` (optional if using only OpenAI-compatible or local Ollama endpoints)
  - `sentence-transformers` (optional fallback if not using Ollama embeddings)
- Optional: **Ollama** running locally for fully offline inference and embeddings (`bge-m3`, etc.).

## Quick Start

### 1. Clone and install dependencies

```bash
git clone https://github.com/ZhangZwaa/Literature-Agent.git
cd Literature-Agent
python -m venv .venv
```

Activate the virtual environment and install packages:

- **Windows (PowerShell):**
  ```powershell
  .venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  ```
- **Linux / macOS:**
  ```bash
  source .venv/bin/activate
  pip install -r requirements.txt
  ```

### 2. Configure environment (optional for local-only mode)

Copy `.env.example` to `.env` and fill in only the API keys you use:

```bash
cp .env.example .env
```

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Google Gemini API key |
| `OPENAI_API_KEY` | OpenAI / OpenAI-compatible API key |
| `GROQ_API_KEY` | Groq API key |
| `SEMANTIC_SCHOLAR_API_KEY` | Optional key to reduce Semantic Scholar 429 rate limits |
| `LLM_FULL_ANALYSIS_TIMEOUT_SECONDS` | Optional timeout override for full-paper analysis (default `90`) |
| `LITERATURE_AGENT_DB_PATH` | Optional custom path for `literature.db` |

### 3. Run the server

- **Windows:** double-click or run `start_server.bat`
- **Linux / macOS:**
  ```bash
  python agent_server.py
  ```

Open the local dashboard URL printed in the terminal (default `http://127.0.0.1:8765/dashboard`).

## Local-Only Mode (Ollama)

To run with zero cloud API usage:

1. Install and start [Ollama](https://ollama.com/).
2. Pull a chat model and an optional embedding model, for example:
   ```bash
   ollama pull qwen3:8b
   ollama pull bge-m3
   ```
3. Open **Settings -> Models & Usage**:
   - Leave Online LLM blank (or configure both for hybrid routing).
   - Select your Ollama model, set **Context window (`num_ctx`)** under **Advanced** (default `16384`), and optionally choose `bge-m3` as the **Embedding model**.
   - Click **Save Models** (saving a new embedding model automatically triggers a background re-index).

## Repository Layout

```text
agent_server.py          Flask server, API routes, job orchestration
literature_agent.py      Research Card / Abstract Card analysis & prompts
core/                    Local store, library, embeddings, knowledge, roadmap,
                         task queue, PDF resolver, LLM providers & routing
sources/                 Adapters (OpenAlex, arXiv, Crossref, PubMed, Europe PMC, S2)
web/templates/           dashboard.html, settings.html
web/static/              CSS, modular JS, and vendored offline KaTeX assets
scripts/                 Contract checks, privacy audit, and offline smoke tests
user/                    Example JSON configs (*.example.json); live files gitignored
```

## Privacy & Git Hygiene

Private runtime files and local library artifacts are excluded in `.gitignore`, including:

- `.env` and `.env.*` (except `.env.example`)
- `agent_settings.json` and `user/*.json` (except `user/*.example.json`), `user/prompts/`
- `data/`, `mirrored_library/`, `downloads/`, `Paper/`, `backups/`
- `*.db`, `*.db-wal`, `*.db-shm`, `*.sqlite*`, `*.log`, `*.bak`, `*.bib`, `*.ris`

## Verification

Run the offline contract checks and smoke test suite from the repository root:

```bash
python scripts/frontend_contract_check.py
python scripts/privacy_check.py
python scripts/watch_runtime_contract_test.py
python scripts/retrieval_stability_contract_test.py
python scripts/search_determinism_contract_test.py
python scripts/search_entity_executor_contract_test.py
python scripts/search_metadata_reconciliation_contract_test.py
PYTHONPATH=. python scripts/source_router_contract_test.py
python scripts/test_arxiv_import.py
python scripts/local_library_smoke_test.py
```

## License

See repository settings for licensing details.
