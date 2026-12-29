# `edw-publisher` (`0.5.0`) Reference: 24 `ContentBlock` Schemas & 34 `publisher_*` (+ 16 Core `edw_*`) MCP Tools

**[← Back to README](../README.md)** · **[Русский обзор (README.ru.md)](../README.ru.md)** · **[Installation Guide](../INSTALL.md)**

---

## 1. Built-In Typed `ContentBlock` Registry (`edw_publisher.blocks`)

Every `ContentBlock` row belongs to a parent `Entity` (`Page`, `Publication`, or `Person`), declares an ordering `position` (plus optional `skip_routing` flag), and validates its `data` JSON payload against `edw_publisher.blocks.registry` without external schema bloat.

Before rendering, `edw_publisher.blocks.loader` batch-resolves all referenced `django-filer` files (`media_ids`), `DataMart` objects, `Poll` / `FormDefinition` slugs, and internal `Entity` links (`entity_ids` / `data-entity-ref`) in a fixed number of queries (**zero `N+1`**). If a referenced `Entity` is unpublished or archived, `<a data-entity-ref="...">` gracefully degrades to plain text without dead `404` links.

| # | `block_type` | Purpose | JSON `data` Schema (`*` = required) | Markdown / GEO Behavior |
|---|---|---|---|---|
| 1 | `rich_text` | Sanitized HTML prose & trusted embeds | `{"html"*: str}` (`nh3`-sanitized; only `rutube`, `vk_video`, `youtube`, `yandex_maps` iframes allowed; supports `<a data-entity-ref="ID">` and `data-open-form="slug"`) | Clean HTML-to-Markdown conversion |
| 2 | `markdown` | Native Markdown prose | `{"text"*: str}` | Emitted verbatim in `*.md` mirrors |
| 3 | `figure` | Single image with caption & alignment | `{"file_id"*: int, "caption": str, "author": str, "alt": str, "align": "wide"\|"center"\|"left"\|"right"}` | Italicized caption + `has-figure` shape term |
| 4 | `gallery` | Universal editorial media gallery (Stage + Filmstrip / Smart Grid + Fullscreen Lightbox) | `{"title": str, "layout": "showcase"\|"grid", "items"*: [{"file_id"*: int, "caption": str, "author": str, "alt": str}]}` | Captions list + `has-gallery` shape term |
| 5 | `file_attachments` | Downloadable documents (`django-filer`) | `{"title": str, "items"*: [{"file_id"*: int, "title": str, "description": str}]}` | Bulleted attachment list + `has-attachments` |
| 6 | `embed` | Validated video or map widget | `{"provider": "rutube"\|"vk_video"\|"youtube"\|"yandex_maps", "url"*: str, "title": str, "caption": str}` | `[title](url)` link + `has-video` |
| 7 | `metrics_kpi` | Key performance indicator cards (up to 12) | `{"title": str, "items"*: [{"value"*: str, "unit": str, "label"*: str, "note": str}]}` | `- **label:** value unit` + `has-metrics-kpi` |
| 8 | `callout` | Highlighted note, warning, or accent box | `{"style": "info"\|"accent"\|"warning"\|"quote", "title": str, "text"*: str}` | Markdown blockquote `> **title** text` |
| 9 | `datamart_embed` | Interactive `django-edw` `DataMart` mount + temporal facet + SSR snapshot | `{"data_mart_id"*: int, "title": str, "limit": int, "view": "tile"\|"list", "ordering": str, "template_name": "data_mart"\|"data_mart_no_tree"\|"related"\|"ssr_list", "show_tree": bool, "date_filter": ""\|"auto"\|"sidebar"\|"toolbar"\|"off", "date_label": str, "grid_class": str}` | Injects SSR `.dm-snapshot` + `ItemList` JSON-LD (filters by `?year=` / `?date_from=` / `?date_to=`) |
| 10 | `faq` | Structured Q&A accordion (up to 30 items) | `{"title": str, "items"*: [{"question"*: str, "answer"*: str}]}` | Markdown Q&A + automatic `FAQPage` in `@graph` |
| 11 | `lead_form` | Quick feedback CTA banner | `{"title": str, "text": str, "button": str}` | Interactive CTA block |
| 12 | `related_incut` | *"Read also"* editorial cross-links (up to 6) | `{"publication_ids": [int], "side": "auto"\|"left"\|"right"\|"inline", "title": str}` | Batch-prefetched live publications only |
| 13 | `official_comment` | Official statement with organization logo/speaker | `{"origin_name"*: str, "text"*: str, "origin_url": str, "logo_file_id": int, "bind_to": str, "person_id": int}` | `> **origin_name:** text` |
| 14 | `expert_quote` | Attributed expert quote linked to `Person` | `{"text"*: str, "person_id": int, "name": str, "position": str}` | `> text — name` |
| 15 | `poll_embed` | Anonymous HMAC-protected reader poll | `{"poll_id"*: int, "title": str}` | Poll widget + `has-poll` shape term |
| 16 | `form_embed` | Custom Form Designer embed (`forms_builder`) | `{"form_slug"*: str, "title": str}` | Renders form with WebCrypto SHA-256 Micro-PoW |
| 17 | `cv_experience` | CV timeline of roles & linked portfolio projects | `{"title": str, "items"*: [{"period"*: str, "role"*: str, "organization": str, "summary": str, "highlights": [str], "project_entity_id": int, "project_url": str, "project_label": str}]}` | Structured `##` / `###` CV experience Markdown |
| 18 | `cv_credentials` | Software registry entries, patents & certificates | `{"title": str, "items"*: [{"kind": "software_registry"\|"rospatent_evm"\|"patent"\|"certificate"\|"award", "title"*: str, "number": str, "issuer": str, "year": str, "role": str, "url": str, "file_id": int}]}` | Structured credential bullets + `Person` `@graph` |
| 19 | `cv_education` | Academic degrees, courses & scientific papers | `{"title": str, "items"*: [{"kind": "education"\|"publication"\|"course", "title"*: str, "organization": str, "year": str, "details": str, "url": str}]}` | Structured education & bibliography Markdown |
| 20 | `feature_cards` | Responsive 2/3/4-column feature card grid | `{"title": str, "subtitle": str, "columns": "2"\|"3"\|"4", "items"*: [{"badge": str, "icon": str, "title"*: str, "text"*: str, "tags": [str], "url": str, "link_label": str}]}` | Structured `###` cards + `has-feature-cards` |
| 21 | `comparison_table` | Responsive comparison / specification matrix | `{"title": str, "caption": str, "headers": [str], "rows"*: [{"cells": [str], "highlight": bool}]}` | GFM Markdown pipe table + `has-comparison-table` |
| 22 | `step_timeline` | Process steps / implementation roadmap | `{"title": str, "subtitle": str, "items"*: [{"step": str, "badge": str, "title"*: str, "text"*: str}]}` | Numbered Markdown timeline + `has-timeline` |
| 23 | `doc_links` | Document, repository & certificate link card | `{"title": str, "text": str, "items"*: [{"title"*: str, "url": str, "file_id": int, "icon": str, "badge": str}]}` | Batch-resolved Filer/external links + `has-doc-links` |
| 24 | `video` | Self-hosted HTML5 video & `9:16` / `16:9` chaptered showcase | `{"file_id": int, "video_url": str, "poster_file_id": int, "aspect": "16:9"\|"9:16"\|"4:3"\|"1:1", "layout": "auto"\|"split"\|"stacked", "anchor": str, "badge": str, "title": str, "subtitle": str, "caption": str, "duration": str, "upload_date": str, "chapters": [{"time"*: str, "title"*: str, "note": str}], "youtube_url": str, "vk_url": str, "rutube_url": str, "repo_url": str, "repo_label": str}` | Chaptered Markdown outline + `VideoObject` (`Clip` `hasPart`) + `has-video` |

