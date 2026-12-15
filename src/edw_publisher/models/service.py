"""Service models: site settings, feeds, external sync, editorial log,
AI jobs/traces and telemetry rollups. All abstract, materialised by the site.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models
from edw import deferred


class BaseSitePortalSettings(models.Model):
    """Singleton with counters, verification codes and robots policy."""

    site_name = models.CharField("Название сайта", max_length=255, default="")
    site_url = models.URLField("Канонический адрес", default="")
    organization_json = models.JSONField("Организация (Schema.org)", default=dict, blank=True)
    canonical_hosts = models.JSONField("Боевые домены (счётчики только на них)", default=list, blank=True)

    yandex_metrika_id = models.CharField("Яндекс.Метрика ID", max_length=32, blank=True)
    yandex_metrika_webvisor = models.BooleanField("Вебвизор", default=True)
    top_mail_ru_id = models.CharField("VK / Top.Mail.Ru ID", max_length=32, blank=True)
    ga4_id = models.CharField("GA4 Measurement ID", max_length=32, blank=True)
    gtm_id = models.CharField("GTM container ID", max_length=32, blank=True)
    liveinternet = models.BooleanField("LiveInternet", default=False)
    rambler_top100_id = models.CharField("Rambler Top-100 ID", max_length=32, blank=True)
    mediascope_id = models.CharField("Mediascope ID", max_length=64, blank=True)

    yandex_verification = models.CharField("yandex-verification", max_length=64, blank=True)
    google_verification = models.CharField("google-site-verification", max_length=128, blank=True)
    zen_verification = models.CharField("zen-verification", max_length=128, blank=True)
    extra_head_html = models.TextField("Доп. код в <head> (только superuser)", blank=True)

    cookie_banner_enabled = models.BooleanField("Плашка cookies", default=False)
    cookie_banner_text = models.TextField("Текст плашки cookies", blank=True)

    allow_search_bots = models.BooleanField("Пускать поисковых и ответных ботов", default=True)
    allow_training_bots = models.BooleanField("Пускать обучающих AI-ботов", default=True)
    robots_extra = models.TextField("Доп. правила robots.txt", blank=True)

    llms_intro = models.TextField("Вступление /llms.txt", blank=True)

    class Meta:
        abstract = True
        verbose_name = "Настройки сайта"
        verbose_name_plural = "Настройки сайта"

    def __str__(self):
        return self.site_name or "Настройки сайта"


class BaseSyndicationFeed(models.Model, metaclass=deferred.ForeignKeyBuilder):
    slug = models.SlugField("Слаг", max_length=64, unique=True)
    title = models.CharField("Название", max_length=255)
    path = models.CharField("URL фида", max_length=255, unique=True,
                            help_text="Например /feed/rss.xml или /feed/yandex_dzen.rss")
    adapter_key = models.CharField("Формат", max_length=40)
    data_mart = deferred.ForeignKey("BaseDataMart", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="Витрина отбора")
    limit = models.PositiveIntegerField("Лимит записей", default=50)
    max_age_days = models.PositiveIntegerField("Окно свежести (дней, 0 = без ограничения)", default=0)
    options = models.JSONField("Опции адаптера", default=dict, blank=True)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        abstract = True
        verbose_name = "Фид синдикации"
        verbose_name_plural = "Фиды синдикации"

    def __str__(self):
        return f"{self.title} ({self.path})"


class BaseExternalPublicationSync(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Idempotent link «publication ⇄ external post» (VK, MAX, ...)."""

    DIRECTION_CHOICES = (("out", "Сайт → канал"), ("in", "Канал → сайт"))
    STATE_CHOICES = (("pending", "В очереди"), ("synced", "Синхронизировано"),
                     ("failed", "Ошибка"), ("deleted", "Удалено"))

    entity = deferred.ForeignKey("BaseEntity", on_delete=models.CASCADE, related_name="external_syncs")
    channel = models.CharField("Канал", max_length=40)
    external_id = models.CharField("Внешний ID", max_length=128, blank=True)
    external_url = models.URLField("Внешний URL", blank=True)
    direction = models.CharField("Направление", max_length=3, choices=DIRECTION_CHOICES)
    synced_hash = models.CharField("Хэш контента", max_length=64, blank=True)
    sync_state = models.CharField("Состояние", max_length=10, choices=STATE_CHOICES, default="pending")
    last_error = models.TextField("Последняя ошибка", blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        verbose_name = "Синхронизация с каналом"
        verbose_name_plural = "Синхронизации с каналами"
        constraints = [
            models.UniqueConstraint(fields=["channel", "external_id"], name="%(app_label)s_ext_sync_unique",
                                    condition=~models.Q(external_id="")),
        ]


class BaseEditorialEvent(models.Model, metaclass=deferred.ForeignKeyBuilder):
    entity = deferred.ForeignKey("BaseEntity", on_delete=models.CASCADE, related_name="editorial_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+")
    actor_role = models.CharField(max_length=20, blank=True)
    via = models.CharField("Канал действия", max_length=10, default="admin")  # admin | mcp | api
    transition = models.CharField(max_length=40, blank=True)
    from_state = models.CharField(max_length=20, blank=True)
    to_state = models.CharField(max_length=20, blank=True)
    comment = models.TextField(blank=True)
    changed_fields = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        abstract = True
        ordering = ("-created_at",)
        verbose_name = "Событие редакции"
        verbose_name_plural = "Журнал редакции"


class BaseAIJob(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Queue item for System-One/Two analysis (pull-worker friendly)."""

    STATE_CHOICES = (("queued", "В очереди"), ("taken", "В работе"), ("done", "Готово"), ("failed", "Ошибка"))

    entity = deferred.ForeignKey("BaseEntity", on_delete=models.CASCADE, related_name="ai_jobs")
    kind = models.CharField(max_length=30, default="analyze")
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default="queued", db_index=True)
    payload = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    backend = models.CharField(max_length=30, blank=True)
    error = models.TextField(blank=True)
    taken_by = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ("created_at",)
        verbose_name = "ИИ-задача"
        verbose_name_plural = "ИИ-задачи"


class BaseAIDecisionTrace(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Teacher · shadow student · human gold for distillation datasets."""

    entity = deferred.ForeignKey("BaseEntity", on_delete=models.CASCADE, related_name="ai_traces")
    term_tree_version = models.CharField(max_length=64)
    questions = models.JSONField(default=dict)
    teacher_backend = models.CharField(max_length=30, blank=True)
    teacher_answers = models.JSONField(default=dict, blank=True)
    student_backend = models.CharField(max_length=30, blank=True)
    student_answers = models.JSONField(default=dict, blank=True)
    gold_terms = models.JSONField(default=list, blank=True)
    gold_layout = models.CharField(max_length=64, blank=True)
    agreement = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    gold_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True
        ordering = ("-created_at",)
        verbose_name = "ИИ-трасса решения"
        verbose_name_plural = "ИИ-трассы решений"


class BaseTelemetryRollup(models.Model):
    """Hourly aggregate per route group and audience."""

    bucket = models.DateTimeField(db_index=True)
    route = models.CharField(max_length=120)
    audience = models.CharField(max_length=20)  # human | search | llm | rss | other
    fmt = models.CharField(max_length=10, default="html")  # html | md | llms | feed | api
    hits = models.PositiveIntegerField(default=0)
    errors_4xx = models.PositiveIntegerField(default=0)
    errors_5xx = models.PositiveIntegerField(default=0)
    total_ms = models.FloatField(default=0)
    db_ms = models.FloatField(default=0)
    db_queries = models.PositiveIntegerField(default=0)
    hist = models.JSONField(default=dict)  # latency histogram buckets

    class Meta:
        abstract = True
        verbose_name = "Телеметрия (час)"
        verbose_name_plural = "Телеметрия"
        constraints = [
            models.UniqueConstraint(fields=["bucket", "route", "audience", "fmt"],
                                    name="%(app_label)s_telemetry_unique"),
        ]
