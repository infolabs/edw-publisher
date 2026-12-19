# EDW Publisher (`0.1.0`)

🌐 **English** | **[Русский (README.ru.md)](README.ru.md)**

**EDW Publisher** (`edw-publisher`) is an open-source **Semantic Publishing, Newsroom Workflow, Generative Engine Optimization (GEO), and Governed AI/MCP Editorial Engine** built on **[`django-edw 0.2.0`](https://github.com/infolabs/django-edw)** (`Django>=5.2,<6.2`, Python 3.12+, PostgreSQL 15/16).

Where traditional CMS platforms treat pages and articles as isolated HTML documents with flat tags—and force engineering teams to bolt on external search indices, BI pipelines, social crossposters, CAPTCHA trackers, and custom LLM scrapers—`edw-publisher` builds directly on the **Zero-ETL polymorphic entity, boolean MPTT taxonomy (`OR` / `XOR` / `AND` / `NOT`), and declarative `DataMart` core** of `django-edw`:

1. **Typed Zero-`N+1` Content Blocks, Visual 24-Block Admin Editor & Sandboxed Templates** — 24 validated JSON `ContentBlock` types (including a built-in **visual block editor for all 24 block types** in Django Admin with WYSIWYG formatting, integrated `django-filer` media library picker & uploader, DataMart/Form/Poll selectors, and raw-JSON toggle; `nh3`-sanitized rich text, batch-resolved `data-entity-ref` links that automatically unlink unpublished targets, responsive composite sections `feature_cards` / `comparison_table` / `step_timeline` / `doc_links`, native HTML5 `video` showcase with `9:16` / `16:9` layouts and clickable chapters, embedded `DataMart` facets, KPIs, FAQs, quotes, polls, forms, and structured CV sections) paired with file-based or sandboxed DB `LayoutTemplate` routing (`template_sandbox.py`) and signed live previews.
2. **Newsroom FSM, Expert/Team Profiles & Privacy-First Forms** — a 3-tier editorial state machine (`draft → on_editing → on_approval → published` + `archived`, `EditorialEvent` audit trail, ad-marking `erid` compliance), first-class `Person` entities (authors, speakers, AI agents, and print-ready A4 CV pages with automatic WebP square derivatives), zero-PII HMAC polls, and a built-in Form Designer protected by **WebCrypto SHA-256 Micro-Proof-of-Work** anti-spam without third-party tracking cookies by default.
3. **First-Class GEO (Generative Engine Optimization) & Multi-Channel Syndication** — every published page, article, and person profile automatically exposes a deterministic Markdown mirror (`*.md` and `Accept: text/markdown` with `Vary: Accept`), `/llms.txt` and `/llms-full.txt` indexes, a unified `Schema.org @graph` JSON-LD payload, SSR `.dm-snapshot` + `ItemList` HTML inside React 18 DataMarts, a `0..100` GEO Readiness Auditor, RSS/Yandex News/Dzen/Google News feeds, and a transactional two-way **`Site ⇄ VK / MAX`** outbox with anti-echo webhook protection.
4. **Local System-One AI Pre-Tagging & Governed MCP Editorial Studio** — compiles the live `django-edw` term tree into structured System-One classification tasks (`XOR → single choice`, `OR → multi-label`, `quality → score`) executable via local ONNX/HTTP sidecars or outbound pull-workers (`edw-publisher-ai-worker`, zero inbound GPU ports), records teacher-student distillation traces (`AIDecisionTrace`), routes optimal layouts via `semantic_similar(mode="routing")`, and extends `edw-mcp` with **35 `publisher_*` MCP tools** (46 tools combined with `django-edw`, sliceable via role-scoped `EDW_MCP_PROFILE=full|webmaster|journalist|analyst`) plus the interactive **`EDW Publisher Studio` MCP App (`ui://edw-publisher/studio.html`)**, multimodal Desktop/Mobile WebP snapshots (`publisher_visual_snapshot`), granular single-block surgery, `ContentRevision` shadow drafts with 1-tap `/editorial/review/<token>/` messenger approval cards, semantic `<a data-entity-ref>` auto-linking (`publisher_semantic_gardener`), navigation tree management, and deterministic preflight QA governed at runtime by `draft_only` / `allow_publish`.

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
    subgraph Core["PostgreSQL 16 + django-edw 0.2.0 (Zero-ETL Core)"]
        ENT["Polymorphic Entities\nPage · Publication · Person · Layout"]
        TAX["Boolean Term Tree (MPTT)\nOR · XOR · AND · NOT"]
        DM["Declarative DataMarts\nFaceted Catalogs · News · Team"]
        ENT <--> TAX
        TAX --> DM
    end

    subgraph Pub["edw-publisher 0.1.0"]
        BLK["24 Typed ContentBlocks\nnh3 Sanitizer · Batch Entity-Ref"]
        FSM["Editorial FSM & Revisions\nJournalist · Editor · Chief · Shadow Drafts"]
        FRM["Form Designer & Polls\nWebCrypto SHA-256 Micro-PoW"]
        AI["System-One AI & Pull-Worker\nPre-Tagging · Routing · Distillation"]
    end

    subgraph Out["Human, Search, Social & AI Consumers"]
        WEB["SSR Web + React 18 DataMarts\n+ Sandboxed DB Templates"]
        GEO["Native GEO & SEO\nllms.txt · *.md · Schema.org @graph · OG"]
        SYN["Syndication & Outbox\nRSS · Yandex/Dzen · Google News · VK/MAX"]
        MCP["edw-mcp + MCP App Studio\n35 publisher_* + 11 edw_* Tools"]
    end

    ENT --> BLK & FSM & FRM & AI
    DM --> WEB & GEO & MCP
    BLK & FSM --> WEB & GEO & SYN
    AI <--> MCP
    FSM <--> MCP
```

---

## Key Capabilities

| Subsystem | Capabilities |
|---|---|
| **24 Typed `ContentBlock` Types (`edw_publisher.blocks`)** | `rich_text` (`nh3` allowlist sanitizer + trusted `iframe` host check for `rutube`, `vk_video`, `youtube`, `yandex_maps` + batch `data-entity-ref` resolver without `N+1`), `markdown`, `figure`, `gallery`, `file_attachments`, `embed`, `video` (native HTML5 `<video>` with `9:16` split showcase & `16:9` stacked layouts, clickable chapter timeline, and `Schema.org VideoObject` + `Clip`), `metrics_kpi`, `callout`, `datamart_embed` (`data_mart`, `data_mart_no_tree`, `related`, `ssr_list`), `faq`, `lead_form`, `related_incut`, `official_comment`, `expert_quote`, `poll_embed`, `form_embed`, `cv_experience`, `cv_credentials`, `cv_education`, plus responsive composite sections `feature_cards`, `comparison_table`, `step_timeline`, and `doc_links`. Legacy `django-fluent-contents` and `django-page-builder` layouts migrate cleanly via `import_legacy_alder`. |
| **MPTT Page Tree & Sandboxed `LayoutTemplate`** | Hierarchical `PageMixin` (`url_path`, `in_main_menu`, `in_footer`, `is_index`) with file-based layouts or DB-editable Django templates audited by `template_sandbox.py` (blocks dangerous tags/attributes, validates syntax before save, and supports signed live preview). |
| **Newsroom FSM & Regulatory Compliance (`PublicationMixin`)** | `django-fsm-2` workflow (`draft → on_editing → on_approval → published`, plus `archived` and `return_for_revision` with mandatory comments), 3-tier role permissions (`journalist`, `editor`, `editor_in_chief`), `EditorialEvent` immutable log, cryptographic preview tokens (`/preview/<token>/` and `/preview/<token>.md`), `origin_source` tracking, and Russian advertising-law fields (`is_advertisement`, `erid`, `advertiser_name`, `advertiser_inn`, `ad_contract_ref`). |
| **`PersonMixin` & Print-Ready Team/Expert CVs** | Unified entity model for editorial authors, quoted experts, service AI agents (`is_ai_agent`), and public team directory cards. Includes experience counters, competency tags via EDW `Term` axes, structured CV blocks, `@media print` A4 PDF layout, and automatic `django-filer` / Pillow WebP square thumbnail normalization (`180 / 240 / 512 px`). |
| **Form Designer, WebCrypto PoW & Local `S1` Triage (`forms_builder`, `ai.form_triage`)** | Admin-configurable `FormDefinition` + `FormField` (`text`, `email`, `phone`, `textarea`, `select`, `checkbox`, `consent`, `date_range`), JSONB `FormSubmission` journal with UTF-8 BOM CSV export, SMTP/webhook delivery with `resend_delivery` and optional `purge_after_delivery`, inline (`form_embed`) or modal (`data-open-form`) rendering, and **multi-layer privacy-first anti-spam + Stage C semantic routing**: one-time signed Redis nonce, minimum fill-time check, honeypot, client **WebCrypto SHA-256 Micro-PoW**, adaptive Yandex SmartCaptcha step-up, plus **Zero-PII local System-One (`S1`) triage**—two-threshold Soft Quarantine (`spam_quarantine` at `P >= 0.80` suppressing SMTP, `[ПРОВЕРИТЬ S1]` prefix in `0.50..0.80`), 4-way intent classification, automatic EDW product/topic subject tags, departmental `routing_rules` (`slug/intent -> email`), and 1-click Admin Active Learning into `AIDecisionTrace`. |
| **First-Class GEO & SEO (`edw_publisher.seo`)** | Single-pass `Schema.org @graph` builder (`Organization`, `WebSite`, `WebPage`, `Article` / `NewsArticle` / `TechArticle`, `FAQPage`, `ProfilePage` + `Person`, `SoftwareApplication`, `BreadcrumbList`), SSR HTML `.dm-snapshot` + `ItemList` JSON-LD inside React DataMart mounts so crawlers and LLMs index dynamic catalogs without executing JS, `/llms.txt`, `/llms-full.txt`, `*.md` mirrors & `Accept: text/markdown` content negotiation (`Vary: Accept`), dynamic `robots.txt` (`allow_search_bots`, `allow_training_bots`), canonical-host analytics counter isolation, Pillow `1200×630` branded OG covers (`og.py`), and a deterministic `0..100` GEO Readiness Auditor. |
| **Multi-Channel Syndication & Two-Way `Site ⇄ VK / MAX` Crossposting** | Configurable `SyndicationFeed` endpoints (`rss2_media`, `yandex_news`, `dzen_channel`, `google_news_sitemap`) scoped to any EDW `DataMart`. Transactional `ExternalPublicationSync` outbox (`publish_crosspost_outbox`) + inbound VK Callback API (`5.199`) and MAX Bot/Channel webhooks with payload hash deduplication and anti-echo suppression. |
| **System-One Local AI, Pull-Worker & Teacher-Student Distillation (`edw_publisher.ai`)** | Compiles designated EDW `Term` branches (`AI.tag_roots`) and form triage questionnaires into System-One prompts; supports local HTTP/ONNX sidecars and an in-process ONNX runner inside the outbound pull-worker (`edw-publisher-ai-worker`, `0` inbound ports, `0 MB` GPU VRAM on CPU ONNX), a streaming Zero-PII dataset builder (`edw_publisher.ai.alder_corpus`, validated on information from open-source online media: `94.7%` held-out choice accuracy, `ECE = 0.0128`, `F1 = 1.000` form anti-spam), editorial & 1-click form Active-Learning distillation traces (`AIDecisionTrace`, `publisher_export_training_dataset`), and semantic template routing via `django-edw` `semantic_similar(mode="routing")`. |
| **Governed MCP Editorial Studio (`edw_publisher.mcp_ext`)** | Plugs into `edw-mcp` via `EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext`, adding **35 `publisher_*` tools** (including the batch `publisher_s1_classify` System-One co-processor & dry-run form triage simulator), **4 MCP resources** (`ui://edw-publisher/studio.html`, `publisher://design-system/catalog`, `publisher://skills/edw-webmaster`, `publisher://prompts/catalog`), **5 native `MCP Prompts`**, automatic **`initialize.instructions`** system-prompt guidance for agent harnesses (DeepSeek Harness, Claude Code, Antigravity), role-scoped **`EDW_MCP_PROFILE`** (`full` / `webmaster` / `journalist` / `analyst`), and a turnkey **`skills/edw-webmaster/SKILL.md` Agent Skill Pack** alongside `django-edw`'s **11 `edw_*` tools** (`46` tools & `5` resources total with Graft token-savings telemetry): multimodal Desktop/Mobile WebP snapshots (`publisher_visual_snapshot`), smart focal-point portrait cropping, `public_reachability` (`Why-404`) diagnostics, 1-tap `/editorial/review/<token>/` messenger approval cards (`publisher_manage_approvals`), semantic `<a data-entity-ref>` auto-linking & fact-drift checks (`publisher_semantic_gardener`), `ContentRevision` shadow drafts, navigation tree management, and portal-wide Graft health sweeps governed by `SiteSettings.mcp_publish_policy` (`draft_only` vs `allow_publish`). |
| **Lightweight Traffic Telemetry (`TelemetryMiddleware`)** | Non-blocking Redis ring-buffer flushed into hourly `TelemetryRollup` summaries separating human readers, search crawlers, and AI/LLM bots, plus slow-request ratios (`slow_ms`). |

---

## Open-Source Landscape Comparison & SWOT Analysis

`edw-publisher` is **not** a general-purpose drag-and-drop website builder for solo bloggers, nor an e-commerce storefront CMS. It is engineered specifically for **structured semantic portals, multi-editorial regional & corporate media networks, B2G/govtech registries, and AI/GEO-native knowledge platforms** running on Python/Django and PostgreSQL.

For the full 16-criterion feature matrix and architectural decision guide, see **[docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md)** (Russian: **[docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md)**).

### 1. Peer Comparison Against Open-Source Publishing & CMS Engines

| Platform (Stack · License) | Where `edw-publisher` (+ `django-edw`) Wins | Where the Alternative Fits Better |
|---|---|---|
| **Wagtail 7 / 8**<br>*(Python / Django · BSD-3-Clause)* | **Zero-ETL boolean ontology & DataMarts**: native MPTT/DAG `OR/XOR/AND/NOT` facet algebra, server-side 1D/2D `/pivot/` analytics, and `semantic_similar` routing on PostgreSQL without external Elasticsearch sync. Built-in newsroom syndication (`yandex_news`, `dzen`, `google_news`, `erid`), `VK/MAX` outbox, WebCrypto PoW + local S1 form triage, `llms.txt` / `*.md` GEO mirrors, and 46 governed MCP tools + MCP App Studio out of the box. | **Visual StreamField editorial UX**: polished WYSIWYG page-canvas editing, inline rich-text commenting, split-screen workflow UI, multi-site/i18n translation trees, and a massive agency ecosystem of third-party Django themes and blocks. |
| **Superdesk**<br>*(Python / Angular · **AGPLv3**)* | **Permissive BSD-3-Clause license** (safe for proprietary B2G, enterprise, and commercial SaaS extensions without AGPLv3 network-copyleft exposure), **single-DB simplicity** (PostgreSQL + Redis vs MongoDB + Elasticsearch + Celery cluster), and a **complete public SSR + React DataMart + GEO delivery layer** (Superdesk is a headless newsroom back-office with no public web frontend). | **Wire-agency newsroom operations**: ANML/IPTC NewsML-G2 wire ingestion (Reuters/AFP/AP), real-time collaborative desk planning boards, print-edition slotting, and multi-desk shift scheduling for 100+ reporter wire agencies. |
| **Ghost**<br>*(Node.js · MIT)* | **Polymorphic domain modeling & hierarchical facets**: arbitrary entity types (`Page`, `Publication`, `Person`, custom MDM registries), boolean multi-axis `DataMart` catalogs, 3-tier newsroom FSM (`journalist / editor / chief`), regional media/ad compliance, local System-One AI pre-tagging, and governed MCP CRUD. | **Creator economy & paid newsletters**: turnkey Stripe subscription paywalls, built-in email newsletter broadcasting, member churn analytics, and zero-code consumer blogging themes. |
| **Payload CMS 3 / Strapi 5**<br>*(TypeScript / Node.js · MIT / Open-Core)* | **Unified Python/Django AI & data stack** (no split TS-CMS + Python-ML backend), **free multi-stage FSM workflow & immutable `EditorialEvent` audit log under BSD-3** (Strapi gates multi-stage Review Workflows and Audit Logs behind paid Enterprise/Growth plans), native PostgreSQL boolean ontology/DataMarts, and built-in SSR + GEO + syndication without building a separate Next.js frontend from scratch. | **TypeScript-first headless DX**: full-stack Next.js App Router co-deployment (Payload 3), auto-generated GraphQL/OpenAPI schemas for mobile apps, and React-native admin field customization for JS-only frontend teams. |
| **Drupal (Thunder) / WordPress (Newspack)**<br>*(PHP · GPLv2+)* | **Modern Python 3.12 / Django 6.1 architecture**, strict `nh3`-sanitized JSON blocks (no raw HTML/shortcode injection sprawl), predictable PostgreSQL performance on multi-axis boolean facets (`10³–10⁶` entities without `wp_postmeta` EAV join degradation), native local AI distillation, and 46 MCP tools. | **No-code plugin & theme marketplace**: tens of thousands of off-the-shelf PHP themes, ad-network widgets, WooCommerce stores, and low-cost shared PHP hosting without Python DevOps. |

### 2. SWOT Matrix

| **Strengths (Internal)** | **Weaknesses (Internal)** |
|---|---|
| • **Semantic MDM + Publishing unity**: articles, pages, persons, and domain records share `django-edw`'s boolean taxonomy (`OR/XOR/AND/NOT`), `DataMart` facets, `/pivot/` analytics, and IC-weighted `semantic_similar` routing.<br>• **AI & GEO native by design**: deterministic `*.md` mirrors, `Accept: text/markdown`, `/llms.txt`, unified `Schema.org @graph`, SSR DataMart snapshots, `0..100` GEO audit, and 35+11 MCP tools (`EDW_MCP_PROFILE`) + SEP-1865 MCP App Studio with runtime `draft_only` / `allow_publish` governance.<br>• **Sovereign local AI contour**: System-One ONNX/HTTP pre-tagging & form anti-spam, batch `publisher_s1_classify` co-processor, outbound pull-worker (`0` inbound ports, `0 MB` GPU VRAM in CPU ONNX mode), and teacher-student trace export without mandatory cloud LLM dependencies.<br>• **Production media & B2G readiness**: newsroom FSM, `erid` ad-marking (+ S1 preflight check), Yandex/Dzen/Google News feeds, two-way `VK/MAX` outbox, and tracker-free WebCrypto SHA-256 PoW anti-spam.<br>• **Permissive BSD-3-Clause license** on modern Python 3.12 / Django 6.1. | • **Schema-strict block cards instead of a freeform pixel canvas**: Django Admin includes a native visual editor for all 24 `ContentBlock` types (with WYSIWYG rich text and an integrated `django-filer` media picker, zero manual JSON editing), but intentionally avoids freeform pixel-level drag-and-drop canvases like Tilda/Webflow. **`edw-publisher`'s strategic answer** pairs structured Admin block cards with the **"Conversational Page Studio"** (natural-language assembly of typed sections by an AI webmaster + interactive MCP App `ui://edw-publisher/studio.html`, multimodal Desktop/Mobile WebP snapshots, and staged revisions with 1-click approval).<br>• **Intentional coupling to `django-edw` & PostgreSQL**: cannot be dropped into a MySQL/SQLite micro-blog without materializing `django-edw` models (`Term`, `DataMart`, `Entity`).<br>• **Compact theme ecosystem**: ships clean semantic primitives and reference layouts rather than hundreds of pre-built visual themes.<br>• **No built-in reader paywall / newsletter ESP**: transactional notifications and syndication are included, but Stripe paywalls and bulk newsletter campaigns require external integration. |
| **Opportunities (External)** | **Threats (External)** |
| • **Shift from classic SEO to GEO & Agentic Web**: enterprises, research institutes, and media urgently need portals that serve verified machine-readable Markdown/JSON-LD to answer engines while letting internal AI agents draft content safely via MCP.<br>• **Next-generation regional media networks**: powering multi-portal media holdings (such as InfoLabs' *Network Media Platform* / «Платформа сетевых СМИ») with shared taxonomies, crossposting, and centralized S1 AI pre-tagging.<br>• **Active-learning local S1 distillation**: turning routine editorial moderation (tag corrections, form spam labeling) into compact domain-specific ONNX student models inside private contours. | • **Rapid AI commoditization in mainstream CMSs**: Wagtail, Payload, and WordPress plugins are actively adding MCP wrappers and LLM assistants around traditional document trees.<br>• **External platform API volatility**: social and aggregator schemas (VK API, MAX Bot API, Dzen/Yandex feeds, ad-marking rules) evolve frequently and require adapter maintenance.<br>• **Scope-creep risk**: attempting to compete with visual landing-page builders or e-commerce suites would dilute `edw-publisher`'s core architectural advantage in semantic data-driven portals. |

### 3. Applicability Frame: Sweet Spot vs When NOT to Use

- **Ideal Sweet Spot (`Use edw-publisher when`)**:
  1. **Multi-editorial online media & regional news networks** requiring `journalist → editor → chief` FSM, news aggregator feeds, `VK / MAX` synchronization, `erid` compliance, and fast local AI rubrication across thousands of articles.
  2. **Corporate, scientific, clinical, and B2G portals** where editorial pages coexist with faceted **DataMarts** (project portfolios, software registries, expert/team CV directories, normative document catalogs, cohort showcases) over `10³ – 10⁶` entities.
  3. **GEO-first & AI-operated web platforms** where an engineering or editorial team manages content jointly through Django Admin and Claude / Cursor / Antigravity / custom MCP agents under strict `draft_only` or `allow_publish` policies.
- **Honest Non-Goals (`Do NOT use edw-publisher when`)**:
  1. **Solo creator blogs with paid memberships & email newsletters** → use **Ghost**.
  2. **Marketing landing pages built visually by non-technical designers without Python developers** → use **Wagtail** (with visual StreamField kits), **Webflow**, or **WordPress**.
  3. **Pure TypeScript/Next.js headless mobile backends with no Python stack** → use **Payload CMS 3**.
  4. **Global wire-agency print + NewsML-G2 intake desks** → use **Superdesk** (if AGPLv3 fits your compliance model).

---

## Production Reference Case Study: [infolabs.ru](https://infolabs.ru/)

`edw-publisher` powers the live production corporate and product portal of **InfoLabs** (**[https://infolabs.ru/](https://infolabs.ru/)**) on **Django 6.1 + `django-edw 0.2.0` + PostgreSQL 16 + Redis**:

- **Unified Entity & DataMart Graph**: pages, news/articles, portfolio case studies, media mentions, registry certificates, and team/AI profiles ([https://infolabs.ru/komanda/](https://infolabs.ru/komanda/)) live in a single polymorphic EDW graph with **6 interactive faceted DataMarts** rendered via React 18 on the client and backed by SSR `.dm-snapshot` + `ItemList` JSON-LD for zero-JS search/LLM indexing.
- **100% Machine-Readable GEO Surface**:
  - Site-wide LLM discovery index: [https://infolabs.ru/llms.txt](https://infolabs.ru/llms.txt) and [https://infolabs.ru/llms-full.txt](https://infolabs.ru/llms-full.txt)
  - Clean Markdown mirror on every URL (append `.md` or send `Accept: text/markdown`): e.g. [https://infolabs.ru/index.md](https://infolabs.ru/index.md), [https://infolabs.ru/komanda/ai.md](https://infolabs.ru/komanda/ai.md), [https://infolabs.ru/sozdaem/smi/index.md](https://infolabs.ru/sozdaem/smi/index.md)
  - Verified **`100/100` GEO Readiness score** across flagship product pages and team/AI profiles (`Person` + `ProfilePage` + `SoftwareApplication` + `FAQPage` `@graph`).
- **Governed Agentic Webmaster Workflow**: **46 active MCP tools** (`11 edw_*` + `35 publisher_*`, sliceable via role-scoped `EDW_MCP_PROFILE`), **5 MCP resources**, **5 native `MCP Prompts`**, and the interactive **`EDW Publisher Studio` MCP App (`ui://edw-publisher/studio.html`)** enable autonomous content updates, granular single-block surgery, staged `ContentRevision` shadow drafts with 1-tap `/editorial/review/<token>/` approval cards, semantic `<a data-entity-ref>` auto-linking & S1 missing-facet enrichment (`publisher_semantic_gardener`), batch System-One classification & dry-run form simulation over a zero-inbound-port ONNX pull-worker (`publisher_s1_classify`, `0 MB` GPU VRAM), multimodal Desktop/Mobile WebP viewport snapshots (`publisher_visual_snapshot`), focal-point WebP portrait optimization (`publisher_attach_media`), and deterministic preflight (with S1 `erid` compliance) & portal-wide Graft health audits (`publisher_preflight_check`, `publisher_site_health_audit`) under runtime `SiteSettings.mcp_publish_policy` control.
- **Next-Generation Media Foundation**: serves as the core engine for the modernized **InfoLabs Network Media Platform** ([https://infolabs.ru/sozdaem/smi/](https://infolabs.ru/sozdaem/smi/), Russian Domestic Software Registry No. 4919).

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

### 3. Running the Outbound System-One Pull-Worker (In-Process CPU ONNX or HTTP Sidecar)

```bash
# In-process ONNX runner (0 MB GPU VRAM, 0 inbound network ports)
EDW_PUBLISHER_SITE_URL=https://portal.example.org \
AI_WORKER_TOKEN="$(cat /run/secrets/ai_worker_token)" \
edw-publisher-ai-worker \
  --onnx-ckpt /var/lib/laya/ckpt-stage-c-s1 \
  --onnx-path /var/lib/laya/stage-c-s1-onnx/laya_stage_c_fp32.onnx \
  --poll-seconds 0.7
```

---

## Documentation Guides

| Topic | Guide |
|---|---|
| **Installation, Concrete Model Wiring & Settings (`EDW_PUBLISHER`)** | [INSTALL.md](INSTALL.md) |
| **Open-Source Comparison, 16-Point Matrix, SWOT & Applicability (EN / RU)** | [docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md) · [docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md) |
| **24 ContentBlock JSON Schemas & 35 `publisher_*` MCP Tools Reference** | [docs/mcp-and-blocks-reference.md](docs/mcp-and-blocks-reference.md) |
| **Underlying Semantic MDM & Faceted DataMart Core (`django-edw 0.2.0`)** | [github.com/infolabs/django-edw](https://github.com/infolabs/django-edw) |

---

## Roadmap

1. **AI-Native Conversational Page Studio (conversational assembly + live visual preview instead of a drag-and-drop admin builder)**:
   - *Strategic thesis*: rather than chasing Wagtail or Tilda/Webflow by rebuilding a complex drag-and-drop JS builder inside Django Admin, `edw-publisher` inverts the non-technical editor's workflow—moving from manual mouse-driven block dragging to a **"Conversational Page Studio"** (dialogue-driven assembly of typed sections + live visual preview & 1-click approval).
   - **Stage 1 (Implemented ✓) — Granular Block Surgery, Shadow Revisions (`ContentRevision`), Design-System Catalog & Preflight Linter**:
     - atomic single-block MCP tools (`publisher_patch_block`, `publisher_insert_block`, `publisher_move_block`, `publisher_delete_block`) avoiding full-page payload re-transmission;
     - `ContentRevision` snapshot history supporting **Shadow Drafts** (`staged`) on already-live `Page` / `Person` / `Publication` entities under `draft_only`, signed `/preview/<rev_token>/` preview links, 1-click Admin approval, and instant rollback (`publisher_list_revisions`, `publisher_rollback_revision`);
     - self-describing design-system catalog (`publisher_get_design_system`, MCP resource `publisher://design-system/catalog`) plus responsive composite section blocks (`feature_cards`, `comparison_table`, `step_timeline`, `doc_links`) replacing raw HTML inside `rich_text`;
     - deterministic preflight QA (`publisher_preflight_check`: verifies image/thumbnail existence & byte budgets, internal links, non-empty `DataMart` embeds, mobile CSS hygiene, heading hierarchy, and `100/100` GEO Readiness);
     - webmaster operational tools: `django-filer` media library search (`publisher_search_media`) and Zero-PII form management & stats (`publisher_manage_form`).
   - **Stage 2 (Implemented ✓) — Interactive MCP Apps Visual Studio (`SEP-1865`), Multimodal Viewport QA & Skill Pack**:
     - side-pane interactive studio `ui://edw-publisher/studio.html` (`text/html;profile=mcp-app`) with live Desktop (`1440px`) / Mobile (`430px`) / Markdown (`.md`) preview switching, drag-to-reorder block cards, and 1-click approval;
     - multimodal viewport screenshots (`publisher_visual_snapshot` → WebP `ImageContent`), smart portrait `focal_point` cropping, native HTML5 `video` (`9:16` Split Showcase & `16:9` Stacked with clickable chapters), MPTT navigation management (`publisher_manage_navigation`), portal-wide `publisher_site_health_audit`, `public_reachability` (`Why-404`) diagnostics, 5 native `MCP Prompts`, and `skills/edw-webmaster/SKILL.md`.
   - **Stage 3 (Implemented ✓) — Event-Driven Messenger Approvals, Role-Scoped MCP Profiles, Live `S1` Pull-Worker Bridge & Semantic Graph Gardener**:
     - cryptographically signed 1-tap editorial review cards (`/editorial/review/<token>/`, GET-safe against messenger link-preview bots) with HMAC-SHA256 Webhook, Telegram Bot API, and MAX Bot API notifications (`publisher_manage_approvals`);
     - role-scoped MCP profiles (`EDW_MCP_PROFILE=full|webmaster|journalist|analyst` & `EDW_MCP_TOOLS_ALLOWLIST`) plus `initialize.instructions` system-prompt injection for agent harnesses;
     - live zero-inbound-port `PullWorkerBackend` bridge for `publisher_analyze_draft` and `publisher_semantic_gardener` for governed `<a data-entity-ref="ID">` auto-linking and cross-page fact-drift detection.
2. **Local System-One Semantic Form Triage, Legacy Newsroom Distillation & MCP `S1` Co-Processor (Stage C — Implemented ✓)**:
   - **Two-threshold S1 Soft Quarantine & open-world semantic routing** (`edw_publisher.ai.form_triage`, `forms_builder`): in-memory Zero-PII scrubbing (`[EMAIL]`, `[PHONE]`, `[URL:domain]`), open-world `noul` product/topic routing without `XOR` softmax distortion, silent quarantine for spam & test flood (`spam_quarantine` at `P >= 0.80` suppressing SMTP/Webhooks), `[ПРОВЕРИТЬ S1]` prefix in `0.50..0.80`, smart subject tags, and `routing_rules` (`slug/intent -> email`).
   - **1-click Active Learning & open-source online media distillation** (`edw_publisher.ai.alder_corpus`): Admin actions record strictly Zero-PII `AIDecisionTrace(trace_kind="form_triage")` gold examples; `Laya S1` distillation validated on information from open-source online media (`94.7%` held-out choice accuracy, `ECE = 0.0128`, `F1 = 1.000` form anti-spam).
   - **Cognitive `S1` Co-Processor for MCP Agents & Visual 24-Block Admin Editor** (`edw_publisher.ai.s1_coprocessor`, `views/block_editor.py`): batch `publisher_s1_classify` (`<= 25` DB entities or raw snippets + `custom_questions`), dry-run form triage simulator `publisher_manage_form(action="simulate")`, `S1` `erid` ad-marking & factual-density checks inside `publisher_preflight_check`, `S1` missing-facet discovery/enrichment in `publisher_semantic_gardener` (`include_s1_facets` / `apply_facets`), plus a full visual editor for all 24 `ContentBlock` types and `django-filer` media picker in Django Admin.
3. **Extended Personal Data Retention & Consent Governance**:
   - Versioned consent registries, scheduled per-form submission retention TTLs (`N` days), and fine-grained per-form RBAC in Django Admin.
4. **Reusable Temporal Range Facet Widget**:
   - Packaging the interactive timeline / date-interval selector proven in clinical MDM dashboards as a plug-and-play `edw-publisher` / `django-edw` facet widget for news archives and event catalogs.

---

## License

Released under the [BSD-3-Clause License](LICENSE.txt). Copyright (c) 2016–2026, InfoLabs LLC.
