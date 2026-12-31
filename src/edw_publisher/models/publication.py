"""Publication: typed article with an editorial FSM.

``PublicationMixin`` is abstract and is combined with the site's materialised
EDW ``Entity``::

    class Publication(PublicationMixin, Entity):
        class Meta:
            verbose_name = "Публикация"
"""
from __future__ import annotations

from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django_fsm import FSMField, transition

from .. import roles
from ..typograph import typograph_text

DRAFT = "draft"
ON_EDITING = "on_editing"
ON_APPROVAL = "on_approval"
PUBLISHED = "published"

STATUS_CHOICES = (
    (DRAFT, "Черновик"),
    (ON_EDITING, "На редактуре"),
    (ON_APPROVAL, "На утверждении"),
    (PUBLISHED, "Опубликовано"),
)

ORIGIN_CHOICES = (
    ("web", "Редакция"),
    ("mcp", "MCP-агент"),
    ("vk", "VK"),
    ("max", "MAX"),
    ("legacy_alder", "Миграция Alder"),
    ("legacy_wp", "Миграция WordPress"),
)

# Transitions that must carry an editorial comment (Alder: to_draft,
# on_approval_to_on_editing).
COMMENT_REQUIRED = {"to_draft", "return_to_editing"}


def _can_journalist(instance, user):
    return roles.has_role(user, roles.JOURNALIST)


def _can_editor(instance, user):
    return roles.has_role(user, roles.EDITOR)


def _can_chief(instance, user):
    return roles.has_role(user, roles.EDITOR_IN_CHIEF)


def live_q(prefix: str = "", now=None) -> Q:
    """Q of publicly visible publications (status + dates + flags)."""
    now = now or timezone.now()
    p = prefix
    return (
        Q(**{f"{p}status": PUBLISHED, "active": True})
        & (Q(**{f"{p}publish_at__isnull": True}) | Q(**{f"{p}publish_at__lte": now}))
        & (Q(**{f"{p}unpublish_at__isnull": True}) | Q(**{f"{p}unpublish_at__gt": now}))
        & Q(**{f"{p}archived_at__isnull": True})
    )


class PublicationQuerySetMixin:
    """Mix into the site's ``EntityQuerySet`` (and ``EntityManager``)."""

    def published(self, now=None):
        get_qs = getattr(self, "get_queryset", None)
        qs = get_qs() if callable(get_qs) else self
        prefix = "" if qs.model.__name__.lower() == "publication" else "publication__"
        return qs.filter(live_q(prefix, now))


