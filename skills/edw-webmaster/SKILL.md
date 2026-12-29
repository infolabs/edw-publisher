---
name: edw-webmaster
description: Governed AI webmaster workflow for edw-publisher and django-edw portals — assembling typed 24-block pages, news/case-study workflows, team CV profiles with smart focal portraits & S1 competency autotagging, LayoutTemplate previews & S1 routing-profile autotagging, Continuous S1 Distillation & ONNX Model Registry (edw_manage_s1_models), controlled DataMart deactivation/deletion, 9:16/16:9 chaptered video showcases, Hybrid RAG knowledge retrieval (publisher_knowledge_search), Shadow Draft revisions, 1-tap messenger approvals (/editorial/review/<token>/), semantic entity-ref gardening, public_reachability (Why-404) diagnostics, GEO 100/100, and multimodal Desktop/Mobile Visual QA via MCP.
---

# EDW Publisher — Governed AI Webmaster Skill (`edw-publisher` + `edw-mcp`)

Use this skill whenever creating, editing, auditing, or diagnosing pages (`Page`), news/articles/case studies (`Publication`), team/expert profiles (`Person`), forms (`FormDefinition`), navigation menus, internal `<a data-entity-ref>` cross-links, or syndication across any portal powered by `edw-publisher` and `django-edw`.

## 1. Golden Rules (Read Before Mutating Content)

1. **Inspect Policy, Active Profile & Design System First**:
   - Call `publisher_get_mcp_policy` to check `mcp_publish_policy` (`draft_only` vs `allow_publish`), active role profile (`mcp_profile`: `full` = 50 tools, `webmaster` = 42, `journalist` = 17, `analyst` = 20 read-only), and live System-One worker telemetry (`s1_pull_worker.online`, `s1_pull_worker.active_model`).
   - Call `publisher_get_design_system` (or read MCP resource `publisher://design-system/catalog`) once per session to inspect all **24 typed `ContentBlock` schemas** and host CSS theme tokens.
   - Use **`publisher_knowledge_search`** (`query`, optional `entity_kinds`, `term_ids`, `year`, `page`, `include_drafts=true|false`) to verify portal facts, software registry/patent numbers, prior case studies, or team competencies in `~300–500` tokens via Hybrid RAG (`FTS + ONNX Dense + RRF` with two-stage adaptive noise cutoff & extractive `answer_capsule`) instead of crawling full pages.
2. **Typed Sections Over Raw `rich_text` Layout HTML**:
   - Never hand-code multi-column Bootstrap grids, tables, KPI cards, timelines, or video iframes inside `rich_text`.
   - Use dedicated typed blocks: `feature_cards`, `comparison_table`, `step_timeline`, `doc_links`, `video` (`9:16` Split Showcase or `16:9` Stacked with clickable `chapters`), `metrics_kpi`, `faq`, `callout`, `datamart_embed` (with `date_filter: "auto" | "sidebar" | "toolbar" | "off"` and `date_label` for chronological year chips, logarithmic period slider, and SSR `?year=` / `?date_from=` / `?date_to=` GEO slices), `form_embed`, `poll_embed`, `official_comment`, `expert_quote`, and `cv_experience` / `cv_credentials` / `cv_education`.
3. **Surgical Block Edits Over Full-Array Overwrites**:
   - On existing pages, articles, or CVs, **always** prefer `publisher_patch_block`, `publisher_insert_block`, `publisher_move_block`, and `publisher_delete_block` (`85–95%` fewer tokens, automatic `ContentRevision` snapshot, zero risk of wiping neighboring `DataMart` blocks).
   - Never pass `blocks` to `publisher_upsert_page` / `publisher_upsert_person` / `publisher_upsert_publication` when updating only metadata, `key_facts`, photos, or `terms`.
4. **Always Check `public_reachability` & 1-Tap Approval Links ("Zero Surprise 404s")**:
   - Every read/write/preflight response includes `public_reachability` (`is_publicly_reachable`, `anonymous_http_status`, `reasons`, `recommended_share_url`).
   - If `is_publicly_reachable` is `false` (e.g., `draft_only` policy created a `staged` Shadow Draft revision, `is_published=false`, `status != "published"`, or future `publish_at`), **explicitly tell the human why the public URL currently returns `404` (or still shows the previous live version)** and share `recommended_share_url` (`/preview/<token>/`) plus the 1-tap editorial review link `approval_review_url` (`/editorial/review/<token>/` via `publisher_manage_approvals`).
