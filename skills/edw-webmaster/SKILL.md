---
name: edw-webmaster
description: Governed AI webmaster workflow for edw-publisher and django-edw portals — assembling typed 24-block pages, news/case-study workflows, team CV profiles with smart focal portraits, 9:16/16:9 chaptered video showcases, Shadow Draft revisions, public_reachability (Why-404) diagnostics, GEO 100/100, and multimodal Desktop/Mobile Visual QA via MCP.
---

# EDW Publisher — Governed AI Webmaster Skill (`edw-publisher` + `edw-mcp`)

Use this skill whenever creating, editing, auditing, or diagnosing pages (`Page`), news/articles/case studies (`Publication`), team/expert profiles (`Person`), forms (`FormDefinition`), navigation menus, or syndication across any portal powered by `edw-publisher` and `django-edw`.

## 1. Golden Rules (Read Before Mutating Content)

1. **Inspect Policy & Design System First**:
   - Call `publisher_get_mcp_policy` (or check `mcp_publish_policy` on retrieved entities) to know whether the contour is in `draft_only` or `allow_publish`.
   - Call `publisher_get_design_system` (or read MCP resource `publisher://design-system/catalog`) once per session to inspect all **24 typed `ContentBlock` schemas** and host CSS theme tokens.
2. **Typed Sections Over Raw `rich_text` Layout HTML**:
   - Never hand-code multi-column Bootstrap grids, tables, KPI cards, timelines, or video iframes inside `rich_text`.
   - Use dedicated typed blocks: `feature_cards`, `comparison_table`, `step_timeline`, `doc_links`, `video` (`9:16` Split Showcase or `16:9` Stacked with clickable `chapters`), `metrics_kpi`, `faq`, `callout`, `datamart_embed`, `form_embed`, `poll_embed`, `official_comment`, `expert_quote`, and `cv_experience` / `cv_credentials` / `cv_education`.
3. **Surgical Block Edits Over Full-Array Overwrites**:
   - On existing pages, articles, or CVs, **always** prefer `publisher_patch_block`, `publisher_insert_block`, `publisher_move_block`, and `publisher_delete_block` (`85–95%` fewer tokens, automatic `ContentRevision` snapshot, zero risk of wiping neighboring `DataMart` blocks).
   - Never pass `blocks` to `publisher_upsert_page` / `publisher_upsert_person` / `publisher_upsert_publication` when updating only metadata, `key_facts`, photos, or `terms`.
4. **Always Check `public_reachability` Before Sharing a URL ("Zero Surprise 404s")**:
   - Every read/write/preflight response includes `public_reachability` (`is_publicly_reachable`, `anonymous_http_status`, `reasons`, `recommended_share_url`).
   - If `is_publicly_reachable` is `false` (e.g., `draft_only` policy created a `staged` Shadow Draft revision, `is_published=false`, `status != "published"`, or future `publish_at`), **explicitly tell the human why the public URL currently returns `404` (or still shows the previous live version)** and give them the signed `preview_url` (`/preview/<token>/`) for 1-click review!
5. **Media & Portrait Hygiene**:
   - Search existing Filer assets first via `publisher_search_media` (`kind="image" | "video" | "file"`).
   - Upload new raster images via `publisher_attach_media` (server auto-converts heavy PNG/JPEG `> 200 KB` to crisp WebP). For non-square portraits, pass normalized face coordinates `focal_x` / `focal_y` (`0.0..1.0`) — you can also tune `focal_x` / `focal_y` on an existing `file_id` without re-uploading bytes.
   - For self-hosted HTML5 demos/reels, upload `.mp4`/`.webm` (`kind="video"`, ideally H.264 `+faststart`) + a WebP poster (`poster_file_id`) and bind them to a `video` block (`aspect="9:16"` for vertical mobile/messenger reels or `"16:9"` for widescreen, plus `chapters: [{"time": "00:00", "title": "..."}]`).
6. **Zero-PII Invariant**:
   - Never attempt to read raw `FormSubmission` contact payloads, personal phone numbers, or emails. Use `publisher_manage_form` for aggregated delivery/spam counters only.

---

## 2. Standard Editorial Playbooks

### A. Assembling or Upgrading a Product / Landing Page (`Page`)
1. Inspect target page (`publisher_get_page`) and active marts/forms (`edw_list_datamarts`, `publisher_manage_form`).
2. Populate structured GEO fields: `lead`, `geo_summary` (2–4 factual sentences), `key_facts` (3–5 verifiable bullets), and `meta_description`.
3. Compose blocks cleanly (`feature_cards` → `video` or `step_timeline` → `comparison_table` → `datamart_embed` → `faq` → `doc_links` / `form_embed`).
4. Run `publisher_preflight_check` (target: `preflight_score = 100/100`, `geo_score >= 95`, `errors = []`).
5. Run `publisher_visual_snapshot` (`Desktop 1440×900` + `Mobile 430×932`): inspect returned WebP images and confirm `horizontal_overflow: false` and `broken_images: []`.

### B. Onboarding or Updating a Team Member / Expert Profile (`Person`)
1. Search taxonomy competencies via `edw_search_terms` (e.g., `person-group`, `person-competency`). Keep the directory group term (such as `team`) plus 3–5 concise competency slugs.
2. Prepare portrait via `publisher_attach_media` (`focal_x=0.5`, `focal_y=0.28..0.38` so circular and square WebP avatars frame the face cleanly without clipping). Leave `photo_file_id` empty if no photo is approved yet (renders clean monogram).
3. Upsert metadata via `publisher_upsert_person` (`name`, `position`, integer `experience_years`, `headline`, `geo_summary`, `key_facts`, `sort_order`, `terms`, `related_publication_ids`), then add/patch CV sections (`cv_experience`, `cv_credentials`, `cv_education`).
4. Verify `publisher_preflight_check`, `publisher_visual_snapshot`, and `public_reachability` (`is_publicly_reachable` vs `preview_url`).

### C. Releasing an Article, News Item, or Case Study (`Publication`)
1. Draft via `publisher_upsert_publication` (`section_path`, `title`, `subtitle`, `lead`, `geo_summary`, `key_facts`, `author_ids`, typed `blocks`; set `ad_marking.erid` if `is_advertisement=true`).
2. Run `publisher_analyze_draft` to review suggested taxonomy `terms` and optimal `layout` (`news`, `article`, `case_study`), applying verified terms without generic false positives.
3. Run `publisher_preflight_check` + `publisher_visual_snapshot`.
4. Advance workflow via `publisher_transition` (`submit_for_editing` → `submit_for_approval` → `publish`, respecting `mcp_publish_policy`). When crossposting to `VK` / `MAX`, run `publisher_sync_crosspost` with `dry_run=true` first.

### D. Portal-Wide GEO & Health Sweep
1. Call `publisher_site_health_audit` (~500 tokens for the entire database: `health_score`, `average_geo_score`, `low_geo_entities`, empty/inactive `DataMart`s, oversized images `> 1.5 MB`, missing portraits, Zero-PII form delivery errors, and pending `staged` revisions).
2. Fix flagged entities surgically via `publisher_patch_block` / `publisher_upsert_*` and re-verify with `publisher_preflight_check`.
