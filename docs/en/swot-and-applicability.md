# Open-Source & Commercial CMS Comparison (incl. 1C-Bitrix), SWOT Analysis & Applicability Boundaries

🌐 **English** | **[Русский](../ru/swot-and-applicability.md)** · **[← Back to README](../../README.md)**

This guide helps software architects, engineering leads, and newsroom CTOs evaluate where **`edw-publisher` + [`django-edw`](https://github.com/infolabs/django-edw)** provides a decisive structural and TCO advantage—and where an alternative open-source or commercial platform is the better tool for the job.

---

## 1. Peer Open-Source & Commercial Reference Set

Publishing and CMS platforms cluster into six distinct architectural families—five leading open-source ecosystems plus the dominant proprietary commercial CMS in the CIS/RF enterprise market (2025–2026 baseline):

1. **Wagtail 7 / 8** *(Python / Django, BSD-3-Clause)* — the flagship Django visual CMS built around `StreamField` page trees and a broad agency ecosystem.
2. **Superdesk** *(Python / Angular, **AGPLv3**)* — an enterprise headless wire-agency newsroom management system developed by Sourcefabric with major national press agencies.
3. **Ghost 5 / 6** *(Node.js, MIT)* — the gold standard for independent creator blogs, paid Stripe memberships, and integrated email newsletters.
4. **Payload CMS 3** *(TypeScript / Next.js, MIT)* and **Strapi 5** *(TypeScript / Node.js, MIT + paid Open-Core Enterprise tiers)* — leading code-first headless CMS frameworks for React/Next.js frontend teams.
5. **Drupal (Thunder distribution)** and **WordPress (Gutenberg / Newspack)** *(PHP, GPLv2+)* — traditional monolithic PHP publishing suites with massive off-the-shelf plugin catalogs.
6. **1C-Bitrix: Site Management** *(PHP / MySQL, **proprietary commercial license**)* — the incumbent proprietary platform across CIS/RF e-commerce, corporate sites, and legacy public-sector portals, against which `edw-publisher` is frequently benchmarked when migrating to license-free Python/PostgreSQL stacks and scaling multi-portal regional media networks.

---

## 2. 16-Criterion Architectural Comparison Matrix

| # | Architectural Criterion | `edw-publisher` + `django-edw` | Wagtail 7 / 8 | Superdesk | Ghost | Payload CMS 3 | Strapi 5 (CE) | Drupal Thunder | 1C-Bitrix |
|---|---|---|---|---|---|---|---|---|---|
| 1 | **Primary Runtime Stack** | Python 3.12 · Django 6.1 · PostgreSQL 16 | Python · Django · PostgreSQL/MySQL | Python (Eve) · Mongo · Elastic · Angular | Node.js · MySQL | TypeScript · Next.js · Postgres/Mongo | TypeScript · Node.js · SQL | PHP 8 · Drupal 10/11 · SQL | PHP 8 · MySQL/MariaDB *(limited Postgres)* |
| 2 | **Core License & Multi-Site Scaling Cost** | **BSD-3-Clause (`$0` per-site licensing)** | **BSD-3-Clause** | **AGPLv3** *(network copyleft)* | MIT | MIT | MIT *(Open-Core)* | GPLv2+ | **Proprietary paid** *(per-tier licenses & annual renewals)* |
| 3 | **Polymorphic Domain Entities & MDM Relations** | **Native (`Entity`, `EntityRelation`)** | Via Django models / Snippets | News items & packages only | No (flat `Post`/`Page`) | JSON/SQL collections | SQL collections | Drupal Entities + Paragraphs | InfoBlocks (`b_iblock_element` EAV) + Highload blocks |
| 4 | **Boolean Taxonomy (`OR/XOR/AND/NOT`) & Faceted DataMarts** | **Native in PostgreSQL (`Term` MPTT + `DataMart` + `v0.2` temporal facet, Zero-ETL)** | Flat `taggit` tags / external Elastic | IPTC categories over Elastic | Flat tags only | Manual SQL/API filters | Manual REST/GraphQL filters | Taxonomy + Facets + Search API | InfoBlock "Smart Filter" *(pre-indexed properties, no `XOR/NOT` boolean algebra)* |
| 5 | **Server-Side 1D/2D Analytical Cross-Tabs (`/pivot/`)** | **Built-in (`XOR` vs `OR` bucket semantics)** | No | No | No | No | No | No (basic SQL Views only) | No (requires external BI export) |
| 6 | **Visual Block Editor & Page Assembly** | Visual 24-type `ContentBlock` Admin editor + Filer media picker + MCP App Studio (`ui://edw-publisher/studio.html`) + template sandbox | **Best-in-class `StreamField` + live preview** | Newsroom story editor | **Best-in-class Koenig block editor** | React block admin builder | Dynamic Zones | Paragraphs + Layout Builder | In-place "Hermitage" mode + Bitrix24 Sites builder |
| 7 | **Newsroom FSM (`journalist → editor → chief`) & Audit Log** | **Built-in (`django-fsm-2` + `EditorialEvent`, free BSD-3)** | Built-in `Workflow` / `Task` moderation | **Industrial multi-desk agency shifts** | Basic roles (`Contributor`..`Owner`) | Drafts + access hooks | **Gated behind paid Enterprise/Growth** | Content Moderation module | Document Workflow module *(paid higher-tier editions only)* |
| 8 | **Turnkey Public SSR Portal + Reactive Catalogs** | **Yes (Django SSR + React 18/19 DataMart)** | Yes (Django SSR) | **No (headless newsroom back-office only)** | Yes (Handlebars SSR) | Via Next.js App Router | **No (headless API only)** | Yes (Twig SSR) | Yes (PHP components + composite HTML cache) |
| 9 | **Native GEO Surface (`llms.txt`, `*.md`, `Accept: text/markdown`, `1200×630` OG)** | **Built-in across all URLs + 3-mode `1200×630` OG (`Publication` + `Page`) + `0..100` GEO Auditor** | Not built-in (requires custom build) | No | No | Not built-in | Not built-in | External contrib modules | Not built-in |
| 10 | **Zero-JS SSR Snapshots Inside Dynamic Faceted Catalogs** | **Built-in (`.dm-snapshot` + `ItemList` JSON-LD)** | Standard SSR pages only | No | Flat post lists only | Custom Next.js implementation | No | Theme/Views dependent | Filter SEF pages without Markdown/LLM `@graph` |
| 11 | **Governed MCP Server (`draft_only` / `allow_publish`)** | **50 tools (`34 publisher_*` + `16 edw_*`, `EDW_MCP_PROFILE`) + MCP App Studio + Graft + RAG** | Community/experimental packages | No | Third-party wrappers | Collection MCP plugin | Third-party wrappers | Experimental contrib modules | No native MCP contour |
| 12 | **Local S1 AI Pre-Tagging, Distillation & Hybrid RAG Search** | **Built-in (ONNX/HTTP S1 + optional Hybrid RAG `Qwen3-Embedding` ONNX + `FTS/RRF` in Postgres 16)** | Cloud LLM plugins (`wagtail-ai` / external Elastic) | External Elastic (lexical only) | Basic client/SQL search | Cloud hooks + external vector setup | Cloud plugins | Search API contrib + external LLMs | Lexical Search module + cloud `BitrixGPT` *(no local vector RAG)* |
| 13 | **Privacy-First Anti-Spam Without Third-Party Cookie Trackers** | **WebCrypto SHA-256 Micro-PoW + local S1 triage + adaptive step-up** | External CAPTCHA packages | No public forms | Built-in signup protection | External integration required | External integration required | Captcha / Antibot contrib modules | Legacy image CAPTCHA or external Marketplace plugins |
| 14 | **News Aggregator Feeds & Ad-Marking (`erid`) Compliance** | **Built-in (`rss2_media`, `yandex_news`, `dzen`, `google_news`, `erid` + S1 QA)** | Basic RSS only | IPTC / NewsML-G2 wire standards | Basic RSS | No | No | Custom/regional contrib modules | Basic RSS/Yandex export; `erid` via third-party Marketplace add-ons |
| 15 | **Two-Way Social Sync (`Site ⇄ VK / MAX`)** | **Transactional Outbox + anti-echo webhooks** | No | Outbound wire/social outputs | Zapier / webhooks | No | No | Separate contrib modules | Paid Marketplace add-ons *(typically one-way posting)* |
| 16 | **E-Commerce, ERP (`1C`) Integration & Reader Paywalls** | **Modular over `django-edw` (`edw-shop` + `CommerceML 2/3/3.1` + governed agentic `1C` catalog-query bridge)**; Paywall/ESP external | External integration | No | **Built-in Paywall (Stripe + Newsletter)** | External integration | External integration | External Commerce/Newsletter modules | Turnkey single-store retail & batch XML `CommerceML` sync with `1C` |

---

## 3. Detailed SWOT Analysis

### Strengths (Internal)

1. **Zero-ETL Unity of Semantic MDM and Publishing (`django-edw`)**:
   - In most CMS architectures, an article, an employee profile, a portfolio case study, and a software certificate live in disconnected tables without shared taxonomy algebra. In `edw-publisher`, every content object is a polymorphic `Entity` classified by a single boolean MPTT `Term` tree (`OR`, `XOR`, `AND`, `NOT`).
   - Any dynamic catalog, news stream, or team showcase is declared as a zero-SQL `DataMart`—instantly serving a faceted React UI, DRF JSON endpoints, 2D analytical `/pivot/` cross-tabs, and IC-weighted `semantic_similar` routing on a single PostgreSQL database.
2. **First-Class Generative Engine Optimization (GEO)**:
   - Discovery is rapidly shifting from traditional search snippets to LLM answer engines and AI research agents. `edw-publisher` treats machine readability as a primary contract: `/llms.txt`, `/llms-full.txt`, clean `*.md` mirrors on every URL, `Accept: text/markdown` HTTP content negotiation (`Vary: Accept`), unified `Schema.org @graph` JSON-LD, SSR `.dm-snapshot` HTML inside React DataMarts, and a deterministic `0..100` GEO Readiness score.
3. **Enterprise-Governed MCP Editorial Workflow & Ontology-Grounded Hybrid RAG (`edw_publisher.knowledge`)**:
   - Combining `16` canonical core `edw_*` tools (7 analytical + 4 CRUD + 3 System-One `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset` + 2 Hybrid RAG `edw_knowledge_search`, `edw_knowledge_status`) with `34` editorial `publisher_*` tools (`50` tools total with role-scoped `EDW_MCP_PROFILE`, including hybrid RAG retrieval via `publisher_knowledge_search` and the dry-run form triage simulator `publisher_manage_form`, `5` MCP resources, `5` native `MCP Prompts`, and the interactive SEP-1865 MCP App `ui://edw-publisher/studio.html`) lets AI agents visually inspect Desktop/Mobile layouts, audit GEO scores, normalize focal-cropped WebP portraits, dispatch 1-tap `/editorial/review/<token>/` approval cards, auto-link `<a data-entity-ref>` mentions, and surgically patch or stage structured blocks without raw SQL or HTML scraping.
   - The optional `edw_publisher.knowledge` engine indexes typed `ContentBlock` sections, `key_facts`, and EDW `Term` facets directly in `PostgreSQL 16` (`tsvector` + `pg_trgm` with strict word-boundary uppercase acronym matching + local `Qwen3-Embedding-0.6B-ONNX` INT8 / `light` ONNX embeddings served by `edw-publisher-knowledge-serve` + `Reciprocal Rank Fusion`), applies a two-stage adaptive relevance cutoff (`>= 55%` of top RRF leader + multi-term lexical anchor), and presents entity-grouped document cards (`1 card = 1 entity` with an instant **By Relevance / By Section** view switcher, `10`-per-page pagination on `/search/` & `/search.md`, and `top-6` in the `⌘K` modal)—powering both zero-draft-leak public search and ~300-token Graft block retrieval for MCP agents without external vector databases.
   - Crucially, `SiteSettings.mcp_publish_policy` (`draft_only` vs `allow_publish`) gives human editors a live runtime kill-switch / permission toggle in Django Admin—solving the governance gap of naive MCP wrappers.
4. **Sovereign Local AI Pre-Tagging & Outbound Pull-Worker**:
   - Automatically compiles live EDW taxonomy folders into structured System-One classification prompts for compact local ONNX/HTTP models.
   - Supports an outbound GPU/CPU pull-worker (`edw-ai-worker` in core `edw.ai`) so private inference servers behind NAT/firewalls never open inbound network ports, while recording teacher-student `AIDecisionTrace` logs for continuous distillation.
5. **Turnkey Media Compliance & Tracker-Free Form Protection**:
   - Ships multi-role newsroom FSM, advertising-law metadata (`erid`), specialized news aggregator feeds, transactional two-way `VK / MAX` synchronization, and WebCrypto SHA-256 Micro-PoW form anti-spam that blocks automated bots without exposing visitors to third-party CAPTCHA tracking cookies.
6. **Permissive `BSD-3-Clause` Licensing & Zero Multi-Site Royalties**:
   - Unlike `Superdesk` (`AGPLv3`), GPL-based PHP platforms, or proprietary **`1C-Bitrix`** (which charges commercial per-tier license and annual renewal fees to unlock document workflows or deploy separate regional instances), `BSD-3-Clause` permits unrestricted commercial, B2G, on-premise, and multi-portal deployments at zero licensing cost on a unified Python/AI stack.

---

### Weaknesses (Internal) & Architectural Mitigations

1. **Schema-Strict Block Cards vs Freeform Pixel-Canvas Builders**:
   - *Reality*: Django Admin includes a full visual editor for all 24 `ContentBlock` types (with WYSIWYG formatting and an integrated `django-filer` media library picker/uploader—zero manual JSON editing), but intentionally enforces structured section schemas and `LayoutTemplate`s rather than a freeform pixel-level canvas like Tilda/Webflow or a real-time multiplayer CRDT editor.
   - *Strategic Thesis & Mitigation (**"Conversational Page Studio"**)*:
     > **Core strategic thesis**: rather than chasing Wagtail or Tilda/Webflow by rebuilding a complex drag-and-drop JS page builder inside Django Admin, `edw-publisher` **inverts the non-technical editor's workflow**—moving from manual mouse-driven block dragging to a **"Conversational Page Studio" (natural-language block assembly by an AI webmaster + live visual preview & 1-click approval)**. This keeps the Django core lean and schema-strict while letting editors ship data-rich pages with guaranteed `GEO 100/100` faster than manual page builders.
     - **Stage 1 (Implemented ✓ — Granular Block Surgery, Shadow Revisions & Deterministic Preflight Linter)**:
       1. *Atomic block operations* (`publisher_patch_block`, `publisher_insert_block`, `publisher_move_block`, `publisher_delete_block`) — surgical single-block updates saving ~90% output tokens with zero risk of clobbering adjacent DataMarts.
       2. *Content revisions & shadow drafts for live pages* (`ContentRevision`, `publisher_list_revisions`, `publisher_rollback_revision`) — under `draft_only`, AI agents safely stage edits to already-live `Page` / `Person` / `Publication` entities with a signed `/preview/<rev_token>/` approval link and 1-click rollback.
       3. *Self-describing design-system catalog & composite section blocks* (`publisher_get_design_system`, MCP resource `publisher://design-system/catalog`, typed `feature_cards`, `comparison_table`, `step_timeline`, `doc_links` blocks) — replacing fragile raw Bootstrap HTML inside `rich_text` with responsive theme-native sections.
       4. *Deterministic preflight QA* (`publisher_preflight_check`) — server-side verification of rendered HTML, media/thumbnail existence and byte budgets, internal link targets, embedded `DataMart` item counts, mobile style hygiene, heading hierarchy, and `100/100` GEO Readiness before publishing.
       5. *Webmaster operational autonomy* (`publisher_search_media` over `django-filer` and `publisher_manage_form` with Zero-PII submission counters).
     - **Stage 2 (Implemented ✓ — Interactive MCP Apps Visual Studio `SEP-1865`, Multimodal Viewport QA & Portal-Wide Graft Governance)**:
       1. *Side-pane & inline interactive studio* `ui://edw-publisher/studio.html` (`text/html;profile=mcp-app`, `publisher_open_studio`) offering live Desktop (`1440px`) / Mobile (`430×932` iPhone 15 Pro Max) / Blocks (drag-and-drop reordering via `publisher_move_block` and quick composite block insertion) / Markdown (`.md` + `Preflight`) tabs and 1-click revision approval or rollback inside MCP-App clients.
       2. *Multimodal viewport snapshots & smart portrait focal cropping* (`publisher_visual_snapshot` returning Desktop `1440×900` & Mobile `430×932` WebP `ImageContent` with DOM `scrollWidth` overflow checks, plus `focal_x` / `focal_y` → `subject_location` in `publisher_attach_media`), eliminating headless visual blindness while keeping the Django web container free of browser binaries.
       3. *Navigation tree management & portal-wide Graft health sweep* (`publisher_manage_navigation` with automatic URL cascade, 301 `legacy_url` preservation, and `Publication.section_path` sync; `publisher_site_health_audit` auditing portal-wide GEO scores, embedded `DataMart`s, Filer media assets, and Zero-PII form delivery health in a single ~500-token call).
       4. *Turnkey Agent Skill Pack, 5 Native `MCP Prompts` & `public_reachability` (`Why-404`) Diagnostics* — shipped across `0.1.0–0.2.1`: `skills/edw-webmaster/SKILL.md` (also served over MCP as `publisher://skills/edw-webmaster`), 5 parameterized `prompts/list` / `prompts/get` playbooks (`publisher_compose_landing_page`, `publisher_onboard_team_member_cv`, `publisher_release_news_or_case_study`, `publisher_surgical_page_edit`, `publisher_portal_geo_and_health_sweep`), and deterministic `public_reachability` payloads across all read/write/preflight responses (`anonymous_http_status: 200 | 404`, exact `reasons`, pending `staged` revision detection, and `recommended_share_url`).
     - **Stage 3 (Implemented ✓ — Event-Driven Messenger Approvals, Role-Scoped MCP Profiles, Live `S1` Pull-Worker Bridge & Semantic Graph Gardener)**:
       1. *Event-driven messenger approval cards & 1-tap review UI (`edw_publisher/approvals.py`, `/editorial/review/<token>/`, `publisher_manage_approvals`)* — automatic outbound notifications to HMAC-signed JSON Webhooks (DSH / Matrix / Slack), Telegram Bot API (inline buttons), and MAX Bot API whenever a `staged` Shadow Draft is created, paired with a mobile-first 1-tap review card (`/editorial/review/<token>/`, `GET`-idempotent for messenger link-preview bots, CSRF-protected `POST` **Approve / Return with Comment**).
       2. *Role-scoped MCP tool profiles (`EDW_MCP_PROFILE=full | journalist | webmaster | analyst` & `EDW_MCP_TOOLS_ALLOWLIST`)* — dynamic toolset projection and JSON-RPC `tools/call` boundary enforcement (`full`: all `48` tools; `webmaster`: `40` studio, RAG & layout tools; `journalist`: `16` newsroom tools; `analyst`: `18` strictly read-only BI, RAG, S1, GEO & audit tools, saving `~70%` input schema tokens).
       3. *Live zero-inbound-port `PullWorkerBackend` & Semantic Graph Gardener (`PullWorkerBackend`, `edw_publisher/gardener.py`, `publisher_semantic_gardener`)* — synchronous `publisher_analyze_draft` calls transparently bridge over `AIJob` to an active outbound System-One ONNX pull-worker (`0` inbound GPU ports, Redis heartbeat detection, instant `StubBackend` fallback when offline), while `publisher_semantic_gardener` discovers unlinked entity mentions, injects `<a data-entity-ref="ID">` links governed by `ContentRevision`, flags dead entity references, and detects cross-page numeric/fact drift.
     - **Stage C (Implemented ✓ — Local `System-One` Form Anti-Spam, Semantic Lead Routing, 1-Click Active Learning, Zero-PII Distillation & MCP `S1` Co-Processor)**:
       1. *Two-threshold S1 Soft Quarantine & semantic form routing (`edw_publisher/ai/form_triage.py`, `forms_builder.py`, `routing_rules`)* — behind the client WebCrypto SHA-256 Micro-PoW gate, validated submissions are scrubbed in memory (`[EMAIL]`, `[PHONE]`, `[URL:domain]`) and evaluated across a 4-axis local S1 questionnaire (`spam_class`, `intent`, `priority_quality`, and live EDW taxonomy branches): `P(spam) >= 0.80` enters `FormSubmission(status="spam_quarantine")` **without firing SMTP/Webhooks**, `0.50 <= P(spam) < 0.80` delivers with a `[ПРОВЕРИТЬ S1]` review flag, and clean inquiries receive structured subject tags (e.g. `[Запрос внедрения · ОСК · Приоритет: высокий]`) and route to departmental recipients via `routing_rules` (`slug/intent -> email`).
       2. *1-click Zero-PII Active Learning in Django Admin (`rehabilitate_deliver_and_train_s1`, `quarantine_spam_and_train_s1`)* — editors rehabilitate false positives (triggering immediate SMTP delivery) or quarantine missed spam in one click, recording strictly anonymized `AIDecisionTrace(trace_kind="form_triage")` gold examples exported directly via `edw_export_s1_dataset`.
       3. *Streaming Zero-PII dataset builder & verified `Laya S1` distillation (`edw_publisher/ai/alder_corpus.py`, **dataset compiled from open-source online media sources**)* — compiles multi-task System-One JSONL training pairs (`11,671` records / `92,403` question pairs with MPTT ancestor breadcrumbs, `ATTR_CHARACTERISTIC`, and `ATTR_MARK` supervision) with strict Zero-PII redaction. Distilling `Laya S1` (`v0.5.0`) achieved **`94.14%`** multi-portal `choice` accuracy (`94.86%` & `ECE = 0.0131` on the regional media benchmark), **`noul_f1 = 0.8542`**, and **`F1 = 1.000`** (`0.0%` false-positive rate on legitimate B2B leads, `CPU QInt8 ONNX p95 = 79.3 ms`) inside a `0 MB` GPU-VRAM CPU ONNX pull-worker.
       4. *Cognitive `S1` Co-Processor for MCP Agents (`edw.ai.coprocessor`, canonical `edw_s1_classify`)* — batch Zero-PII classification across up to 25 entities or external snippets (+ `custom_questions`), dry-run form triage simulation via `publisher_manage_form(action="simulate")`, neural `erid` ad-marking checks inside `publisher_preflight_check`, and missing-facet discovery/enrichment in `publisher_semantic_gardener`.
     - **Releases `v0.4` – `v0.5.0` (Implemented ✓ — Continuous `S1` Distillation Loop, Core `edw.ai` Promotion & Versioned ONNX Model Registry `AIModelArtifact` with `RegressionGate` & `< 1 s` Hot-Swap)**:
       - generalized System-One directly into core `django-edw` (`edw.ai`), automatic `AIJob(kind="distill_train")` scheduling once unconsumed Gold traces across all 4 contours (`publication`, `person`, `layout`, `form_triage`, scrubbed Zero-PII and mixed with stratified `Experience Replay`) reach `SiteSettings.s1_auto_distill_threshold`, isolated GPU trainer `edw-distill-trainer` (zero inbound ports), strict held-out `RegressionGate` (`GateProfile("publisher_full")`: `choice_accuracy`, `ECE`, `noul_f1`, `spam_f1 >= 0.97`, `legit_fpr <= 1%`, `max_logit_diff <= 1e-4`), automatic promotion & `< 1 s` Double-Buffered Hot-Swap with `SHA-256` verification, Self-Healing Auto-Rollback on load errors, and canonical `edw_manage_s1_models` (`14 edw_*` + `34 publisher_*` = `48` MCP tools total without duplicate aliases).
2. **Deliberate Coupling to `django-edw` and PostgreSQL**:
   - *Reality*: Relies on PostgreSQL 15/16 (`JSONField`, indexes, `NOT EXISTS` De Morgan anti-joins) and materialized `django-edw` models (`Entity`, `Term`, `DataMart`). It cannot be used as a lightweight SQLite/MySQL blog app.
   - *Mitigation*: Clear architectural positioning—use `edw-publisher` when `django-edw` + PostgreSQL is the primary operational data core.
3. **Focused Theme Ecosystem**:
   - *Reality*: Ships clean semantic HTML/JSON-LD primitives and reference templates rather than a marketplace of hundreds of consumer themes.
   - *Mitigation*: Clean separation between block schemas (`blocks/`), structured metadata (`seo/`), and presentation layouts (`TEMPLATE_DIRS_PREFIX` + `LayoutTemplate`) allows rapid adaptation to custom design systems—demonstrated by the corporate portal [infolabs.ru](https://infolabs.ru/) and two **full open-source reference portals (`BSD-3-Clause`)**: the NGO portal **[`infolabs/autism31-site`](https://github.com/infolabs/autism31-site)** (bespoke magazine CSS, unified photo gallery & lightbox, `ГОСТ Р 52872` low-vision accessibility, and sensory-friendly «Calm Tone» mode) and the regional digital newspaper **[`infolabs/ob-infolabs-site`](https://github.com/infolabs/ob-infolabs-site)** (`Bootstrap 5.3` + multi-column newspaper `CSS Grid`, 52 semantic DataMarts, and Alder `MySQL` → `PostgreSQL 16` migration).
4. **Modular Separation of Publishing Core and Commerce Layer (`Composable Commerce`) + External Paywall/ESP**:
   - *Reality*: Shopping carts, payment gateways, and ERP sync are deliberately kept out of the base `edw-publisher` package (so newsroom and B2G portals stay lean), as are creator paywalls (`Ghost`) and bulk newsletter ESPs.
   - *Mitigation*: E-commerce and ERP integration plug in **modularly over the same `django-edw` MDM core**—combining production-proven `edw-shop` / `CommerceML 2 / 3 / 3.1` exchange services (B2B distributor pricing matrices, multi-tenant storefronts, TTL stock reservations, fiscal receipt gateways) with a governed agentic `1C:Enterprise` catalog-query bridge.

---

### Opportunities (External)

1. **Rising Demand for GEO-Ready Corporate, Scientific, and Public-Sector Portals**:
   - Organizations increasingly require portals that serve verified, structured facts (`*.md` + `Schema.org @graph`) to external and internal AI assistants without hallucination-inducing HTML noise.
2. **Multi-Portal Regional Media Networks, NGO Portals & Migration Off Legacy `1C-Bitrix` / `WordPress` Monoliths**:
   - Replacing EAV-bottlenecked PHP portals (`b_iblock_element_property`, `wp_postmeta`)—as demonstrated in the open-source 10-year WordPress migration reference **[`infolabs/autism31-site`](https://github.com/infolabs/autism31-site)** (`1,650+` publications, specialist & transparency report DataMarts, deterministic `301` legacy URL preservation, and shared co-hosted CPU ONNX AI)—and running dozens of regional newsrooms or public-interest portals (such as the next-generation InfoLabs *Network Media Platform*) without annual commercial CMS renewals, over shared taxonomy conventions, conversational `VK / MAX` operations, and centralized local S1 ONNX pre-tagging workers.
3. **Next-Generation B2B Distribution, Multi-Brand D2C & Governed Agentic ERP / `1C:Enterprise` Integration**:
   - Moving far beyond `1C-Bitrix`'s flat XML `CommerceML` dumps: pairing `django-edw` + `edw-publisher` (`Schema.org Product / Offer` & `*.md` product catalogs for AI procurement agents, contractor-specific B2B pricing matrices, license-free multi-tenant storefronts, and `CommerceML 2/3/3.1` sync) with a **governed agentic ERP contour over live `1C:Enterprise`**—an approved catalog-query registry (Graft-style, zero arbitrary `SELECT`s and zero exposed DB credentials), `SHA-256`-verified scheduled operational slices, deterministic primary-document/tax-ID validation + local CPU OCR, and strict role-scoped analytics delivered across Web portals, Telegram, and MAX.
4. **Privacy-Preserving Active Learning on Editorial & Form Streams (Shipped in Stage C)**:
   - Unifying editorial rubric traces and 1-click `FormSubmission` triage moderation inside `AIDecisionTrace`—bootstrapped via Zero-PII distillation on information from open-source online media (`alder_corpus.py`)—lets regulated organizations continuously refine calibrated local ONNX S1 classifiers with zero PII exposure.

---

### Threats (External) & Risk Management

1. **Rapid AI/MCP Plugin Proliferation in Mainstream CMSs (incl. cloud CoPilot in `1C-Bitrix`)**:
   - *Mitigation*: Double down on deep structural differentiators that thin plugins cannot replicate—**Zero-ETL boolean MPTT/DAG DataMarts, `/pivot/` analytics, IC-weighted `semantic_similar` routing, ontology-grounded PostgreSQL 16 Hybrid RAG (`edw_publisher.knowledge`), the `edw_s1_classify` MCP co-processor, governed ERP/`1C` catalog queries, and local S1 teacher-student distillation in `edw.ai`**.
2. **Market Inertia Around Commodity `1C-Bitrix` Integrators & Turnkey Marketplace Skins**:
   - *Mitigation*: Lower adoption friction through dialogue-driven page assembly in **Conversational Page Studio** (`48` MCP tools + visual 24-block Admin editor) and ship turnkey reference **Starter Kits** (`Corporate / B2G`, `Regional Media Newsroom`, `B2B & R&D Catalog Hub`) on the `v1.0` roadmap.
3. **External Social & Aggregator API Churn (`VK`, `MAX`, news feeds)**:
   - *Mitigation*: Isolate external protocols behind idempotent `ExternalPublicationSync` outbox adapters and `SyndicationFeed` formatters with `dry_run` verification.
4. **Monolith Bloat Risk**:
   - *Mitigation*: Preserve strict **Composable Architecture** boundaries—keep `edw-publisher` focused on content, DataMarts, newsroom FSM, GEO, and MCP Studio while composing e-commerce (`edw-shop`, `CommerceML 2/3/3.1`) and governed `1C` ERP bridges as modular packages over `django-edw`.

---

## 4. Architectural Decision Tree

```mermaid
flowchart TD
    Q1{"Do you need faceted DataMarts, MDM ontology,\nnewsroom FSM, B2B / multi-brand commerce with ERP/1C,\nnative GEO (*.md / llms.txt), or governed MCP on Python + PostgreSQL?"}
    Q1 -- "Yes" --> WIN["Choose edw-publisher + django-edw (+ edw-shop / Governed 1C Bridge)\n(Media networks, B2G, NGOs & foundations, B2B distributors, multi-brand e-commerce,\nresearch & corporate portals)"]
    Q1 -- "No" --> Q_BX{"Do you need a single commodity retail shop\non an off-the-shelf Bitrix Marketplace PHP template\nwith no Python team or custom MDM/AI needs?"}
    Q_BX -- "Yes" --> BITRIX["Choose 1C-Bitrix: Site Management\n(turnkey PHP storefront template)"]
    Q_BX -- "No" --> Q2{"Is the primary goal a creator blog\nwith Stripe paywalls & email newsletters?"}
    Q2 -- "Yes" --> GHOST["Choose Ghost (Node.js)"]
    Q2 -- "No" --> Q3{"Is your team 100% TypeScript / Next.js\nbuilding a pure headless backend?"}
    Q3 -- "Yes" --> PAYLOAD["Choose Payload CMS 3"]
    Q3 -- "No" --> Q4{"Large wire agency ingesting IPTC NewsML-G2\nwhere AGPLv3 is acceptable?"}
    Q4 -- "Yes" --> SD["Choose Superdesk"]
    Q4 -- "No" --> WAG["For visual Django landing pages — Wagtail;\nfor shared PHP hosting & free themes — WordPress / Drupal"]
```

### Summary of Applicability Boundaries

- **Choose `edw-publisher` (+ the `django-edw` ecosystem)** when your portal is a **living knowledge graph, multi-role newsroom, public-interest / NGO hub, competency registry, or high-complexity B2B/multi-brand product platform**: hundreds to hundreds of thousands of typed entities, intersecting boolean facets, built-in low-vision accessibility and non-webmaster conversational updates over MCP / messengers, multi-tenant or distributor storefronts with zero per-site CMS royalties, two-tier ERP/`1C` integration (`CommerceML 2/3/3.1` + governed agentic catalog queries with role-scoped delivery), sovereign local AI, `100/100` GEO machine readability, and agentic MCP operations.
- **Choose an alternative** when you need a single off-the-shelf retail shop built over a weekend on a PHP Marketplace skin with no Python team (`1C-Bitrix`), a no-code visual landing-page builder for non-technical marketers (`Wagtail` / `Webflow` / `WordPress`), or a solo creator newsletter with built-in Stripe billing (`Ghost`).