Custom project block types can be added at startup via `edw_publisher.blocks.registry.register(BlockType(...))`.

---

## 2. Governed MCP Tools (`EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext`)

When loaded into `edw-mcp`, `edw_publisher.mcp_ext` registers **34 editorial `publisher_*` tools**, **4 MCP resources** (`ui://edw-publisher/studio.html`, `publisher://design-system/catalog`, `publisher://skills/edw-webmaster`, `publisher://prompts/catalog`), **5 native `MCP Prompts`**, and automatic **`initialize.instructions`** system-prompt guidance alongside the **16 canonical core `edw_*` tools** (7 analytical read tools + 4 managed CRUD tools + 3 System-One `edw_s1_*` tools + 2 Hybrid RAG `edw_knowledge_*` tools — **`50` tools** & `5` resources total with `ui://edw-mcp/analytics.html`). Every response includes `telemetry.tokens_saved` ("Graft for EDW" context-compression telemetry).

| # | MCP Tool Name | Category | Governance & Behavior |
|---|---|---|---|
| 1 | `publisher_get_mcp_policy` | Governance | Returns active `mcp_publish_policy` (`draft_only` vs `allow_publish`), effective source (`site_settings` vs `settings`), active `mcp_profile`, and live `s1_pull_worker` heartbeat telemetry (`online`, `worker`, `decision_chain`). |
| 2 | `publisher_list_pages` | Site Tree | Lists MPTT `Page` nodes with `url_path`, `layout`, `active` flag, and menu visibility. |
| 3 | `publisher_get_page` | Site Tree | Fetches full `Page` payload including all typed `ContentBlock` items, `term_ids`, `geo_summary`, and `key_facts`. |
| 4 | `publisher_upsert_page` | Site Tree | Creates or updates a `Page` and replaces `blocks` atomically (`active=True` allowed only when policy is `allow_publish`). |
| 5 | `publisher_list_publications` | Newsroom | Filters `Publication` items by FSM `status`, `section_path`, EDW `term`, and full-text `search` with pagination. |
| 6 | `publisher_get_publication` | Newsroom | Returns full `Publication` metadata (including optional external/press `redirect_url`), typed `blocks`, authors, `erid` fields, and `EditorialEvent` history. |
| 7 | `publisher_analyze_draft` | System-One AI | Runs System-One (`Laya`) classification (routing automatically to an online zero-inbound-port `PullWorkerBackend` worker or local HTTP/ONNX sidecar, with instant fallback to `stub`) across `publication_id` / `page_id` (plus `semantic_similar(mode="routing")` layout suggestion), `person_id` (`~350 ms` 1-pass calibrated `choice_multi` competency autotagging), or `layout_id` / `entity_kind="layout"` (multi-label routing-profile autotagging from `title`, `target`, «Когда применять» `description`, and DTL template code signals, with optional `apply=true` and `AIDecisionTrace(trace_kind="layout")`). |
| 8 | `publisher_upsert_publication` | Newsroom | Creates or updates a `Publication` (blocks, `term_ids`, `author_ids`, optional external/press `redirect_url`, GEO metadata, `erid` fields) respecting `mcp_publish_policy`. |
| 9 | `publisher_transition_state` | Newsroom FSM | Executes validated FSM transitions (`submit_for_editing`, `send_to_approval`, `publish`, `return_for_revision`, `archive`, `restore_to_draft`). Direct `publish` is blocked under `draft_only`. |
| 10 | `publisher_render_preview` | Preview & GEO | Mints a cryptographically signed preview URL (`/preview/<token>/` and `/preview/<token>.md`) for unpublished drafts. |
| 11 | `publisher_list_persons` | Team & Experts | Lists `Person` entities with role/position, `is_ai_agent`, `experience_years`, avatar status, and public CV URLs. |
| 12 | `publisher_get_person` | Team & Experts | Fetches full `Person` profile, EDW competency terms, and `cv_experience` / `cv_credentials` / `cv_education` blocks. |
| 13 | `publisher_upsert_person` | Team & Experts | Creates or updates a `Person` profile, competency `term_ids`, and CV `blocks` respecting `mcp_publish_policy`. |
| 14 | `publisher_attach_media` | Media / Filer | Uploads images (`<= 20 MB`, auto-converting heavy rasters `>200 KB` into WebP), documents (`PDF`/`DOCX`/`XLSX`/`PPTX`/`ODT`/`RTF` `<= 20 MB`; `.txt` & VBA macros rejected), or videos (`MP4`/`WebM` `<= 50 MB`, `kind='video'`) into `django-filer` — supporting Zero-Base64 streaming `multipart/form-data` via `source_path` sandboxed by `EDW_MCP_UPLOAD_ROOTS` (`O_NOFOLLOW`, magic-byte verification, `client_sha256` server-side deduplication `reused=true`, `EDW_MCP_DEFAULT_MEDIA_FOLDER`) as well as `content_base64` and in-place smart focal-point updates (`focal_x`, `focal_y` in `0..1` → `subject_location`) on an existing `file_id`. |
| 15 | `publisher_geo_audit` | GEO / Schema.org | Runs the deterministic `0..100` GEO Readiness audit on any `Page`, `Publication`, or `Person`, reporting missing `geo_summary`, `key_facts`, `@graph` nodes, or Markdown mirror issues. |
| 16 | `publisher_telemetry_report` | Operations | Aggregates `TelemetryRollup` traffic split (`humans`, `search_bots`, `ai_bots`, slow requests, top paths) over a requested window. |
| 17 | `publisher_crosspost_sync` | Social Outbox | Inspects or triggers `ExternalPublicationSync` outbox delivery (`VK` / `MAX`), supporting `dry_run=True` verification. |
| 18 | `publisher_patch_block` | Page Studio (Stage 1) | Surgically updates a single block (`block_id` or `position`) via `data_patch` or `replace_text` (`~90%` token savings); creates a Shadow Revision (`staged`) with `/preview/<rev_token>/` under `draft_only`. |
| 19 | `publisher_insert_block` | Page Studio (Stage 1) | Validates and inserts a single typed `ContentBlock` at `position` (or appends) with automatic revision snapshotting. |
| 20 | `publisher_move_block` | Page Studio (Stage 1) | Moves an existing block to `to_position` without re-transmitting block payloads. |
| 21 | `publisher_delete_block` | Page Studio (Stage 1) | Removes a single block by `block_id` or `position` and re-indexes remaining positions (with rollback snapshot). |
| 22 | `publisher_list_revisions` | Revisions & Staging | Lists `ContentRevision` history (`applied`, `staged`, `superseded`, `rejected`), `diff_summary`, and signed `/preview/<rev_token>/` URLs. |
| 23 | `publisher_rollback_revision` | Revisions & Staging | Restores an entity to any historical `revision_id` (or approves/applies a `staged` Shadow Draft under `allow_publish`). |
| 24 | `publisher_get_design_system` | Design System | Introspects all 24 registered `BlockType` JSON schemas, composite section examples, and host theme CSS tokens (also exposed as MCP resource `publisher://design-system/catalog`). |
| 25 | `publisher_preflight_check` | Preflight QA | Server-side deterministic render + `S1` semantic audit on live entities, drafts, or `revision_id`: checks disk images & `< 250 KB` budgets, internal links, `data-open-form` targets, `DataMart` counts, mobile fixed-width styles, `<h1>`, `0..100` GEO score, and `S1` `erid` ad-marking compliance + factual density (`include_s1=true`). |
| 26 | `publisher_search_media` | Media / Filer | Searches existing `django-filer` images, logos, and documents by `query`, `folder`, and `kind`, returning `file_id`, dimensions, byte size, and URL. |
| 27 | `publisher_manage_form` | Forms (Zero-PII) | Lists/inspects `FormDefinition` schemas with aggregated Zero-PII submission, S1 `spam_quarantine`, `by_intent`, and `by_routed_term` counters (`action='list'\|'get'`), creates/updates form fields, S1 thresholds, and `routing_rules` (`action='upsert'`), or runs a Zero-PII dry-run S1 triage simulator across `1..15` test samples (`action='simulate'`, zero DB writes, zero SMTP). |
| 28 | `publisher_open_studio` | Page Studio (Stage 2) | Launches the interactive SEP-1865 MCP App **`EDW Publisher Studio`** (`ui://edw-publisher/studio.html` inline or in the side pane): Desktop (`1440px`) & Mobile (`430×932`) live preview, drag-and-drop block tree, `.md` + Preflight inspector, and 1-click revision approval/rollback (`{}` opens portal dashboard). |
| 29 | `publisher_visual_snapshot` | Multimodal QA (Stage 2) | Renders live pages, drafts, or `staged` revisions via signed `/preview/` in headless Chromium at Desktop (`1440×900`) & Mobile (`430×932` iPhone 15 Pro Max) viewports, returning WebP `ImageContent` screenshots + `scrollWidth` overflow checks + deterministic `preflight` diagnostics. |
| 30 | `publisher_manage_navigation` | Navigation Tree (Stage 2) | Reads the full `Page` hierarchy (`action='tree'`) or mutates global menu structure (`reorder`, `update` `menu_title`/`in_navigation`/`in_sitemaps`, and `reparent` with automatic URL cascade, 301 `legacy_url` preservation, and `Publication.section_path` sync, gated by `allow_publish`). |
| 31 | `publisher_site_health_audit` | Graft Health (Stage 2) | Single-call (~500 tokens) portal-wide database sweep aggregating `0..100` `health_score`, average GEO score & low-GEO entities, empty/inactive embedded `DataMart`s, missing/oversized Filer assets & portraits, Zero-PII form delivery errors, and pending `staged` revisions. |
| 32 | `publisher_manage_approvals` | Event Approvals (Stage 3) | Lists pending/rejected `staged` revisions with cryptographically signed 1-tap `/editorial/review/<token>/` URLs (`action='list'`), dispatches HMAC-signed Webhook / Telegram / MAX approval cards (`action='notify'`), or applies `approve` / `reject` decisions (`action='decide'`). |
| 33 | `publisher_semantic_gardener` | Graph Gardener (Stage 3) | Audits unlinked plain-text mentions of live `Person` / `Page` / `Publication` entities, stale `data-entity-ref` attributes, cross-page numeric/fact drift, dense-vector semantic cross-link candidates (`include_vector_links=true` via `edw_publisher.knowledge`), and optional `S1` missing high-confidence `Term` facets (`include_s1_facets=true`); injects `<a data-entity-ref='ID'>` links (`apply=true`) or enriches missing facets (`apply_facets=true`) governed by `ContentRevision`. |
| 34 | `publisher_knowledge_search` | Hybrid RAG (`v0.2.1`) | Ontology-grounded Hybrid RAG search over `edw_publisher.knowledge` (`PostgreSQL 16 FTS + pg_trgm` with strict word-boundary acronym matching + local `Qwen3-Embedding-0.6B-ONNX` INT8 / `light` ONNX + `Reciprocal Rank Fusion` + two-stage `>= 55%` adaptive relevance cutoff): retrieves entity-grouped `documents` & `sections`, top-K `ContentBlock` chunks (`entity_id`, `block_id`, `heading_path`, `url`, `snippet`, `key_facts`), `pagination`, and an extractive GEO Answer Capsule in ~300–500 tokens, supporting `entity_kinds`, `term_ids`, `year`, `page`, `include_drafts`, `action='status'`, and `action='reindex'`. |