5. **Media, Open Graph (`1200×630`) & Portrait Hygiene**:
   - Search existing Filer assets first via `publisher_search_media` (`kind="image" | "video" | "file"`).
   - Upload new raster images via `publisher_attach_media` (server auto-converts heavy PNG/JPEG `> 200 KB` to crisp WebP). For non-square portraits and horizontal article photos, pass normalized focal coordinates `focal_x` / `focal_y` (`0.0..1.0`) — you can also tune `focal_x` / `focal_y` on an existing `file_id` without re-uploading bytes.
   - `edw-publisher` automatically generates `1200×630` Open Graph covers (`og:image`, `og:image:width="1200"`, `og:image:height="630"`, `twitter:card="summary_large_image"`) for both `Publication` (`ensure_og_cover`, honoring `subject_location` focal points in `photo_overlay` mode while keeping the clean unwatermarked photo in `Schema.org Article` JSON-LD) and anchor/section `Page` entities (`ensure_page_og_cover`, with `1:1` square-crop-safe central layout on `/` and optional manual `Page.og_image` override), governed site-wide by `SiteSettings` (`favicon`, `logo`, `logo_inverse`, `og_watermark`, `og_style`).
   - For self-hosted HTML5 demos/reels, upload `.mp4`/`.webm` (`kind="video"`, ideally H.264 `+faststart`) + a WebP poster (`poster_file_id`) and bind them to a `video` block (`aspect="9:16"` for vertical mobile/messenger reels or `"16:9"` for widescreen, plus `chapters: [{"time": "00:00", "title": "..."}]`).
6. **Semantic Graph Linking, `S1` Co-Processor & Zero-PII Invariant**:
   - Delegate bulk or multi-axis classification to the local **System-One (`S1`) Co-Processor** via `edw_s1_classify` (`items` up to 25 `Page` / `Person` / `Publication` entities or raw text snippets, `open_world=true` `noul` taxonomy checks, `ad_promo` / `erid` compliance, `factual_quality`, and custom `choice` / `noul` / `score` `custom_questions`) instead of loading dozens of raw texts into LLM context.
   - Use `publisher_semantic_gardener` (`apply=false` to audit, `apply=true` to inject `<a data-entity-ref="ID">` links safely outside headings/anchors, and `include_s1_facets=true` / `apply_facets=true` to discover and attach missing high-confidence `Term` facets for `DataMart` visibility). Linked entities automatically degrade to plain text without `404` if ever unpublished.
   - Never attempt to read raw `FormSubmission` contact payloads, personal phone numbers, or emails. Use `publisher_manage_form` to configure two-threshold local `S1` form anti-spam, departmental `routing_rules` (`slug/intent -> email`), inspect Zero-PII aggregates, and run **`action="simulate"`** (`samples=[...]`) to dry-test routing & thresholds without writing to DB or sending SMTP. When `ontology_empty_description_terms` reports terms with empty `description`, enrich `Term.description` via `edw_manage_term` to sharpen zero-shot `S1` precision without retraining.

---

## 2. Standard Editorial Playbooks

### A. Assembling or Upgrading a Product / Landing Page (`Page`)
1. Ground facts via `publisher_knowledge_search(query=...)`, then inspect target page (`publisher_get_page`) and active marts/forms (`edw_list_datamarts`, `publisher_manage_form`).
2. Populate structured GEO fields: `lead`, `geo_summary` (2–4 factual sentences), `key_facts` (3–5 verifiable bullets), and `meta_description`.
3. Compose blocks cleanly (`feature_cards` → `video` or `step_timeline` → `comparison_table` → `datamart_embed` → `faq` → `doc_links` / `form_embed`).
4. Run `publisher_semantic_gardener` (`path=...`, `apply=true` if appropriate) to bind unlinked product/team mentions via `<a data-entity-ref="ID">`.
5. Run `publisher_preflight_check` (target: `preflight_score = 100/100`, `geo_score >= 95`, `errors = []`) and `publisher_visual_snapshot` (`Desktop 1440×900` + `Mobile 430×932`, `horizontal_overflow: false`, `broken_images: []`).

### B. Onboarding or Updating a Team Member / Expert Profile (`Person`)
1. Search taxonomy competencies via `edw_search_terms` (e.g., `person-group`, `person-competency` — 12 domain competencies including `frontend-ui-ux`, `devops-infrastructure`, `qa-testing`, `data-engineering-db`, `python-backend`, `ai-knowledge-graphs`, `product-project-management`, etc.). Keep the directory group term (such as `team`) plus 3–5 concise competency slugs.
2. Prepare portrait via `publisher_attach_media` (`focal_x=0.5`, `focal_y=0.28..0.38` so circular and square WebP avatars frame the face cleanly without clipping). Leave `photo_file_id` empty if no photo is approved yet (renders clean monogram).
3. Upsert metadata via `publisher_upsert_person` (`name`, `position`, integer `experience_years`, `headline`, `geo_summary`, `key_facts`, `sort_order`, `terms`, `related_publication_ids`), then add/patch CV sections (`cv_experience`, `cv_credentials`, `cv_education`). You can also call `publisher_analyze_draft(person_id=...)` (`~350 ms` 1-pass calibrated `choice_multi` S1 inference) to suggest or verify competency terms directly from the CV text.
4. Verify `publisher_preflight_check`, `publisher_visual_snapshot`, and `public_reachability` (`is_publicly_reachable`, `directory_visible`, `recommended_share_url`).

