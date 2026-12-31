# `_patch_local_library_v1` 补丁包应用与验证指南

本补丁包为 `Literature-Agent` 第一阶段 **Local-First 本地优先文献库重构**产物：彻底解除对 Zotero Web API (`pyzotero`) 的强依赖，建立基于 `data/literature.db`（SQLite WAL + 外键约束）与本地 PDF 存储目录的独立文献库。

> 说明：补丁包生成过程中**未修改任何原仓库文件**、未执行任何写入性 Git 操作、未读取任何私有配置文件（`.env`、`agent_settings.json`、`user/llm.json`、`user/local_llm.json`、`user/profile.json`）。

---

## 一、新增 / 替换文件清单与核心改动摘要

### A. 新增文件
| 相对路径 | 说明 |
|---|---|
| `core/local_library.py` | 核心本地文献库服务 `LocalLibrary`：自动初始化 5 个默认角色目录、旧 Zotero 角色 key 失效自动回退本地 `collections.role`、目录 CRUD（解除顶层数字前缀限制，删除目录绝不删论文且孤立论文自动移入 Inbox）、文献 CRUD 与 DOI/arXiv/PMID/标题指纹去重、标签与归档、PDF 校验与本地归档（SHA-256 + 页数）、Research Card SQLite 读写、DOI/arXiv/PMID 在线元数据抓取与 PDF 前两页识别、兼容前端的 `/cache` JSON 构建（含 `Unfiled` 兜底节点） |
| `scripts/local_library_smoke_test.py` | 离线冒烟测试脚本（完全使用临时 SQLite 库与临时目录，不触碰真实 `data/literature.db`） |
| `APPLY_GUIDE.md` | 本指南 |

### B. 替换文件（后端与配置）
| 相对路径 | 核心改动摘要（函数 / 路由） |
|---|---|
| `core/local_store.py` | 在 `conn()` 中开启 `PRAGMA foreign_keys=ON`、支持 `db_path` 参数及 `LITERATURE_AGENT_DB_PATH` 环境变量覆盖；保留原 `papers`/`usage`/`kv` 表和全部现有函数；新增 `items`、`collections`、`item_collections`、`item_tags`、`attachments`、`research_cards` 6 张表及 6 个索引 |
| `core/research_card.py` | 新增 `parse_research_card()`；改造 `research_card_for_item()` 改为从 SQLite `research_cards` 表读取（兼容 `(agent, item_key)` 和 `(item_key,)` 两种调用方式），彻底移除 `agent.get_children()` |
| `core/pdf_resolver.py` | 改造 `attach_local_pdf()` 为本地归档并写入 `attachments` 表，彻底移除 `agent.zot`；保留 `oa_candidates()`、`download_candidates()`、`token_estimate()` 等 OA 检索下载能力；补充 `arxiv_id` 字段识别 |
| `literature_agent.py` | 移除 `pyzotero`、`ZOTERO_USER_ID`/`ZOTERO_API_KEY` 启动强校验及 `zot` 客户端；`pymupdf` 改为安全导入；重写 `get_all_collections()`、`find_root_collection_keys()`、`get_target_collection_keys()`、`collect_unique_items()`、`get_children()`、`has_ai_summary_note()`、`find_pdf_attachment()`、`write_summary()`（保留别名 `write_summary_to_zotero`）、`add_ai_tag()`、`process_paper()`；**`build_prompt()` 与 `build_abstract_prompt()` 模板逐字保留未改** |
| `agent_server.py` | 版本升至 `2.0.0`；导入 `send_file` 与 `LocalLibrary`，新增 `_lib()` 和 `_refresh_dashboard_snapshot()`；移除 `_is_zotero_version_conflict`、`_update_zotero_item_fresh`、`_reconcile_timer` 及全部 `agent.zot` 调用。<br>**改造已有路由/函数**：`run_job()`、`library_snapshot()`、`_zotero_role_sets()`、`_zotero_role_map()`、`_zotero_integration_snapshot()`、`/cache`、`/cache/sync`、`/cache/item/<key>`、`/zotero/integration`、`/knowledge/enrich-metadata`（移除 412 重试）、`/process/manual`、`/item/<key>/details`、`/item/<key>/memory`、`/item/<key>/tag`、`/library/needs-attention`、`/collections`、`/library/tree`、`/item/<key>/locations`、`/filing`、`/collections/create`（取消顶层数字开头限制）、`/collections/create-path`、`/collections/rename`、`_recover_one_pdf()`、`_find_inbox_key()`、`/watch/candidate/<cid>/accept`、`_summary_text_for_item()`、`_startup_self_check()`。<br>**新增路由**：`POST /library/add`、`POST /library/upload-pdf`、`GET /item/<key>/pdf`、`POST /item/<key>/pdf`、`PUT /item/<key>`、`DELETE /item/<key>`、`DELETE /collections/<key>`。<br>Watch Search Planner / 检索路由 / Comparison / Knowledge / Related 核心算法逻辑保持不动 |
| `requirements.txt` | 移除 `pyzotero` |
| `.env.example` | 移除必填项 `ZOTERO_USER_ID` 与 `ZOTERO_API_KEY`，新增可选 `LITERATURE_AGENT_DB_PATH` 说明 |

