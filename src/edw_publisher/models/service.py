"""Service models: site settings, feeds, external sync, editorial log,
AI jobs/traces and telemetry rollups. All abstract, materialised by the site.
"""
from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from edw import deferred
from edw.ai.models import BaseAIDecisionTrace, BaseAIJob, BaseAIModelArtifact
from filer.fields.file import FilerFileField
from filer.fields.image import FilerImageField


class BaseSitePortalSettings(models.Model):
    """Singleton with counters, verification codes and robots policy."""

    site_name = models.CharField("Название сайта", max_length=255, default="")
    site_url = models.URLField("Канонический адрес", default="")
    organization_json = models.JSONField("Организация (Schema.org)", default=dict, blank=True)
    canonical_hosts = models.JSONField("Боевые домены (счётчики только на них)", default=list, blank=True)

    OG_STYLE_CHOICES = (
        ("inherit", "По умолчанию из настроек проекта (EDW_PUBLISHER.OG_IMAGE.style)"),
        ("photo_overlay", "Фото статьи + водяной знак логотипа + заголовок + рубрика и домен (СМИ)"),
        ("editorial_card", "Типографическая карточка на цветной плашке (корпоративный / B2B)"),
        ("raw_image", "Чистая иллюстрация без наложения текста и плашек (НКО / портфолио)"),
    )
    favicon = FilerFileField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Favicon сайта (.ico / .svg / .png)",
        help_text="Иконка вкладки браузера и админки. При загрузке .ico также синхронизируется с /media/favicon.ico.",
    )
    logo = FilerFileField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Логотип портала (шапка)",
        help_text="Основной логотип сайта (.svg / .png). Если не выбран, используется встроенный логотип темы.",
    )
    logo_inverse = FilerFileField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Светлый логотип (тёмный футер)",
        help_text="Инверсная версия логотипа (.svg / .png) для подвала и тёмных плашек.",
    )
    og_watermark = FilerImageField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Водяной знак / логотип для Open Graph (PNG)",
        help_text="Светлый логотип на прозрачном фоне (.png), накладываемый на брендированные og:image материалов и разделов.",
    )
    og_overlay = FilerImageField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Градиентная маска Open Graph (опционально)",
        help_text="Пользовательская PNG-подложка под текст на og:image. Если не задана, применяется адаптивное затемнение.",
    )
    default_og_image = FilerImageField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Резервная обложка Open Graph (1200×630)",
        help_text="Карточка Open Graph по умолчанию для страниц без собственной иллюстрации.",
    )
    og_style = models.CharField(
        "Стиль генерации og:image",
        max_length=24,
        choices=OG_STYLE_CHOICES,
        default="inherit",
    )
    og_page_cards_enabled = models.BooleanField(
        "Автогенерация именных OG-карточек для опорных страниц (Page)",
        default=True,
        help_text=(
            "Если включено, для главной страницы и разделов без собственной обложки автоматически "
            "создаётся брендированная карточка 1200×630 с логотипом, названием раздела и доменом."
        ),
    )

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

    MCP_POLICY_CHOICES = (
        ("draft_only", "Только черновик / на утверждение (draft_only)"),
        ("allow_publish", "Разрешить прямую публикацию через MCP (allow_publish)"),
    )
    mcp_publish_policy = models.CharField(
        "Политика публикации через MCP",
        max_length=20,
        choices=MCP_POLICY_CHOICES,
        default="draft_only",
        help_text=(
            "Настраиваемое разрешение для MCP-сервиса: «draft_only» — агент создаёт черновики / "
            "отправляет на утверждение с предпросмотром; «allow_publish» — агент может сразу публиковать."
        ),
    )

    KNOWLEDGE_MODE_CHOICES = (
        ("auto", "Авто (Гибридный ONNX + PostgreSQL FTS с фолбэком)"),
        ("lexical", "Только лексический (PostgreSQL FTS + триграммы)"),
        ("off", "Отключён"),
    )
    knowledge_search_enabled = models.BooleanField(
        "Публичный поиск по базе знаний (⌘K / /search/)",
        default=True,
        help_text="Отображает кнопку быстрого поиска (⌘K) в шапке сайта и открывает страницу /search/.",
    )
    knowledge_mode = models.CharField(
        "Режим индекса знаний (Hybrid RAG)",
        max_length=16,
        choices=KNOWLEDGE_MODE_CHOICES,
        default="auto",
        help_text="«Авто» использует гибридное слияние RRF (векторный ONNX + FTS) и прозрачно переходит на FTS, если эмбеддер выключен.",
    )

    s1_auto_distill_enabled = models.BooleanField(
        "Автодообучение S1 по накопленным эталонам",
        default=True,
        help_text=(
            "Автоматически ставит фоновую задачу дообучения Laya на GPU-воркере "
            "при накоплении заданного числа новых эталонов Gold."
        ),
    )
    s1_auto_distill_threshold = models.PositiveIntegerField(
        "Порог новых Gold-эталонов для запуска дообучения S1",
        default=25,
        help_text=(
            "Минимальное количество новых эталонов AIDecisionTrace (публикации, персоны, "
            "шаблоны вёрстки, заявки веб-форм) с момента последнего обучения."
        ),
    )
    s1_auto_promote_on_gate = models.BooleanField(
        "Автопереключение воркера (Hot-Swap) при прохождении шлюза качества",
        default=True,
        help_text=(
            "Если новая версия модели успешно проходит все проверки RegressionGate без деградации "
            "метрик, она автоматически активируется на боевом воркере без участия редактора."
        ),
    )

    class Meta:
        abstract = True
        verbose_name = "Настройки сайта"
        verbose_name_plural = "Настройки сайта"

    def save(self, *args, **kwargs):
        import shutil
        from pathlib import Path
        from urllib.parse import urlsplit

        from django.apps import apps
        from django.core.cache import cache

        from .. import conf as pub_conf
        from ..seo.site import SETTINGS_CACHE_KEY

        og_watch_fields = (
            "site_name", "site_url", "og_watermark_id", "og_overlay_id",
            "default_og_image_id", "og_style", "og_page_cards_enabled",
        )
        prev_vals: dict[str, Any] = {}
        prev_logo_id = None
        if self.pk:
            prev_row = (
                type(self).objects.filter(pk=self.pk)
                .values(*og_watch_fields, "logo_id")
                .first()
            )
            if prev_row:
                prev_logo_id = prev_row.pop("logo_id", None)
                prev_vals = prev_row

        if self.logo_id and (self.logo_id != prev_logo_id or not (self.organization_json or {}).get("logo")):
            try:
                if self.logo and getattr(self.logo, "url", "") and isinstance(self.organization_json, dict):
                    base_u = (self.site_url or "").rstrip("/")
                    self.organization_json = {
                        **self.organization_json,
                        "logo": f"{base_u}{self.logo.url}" if base_u else self.logo.url,
                    }
            except Exception:
                pass

        res = super().save(*args, **kwargs)
        cache.delete(SETTINGS_CACHE_KEY)

        # Keep django.contrib.sites.Site in sync with canonical site_url / site_name
        try:
            if apps.is_installed("django.contrib.sites"):
                Site = apps.get_model("sites", "Site")
                parsed_host = urlsplit(self.site_url or "").netloc.strip()
                site_id = getattr(settings, "SITE_ID", 1)
                updates: dict[str, Any] = {}
                if parsed_host:
                    updates["domain"] = parsed_host
                if self.site_name:
                    updates["name"] = self.site_name[:50]
                if updates:
                    Site.objects.filter(pk=site_id).update(**updates)
        except Exception:
            pass

        # Mirror .ico favicon to /media/favicon.ico (Alder compatibility for legacy crawlers)
        if self.favicon_id:
            try:
                f_obj = self.favicon
                src_p = Path(f_obj.file.path)
                media_root = getattr(settings, "MEDIA_ROOT", None)
                if media_root and src_p.is_file() and src_p.suffix.lower() == ".ico":
                    dst_p = Path(media_root) / "favicon.ico"
                    dst_p.parent.mkdir(parents=True, exist_ok=True)
                    if src_p.resolve() != dst_p.resolve():
                        shutil.copyfile(src_p, dst_p)
            except Exception:
                pass

        # Invalidate generated OG covers whenever branding watermark, style, or canonical domain changes
        if prev_vals and any(getattr(self, k) != prev_vals.get(k) for k in og_watch_fields):
            for model_key in ("PUBLICATION_MODEL", "PAGE_MODEL"):
                m_name = pub_conf.get(model_key)
                if m_name:
                    try:
                        Mdl = apps.get_model(m_name)
                        Mdl.objects.exclude(og_image_path="").update(og_image_path="")
                    except Exception:
                        pass

        return res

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