### Canonical Core `edw.ai` System-One & `edw.knowledge` Hybrid RAG Tools in `edw-mcp` (`v0.5.0+`)

In `edw-publisher 0.5.0`, the universal System-One co-processor, ONNX Model Registry, Gold dataset export, and generic Hybrid RAG knowledge tools live canonically in core `django-edw` (`edw_mcp`) (bringing core `edw_*` from `11` to `16` tools, while `publisher_knowledge_search` remains available for editorial draft/reindex workflows):

| Core `edw_*` Tool | Category | Governance & Behavior |
|---|---|---|
| `edw_s1_classify` | Core `edw.ai` Co-Processor | Universal & batch (`<= 25` `items`) local System-One co-processor across any `Entity` (`Page`, `Person`, `Publication`, clinical cases) or raw text snippets: supports `flat`, `cascade` (MPTT beam traversal), and `hybrid_rerank` modes, 4-way assertion polarity, open-world `noul`, `custom_questions` (`choice` / `noul` / `score`), optional `apply=true`, and empty `Term.description` ontology hints. |
| `edw_manage_s1_models` | Core `edw.ai` Registry | Manages the versioned System-One (`Laya`) ONNX Model Registry (`AIModelArtifact`) and Continuous Active-Learning Distillation Loop: inspects live `edw-ai-worker` ONNX version, unconsumed Gold trace cursor (`+N / threshold`), and `GateProfile` (`publisher_full`, `clinical_mdm`, `taxonomy_core`) metrics (`action='status' \| 'list'`), enqueues background GPU distillation (`action='trigger_train'`), or executes `< 1 s` Double-Buffered Hot-Swap (`action='activate'`) and instant rollback (`action='rollback'`). |
| `edw_export_s1_dataset` | Core `edw.ai` Distillation | Exports Zero-PII multi-contour `AIDecisionTrace` records (`publication`, `person`, `layout`, `form_triage`, clinical reviews), `choice_multi` soft distributions, hard negatives, Shadow Agreement stats, and `max_gold_trace_id` cursors in JSONL-ready format. |
| `edw_knowledge_search` | Core `edw.knowledge` Hybrid RAG | Ontology-grounded Hybrid RAG search (`PostgreSQL 16 FTS` + L2-normalized `ONNX float16` embeddings + `Anchored RRF`) across `edw.knowledge` chunks with `data_mart`, `terms`, boolean `NOT` `exclude_terms`, `kinds`, `scopes`, `year`, `exclude_negated` polarity filtering, pagination, and extractive `answer_capsule`. |
| `edw_knowledge_status` | Core `edw.knowledge` Diagnostics | Inspects indexed chunk/entity counts (`by_kind`, `by_scope`), `float16` vector coverage `%`, active ONNX embedding model/dimension, and HTTP / `pull_worker` embedder status (`fresh`). |