### C. 替换文件（前端 `web/` 生效文件）
| 相对路径 | 核心改动摘要 |
|---|---|
| `web/templates/dashboard.html` | 所有静态资源 `?v=` 更新至 `2.0.0`（防浏览器缓存）；保留 `id="watchAgentPanel"`、`id="candidates"`；新增 `+ Add Paper` 按钮及 `#addPaperModal`（上传 PDF / DOI·arXiv·PMID / 手动建档三标签页）；原 `Sync Library` 改为 `Refresh Index`；Library 区新增 `+ New Folder`；`#renameModal` 升级为 `Manage Library folders`（支持新建/重命名/删除）；Paper View 新增 `Open PDF`、`Upload PDF`、`Edit`、`Delete`、`#paperPdfFileInput`、`#editPaperModal` 及 `id="relatedBtn"` |
| `web/templates/settings.html` | 将 `Zotero Integration` 面板更名为 `Library Folders & Storage`，更新文案，保留 `/zotero/integration` 读写接口 |
| `web/static/app.css` | 追加弹窗标签页、上传区、表单网格、删除按钮与目录操作区样式 |
| `web/static/js/dashboard.js` | `dashboardSync()` 改为即时刷新本地索引，按钮文案同步为 `Refresh Index` |
| `web/static/js/library-paper.js` | 新增顶层具名函数：`openAddPaperModal`、`setAddPaperTab`、`submitUploadPdfs`、`submitAddByIdentifier`、`submitAddManual`、`createTopLevelFolder`、`deleteFolder`、`openCurrentPaperPdf`、`triggerUploadPaperPdf`、`uploadPaperPdfFile`、`openEditPaperModal`、`submitEditPaper`、`deleteCurrentPaper`；修复 `relatedBtn` 空引用隐患；清理过时 Zotero 文案；`renameFolderTree()` 增加安全删除按钮（隐藏 Inbox 删除按钮）并过滤 `__unfiled__` 虚拟节点 |
| `web/static/js/watch.js` | 将确认弹窗和取消提示中的 Zotero 表述替换为本地文献库表述 |

---

## 二、验证通过后可手动删除的旧文件

经全局引用检索确认，以下两个根目录文件在 `agent_server.py`、`web/` 与 `scripts/` 中均**无任何引用**（实际生效文件为 `web/static/app.css` 和 `web/static/js/library-paper.js`）：

- `app.css`（根目录旧副本）
- `library-paper.js`（根目录旧副本）

确认新版本运行正常后，可手动删除这两个文件。

---

## 三、两个关键兜底行为

1. **防论文“隐身”**：删除目录时不会删除任何论文；若某篇论文因此失去所有目录归属，会自动将其移入当前 Inbox。此外 `build_cache_payload()` 若检测到任何无有效目录归属的记录，也会自动在目录树末尾追加 `Unfiled` 分组作为二次兜底。
2. **旧配置兼容与防缓存**：若旧 `agent_settings.json` 的 `zotero_integration` 中仍存有不存在的旧 Zotero 集合 key，`LocalLibrary.get_role_sets()` 会自动忽略失效 key，回退到本地 SQLite `collections.role`（再回退到 `00`–`04` 前缀匹配）。`dashboard.html` 中所有 CSS/JS 引用已统一更新为 `?v=2.0.0`。

---

## 四、安全应用与验证步骤（推荐在副本中先验证）

1. **复制完整项目副本**（保留原目录不动）：
   ```bash
   cp -a Literature-Agent Literature-Agent-local-v1
   ```
2. **将补丁包覆盖进副本目录**：
   ```bash
   cp -a Literature-Agent/_patch_local_library_v1/core/* Literature-Agent-local-v1/core/
   cp -a Literature-Agent/_patch_local_library_v1/web/* Literature-Agent-local-v1/web/
   cp -a Literature-Agent/_patch_local_library_v1/scripts/* Literature-Agent-local-v1/scripts/
   cp -a Literature-Agent/_patch_local_library_v1/literature_agent.py \
         Literature-Agent/_patch_local_library_v1/agent_server.py \
         Literature-Agent/_patch_local_library_v1/requirements.txt \
         Literature-Agent/_patch_local_library_v1/.env.example \
         Literature-Agent-local-v1/
   ```
3. **（可选）卸载 `pyzotero` 并检查依赖**：
   ```bash
   cd Literature-Agent-local-v1
   pip install -r requirements.txt
   ```
4. **运行离线冒烟测试与前端契约检查**：
   ```bash
   python3 scripts/frontend_contract_check.py
   python3 scripts/local_library_smoke_test.py
   ```
5. **启动服务并做浏览器冒烟验证**：
   ```bash
   python3 agent_server.py
   ```
   打开 `http://127.0.0.1:8765/dashboard`（首次建议强刷 `Ctrl+F5`），逐项确认：
   - 无需配置 `ZOTERO_USER_ID` / `ZOTERO_API_KEY` 即可正常启动；
   - 左侧自动显示 `00_Inbox` ~ `04_Projects`；
   - 点击 `+ New Folder` 可新建非数字开头顶层目录；
   - 点击 `+ Add Paper` 可通过 PDF 上传 / DOI·arXiv·PMID / 手动建档入库；
   - 选中论文后 `Open PDF` / `Upload PDF` / `Edit` / `Delete` / `File / Move` 正常；
   - `Manage folders…` 重命名与安全删除目录时，论文不会丢失；
   - Settings 页 `Library Folders & Storage` 可正常加载与保存。
6. 确认副本验证全部通过后，再备份原目录并同步覆盖，或删除根目录旧副本 `app.css` 与 `library-paper.js`。
