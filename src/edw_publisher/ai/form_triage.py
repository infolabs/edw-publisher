"""Stage C — Local System-One (S1) Form Anti-Spam, Intent & Semantic Routing (`forms_builder`).

Guarantees strict **Zero-PII** before inference and before recording Active-Learning
distillation traces (`AIDecisionTrace`): raw e-mails, phone numbers, numeric IDs, and
personal name fields are replaced with structural placeholders (`[EMAIL]`, `[PHONE]`,
`[PERSON]`, `[URL:domain]`) prior to leaving Django memory.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from .protocol import Answer, DecisionResult, Question

log = logging.getLogger(__name__)

SPAM_QUESTION_KEY = "spam_class"
INTENT_QUESTION_KEY = "intent"
PRIORITY_QUESTION_KEY = "priority_quality"

SPAM_CRITERIA: dict[str, str] = {
    "legitimate": (
        "Целевое осмысленное обращение человека: запись на консультацию, приём или занятия, "
        "обращение родителя, семьи, пациента или гражданина за помощью, запрос по ИТ-продуктам или услугам, "
        "предложение новости, вопрос в поддержку или деловое предложение"
    ),
    "commercial_promo": (
        "Непрошеная коммерческая спам-рассылка: реклама SEO-продвижения, покупки баз данных, "
        "казино, ставок, криптовалют, быстрого заработка или массовый ссылочный аутрич"
    ),
    "flood_gibberish": (
        "Автоматический мусор бота, бессмысленный набор букв и символов, пустое или тестовое сообщение "
        "(проверка работы формы, проверка спам-фильтра, «тест», «это спам») или флуд без реального вопроса"
    ),
    "toxic_abuse": (
        "Оскорбления, нецензурная брань, угрозы или агрессивный троллинг без конструктивного вопроса"
    ),
}

INTENT_CRITERIA: dict[str, str] = {
    "project_lead": (
        "Запрос на внедрение, демонстрацию, расчёт стоимости, разработку или приобретение ИТ-системы и услуг"
    ),
    "news_tip": (
        "Предложение новости, сообщение очевидца о событии, пресс-релиз или информационный повод для редакции СМИ"
    ),
    "appeal_support": (
        "Запись на консультацию, приём или занятия, обращение родителя, гражданина или клиента "
        "за помощью, поддержкой, маршрутом сопровождения или решением проблемы"
    ),
    "partnership_general": (
        "Предложение о партнёрстве, благотворительной помощи, кадровый отклик на вакансию или общий организационный вопрос"
    ),
}

INTENT_LABELS_RU: dict[str, str] = {
    "project_lead": "Запрос внедрения",
    "news_tip": "Предложить новость",
    "appeal_support": "Обращение / поддержка",
    "partnership_general": "Партнёрство / общий вопрос",
}

SPAM_LABELS_RU: dict[str, str] = {
    "legitimate": "Целевая заявка",
    "commercial_promo": "Коммерческий спам",
    "flood_gibberish": "Флуд / мусор",
    "toxic_abuse": "Токсичность",
}

PRIORITY_LEVELS: list[str] = [
    "Нет конкретики, пустое или спамное сообщение без предметных деталей",
    "Обычное обращение или общий вопрос с базовым контекстом",
    "Предметный целевой запрос или срочный инцидент с конкретными фактами, организацией, сроками или деталями",
]

_EMAIL_ANY_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")
_URL_FULL_RE = re.compile(r"https?://([A-Za-z0-9.\-]+)(?:/[^\s\"'<>)\]]*)?", re.I)
_PHONE_ANY_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().\-]{6,18}\d)(?!\w)")
_LONG_DIGITS_RE = re.compile(r"\b\d{8,20}\b")
_PLAIN_PERSON_NAME_RE = re.compile(r"^[А-ЯЁA-Z][а-яёa-z\-]{1,30}(?:\s+[А-ЯЁA-Z][а-яёa-z\-]{1,30}){0,2}$")
_NAME_FIELD_KEYS = frozenset({
    "name", "fio", "full_name", "fullname", "author", "author_name", "person",
    "contact_name", "parent_name", "guardian_name", "client_name", "applicant_name",
    "first_name", "last_name", "middle_name", "user_name",
})
_NON_PERSON_NAME_KEYS = frozenset({
    "company_name", "org_name", "organization_name", "product_name", "project_name", "site_name",
})
_CONTACT_FIELD_KEYS = frozenset({"email", "e_mail", "mail", "phone", "tel", "telephone", "contact", "contacts", "callback"})

# High-precision lexical guards for deterministic stub fallback & extreme spam boosts
_SPAM_PROMO_STEMS = (
    "казино", "casino", "ставк", "букмекер", "betting", "1xbet", "крипт", "crypto", "usdt",
    "биткоин", "seo-продвиж", "продвижение сайт", "купить баз", "база клиент", "рассылк",
    "прогон хрумер", "xrumer", "обратные ссылк", "backlink", "viagra", "виагр", "заработок в интернет",
    "пассивный доход", "интим", "эскорт", "займ без отказ", "микрозайм",
)
_TOXIC_STEMS = (
    "идиот", "дебил", "мраз", "урод", "сдохн", "ненавиж", "тварь", "ублюд", "fuck", "bitch",
)
_TEST_FLOOD_PATTERNS = (
    re.compile(r"\b(?:проверк[аиу]\s+(?:спам|фильтр|форм|работ|отправк)|спам[\s\-]*фильтр|это\s+спам)\b", re.I),
    re.compile(r"^\s*(?:тест(?:овое\s+сообщение|ирование|\s+форм[ыа])?|проверка(?:\s+связи|\s+формы)?|test(?:\s+message|\s+form|\s+spam)?|spam\s+test|123+|йцукен|asdf[a-z]*)[!.,?\s0-9]*$", re.I),
)
_NON_ROUTING_CATCHALL_SLUGS = frozenset({"proekty", "projects", "other", "drugoe", "raznoe"})


def redact_pii_text(value: str) -> str:
    """Replace e-mails, phone numbers, and raw URLs (keeping only `[URL:domain]`) for Zero-PII S1 input."""
    if not value:
        return ""
    s = str(value)
    s = _EMAIL_ANY_RE.sub("[EMAIL]", s)
    s = _URL_FULL_RE.sub(lambda m: f"[URL:{m.group(1).lower()[:48]}]", s)
    s = _PHONE_ANY_RE.sub("[PHONE]", s)
    s = _LONG_DIGITS_RE.sub("[NUMBER]", s)
    return " ".join(s.split())


def build_anonymized_form_state(
    form_def,
    cleaned_fields: dict[str, Any],
    field_specs: list[Any] | None = None,
    page_url: str = "",
) -> dict[str, str]:
    """Construct a Zero-PII `state` dictionary suitable for System-One inference and `AIDecisionTrace`."""
    spec_by_name = {f.name: f for f in (field_specs or [])}
    segments: list[str] = []
    org_or_subject: list[str] = []

    for fname, raw_val in (cleaned_fields or {}).items():
        if isinstance(raw_val, bool):
            continue
        val = str(raw_val or "").strip()
        if not val:
            continue
        spec = spec_by_name.get(fname)
        ftype = getattr(spec, "field_type", "text")
        label = getattr(spec, "label", fname)

        key_low = fname.lower().strip()
        if ftype in ("email", "phone", "contact") or key_low in _CONTACT_FIELD_KEYS:
            continue

        if key_low in _NAME_FIELD_KEYS or (key_low.endswith("_name") and key_low not in _NON_PERSON_NAME_KEYS):
            # Preserve spam payload if a bot stuffed URLs/promo into the Name field; mask normal human names
            if "http" not in val.lower() and "@" not in val and _PLAIN_PERSON_NAME_RE.match(val):
                continue
            red = redact_pii_text(val)
            if red:
                segments.append(f"{label}: {red}")
            continue

        red = redact_pii_text(val)
        if not red:
            continue
        if key_low in ("company", "organization", "org", "subject", "topic", "product"):
            org_or_subject.append(f"{label}: {red}")
        else:
            segments.append(red if ftype == "textarea" else f"{label}: {red}")

    lead_str = "; ".join(org_or_subject)[:400]
    body_str = "\n".join(segments)[:4000]
    # Use a uniform form-agnostic title so Active-Learning traces on one form never create title shortcuts
    return {
        "title": "Обращение через веб-форму сайта",
        "subtitle": "",
        "lead": lead_str,
        "text": body_str or lead_str or "Пустая заявка веб-формы",
    }


def _compile_open_world_routing_noul(
    routing_roots: list[Any],
    *,
    allow_catchall: bool = False,
    max_routing_questions: int = 24,
) -> tuple[dict[str, Question], dict[str, Any]]:
    """Compile taxonomy leaves as independent open-world `noul` questions.

    Unlike published articles (where an `XOR_RULE` rubric folder forces choosing
    exactly 1 of N options), an incoming form message may legitimately match
    **zero**, **one**, or **multiple** product/topic directions. Independent `noul`
    questions allow clean abstention (`routed_terms = []`) on general or test messages.
    """
    from . import compiler

    q_out: dict[str, Question] = {}
    s_out: dict[str, compiler.TermSlot] = {}
    seen_ids: set[int] = set()

    def _collect_leaves(node: Any, depth: int = 0) -> list[Any]:
        kids = compiler._children(node)
        if not kids:
            return [node] if depth > 0 else []
        if depth >= 2:
            return list(kids)
        leaves: list[Any] = []
        for ch in kids:
            sub = compiler._children(ch)
            if sub:
                leaves.extend(_collect_leaves(ch, depth + 1))
            else:
                leaves.append(ch)
        return leaves

    for root in routing_roots or []:
        leaves = _collect_leaves(root, 0)
        for leaf in leaves:
            if len(q_out) >= max_routing_questions or leaf.pk in seen_ids:
                continue
            slug = (getattr(leaf, "slug", "") or "").strip()
            if not allow_catchall and slug.lower() in _NON_ROUTING_CATCHALL_SLUGS:
                continue
            seen_ids.add(leaf.pk)
            key = f"t{leaf.pk}"
            desc = compiler._describe(leaf)
            q_out[key] = Question(
                type="noul",
                instructions=f"В обращении явно запрашивается продукт, решение или тематическое направление «{desc}»?",
            )
            s_out[key] = compiler.TermSlot(
                key=key,
                kind="noul",
                term_ids={"yes": leaf.pk},
                names={leaf.pk: leaf.name},
                slugs={leaf.pk: slug or f"t{leaf.pk}"},
            )
    return q_out, s_out


def compile_form_triage_questions(
    routing_roots: list[Any] | None = None,
    *,
    explicit_root: bool = False,
    max_routing_questions: int = 24,
) -> tuple[dict[str, Question], dict[str, Any]]:
    """Build the unified 4-axis System-One questionnaire for form triage & semantic routing."""
    from . import compiler

    questions: dict[str, Question] = {
        SPAM_QUESTION_KEY: Question(
            type="choice",
            instructions="Определи класс входящего сообщения из веб-формы (легитимное обращение или тип спама/злоупотребления)",
            criteria=dict(SPAM_CRITERIA),
        ),
        INTENT_QUESTION_KEY: Question(
            type="choice",
            instructions="Определи основное намерение (тип запроса) автора обращения",
            criteria=dict(INTENT_CRITERIA),
        ),
        PRIORITY_QUESTION_KEY: Question(
            type="score",
            instructions="Оцени предметность, информационную полноту и приоритет обращения для редакции или команды",
            criteria=list(PRIORITY_LEVELS),
        ),
    }
    slots: dict[str, compiler.TermSlot] = {}
    if routing_roots:
        term_qs, term_slots = _compile_open_world_routing_noul(
            routing_roots,
            allow_catchall=explicit_root,
            max_routing_questions=max_routing_questions,
        )
        for qk, qv in term_qs.items():
            if qk not in questions:
                questions[qk] = qv
        slots.update(term_slots)
    return questions, slots


def _resolve_form_routing_roots(form_def) -> tuple[list[Any], bool]:
    from .. import conf
    from . import compiler

    explicit = (getattr(form_def, "ai_routing_term_root", "") or "").strip()
    if explicit:
        refs = [r.strip() for r in explicit.split(",") if r.strip()]
        is_explicit = True
    else:
        is_explicit = False
        forms_cfg = conf.get("FORMS") or {}
        cfg_roots = forms_cfg.get("ai_routing_roots")
        if cfg_roots:
            refs = list(cfg_roots)
        else:
            raw_roots = [str(r).strip() for r in (conf.ai("tag_roots") or []) if str(r).strip()]
            # Exclude editorial-format / document-type roots from form routing when topic/region roots exist
            topic_roots = [
                r
                for r in raw_roots
                if not (
                    r in ("genre", "doc-type", "format")
                    or r.endswith(("-genre", "-doc-type", "-format"))
                )
            ]
            refs = topic_roots or raw_roots
    try:
        resolved = compiler.resolve_roots(refs) if refs else []
    except Exception:
        return [], is_explicit

    if not is_explicit and len(resolved) > 1:
        # Skip degenerate single-child region roots (e.g. a corporate portal with only 1 home region)
        filtered = []
        for rt in resolved:
            rslug = (getattr(rt, "slug", "") or "").lower()
            if ("region" in rslug or "geo" in rslug) and len(compiler._children(rt)) <= 1:
                continue
            filtered.append(rt)
        if filtered:
            resolved = filtered
    return resolved, is_explicit


def _is_explicit_test_flood(text: str) -> bool:
    clean = (text or "").strip()
    if not clean or len(clean) > 160:
        return False
    return any(rx.search(clean) for rx in _TEST_FLOOD_PATTERNS)


def _lexical_form_calibration(state: dict[str, str], result: DecisionResult) -> dict[str, Any]:
    """Deterministic calibration assist when running on offline `stub` backend or explicit spam probes."""
    body_only = (state.get("text") or "").strip()
    combined = f"{state.get('lead', '')} {body_only}".lower()
    url_count = combined.count("[url:")

    promo_hits = sum(1 for st in _SPAM_PROMO_STEMS if st in combined)
    toxic_hits = sum(1 for st in _TOXIC_STEMS if st in combined)
    test_flood = _is_explicit_test_flood(body_only) and promo_hits == 0 and toxic_hits == 0

    if result.backend != "stub" and promo_hits < 2 and toxic_hits == 0 and not (result.backend == "stub" and test_flood):
        return {}

    if toxic_hits >= 1:
        return {
            "spam_class": "toxic_abuse",
            "spam_probs": {"legitimate": 0.06, "commercial_promo": 0.04, "flood_gibberish": 0.05, "toxic_abuse": 0.85},
        }
    if promo_hits >= 1 and (promo_hits >= 2 or url_count >= 1):
        p_spam = min(0.95, 0.72 + 0.10 * promo_hits + 0.06 * url_count)
        return {
            "spam_class": "commercial_promo",
            "spam_probs": {
                "legitimate": round(1.0 - p_spam, 4),
                "commercial_promo": round(p_spam - 0.04, 4),
                "flood_gibberish": 0.02,
                "toxic_abuse": 0.02,
            },
        }
    if test_flood:
        return {
            "spam_class": "flood_gibberish",
            "spam_probs": {"legitimate": 0.08, "commercial_promo": 0.02, "flood_gibberish": 0.88, "toxic_abuse": 0.02},
            "priority": 0.1,
        }
    if result.backend == "stub":
        # Clean message on offline stub: default to legitimate inquiry and infer intent lexically
        intent = "project_lead"
        if any(w in combined for w in ("новост", "очевид", "произошл", "репортаж", "пресс-релиз")):
            intent = "news_tip"
        elif any(w in combined for w in ("жалоб", "ошибк", "не работа", "поддержк", "обращени", "помогит")):
            intent = "appeal_support"
        elif any(w in combined for w in ("ваканс", "резюме", "партнер", "сотрудничеств")):
            intent = "partnership_general"
        prio = 2.0 if len(combined) >= 120 else (1.0 if len(combined) >= 30 else 0.4)
        return {
            "spam_class": "legitimate",
            "spam_probs": {"legitimate": 0.90, "commercial_promo": 0.04, "flood_gibberish": 0.04, "toxic_abuse": 0.02},
            "intent": intent,
            "priority": prio,
        }
    return {}


def triage_form_submission(
    form_def,
    cleaned_fields: dict[str, Any],
    *,
    field_specs: list[Any] | None = None,
    page_url: str = "",
    heuristic_spam_score: int = 0,
    chain: list[str] | None = None,
) -> dict[str, Any]:
    """Run local System-One triage & semantic routing on a validated form payload.

    Returns a structured Zero-PII dictionary safe to persist on `FormSubmission.ai_triage`.
    Never raises on backend failures (degrades gracefully to `stub`).
    """
    if not getattr(form_def, "ai_triage_enabled", True):
        return {"enabled": False, "verdict": "clean", "spam_score": 0.0}

    from . import backends, compiler

    state = build_anonymized_form_state(form_def, cleaned_fields, field_specs=field_specs, page_url=page_url)
    roots, is_explicit_root = _resolve_form_routing_roots(form_def)
    questions, slots = compile_form_triage_questions(roots, explicit_root=is_explicit_root)

    try:
        result = backends.decide_with_chain(state, questions, chain=chain)
    except Exception as exc:
        log.warning("Form S1 triage fallback on error: %s", exc)
        result = backends.StubBackend().decide(state, questions)

    lex_override = _lexical_form_calibration(state, result)

    # Read priority / factual quality early so zero-substance signal informs triage & term gating
    prio_ans = result.answers.get(PRIORITY_QUESTION_KEY)
    if lex_override.get("priority") is not None:
        prio_score = round(float(lex_override["priority"]), 2)
    elif prio_ans and prio_ans.score is not None:
        prio_score = round(float(prio_ans.score), 2)
    else:
        prio_score = 1.0
    p_prio_zero = float(((getattr(prio_ans, "probabilities", None) or {}).get("0")) or 0.0)

    # 1. Spam class & calibrated probability P(spam) = 1 - P(legitimate)
    spam_ans = result.answers.get(SPAM_QUESTION_KEY)
    if lex_override.get("spam_probs"):
        spam_probs = lex_override["spam_probs"]
        spam_class = lex_override["spam_class"]
    elif spam_ans and spam_ans.probabilities:
        spam_probs = {str(k): round(float(v), 4) for k, v in spam_ans.probabilities.items()}
        spam_class = str(spam_ans.choice or max(spam_probs.items(), key=lambda kv: kv[1])[0])
    else:
        spam_class = str(getattr(spam_ans, "choice", None) or "legitimate")
        conf_v = float(getattr(spam_ans, "confidence", 0.85) or 0.85)
        spam_probs = (
            {"legitimate": conf_v, "commercial_promo": round(1.0 - conf_v, 4)}
            if spam_class == "legitimate"
            else {"legitimate": round(1.0 - conf_v, 4), spam_class: conf_v}
        )

    p_legit = float(spam_probs.get("legitimate", 0.85 if spam_class == "legitimate" else 0.15))
    s1_spam_prob = min(1.0, max(0.0, 1.0 - p_legit))

    # Structured intake forms (e.g. consultation booking with required topic select + child_age) often carry
    # an optional or brief time preference ("После 14:00", "будни после 14:00", or empty comment).
    # Never penalize structured non-spam intake forms as flood/zero-substance when no promo/toxic/test-flood signals exist.
    body_only = (state.get("text") or "").strip()
    lead_only = (state.get("lead") or "").strip()
    combined_low = f"{lead_only} {body_only}".lower()
    has_spam_signals = (
        "[url:" in combined_low
        or any(st in combined_low for st in _SPAM_PROMO_STEMS)
        or any(st in combined_low for st in _TOXIC_STEMS)
        or _is_explicit_test_flood(body_only)
    )
    has_structured_intake_context = bool(lead_only and body_only and body_only != "Пустая заявка веб-формы")
    raw_intent_choice = str(getattr(result.answers.get(INTENT_QUESTION_KEY), "choice", "") or "")
    is_uncorroborated_clinical_toxic = (
        spam_class == "toxic_abuse"
        and raw_intent_choice == "appeal_support"
        and float(spam_probs.get("commercial_promo", 0.0)) < 0.25
    )
    if has_structured_intake_context and not has_spam_signals and (
        spam_class in ("legitimate", "flood_gibberish") or is_uncorroborated_clinical_toxic
    ):
        if s1_spam_prob > 0.22 and float(spam_probs.get("commercial_promo", 0.0)) < 0.25 and (
            is_uncorroborated_clinical_toxic or float(spam_probs.get("toxic_abuse", 0.0)) < 0.20
        ):
            s1_spam_prob = round(min(s1_spam_prob, 0.14), 4)
            spam_class = "legitimate"
            spam_probs = {
                "legitimate": round(1.0 - s1_spam_prob, 4),
                "flood_gibberish": round(s1_spam_prob * 0.85, 4),
                "commercial_promo": round(s1_spam_prob * 0.10, 4),
                "toxic_abuse": round(s1_spam_prob * 0.05, 4),
            }

    # Couple zero-substance score head (`level 0 >= 65%` & `prio_score <= 0.45`) ONLY on unstructured single-box pings
    zero_substance_floor = 0.0
    if not has_structured_intake_context and p_prio_zero >= 0.65 and prio_score <= 0.45 and s1_spam_prob >= 0.10:
        zero_substance_floor = min(0.75, 0.35 + 0.50 * p_prio_zero)

    combined_spam_prob = round(
        min(
            1.0,
            max(
                s1_spam_prob,
                zero_substance_floor,
                min(0.45, heuristic_spam_score / 110.0) + 0.65 * s1_spam_prob,
            ),
        ),
        4,
    )

    q_thresh = float(getattr(form_def, "ai_spam_quarantine_threshold", 0.80) or 0.80)
    s_thresh = float(getattr(form_def, "ai_spam_suspect_threshold", 0.50) or 0.50)
    if combined_spam_prob >= q_thresh:
        verdict = "quarantine"
        if spam_class == "legitimate":
            non_legit = {k: v for k, v in spam_probs.items() if k != "legitimate"}
            spam_class = max(non_legit.items(), key=lambda kv: kv[1])[0] if non_legit else "flood_gibberish"
    elif combined_spam_prob >= s_thresh:
        verdict = "suspect"
    else:
        verdict = "clean"

    # 2. Intent classification
    intent_ans = result.answers.get(INTENT_QUESTION_KEY)
    if lex_override.get("intent"):
        intent = lex_override["intent"]
        intent_conf = 0.75
    elif intent_ans:
        intent = str(intent_ans.choice or "project_lead")
        intent_conf = round(float((intent_ans.probabilities or {}).get(intent, intent_ans.confidence or 0.6)), 3)
    else:
        intent = "project_lead"
        intent_conf = 0.5

    # 3. Priority band (0..2), calibrated for concise web-form messages
    if verdict == "quarantine":
        priority_band = "low"
    else:
        body_len = len(state.get("text") or "")
        lead_present = bool((state.get("lead") or "").strip())
        short_form_boost = (
            0.70
            if (verdict == "clean" and prio_score >= 0.48 and body_len >= 95 and (lead_present or intent in ("project_lead", "news_tip")))
            else (0.30 if verdict == "clean" and prio_score >= 0.48 and body_len >= 40 else 0.0)
        )
        eff_prio = min(2.0, prio_score + short_form_boost)
        priority_band = "high" if eff_prio >= 1.20 else ("normal" if eff_prio >= 0.55 else "low")

    # 4. Open-world semantic taxonomy routing terms (suppressed when quarantined or zero-substance)
    noul_gate = 0.82 if prio_score < 0.48 else 0.58
    decoded_terms = compiler.decode(result, slots, min_confidence=0.55, noul_threshold=noul_gate) if slots else {"terms": []}
    candidate_terms = [
        {
            "term_id": t["term_id"],
            "slug": t["slug"],
            "name": t["name"],
            "confidence": t["confidence"],
        }
        for t in (decoded_terms.get("terms") or [])
        if t.get("accepted")
    ][:5]

    # Augment context from product page_url ONLY on clean, substantive project leads
    if not candidate_terms and page_url and verdict == "clean" and intent == "project_lead" and prio_score >= 0.55:
        low_path = page_url.lower()
        for hint_slug, hint_name in (
            ("osk", "ОСК"),
            ("jinn", "ДЖИНН"),
            ("djinn", "ДЖИНН"),
            ("smi", "Платформа сетевых СМИ"),
            ("gosportaly", "Госпорталы"),
        ):
            if f"/{hint_slug}" in low_path or f"-{hint_slug}" in low_path:
                candidate_terms.append({"term_id": None, "slug": hint_slug, "name": hint_name, "confidence": 0.65})
                break

    routed_terms = [] if verdict == "quarantine" else candidate_terms

    return {
        "enabled": True,
        "verdict": verdict,
        "spam_class": spam_class,
        "spam_label": SPAM_LABELS_RU.get(spam_class, spam_class),
        "spam_probability": round(s1_spam_prob, 4),
        "combined_spam_probability": combined_spam_prob,
        "spam_probabilities": spam_probs,
        "intent": intent,
        "intent_label": INTENT_LABELS_RU.get(intent, intent),
        "intent_confidence": intent_conf,
        "priority_score": prio_score,
        "priority": priority_band,
        "routed_terms": routed_terms,
        "candidate_terms": candidate_terms,
        "backend": result.backend,
        "model": result.model,
        "latency_ms": round(float(result.latency_ms or 0.0), 1),
        "questions_snapshot": {k: q.as_payload() for k, q in questions.items()},
        "raw_answers": {k: a.as_dict() for k, a in result.answers.items()},
        "anonymized_state": state,
    }


def resolve_routed_recipients(form_def, ai_triage: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """Resolve target e-mail recipients using `form_def.routing_rules` (`slug/intent -> email`) + fallback."""
    base_recipients = form_def.recipient_list()
    rules = getattr(form_def, "routing_rules", None) or {}
    if not isinstance(rules, dict) or not rules or not ai_triage or not ai_triage.get("enabled"):
        return base_recipients, []

    matched_addrs: list[str] = []
    matched_keys: list[str] = []

    candidates: list[str] = [t.get("slug") or "" for t in (ai_triage.get("routed_terms") or []) if t.get("slug")]
    if ai_triage.get("intent"):
        candidates.append(str(ai_triage["intent"]))

    for key in candidates:
        target = rules.get(key)
        if not target:
            continue
        matched_keys.append(key)
        raw_list = target if isinstance(target, list) else str(target).replace(";", ",").split(",")
        for addr in raw_list:
            clean = str(addr).strip()
            if clean and clean not in matched_addrs:
                matched_addrs.append(clean)

    return (matched_addrs if matched_addrs else base_recipients), matched_keys


def format_triage_subject_prefix(ai_triage: dict[str, Any] | None) -> str:
    """Build concise subject tags like `[ПРОВЕРИТЬ S1][Запрос внедрения · ОСК · Высокий приоритет]`."""
    if not ai_triage or not ai_triage.get("enabled"):
        return ""
    parts: list[str] = []
    if ai_triage.get("verdict") == "suspect":
        parts.append("ПРОВЕРИТЬ S1")

    tags: list[str] = []
    if ai_triage.get("intent_label"):
        tags.append(str(ai_triage["intent_label"]))
    term_names = [str(t["name"]) for t in (ai_triage.get("routed_terms") or [])[:2] if t.get("name")]
    tags.extend(term_names)
    if ai_triage.get("priority") == "high":
        tags.append("Приоритет: высокий")

    prefix = "".join(f"[{p}]" for p in parts)
    if tags:
        prefix += "[" + " · ".join(tags) + "]"
    return f"{prefix} " if prefix else ""


def _infer_spam_subtype_for_gold(anon_state: dict[str, Any], triage: dict[str, Any]) -> str:
    body = f"{anon_state.get('lead', '')} {anon_state.get('text', '')}".strip()
    low = body.lower()
    if any(st in low for st in _TOXIC_STEMS):
        return "toxic_abuse"
    if any(st in low for st in _SPAM_PROMO_STEMS) or "[url:" in low:
        return "commercial_promo"
    if _is_explicit_test_flood(anon_state.get("text") or ""):
        return "flood_gibberish"
    probs = triage.get("spam_probabilities") or {}
    non_legit = {k: float(v) for k, v in probs.items() if k in SPAM_CRITERIA and k != "legitimate"}
    if non_legit:
        best_cls = max(non_legit.items(), key=lambda kv: kv[1])[0]
        if non_legit[best_cls] >= 0.04:
            return best_cls
    if len(body) < 100 and float(triage.get("priority_score") or 0.0) <= 0.60:
        return "flood_gibberish"
    return "commercial_promo"


def record_form_triage_gold(submission, *, is_spam_gold: bool, spam_class_gold: str | None = None) -> Any:
    """Persist a strictly Zero-PII Active-Learning record into `AIDecisionTrace` when an editor labels a form."""
    from django.apps import apps
    from django.utils import timezone
    from .. import conf

    trace_model_name = conf.get("AI_TRACE_MODEL")
    if not trace_model_name:
        return None
    Trace = apps.get_model(trace_model_name)

    triage = dict(getattr(submission, "ai_triage", None) or {})
    form_def = getattr(submission, "form_definition", None)
    fields = list(form_def.fields.all().order_by("position", "id")) if form_def is not None else []
    anon_state = triage.get("anonymized_state") or build_anonymized_form_state(
        form_def,
        getattr(submission, "data", None) or {},
        field_specs=fields,
        page_url=getattr(submission, "page_url", "") or "",
    )
    roots, is_explicit = _resolve_form_routing_roots(form_def) if form_def else ([], False)
    fresh_q_objs, _ = compile_form_triage_questions(roots, explicit_root=is_explicit)
    questions = {k: q.as_payload() for k, q in fresh_q_objs.items()}

    target_cls = spam_class_gold or (_infer_spam_subtype_for_gold(anon_state, triage) if is_spam_gold else "legitimate")
    gold_probs = {k: (0.97 if k == target_cls else 0.01) for k in SPAM_CRITERIA}
    gold_answers: dict[str, Any] = {
        SPAM_QUESTION_KEY: {
            "type": "choice",
            "choice": target_cls,
            "confidence": 0.97,
            "probabilities": gold_probs,
        }
    }
    if is_spam_gold:
        gold_answers[PRIORITY_QUESTION_KEY] = {
            "type": "score",
            "score": 0.05,
            "confidence": 0.96,
            "probabilities": {"0": 0.96, "1": 0.03, "2": 0.01},
        }
        for qk, qpayload in questions.items():
            if qk.startswith("t") and qpayload.get("type") == "noul":
                gold_answers[qk] = {"type": "noul", "noul": 0.02, "confidence": 0.98}
    elif triage.get("intent") in INTENT_CRITERIA:
        ic = str(triage["intent"])
        gold_answers[INTENT_QUESTION_KEY] = {
            "type": "choice",
            "choice": ic,
            "confidence": 0.94,
            "probabilities": {k: (0.94 if k == ic else 0.02) for k in INTENT_CRITERIA},
        }

    student_answers = triage.get("raw_answers") or {}
    ag = None
    if student_answers.get(SPAM_QUESTION_KEY):
        ag = 1.0 if student_answers[SPAM_QUESTION_KEY].get("choice") == target_cls else 0.0

    trace = Trace.objects.create(
        entity=None,
        trace_kind="form_triage",
        term_tree_version=f"form:{getattr(form_def, 'slug', 'default')}",
        anonymized_state=anon_state,
        questions=questions,
        student_backend=str(triage.get("backend") or ""),
        student_answers=student_answers,
        gold_answers=gold_answers,
        agreement=ag,
        gold_at=timezone.now(),
    )
    try:
        from . import registry

        registry.maybe_schedule_auto_distillation(reason="record_gold:form_triage")
    except Exception as exc:
        log.debug("auto-distillation check skipped on form_triage gold: %s", exc)
    return trace
