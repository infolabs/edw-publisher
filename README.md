# EDW Publisher (`0.5.0`)

🌐 **English** | **[Русский (README.ru.md)](README.ru.md)**

**EDW Publisher** (`edw-publisher`) is an open-source **Semantic Publishing, Newsroom Workflow, Generative Engine Optimization (GEO), and Governed AI/MCP Editorial Engine** built on **[`django-edw 0.2.0`](https://github.com/infolabs/django-edw)** (`Django>=5.2,<6.2`, Python 3.12+, PostgreSQL 15/16).

Where traditional CMS platforms treat pages and articles as isolated HTML documents with flat tags—and force engineering teams to bolt on external search indices, BI pipelines, social crossposters, CAPTCHA trackers, and custom LLM scrapers—`edw-publisher` builds directly on the **Zero-ETL polymorphic entity, boolean MPTT taxonomy (`OR` / `XOR` / `AND` / `NOT`), and declarative `DataMart` core** of `django-edw`:

1. **Typed Zero-`N+1` Content Blocks, Visual 24-Block Admin Editor & Sandboxed Templates** — 24 validated JSON `ContentBlock` types (including a built-in **visual block editor for all 24 block types** in Django Admin with WYSIWYG formatting, integrated `django-filer` media library picker & uploader, DataMart/Form/Poll selectors, and raw-JSON toggle; `nh3`-sanitized rich text, batch-resolved `data-entity-ref` links that automatically unlink unpublished targets, responsive composite sections `feature_cards` / `comparison_table` / `step_timeline` / `doc_links`, native HTML5 `video` showcase with `9:16` / `16:9` layouts and clickable chapters, embedded `DataMart` facets, KPIs, FAQs, quotes, polls, forms, and structured CV sections) paired with file-based or sandboxed DB `LayoutTemplate` routing (`template_sandbox.py`) and signed live previews.
2. **Newsroom FSM, Expert/Team Profiles & Privacy-First Forms** — a 3-tier editorial state machine (`draft → on_editing → on_approval → published` + `archived`, `EditorialEvent` audit trail, ad-marking `erid` compliance), first-class `Person` entities (authors, speakers, AI agents, and print-ready A4 CV pages with automatic WebP square derivatives), zero-PII HMAC polls, and a built-in Form Designer protected by **WebCrypto SHA-256 Micro-Proof-of-Work** anti-spam without third-party tracking cookies by default.
3. **First-Class GEO (Generative Engine Optimization) & Multi-Channel Syndication** — every published page, article, and person profile automatically exposes a deterministic Markdown mirror (`*.md` and `Accept: text/markdown` with `Vary: Accept`), `/llms.txt` and `/llms-full.txt` indexes, a unified `Schema.org @graph` JSON-LD payload, SSR `.dm-snapshot` + `ItemList` HTML inside React 18/19 DataMarts, a `0..100` GEO Readiness Auditor, RSS/Yandex News/Dzen/Google News feeds, and a transactional two-way **`Site ⇄ VK / MAX`** outbox with anti-echo webhook protection.
4. **Neuro-Symbolic System-One AI Pre-Tagging on `edw.ai` (with Open Weights on Hugging Face), Core-Backed Hybrid RAG Search (`edw.knowledge`) & Governed MCP Editorial Studio** — powered by the core `edw.ai` and `edw.knowledge` engines in `django-edw`, compiling the live `django-edw` term tree into structured System-One classification tasks (`XOR → single choice`, `OR → multi-label`, `quality → score`), shipping open calibrated weights **[`EagerBeager/laya-edw-s1`](https://huggingface.co/EagerBeager/laya-edw-s1)** (`Apache-2.0`, `Safetensors` + `CPU ONNX`) executable via local ONNX/HTTP sidecars or outbound pull-workers (`edw-ai-worker --hf-repo EagerBeager/laya-edw-s1`, zero inbound GPU ports), recording teacher-student distillation traces (`AIDecisionTrace`), routing optimal layouts via `semantic_similar(mode="routing")`, providing an **optional ontology-grounded Hybrid RAG engine (`edw_publisher.knowledge` over `edw.knowledge`)** (`PostgreSQL 16 FTS + pg_trgm` + local `Qwen3-Embedding-0.6B-ONNX` `FP16`/`INT8` or `light` ONNX embeddings + `Anchored Reciprocal Rank Fusion` powering both public `⌘K` / `/search/` site search and agentic retrieval without schema migrations on existing deployments), shipping an **automated Continuous `S1` Distillation Loop & Versioned ONNX Model Registry (`AIModelArtifact`)** (with `GateProfile("publisher_full")` validation and `< 1 s` Double-Buffered Hot-Swap on the pull-worker), and extending `edw-mcp` with **34 `publisher_*` MCP tools** (`50` tools combined with `16` canonical `edw_*` tools including `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset`, `edw_knowledge_search`, and `edw_knowledge_status`, sliceable via role-scoped `EDW_MCP_PROFILE=full|webmaster|journalist|analyst`) plus the interactive **`EDW Publisher Studio` MCP App (`ui://edw-publisher/studio.html`)**, multimodal Desktop/Mobile WebP snapshots (`publisher_visual_snapshot`), granular single-block surgery, `ContentRevision` shadow drafts with 1-tap `/editorial/review/<token>/` messenger approval cards, semantic `<a data-entity-ref>` auto-linking (`publisher_semantic_gardener`), navigation tree management, and deterministic preflight QA governed at runtime by `draft_only` / `allow_publish`.

---

## Live Demo: Voice-to-Production Editorial Workflow (`02:10`)

[![Live AI-Native Editorial Workflow Demo](docs/assets/ai-agent-demo-showcase.webp)](https://infolabs.ru/sozdaem/smi/#live-ai-demo)

> **▶ [Watch Interactive Chaptered Player on infolabs.ru (Zero-Tracker HTML5, No VPN Required)](https://infolabs.ru/sozdaem/smi/#live-ai-demo)**
> <!-- Add external mirrors once uploaded: · **[YouTube](https://youtu.be/...)** · **[VK Video](https://vkvideo.ru/...)** -->

Real documentary walkthrough showing how a product manager assigns a task by **voice message from a smartphone**, and an AI webmaster connected to `edw-publisher` via MCP searches internal CV records, builds structured blocks, coordinates portrait approval, diagnoses a `404` / publish-policy gate, and ships a live profile page:

| Timecode | Episode | `edw-publisher` + MCP Contour in Action |
|---|---|---|
| **`00:00`** | **01 · Voice Task from Smartphone** | Assigning a new team profile publication in natural language from a mobile messenger |
| **`00:14`** | **02 · Knowledge Search & 3 Artifacts** | Gathering source resume, structured Markdown/PDF CV, and typed `Person` fields |
| **`00:36`** | **03 · Layout & Portrait Approval** | Assembling `cv_experience` / `Term` competencies and coordinating WebP photo cropping |
| **`01:10`** | **04 · Live Verification & `404` Check** | Inspecting live `/komanda/` directory state and publish-policy guardrails |
| **`01:34`** | **05 · Root-Cause Diagnosis & Publish** | Resolving visibility state and verifying the live card on the production portal |
| **`01:49`** | **06 · Follow-Up Illustration Task** | Delegating visual asset refinement in the same governed editorial thread |
| **`02:04`** | **07 · Production Outcome** | Live `Person` card + print-ready CV + `100/100` GEO & `Schema.org` markup |

---

## Architecture at a Glance

```mermaid
flowchart LR
    subgraph Core["PostgreSQL 16 + django-edw 0.2.0 (Zero-ETL Core + edw.ai + edw.knowledge)"]
        ENT["Polymorphic Entities · Page · Publication · Person · Layout"]
        TAX["Boolean Term Tree (MPTT) · OR · XOR · AND · NOT · semantic_similar"]
        DM["Declarative DataMarts · Faceted Catalogs · News · Team · /pivot/"]
        S1["Neuro-Symbolic AI edw.ai & Hybrid RAG edw.knowledge · ONNX · Zero-PII"]
        ENT <--> TAX
        TAX --> DM
        ENT & TAX --> S1
    end

    subgraph Pub["edw-publisher 0.5.0"]
        BLK["24 Typed ContentBlocks · nh3 Sanitizer · Batch Entity-Ref"]
        FSM["Editorial FSM & Revisions · Journalist · Editor · Chief · Shadow Drafts"]
        FRM["Form Designer & Polls · WebCrypto PoW · S1 Spam Triage"]
        RAG["Editorial AI & Knowledge Bridge · Layout/erid · 24-Block Chunker · RRF"]
    end

    subgraph Out["Human, Search, Social & AI Consumers"]
        WEB["SSR Web + React 18/19 DataMarts · Hybrid Search ⌘K / /search/"]
        GEO["Native GEO & SEO · llms.txt · *.md · Schema.org @graph · OG"]
        SYN["Syndication & Outbox · RSS · Yandex/Dzen · Google News · VK/MAX"]
        MCP["edw-mcp + MCP App Studio · 16 edw_* (S1 + RAG) + 34 publisher_* Tools"]
    end

    ENT --> BLK & FSM & FRM
    S1 --> FRM & RAG
    DM --> WEB & GEO & MCP
    BLK & FSM --> WEB & GEO & SYN
    RAG --> WEB & MCP
    S1 <--> MCP
    FSM <--> MCP
```

---

## Key Capabilities

| Subsystem | Capabilities |
|---|---|
| **24 Typed `ContentBlock` Types (`edw_publisher.blocks`)** | `rich_text` (`nh3` allowlist sanitizer + trusted `iframe` host check for `rutube`, `vk_video`, `youtube`, `yandex_maps` + batch `data-entity-ref` resolver without `N+1`), `markdown`, `figure`, `gallery`, `file_attachments`, `embed`, `video` (native HTML5 `<video>` with `9:16` split showcase & `16:9` stacked layouts, clickable chapter timeline, and `Schema.org VideoObject` + `Clip`), `metrics_kpi`, `callout`, `datamart_embed` (`data_mart`, `data_mart_no_tree`, `related`, `ssr_list`), `faq`, `lead_form`, `related_incut`, `official_comment`, `expert_quote`, `poll_embed`, `form_embed`, `cv_experience`, `cv_credentials`, `cv_education`, plus responsive composite sections `feature_cards`, `comparison_table`, `step_timeline`, and `doc_links`. Legacy `django-fluent-contents` and `django-page-builder` layouts migrate cleanly via `import_legacy_alder`. |
| **MPTT Page Tree & Sandboxed `LayoutTemplate`** | Hierarchical `PageMixin` (`url_path`, `in_main_menu`, `in_footer`, `is_index`) with file-based layouts or DB-editable Django templates audited by `template_sandbox.py` (blocks dangerous tags/attributes, validates syntax before save, and supports signed live preview across `publication`, `page`, and `person` targets, studio `preview` showcase cards & changelist thumbnails, editorial «Когда применять» usage annotations, `allow_xor_working_terms=True` routing-profile multiselect, and 1-click `S1` routing-profile autotagging). |
| **Newsroom FSM & Regulatory Compliance (`PublicationMixin`)** | `django-fsm-2` workflow (`draft → on_editing → on_approval → published`, plus `archived` and `return_for_revision` with mandatory comments), 3-tier role permissions (`journalist`, `editor`, `editor_in_chief`), `EditorialEvent` immutable log, cryptographic preview tokens (`/preview/<token>/` and `/preview/<token>.md`), `origin_source` tracking, first-class **external/press redirect publications** (`redirect_url` backed by the zero-migration EDW characteristic `entity/publication_wrapper/redirect-url`), and Russian advertising-law fields (`is_advertisement`, `erid`, `advertiser_name`, `advertiser_inn`, `ad_contract_ref`). |
| **`PersonMixin` & Print-Ready Team/Expert CVs** | Unified entity model for editorial authors, quoted experts, service AI agents (`is_ai_agent`), and public team directory cards. Includes experience counters, competency tags via EDW `Term` axes, structured CV blocks, `@media print` A4 PDF layout, and automatic `django-filer` / Pillow WebP square thumbnail normalization (`180 / 240 / 512 px`). |
| **Form Designer, WebCrypto PoW & Local `S1` Triage (`forms_builder`, `ai.form_triage`)** | Admin-configurable `FormDefinition` + `FormField` (`text`, `email`, `phone`, `textarea`, `select`, `checkbox`, `consent`, `date_range`), JSONB `FormSubmission` journal with UTF-8 BOM CSV export, SMTP/webhook delivery with `resend_delivery` and optional `purge_after_delivery`, inline (`form_embed`) or modal (`data-open-form`) rendering, and **multi-layer privacy-first anti-spam + Stage C semantic routing**: one-time signed Redis nonce, minimum fill-time check, honeypot, client **WebCrypto SHA-256 Micro-PoW**, adaptive Yandex SmartCaptcha step-up, plus **Zero-PII local System-One (`S1`) triage**—two-threshold Soft Quarantine (`spam_quarantine` at `P >= 0.80` suppressing SMTP, `[ПРОВЕРИТЬ S1]` prefix in `0.50..0.80`), 4-way intent classification, automatic EDW product/topic subject tags, departmental `routing_rules` (`slug/intent -> email`), and 1-click Admin Active Learning into `AIDecisionTrace`. |
| **First-Class GEO & SEO (`edw_publisher.seo`)** | Single-pass `Schema.org @graph` builder (`Organization`, `WebSite`, `WebPage`, `Article` / `NewsArticle` / `TechArticle`, `FAQPage`, `ProfilePage` + `Person`, `SoftwareApplication`, `BreadcrumbList`), SSR HTML `.dm-snapshot` + `ItemList` JSON-LD inside React DataMart mounts so crawlers and LLMs index dynamic catalogs without executing JS, `/llms.txt`, `/llms-full.txt`, `*.md` mirrors & `Accept: text/markdown` content negotiation (`Vary: Accept`), dynamic `robots.txt` (`allow_search_bots`, `allow_training_bots`), canonical-host analytics counter isolation, **centralized `SiteSettings` portal branding** (`favicon`, `logo`, `logo_inverse`, `og_watermark`, `og_overlay`, `default_og_image` + `{% site_branding %}` template tag + 1-click bridge from `django.contrib.sites.Site` admin + `/media/favicon.ico` & `Organization.logo` sync), **multi-mode Pillow `1200×630` Open Graph cover engine (`og.py`)** for both `Publication` and anchor/section `Page` entities (`photo_overlay` with Filer `subject_location` focal crop, bundled ParaType Cyrillic fonts, RGBA logo watermark, and clean raw-photo separation in `Schema.org Article`; `editorial_card`; `raw_image`; square-crop-safe `1:1` central homepage card; `generate_og_covers` CLI & 1-click Admin rebuild), and a deterministic `0..100` GEO Readiness Auditor. |
| **Multi-Channel Syndication & Two-Way `Site ⇄ VK / MAX` Crossposting** | Configurable `SyndicationFeed` endpoints (`rss2_media`, `yandex_news`, `dzen_channel`, `google_news_sitemap`) scoped to any EDW `DataMart`. Transactional `ExternalPublicationSync` outbox (`publish_crosspost_outbox`) + inbound VK Callback API (`5.199`) and MAX Bot/Channel webhooks with payload hash deduplication and anti-echo suppression. |
| **System-One Local AI on `edw.ai`, Open Weights (`Laya-EDW-S1`), Pull-Worker & Distillation (`edw.ai` + `edw_publisher.ai`)** | Powered by core `edw.ai` in `django-edw`, compiling designated EDW `Term` branches (`EDW_AI['tag_roots']`, MPTT ancestor breadcrumbs, `ATTR_CHARACTERISTIC`, `ATTR_MARK`, `person_tag_roots` for 1-pass calibrated `choice_multi` competency autotagging on `Person` CV profiles, and target-scoped `layout` routing roots for `LayoutTemplate` profile autotagging from usage annotations & DTL code signals—paired with a 1-click live `✨ Авторазметка ИИ (S1)` `ModernEntityAdmin` toolbar button with spinner, progress bar, confidence badges, and 1-click undo, plus **bulk Admin changelist auto-tagging and the `edw_autotag_s1` CLI with `XOR` cohort safety**) and form triage questionnaires into System-One prompts; ships open calibrated weights **[`EagerBeager/laya-edw-s1`](https://huggingface.co/EagerBeager/laya-edw-s1)** (`v0.6.0`, `Apache-2.0`, `322M`, `94.97%` multi-task choice accuracy, `noul_f1 = 0.8577`, `ECE = 0.0278`, `80.56%` agreement / `86.67%` special-format accuracy on urban magazine journalism, `F1 = 1.000` form anti-spam, `CPU QInt8 ONNX p95 = 74.9 ms`; **the dataset is compiled from open-source online media sources**); supports local HTTP/ONNX sidecars and an in-process ONNX runner inside `edw-ai-worker` with SHA-256-verified Hugging Face auto-download (`--hf-repo`, `--prefer-quant-onnx`, `0` inbound ports, `0 MB` GPU VRAM on CPU ONNX), a streaming Zero-PII dataset builder (`edw_publisher.ai.alder_corpus`) & migrated-archive bootstrap exporter (`bootstrap_s1_corpus`), editorial & 1-click form Active-Learning distillation traces (`AIDecisionTrace` across `publication`, `person`, `layout`, and `form_triage`, exported via `edw_export_s1_dataset`), `GateProfile("publisher_full")` validation, and semantic template routing via `django-edw` `semantic_similar(mode="routing")`. |
| **Optional Hybrid RAG & Semantic Knowledge Search (`edw_publisher.knowledge` → `edw.knowledge`)** | Zero-migration domain bridge over `django-edw`'s `edw.knowledge` Hybrid RAG engine (`register_domain_settings_provider`, 24-block `PublisherBlockChunkBuilder`, and live `Zero-Draft-Leak & Zero-PII` visibility filter) on `PostgreSQL 16` (`tsvector` + `pg_trgm` with strict word-boundary uppercase acronym matching + local `Qwen3-Embedding-0.6B-ONNX` `FP16`/`INT8` or `light` ONNX dense vectors served by `edw-publisher-knowledge-serve` / `edw.knowledge.serve` or `edw-ai-worker --embed-model-dir` + `Anchored Reciprocal Rank Fusion`, auto-detecting `pgvector` HNSW with a zero-extension `float16` SIMD fallback): two-stage adaptive relevance cutoff (`>= 55%` of top RRF leader + multi-term lexical anchor & adaptive vector floor), entity-grouped document cards (`1 card = 1 entity` with nested section sub-hits), instant **By Relevance / By Section** view switcher, `10`-per-page pagination on `/search/` and `/search.md` (`top-6` in the `⌘K` header modal), extractive **GEO Answer Capsules**, and both `edw_knowledge_search` / `edw_knowledge_status` and editorial `publisher_knowledge_search` MCP tools. |
| **Governed MCP Editorial Studio (`edw_publisher.mcp_ext`)** | Plugs into `edw-mcp` via `EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext`, adding **34 editorial `publisher_*` tools** (including `publisher_knowledge_search` Hybrid RAG retrieval, `publisher_analyze_draft`, and the dry-run form triage simulator `publisher_manage_form`), **4 MCP resources** (`ui://edw-publisher/studio.html`, `publisher://design-system/catalog`, `publisher://skills/edw-webmaster`, `publisher://prompts/catalog`), **5 native `MCP Prompts`**, automatic **`initialize.instructions`** system-prompt guidance for agent harnesses (DeepSeek Harness, Claude Code, Antigravity), role-scoped **`EDW_MCP_PROFILE`** (`full` / `webmaster` / `journalist` / `analyst`), and a turnkey **`skills/edw-webmaster/SKILL.md` Agent Skill Pack** alongside `django-edw`'s **16 canonical `edw_*` tools** (7 analytical + 4 CRUD + 3 System-One tools `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset` + 2 Hybrid RAG tools `edw_knowledge_search`, `edw_knowledge_status` — **`50` tools** & `5` resources total with Graft token-savings telemetry): multimodal Desktop/Mobile WebP snapshots (`publisher_visual_snapshot`), Zero-Base64 sandboxed streaming `multipart/form-data` Filer uploads (`publisher_attach_media(source_path=...)` via `EDW_MCP_UPLOAD_ROOTS` with `client_sha256` deduplication) & signed draft preview media access (`edw_preview_access`), smart focal-point portrait cropping, `public_reachability` (`Why-404`) diagnostics, 1-tap `/editorial/review/<token>/` messenger approval cards (`publisher_manage_approvals`), semantic `<a data-entity-ref>` auto-linking & fact-drift checks (`publisher_semantic_gardener`), `ContentRevision` shadow drafts, navigation tree management, and portal-wide Graft health sweeps governed by `SiteSettings.mcp_publish_policy` (`draft_only` vs `allow_publish`). |
| **Lightweight Traffic Telemetry (`TelemetryMiddleware`)** | Non-blocking Redis ring-buffer (with automatic direct-DB rollup fallback for Redis-less deployments) flushed into hourly `TelemetryRollup` summaries and 7-day contour histograms on the Editorial Command Center dashboard separating human readers, search crawlers, and AI/LLM bots, plus slow-request ratios (`slow_ms`). |

---

## Open-Source & Commercial CMS Comparison (incl. 1C-Bitrix) & SWOT Analysis

`edw-publisher` is **not** a freeform pixel-canvas builder for one-off promo landing pages, nor a monolithic all-in-one suite that hardwires a retail shopping cart into a newsroom engine. Within the **Composable `django-edw` ecosystem**, it serves as the **semantic content, faceted DataMart, editorial workflow, GEO, and governed MCP Studio layer**—powering **corporate and B2G portals, regional & enterprise media networks, research platforms, and—when paired with `django-edw` commerce & ERP modules—B2B distributor portals and multi-brand e-commerce storefronts** on Python/Django and PostgreSQL.

For the full 16-criterion feature matrix and architectural decision guide, see **[docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md)** (Russian: **[docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md)**).

### 1. Peer Comparison Against Open-Source & Commercial Publishing Engines

| Platform (Stack · License) | Where `edw-publisher` (+ `django-edw`) Wins | Where the Alternative Fits Better |
|---|---|---|
| **Wagtail 7 / 8**<br>*(Python / Django · BSD-3-Clause)* | **Zero-ETL boolean ontology & DataMarts**: native MPTT/DAG `OR/XOR/AND/NOT` facet algebra, server-side 1D/2D `/pivot/` analytics, and `semantic_similar` routing on PostgreSQL without external Elasticsearch sync. Built-in newsroom syndication (`yandex_news`, `dzen`, `google_news`, `erid`), `VK/MAX` outbox, WebCrypto PoW + local S1 form triage, `llms.txt` / `*.md` GEO mirrors, optional PostgreSQL 16 Hybrid RAG search, and 50 governed MCP tools + MCP App Studio out of the box. | **Visual StreamField editorial UX**: polished WYSIWYG page-canvas editing, inline rich-text commenting, split-screen workflow UI, multi-site/i18n translation trees, and a massive agency ecosystem of third-party Django themes and blocks. |
| **Superdesk**<br>*(Python / Angular · **AGPLv3**)* | **Permissive BSD-3-Clause license** (safe for proprietary B2G, enterprise, and commercial SaaS extensions without AGPLv3 network-copyleft exposure), **single-DB simplicity** (PostgreSQL + Redis vs MongoDB + Elasticsearch + Celery cluster), and a **complete public SSR + React DataMart + GEO delivery layer** (Superdesk is a headless newsroom back-office with no public web frontend). | **Wire-agency newsroom operations**: ANML/IPTC NewsML-G2 wire ingestion (Reuters/AFP/AP), real-time collaborative desk planning boards, print-edition slotting, and multi-desk shift scheduling for 100+ reporter wire agencies. |
| **Ghost**<br>*(Node.js · MIT)* | **Polymorphic domain modeling & hierarchical facets**: arbitrary entity types (`Page`, `Publication`, `Person`, custom MDM registries), boolean multi-axis `DataMart` catalogs, 3-tier newsroom FSM (`journalist / editor / chief`), regional media/ad compliance, local System-One AI pre-tagging, and governed MCP CRUD. | **Creator economy & paid newsletters**: turnkey Stripe subscription paywalls, built-in email newsletter broadcasting, member churn analytics, and zero-code consumer blogging themes. |
| **Payload CMS 3 / Strapi 5**<br>*(TypeScript / Node.js · MIT / Open-Core)* | **Unified Python/Django AI & data stack** (no split TS-CMS + Python-ML backend), **free multi-stage FSM workflow & immutable `EditorialEvent` audit log under BSD-3** (Strapi gates multi-stage Review Workflows and Audit Logs behind paid Enterprise/Growth plans), native PostgreSQL boolean ontology/DataMarts, and built-in SSR + GEO + syndication without building a separate Next.js frontend from scratch. | **TypeScript-first headless DX**: full-stack Next.js App Router co-deployment (Payload 3), auto-generated GraphQL/OpenAPI schemas for mobile apps, and React-native admin field customization for JS-only frontend teams. |
| **Drupal (Thunder) / WordPress (Newspack)**<br>*(PHP · GPLv2+)* | **Modern Python 3.12 / Django 6.1 architecture**, strict `nh3`-sanitized JSON blocks (no raw HTML/shortcode injection sprawl), predictable PostgreSQL performance on multi-axis boolean facets (`10³–10⁶` entities without `wp_postmeta` EAV join degradation), native local AI distillation, Hybrid RAG search, and 50 MCP tools. | **No-code plugin & theme marketplace**: tens of thousands of off-the-shelf PHP themes, ad-network widgets, WooCommerce stores, and low-cost shared PHP hosting without Python DevOps. |
| **1C-Bitrix: Site Management**<br>*(PHP / MySQL · **Proprietary Commercial**)* | **Zero multi-site licensing royalties (`BSD-3-Clause`, `$0` across dozens of portals, storefronts & editorial workflows)** with no vendor lock-in or annual renewal fees; **native PostgreSQL boolean MDM `Term` algebra + `DataMart`s & `/pivot/`** instead of EAV InfoBlock property joins (`b_iblock_element_property`) and pre-indexed "Smart Filter" rebuilds; **next-generation two-tier `1C:Enterprise` integration** (transactional `CommerceML 2/3/3.1` + governed agentic catalog-query bridge over live `1C` with role-scoped operational analytics and primary-document validation across Web / Telegram / MAX, replacing flat XML dumps); unified Python 3.12 + local ONNX `System-One` & Hybrid RAG AI, `100/100` GEO (`llms.txt`, `*.md`, `Schema.org @graph`), and 50 governed MCP tools. | **Weekend commodity retail launches on pre-built PHP skins**: single retail shops spun up on turnkey Bitrix Marketplace templates (Aspro, etc.) by commodity PHP integrators with no Python team and no need for complex MDM ontologies, multi-tenant brand scaling, GEO procurement feeds, or governed agentic ERP analytics. |

### 2. SWOT Matrix

| **Strengths (Internal)** | **Weaknesses (Internal)** |
|---|---|
| • **Semantic MDM + Publishing unity**: articles, pages, persons, and domain records share `django-edw`'s boolean taxonomy (`OR/XOR/AND/NOT`), `DataMart` facets, `v0.2` temporal range selectors, `/pivot/` analytics, and IC-weighted `semantic_similar` routing.<br>• **AI, Hybrid RAG & GEO native by design**: deterministic `*.md` mirrors, `Accept: text/markdown`, `/llms.txt`, unified `Schema.org @graph`, SSR DataMart snapshots, `0..100` GEO audit, multi-mode `1200×630` Open Graph cards (`Publication` + `Page`), optional `edw_publisher.knowledge` Hybrid RAG (`FTS + Qwen3-Embedding ONNX + RRF`), and 34+16 MCP tools (`EDW_MCP_PROFILE`) + SEP-1865 MCP App Studio with runtime `draft_only` / `allow_publish` governance.<br>• **Sovereign local AI contour on `edw.ai`**: System-One ONNX/HTTP pre-tagging (articles & `Person` CV profiles) & form anti-spam, batch `edw_s1_classify` co-processor, outbound `edw-ai-worker` (`0` inbound ports, `0 MB` GPU VRAM in CPU ONNX mode), and teacher-student trace export without mandatory cloud LLM dependencies.<br>• **Production media & B2G readiness**: newsroom FSM, `erid` ad-marking (+ S1 preflight check), Yandex/Dzen/Google News feeds, two-way `VK/MAX` outbox, and tracker-free WebCrypto SHA-256 PoW anti-spam.<br>• **Permissive BSD-3-Clause license (`$0` multi-site scaling)** on modern Python 3.12 / Django 6.1. | • **Schema-strict block cards instead of a freeform pixel canvas**: Django Admin includes a native visual editor for all 24 `ContentBlock` types (with WYSIWYG rich text and an integrated `django-filer` media picker, zero manual JSON editing), but intentionally avoids freeform pixel-level drag-and-drop canvases like Tilda/Webflow. **`edw-publisher`'s strategic answer** pairs structured Admin block cards with the **"Conversational Page Studio"** (natural-language assembly of typed sections by an AI webmaster + interactive MCP App `ui://edw-publisher/studio.html`, multimodal Desktop/Mobile WebP snapshots, and staged revisions with 1-click approval).<br>• **Intentional coupling to `django-edw` & PostgreSQL**: cannot be dropped into a MySQL/SQLite micro-blog without materializing `django-edw` models (`Term`, `DataMart`, `Entity`).<br>• **Compact theme ecosystem**: ships clean semantic primitives and reference layouts rather than hundreds of pre-built Marketplace themes.<br>• **Composable separation of publishing & commerce modules**: carts, payment gateways, and `CommerceML` plug in as modular `django-edw` commerce packages (`edw-shop`), while reader paywalls and bulk ESPs integrate externally. |
| **Opportunities (External)** | **Threats (External)** |
| • **Shift from classic SEO to GEO & Agentic Web**: enterprises, research institutes, and media urgently need portals that serve verified machine-readable Markdown/JSON-LD to answer engines while letting internal AI agents draft content safely via MCP.<br>• **Regional media networks & legacy `1C-Bitrix` modernization**: migrating EAV-heavy legacy portals onto a license-free Python/PostgreSQL foundation (powering InfoLabs' next-generation *Network Media Platform* / «Платформа сетевых СМИ») with shared taxonomies and centralized S1 AI pre-tagging.<br>• **Next-generation B2B distribution, multi-brand D2C & governed agentic ERP / `1C` integration**: combining MDM catalogs and `CommerceML 2/3/3.1` with an approved catalog-query gateway over live `1C:Enterprise`, `Product / Offer` GEO surfaces for AI procurement agents, and role-scoped executive/supervisor slices across Web, Telegram, and MAX.<br>• **Active-learning local S1 distillation**: turning routine editorial moderation (tag corrections, form spam labeling) into compact domain-specific ONNX student models inside private contours. | • **Rapid AI commoditization in mainstream CMSs**: Wagtail, Payload, WordPress, and cloud CoPilot in `1C-Bitrix` are adding surface-level AI assistants around traditional document trees.<br>• **Commodity PHP/Bitrix agency & template inertia**: mitigated via dialogue-driven page assembly in `Conversational Page Studio` and turnkey `v1.0` reference `Starter Kits`.<br>• **External platform API volatility**: social and aggregator schemas (VK API, MAX Bot API, Dzen/Yandex feeds, ad-marking rules) evolve frequently and require adapter maintenance.<br>• **Monolith-bloat risk**: mitigated by strict Composable boundaries—`edw-publisher` stays a clean publishing/GEO/MCP core while `edw-shop` and governed `1C` ERP bridges plug in modularly over `django-edw`. |

### 3. Applicability Frame: Sweet Spot vs When NOT to Use

- **Ideal Sweet Spot (`Use edw-publisher when`)**:
  1. **Multi-editorial online media & regional news networks** requiring `journalist → editor → chief` FSM, news aggregator feeds, `VK / MAX` synchronization, `erid` compliance, and fast local AI rubrication across thousands of articles with zero per-site CMS license fees.
  2. **Corporate, scientific, clinical, B2G, and socially oriented NGO portals** where editorial pages coexist with faceted **DataMarts** (project portfolios, software registries, specialist & beneficiary directories, public financial/regulatory report archives, cohort showcases) over `10³ – 10⁶` entities, accessible low-vision modes (`ГОСТ Р 52872`), and non-webmaster conversational operations via MCP / messengers.
  3. **B2B wholesale distributor portals, complex industrial catalogs, and multi-brand D2C storefront networks** paired with `django-edw` commerce modules: contractor-specific pricing matrices, dozens of branded storefronts on one instance (`$0` CMS licensing), `CommerceML 2/3/3.1`, `Product / Offer` GEO mirrors, and governed agentic `1C:Enterprise` catalog queries with role-scoped analytics.
  4. **GEO-first & AI-operated web platforms** where an engineering or editorial team manages content jointly through Django Admin and Claude / Cursor / Antigravity / custom MCP agents under strict `draft_only` or `allow_publish` policies.
- **Honest Non-Goals (`Do NOT use edw-publisher when`)**:
  1. **Single-store commodity retail shops spun up over a weekend on a pre-built PHP Marketplace template with no Python team or MDM/GEO/AI needs** → use **1C-Bitrix** (or **WooCommerce / Shopify**).
  2. **Solo creator blogs with paid memberships & email newsletters** → use **Ghost**.
  3. **Marketing landing pages built visually by non-technical designers without Python developers** → use **Wagtail** (with visual StreamField kits), **Webflow**, or **WordPress**.
  4. **Pure TypeScript/Next.js headless mobile backends with no Python stack** → use **Payload CMS 3**.
  5. **Global wire-agency print + NewsML-G2 intake desks** → use **Superdesk** (if AGPLv3 fits your compliance model).

---

## Production & Open-Source Reference Portals

### 1. Corporate & Product Portal — [infolabs.ru](https://infolabs.ru/)

`edw-publisher` powers the live production corporate and product portal of **InfoLabs** (**[https://infolabs.ru/](https://infolabs.ru/)**) on **Django 6.1 + `django-edw 0.2.0` + PostgreSQL 16 + Redis**:

- **Unified Entity & DataMart Graph**: pages, news/articles, portfolio case studies, media mentions, registry certificates, and team/AI profiles ([https://infolabs.ru/komanda/](https://infolabs.ru/komanda/)) live in a single polymorphic EDW graph with **6 interactive faceted DataMarts** rendered via React 18/19 on the client and backed by SSR `.dm-snapshot` + `ItemList` JSON-LD for zero-JS search/LLM indexing.
- **100% Machine-Readable GEO Surface**:
  - Site-wide LLM discovery index: [https://infolabs.ru/llms.txt](https://infolabs.ru/llms.txt) and [https://infolabs.ru/llms-full.txt](https://infolabs.ru/llms-full.txt)
  - Clean Markdown mirror on every URL (append `.md` or send `Accept: text/markdown`): e.g. [https://infolabs.ru/index.md](https://infolabs.ru/index.md), [https://infolabs.ru/komanda/ai.md](https://infolabs.ru/komanda/ai.md), [https://infolabs.ru/sozdaem/smi/index.md](https://infolabs.ru/sozdaem/smi/index.md)
  - Verified **`100/100` GEO Readiness score** across flagship product pages and team/AI profiles (`Person` + `ProfilePage` + `SoftwareApplication` + `FAQPage` `@graph`).
- **Ontology-Grounded Hybrid RAG & Portal Search (`edw_publisher.knowledge`)**: live semantic & lexical search at [https://infolabs.ru/search/](https://infolabs.ru/search/) (with `/search.md?q=...` GEO mirror and `⌘K` header modal) powered by `PostgreSQL 16 FTS` + a dedicated `Qwen3-Embedding-0.6B-ONNX` INT8 daemon (`Reciprocal Rank Fusion`, two-stage `>= 55%` adaptive relevance cutoff, entity-grouped document cards with **By Relevance / By Section** view switcher, and `10`-per-page pagination).
- **Governed Agentic Webmaster Workflow & Branded Social Cards**: **50 active MCP tools** (`16 edw_*` + `34 publisher_*`, sliceable via role-scoped `EDW_MCP_PROFILE`), **5 MCP resources**, **5 native `MCP Prompts`**, and the interactive **`EDW Publisher Studio` MCP App (`ui://edw-publisher/studio.html`)** enable autonomous content updates, hybrid RAG retrieval (`publisher_knowledge_search`), granular single-block surgery, staged `ContentRevision` shadow drafts with 1-tap `/editorial/review/<token>/` approval cards, semantic `<a data-entity-ref>` auto-linking & S1 missing-facet enrichment (`publisher_semantic_gardener`), batch System-One classification & dry-run form simulation over a zero-inbound-port ONNX pull-worker (`edw_s1_classify`, `0 MB` GPU VRAM), multimodal Desktop/Mobile WebP viewport snapshots (`publisher_visual_snapshot`), focal-point WebP portrait & `1200×630` `photo_overlay` Open Graph cover generation across all case studies and section pages (`SiteSettings` branding + `generate_og_covers`), and deterministic preflight (with S1 `erid` compliance) & portal-wide Graft health audits (`publisher_preflight_check`, `publisher_site_health_audit`) under runtime `SiteSettings.mcp_publish_policy` control.
- **Next-Generation Media Foundation**: serves as the core engine for the modernized **InfoLabs Network Media Platform** ([https://infolabs.ru/sozdaem/smi/](https://infolabs.ru/sozdaem/smi/), Russian Domestic Software Registry No. 4919).

### 2. Full Open-Source NGO Reference Portal — [github.com/infolabs/autism31-site](https://github.com/infolabs/autism31-site) (`BSD-3-Clause`)

For developers and integrators seeking a **complete, cloneable `edw-publisher` implementation**, **[`infolabs/autism31-site`](https://github.com/infolabs/autism31-site)** provides the open-source portal of the regional autism family support NGO **«Синяя птица» ("Bluebird")**:

- **End-to-End Materialization & Editorial Design System**: complete Django 6.1 host application (`EDW_APP_LABEL = "bluebird"`) materializing `Page`, `Publication`, `Person`, `DataMart`, `FormDefinition`, custom file-based layouts, an accessible magazine-style CSS design system (self-hosted `Lora` italic accents, unified responsive photo gallery & lightbox, step timelines, consultation intake workflows, and zero-commission SBP QR + 1-click bank requisite donations), and Docker Compose deployment.
- **Real-World WordPress → `edw-publisher` Migration at Scale**: automated ETL & normalization pipeline migrating a 10-year WordPress archive (**`1,650+` publications**, **`43` `Person` profiles** across multidisciplinary specialists and documentary parent stories, **`44` monthly/annual financial & Ministry of Justice reports**, and **`127` external media mentions** modeled via `Publication.redirect_url`) while preserving legacy URLs through a deterministic `301` redirect map.
- **Inclusive Accessibility (`ГОСТ Р 52872`) & Sensory-Friendly UX**: built-in low-vision accessibility toolbar (`85% – 150%` font scaling, high-contrast `B/W`, `Inverse`, and `Blue` themes persisted in cookies) paired with a 1-click **«Calm Tone» (`Спокойный тон`)** sensory mode that mutes palette saturation and disables canvas/scroll animations for neurodivergent visitors.
- **Co-Hosted Shared Local AI, Branded Open Graph & Non-Webmaster Operations**: demonstrates running multiple `edw-publisher` portals side-by-side on compact hardware while sharing a single CPU ONNX **`Laya-EDW-S1`** pull-worker (used for batch `edw_autotag_s1` rubrication with `XOR` cohort safety and Zero-PII form triage), **`Qwen3-Embedding` Hybrid RAG** search (`⌘K` / `/search/`), and `SiteSettings`-driven `1200×630` `photo_overlay` Open Graph cards across `1,600+` publications and `30` anchor pages, enabling NGO staff without webmaster skills to maintain portal content conversationally via MAX / MCP (`0 MB` GPU VRAM, `$0` CMS licensing).

### 3. Full Open-Source Online Media Reference Portal — [github.com/infolabs/ob-infolabs-site](https://github.com/infolabs/ob-infolabs-site) (`BSD-3-Clause`)

Complementing `autism31-site` (bespoke Swiss CSS + WordPress NGO migration), **[`infolabs/ob-infolabs-site`](https://github.com/infolabs/ob-infolabs-site)** provides the open-source demo portal of the regional digital newspaper **«Открытый Белгород» ("Open Belgorod", [ob.infolabs.ru](https://ob.infolabs.ru/))**:

- **`Bootstrap 5.3` (`MIT`) + Newspaper `CSS Grid` Editorial System (`Zero-Build`)**: demonstrates native integration of `edw-publisher`'s 24 built-in typed blocks and `django-edw` faceted DataMarts with self-hosted **Bootstrap 5.3.3** + a multi-column newspaper grid (`PT Serif` & `Golos Text` `OFL-1.1` local fonts, lead-story + live news wire front page, daily micro-format strips *«Цифра дня» / «Земляк дня» / «Офис дня» / «Рецепт дня»*, *«Точка зрения»* opinion columns, *«Самое читаемое»* rankings, `SiteSettings`-managed newsroom branding & Alder-compatible `photo_overlay` `1200×630` Open Graph covers (`NV1` / `NV2` / `BP1`) for all articles and rubric pages, and `ГОСТ Р 52872` low-vision accessibility persisted in `ob_a11y` cookies).
- **Legacy Alder EDW `3.1.1` (`MySQL 5.7` + `fluent_pages` + `page_builder`) → `edw-publisher 0.5.0` (`PostgreSQL 16`) Migration**: idempotent `import_ob_alder` ETL pipeline migrating **`965` publications** (`913` live articles with `100%` `sitemap.xml` canonical URL parity + `52` editorial drafts), **`39` rubric sections**, **`52` semantic `DataMart`s** across **`203` `Term`s** (preserving all 5 Alder polymorphic ordering modes across REST and SSR), **`13` author/editorial `Person` profiles**, **`6,124` `django-filer` media assets**, inline story incuts (`alder_block_subjects`), scoped `HotTag` glossary links, and **`44` `RedirectNode` `301` redirects**.

---

## Quick Usage Examples

### 1. Querying Markdown Mirrors & GEO Indexes (`Accept: text/markdown`)

```bash
# Site-wide curated LLM index
curl -s https://infolabs.ru/llms.txt

# Deterministic Markdown mirror of any page, publication, or CV profile
curl -s https://infolabs.ru/komanda/ai.md
curl -s -H "Accept: text/markdown" https://infolabs.ru/sozdaem/smi/
```

### 2. Launching the Combined `edw-mcp` + `edw-publisher` MCP Server

```bash
EDW_BASE_URL=https://portal.example.org \
EDW_USER=mcp_editor \
EDW_PASSWORD_FILE=/run/secrets/mcp_editor_password \
EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext \
python -m edw_mcp.server
```

### 3. Running the Outbound System-One Pull-Worker (Auto-Downloading Open Weights from Hugging Face)

```bash
# Auto-download & SHA-256-verify EagerBeager/laya-edw-s1 (0 MB GPU VRAM, 0 inbound network ports)
EDW_SITE_URL=https://portal.example.org \
AI_WORKER_TOKEN="$(cat /run/secrets/ai_worker_token)" \
edw-ai-worker \
  --hf-repo EagerBeager/laya-edw-s1 \
  --poll-seconds 0.7
```

### 4. Developer Toolchain & Static Quality Gate (Astral `uv` + `Ruff` + `ty`)

`pyproject.toml` provides a PEP 735 `[dependency-groups]` `dev` group alongside `ruff.toml` and zonal `ty.toml` (covering `mcp_ext.py`, `knowledge/`, `ai/`, `blocks/`, `forms_builder/`, `syndication/`, `geo/`, `views/`, `admin/`, and `models/`):

```bash
uv sync --group dev
uvx ruff check --no-cache .
uv run ty check
```

---

## Documentation Guides

| Topic | Guide |
|---|---|
| **Installation, Concrete Model Wiring & Settings (`EDW_PUBLISHER`)** | [INSTALL.md](INSTALL.md) |
| **Open-Source & 1C-Bitrix Comparison, 16-Point Matrix, SWOT & Applicability (EN / RU)** | [docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md) · [docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md) |
| **24 ContentBlock JSON Schemas & 34 `publisher_*` (+ 16 Core `edw_*`) MCP Tools Reference** | [docs/mcp-and-blocks-reference.md](docs/mcp-and-blocks-reference.md) |
| **Full Open-Source NGO Reference Portal (`BSD-3-Clause`, WordPress Migration, Bespoke CSS & Accessibility)** | [github.com/infolabs/autism31-site](https://github.com/infolabs/autism31-site) |
| **Full Open-Source Online Media Reference Portal (`BSD-3-Clause`, Alder MySQL → PG16 Migration, Bootstrap 5.3 Newspaper UI)** | [github.com/infolabs/ob-infolabs-site](https://github.com/infolabs/ob-infolabs-site) |
| **Open Calibrated System-One Weights `Laya-EDW-S1` (`Apache-2.0`, `Safetensors` + `ONNX`)** | [huggingface.co/EagerBeager/laya-edw-s1](https://huggingface.co/EagerBeager/laya-edw-s1) |
| **Underlying Semantic MDM & Faceted DataMart Core (`django-edw 0.2.0`)** | [github.com/infolabs/django-edw](https://github.com/infolabs/django-edw) |

---

## Shipped Milestones & Product Roadmap

`edw-publisher`'s guiding architectural principle is **not to rebuild heavy pixel-canvas builders inside Django Admin, but to pair schema-strict visual Admin cards for all 24 `ContentBlock` types with a "Conversational Page Studio"** (natural-language section assembly over MCP, live multimodal viewport preview, and 1-click approval with guaranteed `100/100` GEO Readiness).

### 1. Shipped in `0.1.x` – `0.5.0` (In Production ✓)

| Milestone | Status | Delivered Capabilities in `edw-publisher` |
|---|---|---|
| **`v0.1` · Core, Editorial Dashboard, Visual 24-Block Editor & `100/100` GEO** | **Shipped ✓** | Zero-ETL over `django-edw 0.2.0` (`Page`, `Publication`, `Person`, sandboxed `LayoutTemplate`), full-width Django 6.1 **Editorial Command Center** (`configure_publisher_admin_dashboard` with funnel/GEO/`S1` KPIs, brand logo & favicon), content-first visual editor for all 24 `ContentBlock` types + `django-filer` media picker + live-DOM `S1` autotagging without page reload, 3-tier newsroom FSM + `erid` compliance, `/llms.txt` + `*.md` mirrors + `Schema.org @graph` + `.dm-snapshot`, Yandex/Dzen/Google News feeds, and two-way `Site ⇄ VK / MAX` outbox sync. |
| **`Stage 1–2` · Conversational Page Studio & `SEP-1865` MCP App** | **Shipped ✓** | Atomic single-block surgery (`patch/insert/move/delete`), `ContentRevision` shadow drafts on live entities under `draft_only`, interactive `ui://edw-publisher/studio.html` side-pane App (Desktop / Mobile / Blocks / `.md`), multimodal WebP snapshots (`publisher_visual_snapshot`), portrait `focal_point` cropping, `public_reachability` (`Why-404`) diagnostics, `Preflight` & portal-wide Graft health sweeps, 5 native `MCP Prompts`, and `skills/edw-webmaster/SKILL.md`. |
| **`Stage 3` · Event-Driven Approvals & Semantic Graph Gardener** | **Shipped ✓** | Signed 1-tap `/editorial/review/<token>/` approval cards pushed to HMAC Webhooks / Telegram / MAX (`publisher_manage_approvals`), role-scoped `EDW_MCP_PROFILE` (`full` / `webmaster` / `journalist` / `analyst`, `48` tools + `initialize.instructions`), zero-inbound-port `PullWorkerBackend`, and governed `<a data-entity-ref>` auto-linking with cross-page fact-drift checks (`publisher_semantic_gardener`). |
| **`Stage C` · Local `System-One` Triage & Agent Co-Processor** | **Shipped ✓** | WebCrypto SHA-256 Micro-PoW + two-threshold local `S1` Soft Quarantine & open-world `noul` form routing, 1-click Admin Active Learning into `AIDecisionTrace`, streaming Zero-PII `Laya S1` distillation on information from open-source online media (`94.7%` choice accuracy, `ECE = 0.0128`, `F1 = 1.000` form anti-spam on `0 MB` GPU-VRAM CPU ONNX), batch `edw_s1_classify` MCP co-processor, dry-run form simulator, and `S1` `erid` preflight checks. |
| **`v0.2` · Temporal Range Facet & Chronological DataMart Navigation** | **Shipped ✓** | Non-linear logarithmic dual-thumb period selector with adaptive density histogram (`month` / `quarter` / `year`), 1-click year pills, `7 d. / 30 d. / Year / All` presets, dual layout modes (`sidebar` inside rubricators & horizontal `toolbar` above cards, including sidebarless `DataMart`s), `date_filter` / `date_label` options on `datamart_embed`, and synchronized server-side `.dm-snapshot` + `ItemList` filtering on `?year=` / `?date_from=` / `?date_to=` for GEO crawlers. |
| **`v0.2.1` · Optional Hybrid RAG & Semantic Knowledge Search (`edw_publisher.knowledge`)** | **Shipped ✓** | Optional ontology-grounded Hybrid RAG engine over `PostgreSQL 16` (`Lexical-first` `tsvector` + `pg_trgm` with strict word-boundary uppercase acronym matching + local `Qwen3-Embedding-0.6B-ONNX` INT8 / `light` ONNX embeddings in a shared `edw-publisher-knowledge-serve` daemon + `Reciprocal Rank Fusion`, auto-detecting `pgvector` HNSW with a zero-extension `float16` SIMD fallback): incremental `ContentBlock` chunking with strict `Zero-Draft-Leak & Zero-PII` filtering, two-stage adaptive relevance cutoff (`>= 55%` of top RRF leader + multi-term lexical anchor), entity-grouped document cards with **By Relevance / By Section** view switcher, `10`-per-page pagination on `/search/` and `/search.md` (`top-6` in `⌘K` modal), extractive GEO fact capsules, 1-pass `S1` autotagging for `Person` CVs & `LayoutTemplate` routing profiles (`~350 ms`), and the `publisher_knowledge_search` MCP tool. |
| **`v0.4` · Continuous `S1` Distillation Loop & ONNX Model Registry (`edw.ai.registry`)** | **Shipped ✓** | Automated Continuous Active-Learning Loop over accumulated Gold `AIDecisionTrace` records across all 4 contours (`publication`, `person`, `layout`, `form_triage` with strict `Zero-PII` scrubbing and stratified `Experience Replay` against catastrophic forgetting): automatic `AIJob(kind="distill_train")` scheduling at `SiteSettings.s1_auto_distill_threshold`, isolated background GPU trainer `edw-distill-trainer` (zero inbound ports, zero starvation of live CPU ONNX inference), strict held-out **`RegressionGate`** (`GateProfile("publisher_full")`: `choice_accuracy`, `ECE`, `noul_f1`, `spam_f1 >= 0.97`, `legit_fpr <= 1%`, `portal_gold_agreement`, `max_logit_diff <= 1e-4`), automatic promotion & **`< 1 s` Double-Buffered Hot-Swap** with `SHA-256` verification, Self-Healing Auto-Rollback on load errors, and Django Admin Registry UI. |
| **`v0.5.0` · Core `edw.ai` & `edw.knowledge` Promotion, `Laya-EDW-S1 v0.5.0` Open Weights & Canonical `edw-mcp` Unification** | **Shipped ✓** | Promoted both the Neuro-Symbolic `System-One` engine (`EagerBeager/laya-edw-s1` `v0.5.0`: **dataset compiled from open-source online media sources** — `11,671` Zero-PII records / `92,403` question pairs covering MPTT ancestor paths, `ATTR_CHARACTERISTIC`, `ATTR_MARK`, and `QInt8 ONNX p95 = 79.3 ms`; `BaseAIJob` / `BaseAIDecisionTrace` / `BaseAIModelArtifact`, `OntologyCompiler` v2, `Zero-PII` scrubbers, `edw-ai-worker` / `edw-distill-trainer`, `edw_s1_*`) and the **Ontology-Grounded Hybrid RAG engine (`edw.knowledge`: `BaseKnowledgeChunk`, `Anchored RRF`, `edw.knowledge.serve`, `edw-ai-worker --embed-model-dir`, `edw_knowledge_search` / `edw_knowledge_status`)** directly into core `django-edw` (`16 edw_*` + `34 publisher_*` = `50` tools), while keeping `edw_publisher.knowledge` as a zero-migration 24-block editorial bridge for cross-domain reuse across editorial portals, NGO hubs, and clinical MDM registries. |
| **`v0.6.0` · Editorial Archive Bootstrap Exporter (`bootstrap_s1_corpus`) & Multi-Portal `Laya-EDW-S1 v0.6.0` Open Weights** | **Shipped ✓** | Universal `Zero-PII` published-archive exporter `export_published_corpus_dataset` / `bootstrap_s1_corpus` (automatic filtering of calendar/system facets `added-year/month/day`, `entity`, `view-layout`, `content-shape`, in-memory `Page`-description prompt enrichment, sibling-prioritized balanced `noul` negatives, and idempotent `AIDecisionTrace` Gold seeding) paired with multi-portal distillation of `EagerBeager/laya-edw-s1` `v0.6.0` across urban magazine genres & special formats with `Experience Replay` and `RegressionGate` validation (`94.97%` choice accuracy, `noul_f1 = 0.8577`, `ECE = 0.0278`, urban magazine agreement `53.70% → 80.56%`, `86.67%` special-format accuracy, `F1 = 1.000` form anti-spam, `CPU QInt8 ONNX p95 = 74.9 ms`). |
| **`v0.5.0+` · Centralized `SiteSettings` Portal Branding & Multi-Mode `1200×630` Open Graph Engine (`Publication` + `Page`)** | **Shipped ✓** | Admin-managed portal branding in `SiteSettings` (`favicon`, `logo`, `logo_inverse`, `og_watermark`, `og_overlay`, `default_og_image` + `{% site_branding %}` template tag + 1-click bridge from `django.contrib.sites.Site` admin + `/media/favicon.ico` & `Schema.org Organization.logo` sync + automatic OG cache invalidation on branding changes) paired with a 3-mode `1200×630` Open Graph generator (`photo_overlay` with Filer `subject_location` focal crop, bundled ParaType Cyrillic fonts, Alder `NV1`/`NV2`/`BP1` term compatibility, and clean raw-image preservation in `JSON-LD Article`; `editorial_card`; `raw_image`), automatic & manual anchor `Page` OG cards (with square-crop-safe `1:1` central layout on `/` for messenger chat lists), and `generate_og_covers` CLI / 1-click Admin rebuild. |

### 2. Product Roadmap (`v0.5.x` → `v1.0`)

1. **`v0.5.x` — Extended Personal Data Retention & Form Consent Governance**:
   - Versioned consent-text registries binding every `FormSubmission` to an exact consent revision/hash, scheduled per-form submission retention TTLs (automated purge or PII anonymization after `N` days), and fine-grained per-form / per-department RBAC in Django Admin.
2. **`v0.5.x` — Regional Media Monitoring & `S1` Newsroom Intake Radar**:
   - Pluggable ingestion pipeline for open regional and industry feeds (RSS, public social channels, official press releases) performing near-duplicate story clustering, local `System-One` noise/promo filtering, and ranked editorial pitch queues with 1-click `Publication(status="draft")` scaffolding.
3. **`v0.5.x` — Multi-Portal Media Holding Mode (`Multi-Site Network`)**:
   - Operating networks of regional or vertical publications over a shared PostgreSQL instance and shared/inherited `Term` taxonomies: cross-newsroom story syndication ("pitch to flagship portal"), isolated per-site `SiteSettings`, domains, and social channels backed by a shared pool of `S1` ONNX pull-workers.
4. **`v0.6` — Composable B2B/D2C E-Commerce & Governed Agentic ERP / `1C:Enterprise` Bridge**:
   - Unifying `edw-publisher`'s content & GEO layer (`Schema.org Product / Offer`, expert reviews, technical documentation, and `*.md` product catalogs for AI procurement agents) with `django-edw`'s multi-tenant commerce modules (`edw-shop`, contractor-specific B2B pricing matrices, TTL stock reservations, fiscal receipt compliance, `CommerceML 2/3/3.1`) and a **governed agentic gateway to live `1C:Enterprise`**—an approved catalog-query registry (zero arbitrary `SELECT`s), `SHA-256`-verified scheduled operational slices, deterministic primary-document/requisite validation, and role-scoped analytics across Web portals, Telegram, and MAX.
5. **`v1.0` — PyPI Releases, Turnkey Theme `Starter Kits` & Reproducible GEO/Facet Benchmarks**:
   - Official PyPI packages, turnkey reference theme starter kits (`Corporate / B2G Portal`, `Regional Media Newsroom`, `B2B & R&D Catalog Hub`) with pre-wired block presets and `DataMart` fixtures, plus an automated CI benchmark suite for boolean facet latency and `100/100` GEO compliance.

---

## License

Released under the [BSD-3-Clause License](LICENSE.txt). Copyright (c) 2016–2026, InfoLabs LLC.
