# Installing & Integrating `edw-publisher` (`0.5.0`)

**[← Back to README](README.md)** · **[Русский обзор (README.ru.md)](README.ru.md)**

`edw-publisher` is a reusable Django publishing engine designed to sit on top of **[`django-edw 0.2.0`](https://github.com/infolabs/django-edw)**. Following `django-edw`'s deferred-materialization architecture, `edw-publisher` ships abstract mixins and base models (`PageMixin`, `PublicationMixin`, `PersonMixin`, `BaseContentBlock`, `BaseFormDefinition`, etc.) that your project materializes under its own `EDW_APP_LABEL`.

> **Tip — Full Open-Source Reference Projects (`BSD-3-Clause`)**: Want to inspect or fork a complete working host application instead of wiring files from scratch? Browse two full open-source reference portals:
> - **[`github.com/infolabs/autism31-site`](https://github.com/infolabs/autism31-site)** (`EDW_APP_LABEL = "bluebird"`) — NGO portal featuring bespoke Swiss editorial CSS, `ГОСТ Р 52872` + sensory-calm accessibility, `DataMart` & `FormDefinition` bootstrap commands, and a WordPress → `edw-publisher` migration pipeline;
> - **[`github.com/infolabs/ob-infolabs-site`](https://github.com/infolabs/ob-infolabs-site)** (`EDW_APP_LABEL = "openbelgorod"`) — regional digital newspaper built on **Bootstrap 5.3 (`MIT`) + newspaper CSS Grid** (`Zero-Build`), 52 semantic `DataMart`s across 203 `Term`s, and a legacy Alder EDW (`MySQL 5.7`) → `PostgreSQL 16` migration pipeline.

---

## 1. Runtime Prerequisites

- **Python**: `>=3.12` (verified on CPython `3.12.3`)
- **Django**: `>=5.2,<6.2` (verified on Django `6.1.4` + DRF `3.18.3`)
- **Database & Cache**: **PostgreSQL 15 / 16** + **Redis 7** (used by `django-edw` facet caches, `TelemetryMiddleware` ring buffers, and `forms_builder` one-time anti-spam nonces / rate limits)
- **Core Packages**:
  - [`django-edw >= 0.2.0`](https://github.com/infolabs/django-edw)
  - `django-fsm-2 >= 4.0`, `django-filer >= 3.3`, `easy-thumbnails >= 2.10`, `nh3 >= 0.2.18`, `Pillow >= 10.4`

```bash
# Using Astral uv (recommended) or standard pip:
uv pip install git+https://github.com/infolabs/django-edw.git
uv pip install git+https://github.com/infolabs/edw-publisher.git
```

*(Optional extras: `pip install "django-edw[onnx]"` / `"edw-publisher[onnx]"` for local in-process System-One ONNX inference in `edw.ai`, `"edw-publisher[rag]"` for `edw_publisher.knowledge` ONNX dense embeddings (`numpy`, `onnxruntime`, `tokenizers`), `"edw-publisher[visual]"` for `publisher_visual_snapshot` headless Chromium QA, or the optional native Rust/PyO3 accelerator wheel `edw-accel` built via `maturin build --release` from `django-edw/rust/edw-core-rs` to accelerate `semantic_similar`, `Float16VectorIndex` Hybrid RAG retrieval, and `SurfaceAutolinker` Aho-Corasick HTML auto-linking across `50,000+` articles with 100% automatic pure-Python fallback.)*

---

## 2. Materializing Domain & Service Models

In your host app (whose `app_label` matches `EDW_APP_LABEL`, e.g. `portal`), materialize the polymorphic `Entity` subclasses and concrete service tables:

```python
# portal/models/content.py
from edw.ai.models import (
    BaseAIDecisionTrace,
    BaseAIJob,
    BaseAIModelArtifact,
)
from edw_publisher.models import (
    BaseContentBlock,
    BaseContentRevision,
    BaseEditorialEvent,
    BaseExternalPublicationSync,
    BaseFormDefinition,
    BaseFormField,
    BaseFormSubmission,
    BaseKnowledgeChunk,
    BasePoll,
    BasePollOption,
    BasePollVote,
    BaseSitePortalSettings,
    BaseSyndicationFeed,
    BaseTelemetryRollup,
    LayoutTemplateMixin,
    PageMixin,
    PersonMixin,
    PublicationMixin,
)
from .core import Entity, EntityManager


class Page(PageMixin, Entity):
    objects = EntityManager()


class Publication(PublicationMixin, Entity):
    objects = EntityManager()


class Person(PersonMixin, Entity):
    objects = EntityManager()


class LayoutTemplate(LayoutTemplateMixin, Entity):
    objects = EntityManager()


class ContentBlock(BaseContentBlock):
    class Meta(BaseContentBlock.Meta):
        abstract = False


class SiteSettings(BaseSitePortalSettings):
    class Meta(BaseSitePortalSettings.Meta):
        abstract = False


class SyndicationFeed(BaseSyndicationFeed):
    class Meta(BaseSyndicationFeed.Meta):
        abstract = False


class ExternalPublicationSync(BaseExternalPublicationSync):
    class Meta(BaseExternalPublicationSync.Meta):
        abstract = False


class EditorialEvent(BaseEditorialEvent):
    class Meta(BaseEditorialEvent.Meta):
        abstract = False


class AIJob(BaseAIJob):
    class Meta(BaseAIJob.Meta):
        abstract = False


class AIDecisionTrace(BaseAIDecisionTrace):
    class Meta(BaseAIDecisionTrace.Meta):
        abstract = False


class TelemetryRollup(BaseTelemetryRollup):
    class Meta(BaseTelemetryRollup.Meta):
        abstract = False


class Poll(BasePoll):
    class Meta(BasePoll.Meta):
        abstract = False


class PollOption(BasePollOption):
    class Meta(BasePollOption.Meta):
        abstract = False


class PollVote(BasePollVote):
    class Meta(BasePollVote.Meta):
        abstract = False


class FormDefinition(BaseFormDefinition):
    class Meta(BaseFormDefinition.Meta):
        abstract = False


class FormField(BaseFormField):
    class Meta(BaseFormField.Meta):
        abstract = False


class FormSubmission(BaseFormSubmission):
    class Meta(BaseFormSubmission.Meta):
        abstract = False


class ContentRevision(BaseContentRevision):
    class Meta(BaseContentRevision.Meta):
        abstract = False


class KnowledgeChunk(BaseKnowledgeChunk):
    """Optional Hybrid RAG chunk table for edw_publisher.knowledge (v0.2.1+)."""

    class Meta(BaseKnowledgeChunk.Meta):
        abstract = False


class AIModelArtifact(BaseAIModelArtifact):
    """Versioned System-One ONNX Model Registry & RegressionGate audit table (edw.ai)."""

    class Meta(BaseAIModelArtifact.Meta):
        abstract = False
```

Register the corresponding Admin classes from `edw_publisher.admin` (`BasePageAdmin`, `BasePublicationAdmin`, `BasePersonAdmin`, `BaseLayoutTemplateAdmin`, `BaseSiteSettingsAdmin`, `BaseFormDefinitionAdmin`, `BaseFormSubmissionAdmin`, etc.) and enable the zero-dependency **Editorial Command Center Dashboard** + logical 4-section menu grouping in `portal/admin.py`:

```python
from django.contrib import admin
from edw_publisher.admin import configure_publisher_admin_dashboard

configure_publisher_admin_dashboard(admin.site, app_label="portal")
```

To render your portal's favicon and vector brand logo in the Django Admin header across all pages, create `templates/admin/base_site.html` with `{% extends "admin/edw_publisher/base_site.html" %}`.

---

## 3. Configuring `settings.py`

Add `edw_publisher` to `INSTALLED_APPS`, enable `TelemetryMiddleware` (optional), and wire `EDW_PUBLISHER` to your materialized models:

```python
INSTALLED_APPS = [
    # ... Django & django-edw apps ...
    "filer",
    "easy_thumbnails",
    "edw",
    "edw_publisher",
    "portal",
]

MIDDLEWARE = [
    # ... standard Django middleware ...
    "edw_publisher.telemetry.TelemetryMiddleware",
]

EDW_AI = {
    "enabled": True,
    "job_model": "portal.AIJob",
    "trace_model": "portal.AIDecisionTrace",
    "artifact_model": "portal.AIModelArtifact",
    "decision_chain": ["pull_worker", "laya_http", "stub"],
    "laya_url": "http://127.0.0.1:8911",
    "tag_roots": ["rubrics", "themes"],
    "person_tag_roots": ["person-competency"],
    "gate_profile": "publisher_full",
    "worker_token": "",  # Load from secret file in production
}

EDW_PUBLISHER = {
    "PAGE_MODEL": "portal.Page",
    "PUBLICATION_MODEL": "portal.Publication",
    "PERSON_MODEL": "portal.Person",
    "LAYOUT_MODEL": "portal.LayoutTemplate",
    "BLOCK_MODEL": "portal.ContentBlock",
    "SITE_SETTINGS_MODEL": "portal.SiteSettings",
    "FEED_MODEL": "portal.SyndicationFeed",
    "EDITORIAL_EVENT_MODEL": "portal.EditorialEvent",
    "TELEMETRY_MODEL": "portal.TelemetryRollup",
    "EXTERNAL_SYNC_MODEL": "portal.ExternalPublicationSync",
    "POLL_MODEL": "portal.Poll",
    "POLL_OPTION_MODEL": "portal.PollOption",
    "POLL_VOTE_MODEL": "portal.PollVote",
    "FORM_DEFINITION_MODEL": "portal.FormDefinition",
    "FORM_FIELD_MODEL": "portal.FormField",
    "FORM_SUBMISSION_MODEL": "portal.FormSubmission",
    "REVISION_MODEL": "portal.ContentRevision",
    "KNOWLEDGE_CHUNK_MODEL": "portal.KnowledgeChunk",  # Optional (v0.2.1+ Hybrid RAG)
    "SITE_NAME": "Example Portal",
    "SITE_URL": "https://portal.example.org",
    "ADMIN_FAVICON_URL": "/media/favicon.ico",
    "ADMIN_LOGO_URL": "/static/brand/logo-white.svg",
    "ADMIN_BRAND_BADGE": "Newsroom",
    "LANGUAGE": "ru",
    "TEMPLATE_DIRS_PREFIX": "layouts",
    "DEFAULT_LAYOUT": "article",
    "ARTICLE_TYPE": "NewsArticle",  # Article | NewsArticle | TechArticle
    "MCP_PUBLISH_POLICY": "draft_only",  # Overridable live in SiteSettings admin
    "OG_IMAGE": {
        "enabled": True,
        "style": "photo_overlay",      # "photo_overlay" | "editorial_card" | "raw_image" (overridable in SiteSettings.og_style)
        "page_cards_enabled": True,    # Auto-generates 1200x630 cards for anchor/section Pages without manual Page.og_image
        "brand_label": "Example Portal",
        "default_preset": "dark",      # "dark" | "crimson" | "light" (for editorial_card mode)
        "watermark_static": "brand/og-watermark-white.png",  # Fallback transparent RGBA PNG watermark if SiteSettings.og_watermark is unset
        "default_image": "",           # Optional static/media fallback URL for raw_image mode
    },
    "DESIGN_SYSTEM": {
        "theme_name": "portal-ui",
        "tokens": {
            "brand_primary": "#0d293c",  # Used by edw_publisher.seo.og for branded section/homepage backdrops
            "brand_eyes": "#3699c6",     # Kicker / domain accent on branded OG backdrops
            "brand_accent": "#c43b1e",   # Top accent bar & divider rule on branded OG backdrops
        },
    },
    "KNOWLEDGE": {
        "enabled": True,               # Toggleable live in SiteSettings.knowledge_search_enabled
        "public_ui_enabled": True,     # Exposes /search/, /search.md & /api/publisher/knowledge/search/
        "mode": "auto",                # "auto" (hybrid when ONNX online, else lexical) | "hybrid" | "lexical"
        "embed_backend": "http",       # "http" (edw-publisher-knowledge-serve) | "onnx" | "none"
        "embed_url": "http://127.0.0.1:8915",
        "embed_preset": "pro",         # "pro" (Qwen3-Embedding-0.6B-ONNX 1024d) | "light" (e5-small 384d)
        "per_page": 10,                # Paginated document cards per page on /search/
        "relative_score_cutoff": 0.55, # Drops noisy tail < 55% of top RRF leader
        "vector_only_min_similarity": 0.56,
    },
    "FORMS": {
        "pow_difficulty": 14,          # WebCrypto SHA-256 Micro-PoW leading zero bits
        "min_fill_seconds": 3,
        "rate_limit_per_10m": 5,
        "quarantine_spam": True,
    },
}
```

### 3.1. Portal Branding (`SiteSettings`), `{% site_branding %}`, & `1200×630` Open Graph Covers

`BaseSitePortalSettings` centralizes visual identity and Open Graph social-card controls directly in Django Admin (with a 1-click shortcut button automatically added to `/admin/sites/site/<id>/change/`):

- **Branding Assets (`django-filer`)**: `favicon` (`.ico` / `.svg` / `.png`; `.ico` uploads also mirror automatically to `/media/favicon.ico`), `logo` (header logo), `logo_inverse` (footer / dark-surface logo), `og_watermark` (transparent RGBA PNG overlaid on `photo_overlay` and `Page` cards), `og_overlay` (optional custom RGBA gradient mask), and `default_og_image` (`1200×630` fallback). Updating `site_name` / `site_url` syncs `django.contrib.sites.Site`, `logo` fills `Schema.org Organization.logo` when unset, and changing any OG branding field automatically invalidates cached `og_image_path` paths.
- **Three Open Graph Modes (`SiteSettings.og_style` or `EDW_PUBLISHER["OG_IMAGE"]["style"]`)**:
  1. `photo_overlay` — composites the article's horizontal photo (honoring Filer `subject_location` focal points), dark readability scrim (or custom `og_overlay`), white brand watermark PNG, wrapped Cyrillic/Latin headline (using bundled open-source ParaType `PT Sans` / `PT Sans Caption` `.ttf` fonts), uppercase rubric bottom-left, and canonical domain bottom-right, while **preserving the clean unwatermarked photograph in `Schema.org Article` JSON-LD**;
  2. `editorial_card` — clean typographic `1200×630` card on solid `dark`, `crimson`, or `light` surfaces;
  3. `raw_image` — serves the clean unwatermarked photo with `default_og_image` fallback.
- **Anchor & Section `Page` Open Graph Cards**: resolved in priority order `Page.og_image` (manual override) → first content-block image (`figure` / `gallery` / `hero`) → auto-generated `1200×630` section/homepage card (`ensure_page_og_cover`, using a `1:1` square-crop-safe central layout on `/` for Telegram/MAX chat lists) → `SiteSettings.default_og_image`.
- **Host `base.html` Integration (`{% site_branding %}`)**:
  ```django
  {% load static publisher_tags %}
  {% site_branding as brand %}
  {% if brand.favicon_url %}
    <link rel="icon" href="{{ brand.favicon_url }}"{% if brand.favicon_mime %} type="{{ brand.favicon_mime }}"{% endif %}>
  {% else %}
    <link rel="icon" href="{% static 'brand/favicon.svg' %}" type="image/svg+xml">
  {% endif %}
  ```
- **Production `X-Accel-Redirect` Media Gate & Draft Preview Cookie Note**: if your deployment serves `/media/` behind a strict `X-Accel-Redirect` allowlist gate (as in `infolabs-site`, `autism31-site`, and `ob-infolabs-site`), allow `/media/og_covers/` paths matching either `Publication.og_image_path` (live) or `Page.og_image_path` (`active=True, is_published=True`), as well as Filer files referenced by `SiteSettings` branding fields and `Page.og_image`. For unpublished draft / Shadow Draft media reviewed on mobile messengers (`/preview/<token>/` and `/editorial/review/<token>/`) without a Django `/admin/` session, `edw_publisher` automatically issues the short-lived signed `HttpOnly` cookie `edw_preview_access` (TTL `30 min`) — call `edw_publisher.preview_access.is_preview_authorized_media(request, clean_rel)` inside your `ope_media_gate` fallback (returning `Cache-Control: private, no-store` for non-public assets) and ensure Nginx passes `Set-Cookie` on `/preview/` and `/editorial/review/`.

---

## 4. Wiring `urls.py`

Mount `edw_publisher.urls` as the **last** pattern in your root URLconf (its catch-all router resolves MPTT `Page` trees, `Publication` items, `Person` CV profiles, and `*.md` GEO mirrors):

```python
from django.contrib import admin
from django.urls import include, path
from edw_publisher.feeds import SyndicationFeedView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("edw/api/", include("edw.urls")),
    path("feeds/<slug:slug>/", SyndicationFeedView.as_view(), name="syndication-feed"),
    path("", include("edw_publisher.urls")),
]
```

---

## 5. Bootstrapping Editorial Roles & Running Migrations

```bash
python manage.py makemigrations portal
python manage.py migrate
python manage.py setup_editorial_roles
python manage.py collectstatic --noinput
```

`setup_editorial_roles` creates the standard 3-tier newsroom groups (`journalist`, `editor`, `editor_in_chief`) with model and FSM transition permissions. Pass `--with-demo-users` in local/staging sandboxes to generate test accounts with a random password.

---

## 6. Connecting the Governed MCP Server (`edw-mcp`)

Point `edw-mcp` (from `django-edw`) at your portal with `EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext`:

```json
{
  "mcpServers": {
    "portal-editorial": {
      "command": "python",
      "args": ["-m", "edw_mcp.server"],
      "env": {
        "EDW_BASE_URL": "https://portal.example.org",
        "EDW_USER": "mcp_editor",
        "EDW_PASSWORD_FILE": "/path/to/mcp_password",
        "EDW_MCP_ALLOW_WRITES": "1",
        "EDW_MCP_PROFILE": "full",
        "EDW_MCP_EXTENSIONS": "edw_publisher.mcp_ext",
        "EDW_MCP_UPLOAD_ROOTS": "/path/to/allowed/uploads:/path/to/workspace/media",
        "EDW_MCP_DEFAULT_MEDIA_FOLDER": "Редакция"
      }
    }
  }
}
```

`EDW_MCP_UPLOAD_ROOTS` (colon-separated absolute directories; **fail-closed** when unset) enables Zero-Base64 streaming `multipart/form-data` uploads via `publisher_attach_media(source_path=...)` across messenger attachment buffers (`.dsh-im/group-files/...`), Web UI uploads (`.dsh-uploads/<sessionId>/`), and local IDE workspaces (Antigravity, Claude Code, Cursor) with `O_NOFOLLOW` symlink rejection, magic-byte & OOXML container validation (`<= 20 MB` image/document, `<= 50 MB` MP4/WebM; `.txt` and VBA-macro Office files rejected), and `client_sha256` server-side deduplication (`client_max_body_size 60m` recommended on Nginx for `/api/publisher/mcp/`).

Set `EDW_MCP_PROFILE` to `full` (`50` tools: `16 edw_*` + `34 publisher_*`), `webmaster` (`42` tools), `journalist` (`17` tools), or `analyst` (`20` strictly read-only tools) to match the agent session's persona. During `initialize`, the server also returns concise operational `instructions` (automatically injected into the system prompt by harnesses such as DeepSeek Harness `@deepseek-ai/dsh-mcp-client`) and exposes `publisher://skills/edw-webmaster` + `publisher://prompts/catalog`.

By default, `MCP_PUBLISH_POLICY = "draft_only"` forces `publisher_upsert_*` and `publisher_transition_state` to keep AI-authored edits in `draft` / `on_editing` / `on_approval` states until a human editor approves them, unless `SiteSettings.mcp_publish_policy` is switched to `allow_publish` in Django Admin.

---

## 7. Running Optional Background Workers

- **Outbound System-One Pull-Worker & Continuous Distillation Trainer (`edw.ai`, `v0.5.0+`)** (runs on an internal inference/GPU node with zero inbound ports; auto-downloads and `SHA-256`-verifies the open **[`EagerBeager/laya-edw-s1`](https://huggingface.co/EagerBeager/laya-edw-s1)** CPU ONNX checkpoint from Hugging Face Hub via `--hf-repo`, or loads local `--onnx-ckpt` / `--onnx-path` files, performing Double-Buffered `< 1 s` ONNX Hot-Swap, Self-Healing Auto-Rollback, and isolated background GPU fine-tuning via `edw-distill-trainer` when `AIJob(kind="distill_train")` is queued):
  ```bash
  EDW_SITE_URL=https://portal.example.org \
  AI_WORKER_TOKEN="$(cat /run/secrets/ai_worker_token)" \
  edw-ai-worker \
    --hf-repo EagerBeager/laya-edw-s1 \
    --poll-seconds 0.7
  ```
- **Optional Knowledge Embedding Daemon & Index Builder (`v0.2.1+`, backed by core `edw.knowledge`)** (shares one ONNX embedding model across all Gunicorn workers via `edw-publisher-knowledge-serve` / `python -m edw.knowledge.serve`, or pass `--embed-model-dir /var/lib/models/Qwen3-Embedding-0.6B-ONNX` directly to `edw-ai-worker` for zero-inbound-port pull embedding):
  ```bash
  edw-publisher-knowledge-serve \
    --host 127.0.0.1 --port 8915 \
    --preset pro \
    --model-dir /var/lib/models/Qwen3-Embedding-0.6B-ONNX \
    --threads 4

  python manage.py rebuild_knowledge_index
  ```
- **Bootstrapping Zero-PII `S1` Distillation Datasets from Migrated Editorial Archives** (auto-discovers semantic `Term` axes, filters out calendar/system facets like `added-year/month/day`, enriches prompt criteria from matching `Page` descriptions, and optionally seeds idempotent `AIDecisionTrace` Gold records):
  ```bash
  python manage.py bootstrap_s1_corpus --output /tmp/portal_s1_corpus.jsonl --seed-traces
  ```
- **Pre-Generating or Refreshing `1200×630` Open Graph Covers (`Publication` + `Page`)** (also available as a 1-click action in `SiteSettings` Admin):
  ```bash
  python manage.py generate_og_covers --only all --force
  ```
- **Transactional Social Crossposting Outbox (`VK / MAX`)**:
  ```bash
  python manage.py sync_crosspost --limit 25
  ```
- **Hourly Traffic Telemetry Rollup**:
  ```bash
  python manage.py publisher_telemetry_rollup
  ```

---

## 8. Developer Toolchain & Static Verification (Astral `uv` + `Ruff` + `ty`)

For local development and CI checks on `edw-publisher`, use Astral `uv` with the PEP 735 `[dependency-groups]` `dev` profile (`ruff.toml` + zonal `ty.toml`):

```bash
uv sync --group dev
uvx ruff check --no-cache .
uv run ty check
```