class PublicationMixin(models.Model):
    EDW_DATE_FILTER_FIELD = "published_at"
    EDW_DATE_FILTER_LABEL = "Период публикации"

    title = models.CharField("Заголовок", max_length=255)
    subtitle = models.CharField("Подзаголовок", max_length=255, blank=True)
    lead = models.TextField("Лид", blank=True)
    tags = ArrayField(models.CharField(max_length=100), verbose_name="Теги", default=list, blank=True)

    # GEO answer capsule ("Кратко" + verifiable key facts).
    geo_summary = models.TextField("Кратко (GEO-капсула)", blank=True)
    key_facts = models.JSONField("Ключевые факты", default=list, blank=True)

    status = FSMField("Статус", default=DRAFT, choices=STATUS_CHOICES, protected=False, db_index=True)
    publish_at = models.DateTimeField("Плановая дата выпуска", null=True, blank=True, db_index=True)
    published_at = models.DateTimeField("Дата публикации", null=True, blank=True, db_index=True)
    unpublish_at = models.DateTimeField("Снять с публикации", null=True, blank=True)
    archived_at = models.DateTimeField("В архиве с", null=True, blank=True)
    pinned = models.BooleanField("Закрепить", default=False)

    erid = models.CharField("Маркировка рекламы (erid)", max_length=64, blank=True)
    origin_source = models.CharField("Источник", max_length=20, choices=ORIGIN_CHOICES, default="web")

    # Template routing: resolved automatically, a pinned value wins.
    layout_key = models.CharField("Шаблон (авто)", max_length=64, blank=True)
    pinned_layout = models.CharField("Шаблон (закреплён)", max_length=64, blank=True)

    seo_title = models.CharField("SEO title", max_length=255, blank=True)
    meta_description = models.CharField("Meta description", max_length=320, blank=True)
    no_index = models.BooleanField("Не индексировать", default=False)
    og_image_path = models.CharField("OG-обложка", max_length=255, blank=True, editable=False)

    statistic = models.PositiveIntegerField("Просмотры", default=0)
    section_path = models.CharField("Раздел (путь страницы)", max_length=500, blank=True, db_index=True,
                                    help_text="Например /sozdaem/smi/ — URL статьи будет /sozdaem/smi/<id>.html")
    legacy_url = models.CharField("Старый URL", max_length=500, blank=True, db_index=True)

    class Meta:
        abstract = True
        indexes = [GinIndex(fields=["tags"], name="%(app_label)s_pub_tags_gin")]

    # --- EDW contract -------------------------------------------------------
    @property
    def entity_name(self):
        return self.title

    def __str__(self):
        return self.title or f"Публикация #{self.pk}"

    def need_terms_validation_after_save(self, origin, **kwargs):
        changed = (
            origin is None
            or getattr(origin, "status", None) != self.status
            or getattr(origin, "date_published", None) != self.date_published
        )
        return super().need_terms_validation_after_save(origin, **kwargs) or changed

    def validate_terms(self, origin, **kwargs):
        super().validate_terms(origin, **kwargs)
        from edw.models.term import TermModel

        to_add: list[int] = []
        to_remove: list[int] = []

        # 1. Sync editorial FSM state term (e.g. entity/publication_wrapper/state/<status>)
        state_parent = TermModel.objects.filter(path__endswith="publication_wrapper/state").first()
        if state_parent is not None:
            siblings = list(state_parent.get_children().values_list("id", "slug"))
            for tid, tslug in siblings:
                if tslug == self.status:
                    to_add.append(tid)
                else:
                    to_remove.append(tid)

        # 2. Sync added-year / added-month / added-day decade terms
        dt = timezone.localtime(self.date_published or timezone.now())
        year_root = TermModel.objects.filter(slug="added-year", parent__isnull=True).first()
        if year_root is not None:
            yslug = f"added-year-{dt.year}"
            yterm, _ = TermModel.objects.get_or_create(
                slug=yslug,
                parent=year_root,
                defaults={
                    "name": str(dt.year),
                    "semantic_rule": TermModel.OR_RULE,
                    "system_flags": year_root.system_flags,
                },
            )
            for tid in year_root.get_children().exclude(pk=yterm.pk).values_list("id", flat=True):
                to_remove.append(tid)
            to_add.append(yterm.pk)

        month_root = TermModel.objects.filter(slug="added-month", parent__isnull=True).first()
        if month_root is not None:
            mslug = f"added-month-{dt.month:02d}"
            mterm = month_root.get_children().filter(slug=mslug).first()
            if mterm is not None:
                for tid in month_root.get_children().exclude(pk=mterm.pk).values_list("id", flat=True):
                    to_remove.append(tid)
                to_add.append(mterm.pk)

        day_root = TermModel.objects.filter(slug="added-day", parent__isnull=True).first()
        if day_root is not None:
            dslug = "added-day-01-10" if dt.day <= 10 else ("added-day-11-20" if dt.day <= 20 else "added-day-21-31")
            dterm = day_root.get_children().filter(slug=dslug).first()
            if dterm is not None:
                for tid in day_root.get_children().exclude(pk=dterm.pk).values_list("id", flat=True):
                    to_remove.append(tid)
                to_add.append(dterm.pk)

        if to_remove:
            self.terms.remove(*to_remove)
        if to_add:
            self.terms.add(*to_add)

    def clean(self):
        super().clean()
        self.title = typograph_text(self.title)
        self.subtitle = typograph_text(self.subtitle)
        self.lead = typograph_text(self.lead)
        if len(self.title) > 120:
            raise ValidationError({"title": "Не более 120 символов."})
        if self.publish_at and self.unpublish_at and self.unpublish_at <= self.publish_at:
            raise ValidationError({"unpublish_at": "Должна быть позже даты выпуска."})

    # --- Derived ------------------------------------------------------------
    def get_detail_url(self, data_mart=None):
        section = self.section_path or "/"
        if not section.endswith("/"):
            section += "/"
        return f"{section}{self.pk}.html"

    def get_absolute_url(self, request=None, format=None):
        return self.get_detail_url()

    def get_markdown_url(self):
        return self.get_detail_url().removesuffix(".html") + ".md"

    def with_erid_url(self, url: str) -> str:
        """Append ``?erid=<token>`` to outbound promotional links per ORD rules."""
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        token = (self.erid or "").strip()
        if not token or not url:
            return url
        parts = urlsplit(url)
        q = dict(parse_qsl(parts.query, keep_blank_values=True))
        q.setdefault("erid", token)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))

    @staticmethod
    def normalize_redirect_url(raw_url: str, *, strict: bool = True) -> str:
        """Validate and normalize an external or local redirect target URL."""
        from urllib.parse import urlsplit, urlunsplit

        val = str(raw_url or "").strip()
        if not val:
            return ""
        # Strip trailing empty '#' fragment often left in CMS copy-pastes.
        if val.endswith("#"):
            val = val[:-1].strip()
        if not val:
            return ""
        if val.startswith("/") and not val.startswith("//"):
            return val
        parts = urlsplit(val)
        if parts.scheme.lower() in ("http", "https") and parts.netloc:
            return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path, parts.query, parts.fragment))
        if strict:
            raise ValidationError(
                {"redirect_url": "Укажите полный URL (https://...) или локальный путь, начинающийся с «/»."}
            )
        return ""

    @staticmethod
    def ensure_redirect_url_term():
        """Ensure ``entity/publication_wrapper/redirect-url`` characteristic term exists."""
        from edw.models.term import TermModel

        term = TermModel.objects.filter(path="entity/publication_wrapper/redirect-url").first()
        if term is not None:
            changed = False
            if not term.attributes.is_characteristic:
                term.attributes.is_characteristic = True
                changed = True
            if not term.active:
                term.active = True
                changed = True
            if changed:
                term.save()
            return term

        ent_root, _ = TermModel.objects.get_or_create(
            slug="entity",
            parent=None,
            defaults={"name": "Объект", "semantic_rule": TermModel.OR_RULE, "active": True},
        )
        pub_wrapper, _ = TermModel.objects.get_or_create(
            slug="publication_wrapper",
            parent=ent_root,
            defaults={
                "name": "Публикация",
                "semantic_rule": TermModel.AND_RULE,
                "view_class": "hide-in-tree hide-in-ribbon hide-in-baloon",
                "active": True,
            },
        )
        term = TermModel.objects.filter(slug="redirect-url", parent=pub_wrapper).first()
        if term is None:
            term = TermModel(
                slug="redirect-url",
                parent=pub_wrapper,
                name="Перенаправление",
                semantic_rule=TermModel.OR_RULE,
                view_class="hide-in-meta hide-in-characteristics hide-in-baloon hide-in-tree",
                active=True,
            )
        term.attributes.is_characteristic = True
        term.active = True
        term.save()
        return term

    def get_redirect_url(self) -> str:
        """Return validated ``redirect-url`` characteristic target if configured."""
        if not self.pk:
            return ""
        cached = self.__dict__.get("_cached_redirect_url")
        if cached is not None:
            return cached
        from edw.models.related import AdditionalEntityCharacteristicOrMarkModel

        raw = (
            AdditionalEntityCharacteristicOrMarkModel.objects.filter(
                entity_id=self.pk,
                term__slug="redirect-url",
            )
            .values_list("value", flat=True)
            .first()
            or ""
        )
        clean = self.normalize_redirect_url(raw, strict=False)
        self.__dict__["_cached_redirect_url"] = clean
        return clean

    def set_redirect_url(self, raw_url: str) -> str:
        """Create, update, or clear the ``entity/publication_wrapper/redirect-url`` characteristic."""
        if not self.pk:
            raise ValueError("Сохраните публикацию перед установкой redirect_url.")
        from edw.models.related import AdditionalEntityCharacteristicOrMarkModel

        clean = self.normalize_redirect_url(raw_url, strict=True)
        if not clean:
            AdditionalEntityCharacteristicOrMarkModel.objects.filter(
                entity_id=self.pk,
                term__slug="redirect-url",
            ).delete()
            self.__dict__["_cached_redirect_url"] = ""
            return ""

        term = self.ensure_redirect_url_term()
        AdditionalEntityCharacteristicOrMarkModel.objects.filter(
            entity_id=self.pk,
            term__slug="redirect-url",
        ).exclude(term_id=term.pk).delete()
        AdditionalEntityCharacteristicOrMarkModel.objects.update_or_create(
            entity_id=self.pk,
            term_id=term.pk,
            defaults={"value": clean},
        )
        self.__dict__["_cached_redirect_url"] = clean
        return clean

    @property
    def effective_layout(self) -> str:
        return self.pinned_layout or self.layout_key

    @property
    def date_published(self):
        return self.published_at or self.publish_at or self.created_at

    def is_live(self, now=None) -> bool:
        now = now or timezone.now()
        return (
            self.status == PUBLISHED
            and self.active
            and (self.publish_at is None or self.publish_at <= now)
            and (self.unpublish_at is None or self.unpublish_at > now)
            and self.archived_at is None
        )

    def get_short_subtitle(self, words: int = 28) -> str:
        import re
        from django.utils.html import strip_tags
        from django.utils.text import Truncator

        sub = strip_tags(self.subtitle or "").strip()
        body = strip_tags(self.lead or self.geo_summary or self.meta_description or "").strip()
        if sub and body and self.get_redirect_url() and len(sub) <= 64 and not body.lower().startswith(sub.lower()):
            raw = f"{sub} — {body}"
        else:
            raw = body or sub
        raw = re.sub(r"\s+", " ", raw)
        raw = re.sub(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\s]+", "", raw)
        letters = [ch for ch in raw if ch.isalpha()]
        if len(letters) >= 24 and (sum(1 for ch in letters if ch.isupper()) / len(letters)) > 0.72:
            keep_upper = {
                "РАС", "ОВЗ", "НКО", "ПМПК", "МСЭ", "ИПРА", "РФ", "БРОО", "ФРЦ",
                "АДК", "АФК", "СМИ", "ФЗ", "ООН", "ВОЗ", "ИТ", "ИИ", "ПО", "ЭВМ",
                "БД", "ГИС", "СБП", "I", "II", "III", "IV", "V", "VI", "VII", "VIII",
                "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX",
            }
            low = raw.lower()
            tokens = re.split(r"(\W+)", low)
            cap_next = True
            rebuilt: list[str] = []
            for tok in tokens:
                if not tok:
                    continue
                if tok.isalpha():
                    up = tok.upper()
                    if up in keep_upper:
                        rebuilt.append(up)
                    elif cap_next:
                        rebuilt.append(tok[:1].upper() + tok[1:])
                    else:
                        rebuilt.append(tok)
                    cap_next = False
                else:
                    rebuilt.append(tok)
                    if any(mark in tok for mark in (".", "!", "?", "«", "\"")):
                        if "»" not in tok:
                            cap_next = True
            raw = "".join(rebuilt)
        return Truncator(raw).words(words, truncate="\u2026")

    @classmethod
    def prefetch_summary_extra(cls, entities, context=None) -> None:
        """Batch-prefetch terms, EntityImage covers, and redirect-url characteristics for card lists."""
        ent_list = [e for e in (entities or ()) if getattr(e, "pk", None)]
        if not ent_list:
            return

        from django.db.models import prefetch_related_objects
        from edw.models.related import AdditionalEntityCharacteristicOrMarkModel

        lookups: list[str] = []
        sample = ent_list[0]
        if hasattr(sample, "terms") and "terms" not in getattr(sample, "_prefetched_objects_cache", {}):
            lookups.append("terms")
        if hasattr(sample, "entityimage_set") and "entityimage_set" not in getattr(
            sample, "_prefetched_objects_cache", {}
        ):
            lookups.append("entityimage_set__image")
        if lookups:
            try:
                prefetch_related_objects(ent_list, *lookups)
            except Exception:
                pass

        missing_redir = [e for e in ent_list if "_cached_redirect_url" not in e.__dict__]
        if missing_redir:
            pks = [e.pk for e in missing_redir]
            redir_by_eid: dict[int, str] = {}
            for eid, raw_val in AdditionalEntityCharacteristicOrMarkModel.objects.filter(
                entity_id__in=pks,
                term__slug="redirect-url",
            ).values_list("entity_id", "value"):
                if eid not in redir_by_eid and raw_val:
                    redir_by_eid[int(eid)] = cls.normalize_redirect_url(raw_val, strict=False)
            for e in missing_redir:
                e.__dict__["_cached_redirect_url"] = redir_by_eid.get(int(e.pk), "")

    def get_summary_extra(self, context=None):
        from django.utils.formats import date_format

        dt = self.date_published
        pub_date_display = ""
        if dt is not None:
            try:
                pub_date_display = date_format(timezone.localtime(dt), "j E Y")
            except Exception:
                pub_date_display = ""

        rubrics: list[str] = []
        if self.pk and hasattr(self, "terms"):
            try:
                primary_rubrics: list[str] = []
                genre_rubrics: list[str] = []
                origin_rubrics: list[str] = []
                seen: set[str] = set()
                for t in self.terms.all():
                    if not getattr(t, "active", True) or getattr(t, "parent_id", None) is None:
                        continue
                    t_path = str(getattr(t, "path", "") or "")
                    if t_path.startswith((
                        "entity/", "added-year", "added-month", "added-day",
                        "person-", "view-layout/", "content-shape/", "publication-rel/",
                    )):
                        continue
                    t_name = str(getattr(t, "name", "") or "").strip()
                    if not t_name or t_name in seen:
                        continue
                    seen.add(t_name)
                    if t_path.startswith("publication-origin/"):
                        if not t_path.endswith("/own"):
                            origin_rubrics.append(t_name)
                    elif t_path.startswith("publication-genre/"):
                        genre_rubrics.append(t_name)
                    else:
                        primary_rubrics.append(t_name)
                rubrics = (primary_rubrics + genre_rubrics + origin_rubrics)[:3]
            except Exception:
                rubrics = []

        redir_url = self.get_redirect_url()
        redir_domain = ""
        if redir_url:
            if redir_url.startswith("/"):
                redir_domain = "PDF" if redir_url.lower().endswith(".pdf") else ""
            else:
                from urllib.parse import urlsplit

                host = (urlsplit(redir_url).hostname or "").lower()
                if host.startswith("www."):
                    host = host[4:]
                redir_domain = host

        return {
            "url": self.get_detail_url(),
            "short_subtitle": self.get_short_subtitle(),
            "published_at": dt.isoformat() if dt else None,
            "published_date_display": pub_date_display,
            "rubrics": rubrics,
            "tags": list(self.tags or []),
            "section_path": self.section_path or "/",
            "is_redirect": bool(redir_url),
            "redirect_domain": redir_domain,
        }

    # --- Editorial FSM ------------------------------------------------------
    @transition(field=status, source=DRAFT, target=ON_EDITING, permission=_can_journalist,
                custom={"label": "На редактуру"})
    def send_to_editing(self):
        pass

    @transition(field=status, source=ON_EDITING, target=DRAFT, permission=_can_journalist,
                custom={"label": "Вернуть в черновик"})
    def to_draft(self):
        pass

    @transition(field=status, source=ON_EDITING, target=ON_APPROVAL, permission=_can_editor,
                custom={"label": "На утверждение"})
    def send_to_approval(self):
        pass

    @transition(field=status, source=ON_APPROVAL, target=ON_EDITING, permission=_can_editor,
                custom={"label": "Вернуть на редактуру"})
    def return_to_editing(self):
        pass

    @transition(field=status, source=[ON_APPROVAL, DRAFT, ON_EDITING], target=PUBLISHED,
                permission=_can_chief, custom={"label": "Опубликовать"})
    def publish(self):
        now = timezone.now()
        if not self.published_at:
            self.published_at = self.publish_at if (self.publish_at and self.publish_at > now) else now

    @transition(field=status, source=PUBLISHED, target=ON_APPROVAL, permission=_can_chief,
                custom={"label": "Снять на утверждение"})
    def unpublish(self):
        pass