### C. Releasing an Article, News Item, or Case Study (`Publication`)
1. Draft via `publisher_upsert_publication` (`section_path`, `title`, `subtitle`, `lead`, `geo_summary`, `key_facts`, `author_ids`, typed `blocks`; set `ad_marking.erid` if `is_advertisement=true`).
2. Run `publisher_analyze_draft` (routes automatically to the live `S1` ONNX pull-worker when online) to review suggested taxonomy `terms` and optimal `layout` (`news`, `article`, `case_study`).
3. Run `publisher_preflight_check` + `publisher_visual_snapshot`.
4. Advance workflow via `publisher_transition_state` (`submit_for_editing` → `submit_for_approval` → `publish`, respecting `mcp_publish_policy`). In `draft_only` mode, inspect or dispatch 1-tap review cards via `publisher_manage_approvals` (`action="list" | "notify"`). When crossposting to `VK` / `MAX`, run `publisher_crosspost_sync` with `dry_run=true` first.

### D. Portal-Wide GEO, Semantic Graph & Health Sweep
1. Call `publisher_site_health_audit` (~500 tokens for the entire database: `health_score`, `average_geo_score`, `low_geo_entities`, empty/inactive `DataMart`s, oversized images `> 1.5 MB`, missing portraits, Zero-PII form delivery errors, and pending `staged` revisions).
2. Call `publisher_semantic_gardener(apply=false)` to inspect unlinked entity mentions, stale `data-entity-ref` attributes, and cross-page numeric/metric drift.
3. Fix flagged entities surgically via `publisher_patch_block` / `publisher_upsert_*` and re-verify with `publisher_preflight_check`.

### E. Managing DataMarts (`DataMart`) & Layout Routing Profiles (`LayoutTemplate`)
1. **Inspect DataMarts first**: call `edw_list_datamarts` to check existing `slug`, `id`, `path`, and active state (`*(неактивна)*` when `active=false`).
2. **Deactivate a DataMart without losing configuration (recommended reversible archive)**:
   - Call `edw_save_datamart(action="update", data_mart="<slug_or_id>", active=false)` — removes the DataMart from active public selection while preserving its `terms`, `exclude_terms`, `relations`, and `id` (re-enable anytime with `active=true`). Do **not** pass `terms` or `exclude_terms` when toggling only `active`, `name`, `description`, `ordering`, or `limit`, so existing filter terms stay intact.
3. **Permanent deletion of scratch / unused DataMarts**:
   - Call `edw_delete_datamart(data_mart="<slug_or_id>")` (requires `allow_publish` policy for service agents).
   - Server guardrails (`PublisherEdwWriteBackend`) automatically block deleting or deactivating under `draft_only` any DataMart embedded in a page/article `datamart_embed` block or bound to a `SyndicationFeed`, as well as marts with child nodes or `delete_restriction`. Detach or replace the `datamart_embed` block first before deleting a formerly used DataMart.
4. **System-One (`S1`) Routing-Profile Autotagging for `LayoutTemplate`**:
   - Every `LayoutTemplate` carries a visual studio `preview` (`FilerImageField`), a clear editorial usage annotation (`description` — «Когда применять»), and EDW routing terms ranked by `semantic_similar(mode="routing")`.
   - Call `publisher_analyze_draft(layout_id=<id>)` (or `entity_kind="layout"`, `key`, `title`, `target`, `description`, optional `apply=true`) to derive the layout's multi-label EDW routing profile (`view-layout`, `content-shape`, `publication-genre`, `publication-subject`, `person-group`) from its «Когда применять» annotation and DTL template code signals (`XOR`-branch multiselect `allow_xor_working_terms=true` is enabled for `LayoutTemplate` routing profiles).
5. **Continuous `S1` Distillation & ONNX Model Registry (`edw.ai`, `edw_manage_s1_models`)**:
   - Human-approved Gold `AIDecisionTrace` labels across all 4 contours (`publication`, `person`, `layout`, `form_triage`) automatically schedule a background GPU distillation run (`AIJob(kind="distill_train")`) once unconsumed Gold traces reach `SiteSettings.s1_auto_distill_threshold` (default `25`).
   - Every trained ONNX release is evaluated against the Frozen Held-Out Test Set + Portal Gold Sentinel via `RegressionGate` (`GateProfile("publisher_full")`: `choice_accuracy`, `ECE`, `noul_f1`, `spam_f1 >= 0.97`, `legit_fpr <= 0.01`, `max_logit_diff <= 1e-4`). Models passing the gate auto-promote (`SiteSettings.s1_auto_promote_on_gate=True`) via zero-downtime Double-Buffered Hot-Swap (`< 1 s`) on `edw-ai-worker`, with `SHA-256` verification and Self-Healing Auto-Rollback on load errors.
   - Use `edw_manage_s1_models` (`action="status" | "list" | "trigger_train" | "activate" | "rollback"`; mutating actions require `allow_publish` or chief-editor privileges) to inspect the active ONNX version, trigger on-demand fine-tuning, or roll back instantly, and `edw_export_s1_dataset` to audit Zero-PII distillation bundles.