### Role-Scoped MCP Tool Profiles (`EDW_MCP_PROFILE`)

Set `EDW_MCP_PROFILE` (or `--profile`) on `python -m edw_mcp.server` to trim input schema token overhead and enforce role boundaries at the JSON-RPC `tools/list` and `tools/call` layer:

| Profile | Exposed Tools | Intended Persona |
|---|---|---|
| `full` *(default)* | **`50`** (`16 edw_*` + `34 publisher_*`) | Senior AI webmaster / full-stack portal administrator |
| `webmaster` | **`42`** (`9 edw_*` + `33 publisher_*`) | Page Studio, layout, media, navigation, RAG, S1 registry & SEO/GEO specialist |
| `journalist` | **`17`** (`3 edw_*` + `14 publisher_*`) | Newsroom reporter / copywriter bot (`~70%` fewer schema tokens) |
| `analyst` | **`20`** (`12 edw_*` + `8 publisher_*`, **strict read-only**) | Editorial BI, cohort analytics, Hybrid RAG, S1 co-processor/registry status, GEO & portal health auditor |

Every detail, upsert, block-surgery, and `publisher_preflight_check` response also includes a deterministic **`public_reachability`** diagnostic block (`is_publicly_reachable`, `anonymous_http_status: 200 | 404`, `reasons`, `has_pending_staged_revision`, `directory_visible`, and `recommended_share_url`) so AI agents never hand an unpublished `404` URL to human reviewers without explanation.

