# Scrub Data: A Framework for Reproducible Data Curation with AI Coding Agents

- **Item Key**: `L_21FA1BFB`
- **arXiv**: 2611.28003
- **Evidence Level**: full_text

---

RESEARCH CARD

[Quick Meta]
Methods | Human-Centered AI & Scientific Data Curation | Evidence: Low
AI coding agents · Data provenance DAG · FastAPI REST scaffold · Human-in-the-loop visualization · Executable transformation scripts
Citation: Methods · Technical Reference · Discussion

[Recommended Collection]
02_Methods/Agentic_Data_Curation
02_Methods/Data_Provenance_and_Reproducibility

[Problem]
Real-world data curation requires bespoke cleaning, formatting, and train/test splitting across heterogeneous sources, motivating practitioners to use AI coding agents that inspect files and execute scripts autonomously. However, unguarded agentic workflows ("vibe curating") exacerbate two critical risks: irreproducibility, because agents can overwrite raw data en masse without versioned logs or rollback capability, and unverifiability, because prompt-driven changes outpace manual inspection and automated LLM verifiers often miss domain-specific errors or data leakage. Small unnoticed preparation errors can substantially distort downstream statistical or machine learning conclusions.

[Approach]
The authors introduce Scrub Data, a lightweight FastAPI web scaffold and agent prompt scaffold that separates AI coding agents (e.g., Codex, Claude Code, OpenCode) from raw data files via a REST API (11 default endpoints) backed by an append-only directed acyclic graph (DAG). Graph nodes represent dataset versions stored as file manifests—copying only modified files and referencing unchanged files—with a movable current-dataset pointer enabling non-destructive undo and branching, while edges store self-contained executable Python scripts and JSON metadata (request, user, reason, affected files) that are committed only upon successful execution. Non-mutating exploratory scripts are logged separately as `analyses` without creating dataset versions, and agents are guided via the prompt scaffold to iteratively extend the HTML/CSS/JS frontend with domain-specific visualization and UI-triggered transformation buttons.

To demonstrate the workflow, two curators used Scrub Data with Codex and GPT-5.4 (March 2026) to construct MOVEBENCH, a wildlife probabilistic movement-forecasting benchmark supporting both temporal and individual generalization splits. Starting from 89M raw GPS coordinates across 234 studies (215 Creative Commons Movebank studies, 14 from recent literature, and 5 suggested by Move BON experts), the authors first built an interactive map and timeline visualizer (using deck.gl, MapLibre GL JS, and CARTO basemaps), then executed terminal-based DAG steps (e.g., DuckDB-backed hourly thinning) followed by study-by-study interactive visual inspection and UI-triggered curation (e.g., removing anomalous tracks, aligning train/test cutoff timestamps within subpopulations to prevent spatiotemporal leakage).

[Results]
Using Scrub Data, the two curators completed MOVEBENCH in three days, reducing 89M raw GPS coordinates (234 studies) to 14M points after GPS-only hourly thinning (30–90 minute tolerance window), to 5.9M points after capping individuals at two years (17,520 points max), subsampling up to 15 candidate individuals per study, and applying initial 50/50 temporal splits, and finally to 2.6M curated GPS coordinates (reported as 2.5M in the abstract) spanning 807 individuals, 110 species, and 147 studies. During curation, the agent generated both standalone backend scripts and UI callbacks that dynamically emitted self-contained `.py` DAG steps with confirmation prompts recording user identity and rationale, alongside custom workflow features such as study-completion sorting and aligned subpopulation splits. Practically, the case study shows that pairing an executable provenance-graph API with an agent-malleable visual interface can accelerate large-scale bespoke curation while retaining an auditable, replayable transformation history from raw inputs.

[Limitations]
- No hard isolation guarantee: Because the framework relies on prompt scaffolding rather than strict OS-level sandboxing, agents could still bypass the API and directly mutate data files; the authors recommend maintaining backups and removing agents once UI workflows stabilize.
- Proprietary LLM tradeoffs: Using commercial coding agents incurs financial costs, potential data privacy risks, and environmental resource consumption that must be weighed per project.
- Unvalidated comparative efficacy (AI assessment): The paper presents only a single author-conducted case study without quantitative benchmarks, error-rate measurements, or user studies comparing Scrub Data against manual scripting, existing workflow managers, or unguarded agent curation.
- Narrowly demonstrated scope (AI assessment): The demonstration relies on one agent stack (Codex/GPT-5.4) and tabular CSV trajectory files, leaving performance on multimodal/non-tabular datasets or with less capable models unestablished.

[Reproducibility]
Data: Raw Movebank/literature studies (234 studies) not bundled; curated MOVEBENCH (2.6M points) under submission with provenance history to be released alongside | Code: Framework source and example curation/UI scripts provided in repository and Appendix C | Software/Repository: https://github.com/justinkay/scrubdata (FastAPI, Python, HTML/CSS/JS; case study used Codex/GPT-5.4, DuckDB, deck.gl, MapLibre GL JS) | Supplement: Appendices A–C (REST API endpoints, DAG storage/branching details, full thinning conversation and Python scripts)

[Keywords]
data curation, AI coding agents, data provenance, directed acyclic graph, reproducibility, human-in-the-loop verification, movement ecology, FastAPI

[My Notes]
Why useful to me:
