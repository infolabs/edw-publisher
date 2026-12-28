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

*(Optional extras: `pip install "django-edw[onnx]"` / `"edw-publisher[onnx]"` for local in-process System-One ONNX inference in `edw.ai`, `"edw-publisher[rag]"` for `edw_publisher.knowledge` ONNX dense embeddings (`numpy`, `onnxruntime`, `tokenizers`), or `"edw-publisher[visual]"` for `publisher_visual_snapshot` headless Chromium QA.)*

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
        "EDW_MCP_EXTENSIONS": "edw_publisher.mcp_ext"
      }
    }
  }
}
```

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