For `DataMart` and `Term` mutations (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`), `setup_editorial_roles` grants `publisher_editors` and `publisher_chiefs` least-privilege `view/add/change/delete_datamart` and `view/add/change/delete_term` model permissions (without `is_superuser`), paired with host-level `EDW_REST["write_backend"]` guardrails that block deleting DataMarts currently embedded in `datamart_embed` blocks or `SyndicationFeed`, enforce `mcp_publish_policy` (`draft_only` blocks destructive `DELETE`), and mirror `[MCP · <node>]` mutations into Django `LogEntry`.

---

## 3. Built-In MCP Resources, Agent Skill Pack & Native MCP Prompts

### MCP Resources (`resources/list` & `resources/read`)

| URI | MIME Type | Purpose |
|---|---|---|
| `ui://edw-publisher/studio.html` | `text/html;profile=mcp-app` | Interactive SEP-1865 **`EDW Publisher Studio`** (Desktop/Mobile live preview, block tree, `.md` + Preflight, 1-click revision approval/rollback). |
| `publisher://design-system/catalog` | `application/json` | Live introspection of all 24 `ContentBlock` JSON schemas, composite section examples, and host CSS theme tokens. |
| `publisher://skills/edw-webmaster` | `text/markdown` | Turnkey AI webmaster operational playbook (`skills/edw-webmaster/SKILL.md`, bundled inside `edw_publisher/skills/edw-webmaster/SKILL.md` and at repository root `skills/edw-webmaster/SKILL.md` for Claude Code, Antigravity, Cursor, and DeepSeek Harness). |
| `publisher://prompts/catalog` | `application/json` | Machine-readable catalog of all 5 editorial workflow playbooks with arguments and rendered templates (for MCP harnesses like DeepSeek Harness that expose `resources/read` via `@deepseek-ai/dsh-mcp-resources`). |

During MCP `initialize`, `edw_publisher.mcp_ext` also registers concise role-aware **`instructions`** (`initialize.result.instructions`, `< 3 KB`), which agent harnesses such as DeepSeek Harness (`@deepseek-ai/dsh-mcp-client`) automatically inject into the model's system prompt.

### Native MCP Prompts (`prompts/list` & `prompts/get`)

| Prompt Name | Arguments (`*` = required) | Editorial Workflow Recipe |
|---|---|---|
| `publisher_compose_landing_page` | `target_path`*, `product_name`*, `goal` | Assemble or modernize a `Page` using typed composite blocks (`feature_cards`, `comparison_table`, `step_timeline`, `video`, `doc_links`, `datamart_embed`), `Preflight 100/100`, and Desktop/Mobile Visual QA. |
| `publisher_onboard_team_member_cv` | `full_name`*, `position`*, `experience_years` | Onboard or update a `Person` profile & print-ready CV with `focal_x`/`focal_y` portrait cropping, competency terms, CV blocks, and `public_reachability` (`Why-404` & `directory_visible`) verification. |
| `publisher_release_news_or_case_study` | `title`*, `layout`, `section_path` | Draft a `Publication`, run System-One `publisher_analyze_draft`, verify `Preflight` + Visual QA, advance FSM transitions, and optionally crosspost to `VK / MAX`. |
| `publisher_surgical_page_edit` | `target`*, `change_request`* | Non-destructive single-block surgery (`publisher_patch_block` / `insert` / `move` / `delete`) with automatic `staged` Shadow Draft revision under `draft_only`. |
| `publisher_portal_geo_and_health_sweep` | `auto_fix` | Low-token (`~500` tokens) portal-wide Graft health & GEO sweep (`publisher_site_health_audit` → targeted `publisher_preflight_check` & Zero-PII remediation). |
