"""URL configuration. Include as the LAST pattern of the site URLconf::

    path("", include("edw_publisher.urls")),
"""
from django.urls import path, re_path

from .crosspost import webhooks as crosspost_webhooks
from .views import (
    ai,
    api,
    approvals as approvals_views,
    block_editor as block_editor_views,
    forms as forms_views,
    gardener as gardener_views,
    polls,
    public,
    studio,
)

app_name = "edw_publisher"

urlpatterns = [
    path("robots.txt", public.robots, name="robots"),
    path("llms.txt", public.llms, name="llms"),
    path("llms-full.txt", public.llms, {"full": True}, name="llms-full"),
    path("sitemap.xml", public.sitemap_root, name="sitemap"),
    path("sitemap-<section>.xml", public.sitemap_section, name="sitemap-section"),
    path("preview/<str:token>.md", public.preview, {"as_markdown": True}, name="preview-md"),
    path("preview/<str:token>/", public.preview, name="preview"),
    path("editorial/review/<str:token>/", approvals_views.editorial_review, name="editorial-review"),
    path("feedback/", public.feedback, name="feedback"),
    path("forms/<slug:slug>/render/", forms_views.form_render, name="form-render"),
    path("forms/<slug:slug>/submit/", forms_views.form_submit, name="form-submit"),
    path("api/publisher/polls/<int:poll_id>/vote/", polls.poll_vote, name="poll-vote"),
    path("api/publisher/webhooks/vk/", crosspost_webhooks.vk_webhook, name="vk-webhook"),
    path("api/publisher/webhooks/max/", crosspost_webhooks.max_webhook, name="max-webhook"),
    # Admin & pull-worker AI endpoints.
    path("api/publisher/ai/analyze-live/", ai.analyze_live_draft, name="ai-analyze-live"),
    path("api/publisher/ai/analyze/<int:pk>/", ai.analyze, name="ai-analyze"),
    path("api/publisher/ai/enqueue/<int:pk>/", ai.enqueue, name="ai-enqueue"),
    path("api/publisher/ai/apply/<int:pk>/", ai.apply, name="ai-apply"),
    path("api/publisher/ai/reload/", ai.reload_model, name="ai-reload"),
    path("api/publisher/ai/jobs/next/", ai.next_job, name="ai-next-job"),
    path("api/publisher/ai/jobs/<int:job_id>/", ai.job_status, name="ai-job-status"),
    path("api/publisher/ai/jobs/<int:job_id>/result/", ai.job_result, name="ai-job-result"),
    path("api/publisher/telemetry/", ai.telemetry_report, name="telemetry"),
    path("api/publisher/editorial/entity-ref-search/", api.entity_ref_search, name="entity-ref-search"),
    path("api/publisher/editorial/block-editor-context/", block_editor_views.block_editor_context, name="block-editor-context"),
    path("api/publisher/editorial/media-library/", block_editor_views.media_library, name="block-editor-media-library"),
    path("api/publisher/editorial/media-upload/", block_editor_views.media_upload, name="block-editor-media-upload"),
    # Authenticated MCP / editorial management API.
    path("api/publisher/mcp/publications/", api.list_publications, name="mcp-publications"),
    path("api/publisher/mcp/publications/upsert/", api.upsert_publication, name="mcp-publication-upsert"),
    path("api/publisher/mcp/publications/<int:pk>/", api.get_publication, name="mcp-publication-detail"),
    path("api/publisher/mcp/publications/<int:pk>/transition/", api.transition_publication,
         name="mcp-publication-transition"),
    path("api/publisher/mcp/publications/<int:pk>/preview/", api.render_preview,
         name="mcp-publication-preview"),
    path("api/publisher/mcp/pages/", api.list_pages, name="mcp-pages"),
    path("api/publisher/mcp/pages/detail/", api.get_page, name="mcp-page-detail"),
    path("api/publisher/mcp/pages/upsert/", api.upsert_page, name="mcp-page-upsert"),
    path("api/publisher/mcp/persons/", api.list_persons, name="mcp-persons"),
    path("api/publisher/mcp/persons/detail/", api.get_person, name="mcp-person-detail"),
    path("api/publisher/mcp/persons/upsert/", api.upsert_person, name="mcp-person-upsert"),
    path("api/publisher/mcp/policy/", api.get_mcp_policy, name="mcp-policy"),
    path("api/publisher/mcp/analyze-draft/", api.analyze_draft, name="mcp-analyze-draft"),
    path("api/publisher/mcp/media/attach/", api.attach_media, name="mcp-media-attach"),
    path("api/publisher/mcp/geo-audit/", api.geo_audit, name="mcp-geo-audit"),
    path("api/publisher/mcp/telemetry/", api.telemetry, name="mcp-telemetry"),
    path("api/publisher/mcp/training-dataset/", api.training_dataset, name="mcp-training-dataset"),
    path("api/publisher/mcp/crosspost/sync/", api.crosspost_sync, name="mcp-crosspost-sync"),
    # Stage 1 AI-Native Page Studio endpoints (block surgery, revisions, design-system, preflight, media & forms).
    path("api/publisher/mcp/blocks/patch/", studio.block_patch, name="mcp-block-patch"),
    path("api/publisher/mcp/blocks/insert/", studio.block_insert, name="mcp-block-insert"),
    path("api/publisher/mcp/blocks/move/", studio.block_move, name="mcp-block-move"),
    path("api/publisher/mcp/blocks/delete/", studio.block_delete, name="mcp-block-delete"),
    path("api/publisher/mcp/revisions/", studio.list_revisions, name="mcp-revisions"),
    path("api/publisher/mcp/revisions/<int:rev_id>/rollback/", studio.rollback_revision, name="mcp-revision-rollback"),
    path("api/publisher/mcp/design-system/", studio.design_system_catalog, name="mcp-design-system"),
    path("api/publisher/mcp/preflight/", studio.preflight_check, name="mcp-preflight"),
    path("api/publisher/mcp/media/search/", studio.search_media, name="mcp-media-search"),
    path("api/publisher/mcp/forms/", studio.list_forms, name="mcp-forms"),
    path("api/publisher/mcp/forms/upsert/", studio.upsert_form, name="mcp-form-upsert"),
    path("api/publisher/mcp/forms/simulate/", studio.simulate_form, name="mcp-form-simulate"),
    path("api/publisher/mcp/s1-classify/", studio.s1_classify, name="mcp-s1-classify"),
    # Stage 2 AI-Native Page Studio endpoints (MCP App workspace, navigation tree, portal-wide health audit).
    path("api/publisher/mcp/studio/", studio.studio_workspace, name="mcp-studio-workspace"),
    path("api/publisher/mcp/navigation/", studio.manage_navigation, name="mcp-navigation"),
    path("api/publisher/mcp/site-health/", studio.site_health_audit, name="mcp-site-health"),
    # Stage 3 Event-Driven Approvals & Semantic Graph Gardener endpoints.
    path("api/publisher/mcp/approvals/", approvals_views.mcp_approvals, name="mcp-approvals"),
    path("api/publisher/mcp/gardener/", gardener_views.mcp_gardener, name="mcp-gardener"),
    re_path(r"^(?P<path>.*)$", public.router, name="router"),
]