class BasePoll(models.Model):
    """Interactive editorial poll embeddable via ``poll_embed`` block."""

    title = models.CharField("Вопрос опроса", max_length=300)
    description = models.TextField("Пояснение", blank=True)
    is_active = models.BooleanField("Активен", default=True, db_index=True)
    allow_multiple = models.BooleanField("Несколько вариантов", default=False)
    closes_at = models.DateTimeField("Приём голосов до", null=True, blank=True)
    legacy_id = models.IntegerField("Старый ID (Alder)", null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ("-created_at", "-id")
        verbose_name = "Опрос"
        verbose_name_plural = "Опросы"

    def __str__(self):
        return self.title

    def is_open(self, now=None) -> bool:
        from django.utils import timezone

        if not self.is_active:
            return False
        if self.closes_at and (now or timezone.now()) >= self.closes_at:
            return False
        return True

    def total_votes(self) -> int:
        return sum(int(o.votes_count or 0) for o in self.options.all())

    def options_summary(self, voted_ids: set[int] | None = None) -> list[dict]:
        opts = list(self.options.all())
        total = sum(int(o.votes_count or 0) for o in opts)
        voted = voted_ids or set()
        out = []
        for o in opts:
            cnt = int(o.votes_count or 0)
            pct = round((cnt * 100.0) / total, 1) if total > 0 else 0.0
            out.append({
                "id": o.pk,
                "text": o.text,
                "votes": cnt,
                "percent": pct,
                "voted": o.pk in voted,
            })
        return out


class BasePollOption(models.Model):
    text = models.CharField("Вариант ответа", max_length=255)
    position = models.PositiveSmallIntegerField("Порядок", default=0)
    votes_count = models.PositiveIntegerField("Голосов", default=0)

    class Meta:
        abstract = True
        ordering = ("position", "id")
        verbose_name = "Вариант опроса"
        verbose_name_plural = "Варианты опроса"

    def __str__(self):
        return self.text


class BasePollVote(models.Model):
    """Zero-PII deduplicated vote token (HMAC-SHA256 hash, never raw IP)."""

    voter_token = models.CharField("Хэш избирателя", max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        verbose_name = "Голос опроса"
        verbose_name_plural = "Голоса опросов"


class BaseFormDefinition(models.Model):
    """Configurable form definition (replaces legacy django-form-designer-ai)."""

    slug = models.SlugField("Код формы (слаг)", max_length=80, unique=True)
    title = models.CharField("Заголовок формы", max_length=255)
    description = models.TextField("Вступительный текст", blank=True)
    submit_label = models.CharField("Текст кнопки отправки", max_length=100, default="Отправить")
    success_message = models.CharField(
        "Сообщение об успешной отправке",
        max_length=255,
        default="Заявка успешно отправлена.",
    )
    error_message = models.CharField(
        "Сообщение при ошибке",
        max_length=255,
        default="Проверьте правильность заполнения полей.",
    )
    is_active = models.BooleanField("Активна", default=True, db_index=True)

    # Storage, delivery & 152-FZ controls
    log_submissions = models.BooleanField("Сохранять записи в журнале форм", default=True)
    send_email = models.BooleanField("Отправлять уведомления на e-mail", default=True)
    mail_to = models.CharField(
        "Получатели e-mail (через запятую)",
        max_length=500,
        blank=True,
        help_text="Если не указано — используются получатели FEEDBACK.recipients из настроек сайта.",
    )
    mail_subject = models.CharField("Тема письма", max_length=255, blank=True)
    webhook_url = models.URLField("Webhook URL (опционально)", blank=True)
    purge_after_delivery = models.BooleanField(
        "Удалять из журнала после успешной доставки",
        default=False,
        help_text="Удаляет запись из БД сразу после успешной отправки на e-mail или webhook.",
    )
    require_consent = models.BooleanField("Требовать согласие на обработку данных", default=False)
    consent_label = models.CharField(
        "Текст согласия",
        max_length=400,
        blank=True,
        default="Согласен(на) на обработку контактных данных для обратной связи",
    )
    require_pow = models.BooleanField("Фоновая защита Proof-of-Work", default=True)
    # Stage C — Local System-One (S1) semantic anti-spam & routing
    ai_triage_enabled = models.BooleanField("Локальный S1 ИИ-антиспам и маршрутизация", default=True)
    ai_spam_quarantine_threshold = models.FloatField(
        "Порог S1-карантина (0..1)",
        default=0.80,
        help_text="При вероятности спама >= порога заявка помещается в карантин журнала без отправки на почту и webhook.",
    )
    ai_spam_suspect_threshold = models.FloatField(
        "Порог пометки [ПРОВЕРИТЬ S1] (0..1)",
        default=0.50,
        help_text="Серая зона: письмо отправляется с префиксом [ПРОВЕРИТЬ S1] в теме.",
    )
    ai_routing_term_root = models.CharField(
        "Ветки терминов EDW для S1-маршрутизации",
        max_length=200,
        blank=True,
        default="",
        help_text="Слаги корневых веток Term через запятую (по умолчанию AI.tag_roots портала).",
    )
    routing_rules = models.JSONField(
        "Правила email-маршрутизации (slug/intent → e-mail)",
        default=dict,
        blank=True,
        help_text='Необязательная карта {"osk": "osk@domain.ru", "news_tip": "news@domain.ru"} с откатом на mail_to.',
    )
    legacy_id = models.IntegerField("Старый ID (Alder)", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ("slug",)
        verbose_name = "Форма"
        verbose_name_plural = "Формы"

    def __str__(self):
        return f"{self.title} ({self.slug})"

    def recipient_list(self) -> list[str]:
        from django.conf import settings
        from .. import conf

        raw = [addr.strip() for addr in (self.mail_to or "").replace(";", ",").split(",") if addr.strip()]
        if raw:
            return raw
        fb = conf.get("FEEDBACK") or {}
        fb_list = [str(x).strip() for x in (fb.get("recipients") or []) if str(x).strip()]
        if fb_list:
            return fb_list
        default_to = str(getattr(settings, "DEFAULT_TO_EMAIL", "") or "").strip()
        return [addr.strip() for addr in default_to.replace(";", ",").split(",") if addr.strip()]


class BaseFormField(models.Model):
    """Ordered field inside a ``BaseFormDefinition``."""

    FIELD_TYPES = (
        ("text", "Строка"),
        ("contact", "Телефон или e-mail"),
        ("email", "E-mail"),
        ("phone", "Телефон"),
        ("textarea", "Многострочный текст"),
        ("number", "Число"),
        ("select", "Выпадающий список"),
        ("radio", "Переключатели"),
        ("checkbox", "Флажок"),
        ("date", "Дата"),
        ("hidden", "Скрытое поле"),
    )

    position = models.PositiveSmallIntegerField("Порядок", default=0)
    name = models.SlugField("Имя поля (ключ)", max_length=80)
    label = models.CharField("Подпись поля", max_length=255)
    field_type = models.CharField("Тип поля", max_length=20, choices=FIELD_TYPES, default="text")
    required = models.BooleanField("Обязательное", default=True)
    placeholder = models.CharField("Подсказка (placeholder)", max_length=255, blank=True)
    help_text = models.CharField("Пояснение под полем", max_length=255, blank=True)
    choices_text = models.TextField(
        "Варианты выбора (по одному в строке)",
        blank=True,
        help_text="Для списков и переключателей: строка или значение|подпись.",
    )
    default_value = models.CharField("Значение по умолчанию", max_length=255, blank=True)
    min_length = models.PositiveIntegerField("Мин. длина", null=True, blank=True)
    max_length = models.PositiveIntegerField("Макс. длина", null=True, blank=True)
    validation_regex = models.CharField("Регулярное выражение", max_length=255, blank=True)

    class Meta:
        abstract = True
        ordering = ("position", "id")
        verbose_name = "Поле формы"
        verbose_name_plural = "Поля формы"

    def __str__(self):
        return f"{self.label} ({self.name})"

    def parsed_choices(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for line in (self.choices_text or "").splitlines():
            s = line.strip()
            if not s:
                continue
            if "|" in s:
                val, lbl = s.split("|", 1)
                out.append((val.strip(), lbl.strip()))
            else:
                out.append((s, s))
        return out


class BaseFormSubmission(models.Model):
    """JSONB form submission journal entry with spam quarantine & delivery audit."""

    STATUS_NEW = "new"
    STATUS_PROCESSED = "processed"
    STATUS_DELIVERED = "delivered"
    STATUS_SPAM = "spam"
    STATUS_SPAM_QUARANTINE = "spam_quarantine"

    STATUS_CHOICES = (
        (STATUS_NEW, "Новая"),
        (STATUS_PROCESSED, "Обработана"),
        (STATUS_DELIVERED, "Доставлена"),
        (STATUS_SPAM, "Спам (эвристики)"),
        (STATUS_SPAM_QUARANTINE, "Карантин S1 (спам)"),
    )

    status = models.CharField("Статус", max_length=20, choices=STATUS_CHOICES, default=STATUS_NEW, db_index=True)
    data = models.JSONField("Данные заявки", default=dict)
    field_labels = models.JSONField("Подписи полей", default=dict, blank=True)
    page_url = models.CharField("Страница отправки", max_length=500, blank=True)
    spam_score = models.PositiveSmallIntegerField("Спам-скор", default=0)
    spam_reasons = models.JSONField("Сработавшие эвристики", default=list, blank=True)
    ai_triage = models.JSONField("Результат S1-триажа и маршрутизации (Zero-PII)", default=dict, blank=True)
    sender_hash = models.CharField("Хэш отправителя", max_length=64, blank=True, db_index=True)
    delivered_email = models.BooleanField("Отправлено по e-mail", default=False)
    delivered_webhook = models.BooleanField("Отправлено по webhook", default=False)
    delivery_error = models.TextField("Ошибка доставки", blank=True)
    created_at = models.DateTimeField("Дата создания", auto_now_add=True, db_index=True)

    class Meta:
        abstract = True
        ordering = ("-created_at", "-id")
        verbose_name = "Запись журнала формы"
        verbose_name_plural = "Журналы форм"

    def __str__(self):
        return f"#{self.pk} ({self.get_status_display()})"

    def formatted_pairs(self) -> list[tuple[str, Any]]:
        labels = self.field_labels or {}
        payload = self.data or {}
        return [(str(labels.get(k) or k), v) for k, v in payload.items()]


class BaseContentRevision(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Versioned entity + blocks snapshot supporting Shadow Drafts (``staged``) and 1-click rollback."""

    STATE_APPLIED = "applied"
    STATE_STAGED = "staged"
    STATE_SUPERSEDED = "superseded"
    STATE_REJECTED = "rejected"

    STATE_CHOICES = (
        (STATE_APPLIED, "Применена"),
        (STATE_STAGED, "Теневой черновик (ожидает утверждения)"),
        (STATE_SUPERSEDED, "Заменена более новой"),
        (STATE_REJECTED, "Отклонена"),
    )

    entity = deferred.ForeignKey(
        "BaseEntity",
        on_delete=models.CASCADE,
        related_name="content_revisions",
        verbose_name="Объект",
    )
    entity_kind = models.CharField("Тип объекта", max_length=24, default="page", db_index=True)
    revision_number = models.PositiveIntegerField("Номер ревизии", default=1)
    state = models.CharField(
        "Состояние",
        max_length=16,
        choices=STATE_CHOICES,
        default=STATE_APPLIED,
        db_index=True,
    )
    via = models.CharField("Канал", max_length=16, default="mcp")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Инициатор",
    )
    actor_name = models.CharField("Имя инициатора", max_length=150, blank=True)
    operation = models.CharField("Операция", max_length=40, default="upsert")
    comment = models.CharField("Комментарий", max_length=500, blank=True)
    snapshot = models.JSONField("Снимок полей и блоков", default=dict)
    diff_summary = models.JSONField("Сводка изменений", default=dict, blank=True)
    created_at = models.DateTimeField("Дата создания", auto_now_add=True, db_index=True)
    applied_at = models.DateTimeField("Дата применения", null=True, blank=True)

    class Meta:
        abstract = True
        ordering = ("-revision_number", "-id")
        verbose_name = "Ревизия контента"
        verbose_name_plural = "Ревизии контента"

    def __str__(self):
        return f"Rev #{self.revision_number} [{self.state}] ({self.entity_kind} #{self.entity_id})"


class BaseKnowledgeChunk(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Ontology-grounded RAG chunk indexed in PostgreSQL 16 (FTS + float16/pgvector)."""

    entity = deferred.ForeignKey(
        "BaseEntity",
        on_delete=models.CASCADE,
        related_name="knowledge_chunks",
        verbose_name="Объект",
    )
    entity_kind = models.CharField("Тип объекта", max_length=24, default="page", db_index=True)
    block_id = models.IntegerField("ID блока", null=True, blank=True, db_index=True)
    block_type = models.CharField("Тип блока", max_length=40, blank=True, default="header")
    chunk_index = models.PositiveIntegerField("Индекс фрагмента", default=0)

    title = models.CharField("Заголовок объекта", max_length=300)
    heading_path = models.CharField("Путь секции", max_length=500, blank=True)
    url = models.CharField("URL фрагмента", max_length=500, db_index=True)
    published_year = models.PositiveSmallIntegerField("Год публикации", null=True, blank=True, db_index=True)

    term_ids = models.JSONField("Активные термины EDW", default=list, blank=True)
    key_facts = models.JSONField("Ключевые факты (GEO)", default=list, blank=True)

    content = models.TextField("Чистый текст фрагмента")
    content_hash = models.CharField("SHA-256 текста", max_length=64, db_index=True)

    search_vector = SearchVectorField("Полнотекстовый вектор (FTS)", null=True, blank=True)

    embedding_model = models.CharField("Модель эмбеддингов", max_length=80, blank=True, db_index=True)
    embedding_dim = models.PositiveSmallIntegerField("Размерность вектора", default=0)
    embedding_f16 = models.BinaryField("Вектор L2 float16", null=True, blank=True)

    updated_at = models.DateTimeField("Обновлён", auto_now=True)

    class Meta:
        abstract = True
        ordering = ("entity_id", "chunk_index", "id")
        verbose_name = "Фрагмент базы знаний (RAG)"
        verbose_name_plural = "База знаний (RAG-индекс)"
        indexes = [
            GinIndex(fields=["search_vector"], name="%(app_label)s_kb_fts_gin"),
        ]

    def __str__(self):
        sec = f" · {self.heading_path}" if self.heading_path else ""
        return f"[{self.entity_kind} #{self.entity_id}] {self.title}{sec} (#{self.chunk_index})"


class BaseLegacyRedirect(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Many-to-one legacy URL & media redirect registry bound to live EDW Entities or Filer files.

    Inspired by legacy Alder ``Redirect`` + ``redirect-url`` patterns, upgraded with direct
    polymorphic ``Entity`` / ``filer.File`` foreign keys so subsequent page renames or moves
    resolve in a single 301 hop without redirect chains.
    """

    STATUS_CHOICES = (
        (301, "301 Постоянный редирект"),
        (302, "302 Временный редирект"),
        (410, "410 Удалено навсегда (Gone)"),
    )

    old_path = models.CharField("Старый путь (URL)", max_length=500, unique=True, db_index=True)
    legacy_source_id = models.CharField(
        "Внешний ID источника",
        max_length=80,
        blank=True,
        db_index=True,
        help_text="Например wp:post:10536 или wp:page:6228 для редиректов /?p=<id>.",
    )
    target_entity = deferred.ForeignKey(
        "BaseEntity",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="legacy_redirects",
        verbose_name="Целевой объект EDW",
    )
    target_file = models.ForeignKey(
        "filer.File",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Целевой файл Filer",
    )
    target_url = models.CharField("Прямой целевой URL (резерв)", max_length=500, blank=True)
    http_status = models.PositiveSmallIntegerField("HTTP-статус", choices=STATUS_CHOICES, default=301)
    is_active = models.BooleanField("Активен", default=True, db_index=True)
    note = models.CharField("Примечание", max_length=200, blank=True)
    hits_count = models.PositiveIntegerField("Переходов", default=0)
    updated_at = models.DateTimeField("Обновлён", auto_now=True)

    class Meta:
        abstract = True
        ordering = ("old_path",)
        verbose_name = "Исторический редирект (Legacy URL)"
        verbose_name_plural = "Исторические редиректы (Legacy URL)"

    def __str__(self):
        dest = self.resolve_destination() or (self.target_url or "—")
        return f"{self.old_path} → {dest} [{self.http_status}]"

    @staticmethod
    def normalize_old_path(raw: str) -> str:
        from urllib.parse import unquote, urlparse

        s = (raw or "").strip()
        if not s:
            return "/"
        if "://" in s:
            parsed = urlparse(s)
            s = parsed.path or "/"
        else:
            s = s.split("?", 1)[0].split("#", 1)[0]
        s = unquote(s)
        return "/" + s.lstrip("/")

    def clean(self):
        super().clean()
        self.old_path = self.normalize_old_path(self.old_path)

    def save(self, *args, **kwargs):
        self.old_path = self.normalize_old_path(self.old_path)
        super().save(*args, **kwargs)

    def resolve_destination(self) -> str | None:
        if self.http_status == 410:
            return None
        if self.target_entity_id:
            ent = self.target_entity
            if ent is not None and hasattr(ent, "get_real_instance"):
                ent = ent.get_real_instance()
            if ent is not None and getattr(ent, "active", True):
                # Respect publication/page/person live status
                if hasattr(ent, "status") and getattr(ent, "status", "published") != "published":
                    pass
                elif hasattr(ent, "is_published") and not getattr(ent, "is_published", True):
                    pass
                else:
                    if getattr(ent, "path", ""):
                        return ent.path
                    fn = getattr(ent, "get_absolute_url", None)
                    if callable(fn):
                        url = fn()
                        if url:
                            return url
        if self.target_file_id and self.target_file is not None:
            try:
                if self.target_file.url:
                    return self.target_file.url
            except Exception:
                pass
        if self.target_url:
            return self.target_url
        return None
