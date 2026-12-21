"""System-One (`Laya S1`) Co-Processor for MCP `System-Two` Agents.

Provides four high-leverage, strictly Zero-PII capabilities over the active local
System-One decision chain (`pull_worker -> laya_onnx -> laya_http -> jev -> stub`):

1. **Universal & Batch S1 Classification (`classify_batch`)** — evaluates `1..25`
   existing EDW entities (`Page`, `Person`, `Publication`) or raw external text
   candidates against designated `Term` taxonomy roots (open-world `noul` or
   closed-world `XOR` `choice`), `ad_promo` (`erid` compliance), `factual_quality`
   (`0..2` GEO density), and arbitrary agent-defined `choice / noul / score` questions.
2. **Dry-Run Form Triage & Routing Simulator (`simulate_form_triage`)** — tests how
   `S1` classifies and routes `1..15` synthetic inquiries with optional ephemeral
   threshold / `routing_rules` overrides (zero DB writes, zero SMTP/Webhooks, Zero-PII).
3. **Preflight Semantic Check (`preflight_s1_semantic_audit`)** — flags unlabelled
   advertising/promo copy (`P(ad_promo) >= 0.80` without `erid`) and low factual
   density (`score < 0.45`) during `publisher_preflight_check`.
4. **Taxonomy Missing-Facet Audit (`audit_missing_s1_facets`)** — discovers live
   entities missing high-confidence (`>= 0.85`) EDW `Term` facets for `DataMart` visibility.
"""
from __future__ import annotations

import copy
import logging
import re
from types import SimpleNamespace
from typing import Any

from django.apps import apps

from .. import conf
from ..blocks import registry as block_registry
from ..blocks.loader import load_blocks
from . import backends, compiler
from .form_triage import (
    _compile_open_world_routing_noul,
    _resolve_form_routing_roots,
    format_triage_subject_prefix,
    redact_pii_text,
    resolve_routed_recipients,
    triage_form_submission,
)
from .protocol import Question

log = logging.getLogger(__name__)

AD_PROMO_KEY = "_s1_ad_promo"
FACTUAL_QUALITY_KEY = "_s1_factual_quality"

AD_PROMO_QUESTION = Question(
    type="noul",
    instructions="Материал является рекламным, коммерческим PR-размещением, платным анонсом акции или партнёрской промо-публикацией?",
)
FACTUAL_QUALITY_QUESTION = Question(
    type="score",
    instructions="Насколько текст содержит проверяемые измеримые факты (для цитирования в поиске)?",
    criteria=list(compiler.QUALITY_LEVELS),
)


def _model(key: str):
    name = conf.get(key)
    return apps.get_model(name) if name else None


def _extract_blocks_prose(blocks: list[Any], max_chars: int = 3600) -> str:
    chunks: list[str] = []
    for blk in blocks or []:
        btype = getattr(blk, "block_type", None) or (blk.get("block_type") if isinstance(blk, dict) else "")
        bdata = getattr(blk, "data", None) if not isinstance(blk, dict) else blk.get("data")
        bdata = bdata or {}
        if btype == "rich_text" and bdata.get("html"):
            txt = block_registry.html_to_text(str(bdata["html"]))
            if txt:
                chunks.append(txt)
        elif btype in ("markdown", "callout", "expert_quote", "official_comment") and bdata.get("text"):
            chunks.append(str(bdata["text"]))
        elif btype == "feature_cards":
            for it in (bdata.get("items") or [])[:8]:
                if isinstance(it, dict):
                    chunks.append(f"{it.get('title', '')}: {it.get('text', '')}".strip(": "))
        elif btype == "step_timeline":
            for it in (bdata.get("items") or [])[:8]:
                if isinstance(it, dict):
                    chunks.append(f"{it.get('title', '')}: {it.get('text', '')}".strip(": "))
        elif btype == "faq":
            for it in (bdata.get("items") or [])[:8]:
                if isinstance(it, dict):
                    chunks.append(f"{it.get('question', '')} {it.get('answer', '')}".strip())
        elif btype == "cv_experience":
            for it in (bdata.get("items") or [])[:6]:
                if isinstance(it, dict):
                    hl = "; ".join(str(x) for x in (it.get("highlights") or [])[:4])
                    chunks.append(f"{it.get('role', '')} ({it.get('organization', '')}): {it.get('summary', '')} {hl}".strip())
        if sum(len(c) for c in chunks) >= max_chars:
            break
    return "\n\n".join(c for c in chunks if c)[:max_chars]


def build_any_entity_state(kind: str, obj: Any, blocks: list[Any] | None = None) -> dict[str, str]:
    """Build a canonical Zero-PII System-One `state` dict for `Page`, `Person`, or `Publication`."""
    if blocks is None:
        blocks = load_blocks([obj.pk], live_only=False).get(obj.pk, [])
    prose = _extract_blocks_prose(blocks)
    if kind == "person":
        title = str(getattr(obj, "name", "") or "")
        subtitle = str(getattr(obj, "position_title", "") or getattr(obj, "role", "") or "")
        lead = str(getattr(obj, "headline", "") or getattr(obj, "bio", "") or getattr(obj, "geo_summary", "") or "")
        extra_bio = str(getattr(obj, "bio", "") or "")
        body = f"{extra_bio}\n\n{prose}".strip() if extra_bio and extra_bio != lead else (prose or lead)
    else:
        title = str(getattr(obj, "title", "") or "")
        subtitle = str(getattr(obj, "subtitle", "") or getattr(obj, "menu_title", "") or "")
        lead = str(getattr(obj, "lead", "") or getattr(obj, "geo_summary", "") or getattr(obj, "meta_description", "") or "")
        facts = "; ".join(str(f) for f in (getattr(obj, "key_facts", None) or [])[:6])
        body = f"{prose}\n\n{facts}".strip() if facts else (prose or lead)

    return {
        "title": redact_pii_text(title)[:300],
        "subtitle": redact_pii_text(subtitle)[:240],
        "lead": redact_pii_text(lead)[:600],
        "text": redact_pii_text(body)[:3600],
    }


def publisher_entity_state_builder(entity: Any, context: dict[str, Any] | None = None) -> dict[str, str]:
    """Domain state builder hook registered in `EDW_AI['state_builder']` for `edw.ai`."""
    from . import service as pub_service

    kind = pub_service.infer_entity_kind(entity)
    if kind == "layout":
        return pub_service.build_state(entity, [])
    return build_any_entity_state(kind, entity)


def publisher_classify_target_resolver(item: dict[str, Any]) -> tuple[str, Any]:
    """Resolve `page_id` / `path` / `publication_id` / `person_id` / `person_slug` / `entity_id` for `edw_s1_classify`."""
    from ..views.studio import _resolve_target_entity

    return _resolve_target_entity(item)


def publisher_classify_extra_questions(body: dict[str, Any]) -> dict[str, Question]:
    """Inject editorial `AD_PROMO_QUESTION` (`erid` ОРД check) into `edw.ai.coprocessor.classify_batch`."""
    out: dict[str, Question] = {}
    if bool(body.get("include_ad_promo", True)):
        out[AD_PROMO_KEY] = AD_PROMO_QUESTION
    return out


def publisher_classify_postprocess(
    row_payload: dict[str, Any],
    *,
    entry: dict[str, Any],
    extra_answers: dict[str, Any],
    backend: str,
    body: dict[str, Any],
) -> None:
    """Populate `ad_promo_probability` and `erid_compliance_warning` on `edw_s1_classify` responses."""
    ad_prob = None
    erid_warn = None
    if bool(body.get("include_ad_promo", True)) and AD_PROMO_KEY in extra_answers:
        raw_noul = extra_answers[AD_PROMO_KEY].get("noul")
        if raw_noul is not None:
            ad_prob = round(float(raw_noul), 4)
            ent = entry.get("entity")
            kind = entry.get("kind")
            if (
                ent is not None
                and kind == "publication"
                and backend != "stub"
                and ad_prob >= 0.80
                and not getattr(ent, "erid", "")
                and not getattr(ent, "is_advertisement", False)
            ):
                erid_warn = (
                    f"Высокая вероятность рекламного/промо-материала ({int(round(ad_prob * 100))}%), "
                    f"но поле маркировки рекламы erid не заполнено."
                )
    row_payload["ad_promo_probability"] = ad_prob
    row_payload["erid_compliance_warning"] = erid_warn


def collect_ontology_description_hints(roots: list[Any]) -> list[dict[str, Any]]:
    """List active leaf terms under `roots` that have an empty `description` (zero-shot S1 prompt opportunity)."""
    hints: list[dict[str, Any]] = []
    seen: set[int] = set()

    def _walk(node: Any, depth: int = 0) -> None:
        kids = compiler._children(node)
        if not kids:
            if depth > 0 and node.pk not in seen:
                seen.add(node.pk)
                if not (getattr(node, "description", "") or "").strip():
                    hints.append({
                        "term_id": node.pk,
                        "slug": node.slug,
                        "name": node.name,
                        "path": getattr(node, "path", node.slug),
                    })
            return
        if depth >= 2:
            return
        for ch in kids:
            _walk(ch, depth + 1)

    for rt in roots or []:
        _walk(rt, 0)
    return hints[:20]


def _parse_custom_questions(raw_custom: Any, max_custom: int = 16) -> dict[str, Question]:
    if not raw_custom:
        return {}
    if not isinstance(raw_custom, dict):
        raise ValueError("'custom_questions' должен быть объектом {ключ: {type, instructions, criteria}}.")
    out: dict[str, Question] = {}
    for idx, (qkey, spec) in enumerate(raw_custom.items()):
        if idx >= max_custom:
            break
        if not isinstance(spec, dict):
            raise ValueError(f"custom_questions['{qkey}']: ожидается объект.")
        qtype = str(spec.get("type") or "noul").strip()
        if qtype not in ("choice", "noul", "score"):
            raise ValueError(f"custom_questions['{qkey}']: неизвестный type='{qtype}' (допустимы choice, noul, score).")
        ins = str(spec.get("instructions") or "").strip()
        if not ins:
            raise ValueError(f"custom_questions['{qkey}']: обязательно поле 'instructions'.")
        crit = spec.get("criteria")
        if qtype == "choice":
            if not isinstance(crit, dict) or len(crit) < 2:
                raise ValueError(f"custom_questions['{qkey}']: для type='choice' нужен словарь 'criteria' (>= 2 вариантов).")
        elif qtype == "score":
            if not isinstance(crit, list) or len(crit) < 2:
                raise ValueError(f"custom_questions['{qkey}']: для type='score' нужен список уровней 'criteria' (>= 2).")
        out[str(qkey)] = Question(type=qtype, instructions=ins, criteria=crit)
    return out


def classify_batch(
    body: dict[str, Any],
    *,
    resolve_target_fn,
) -> dict[str, Any]:
    """Run universal/batch System-One classification across entities or raw texts."""
    raw_items = body.get("items")
    if not raw_items:
        has_single_target = any(
            body.get(k) not in (None, "")
            for k in ("entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
        )
        has_single_text = any(body.get(k) not in (None, "") for k in ("title", "lead", "text"))
        if has_single_target or has_single_text:
            raw_items = [body]
        else:
            raise ValueError("Передайте список 'items' (до 25 объектов/текстов) или одиночный идентификатор / 'text'.")

    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("'items' должен быть непустым списком.")
    if len(raw_items) > 25:
        raise ValueError("За один пакетный вызов можно классифицировать не более 25 элементов ('items' <= 25).")

    include_taxonomy = bool(body.get("include_taxonomy", True))
    open_world = bool(body.get("open_world", True))
    include_ad_promo = bool(body.get("include_ad_promo", True))
    include_quality = bool(body.get("include_quality", True))
    min_conf = float(body.get("min_confidence") or 0.58)

    root_refs = body.get("term_roots")
    if isinstance(root_refs, str):
        root_refs = [r.strip() for r in root_refs.split(",") if r.strip()]
    roots = compiler.resolve_roots(root_refs) if include_taxonomy else []

    questions: dict[str, Question] = {}
    slots: dict[str, compiler.TermSlot] = {}
    if roots:
        if open_world:
            t_qs, t_slots = _compile_open_world_routing_noul(roots, allow_catchall=bool(root_refs), max_routing_questions=32)
        else:
            t_qs, t_slots = compiler.compile_questions(roots, with_quality=False, budget=32)
        questions.update(t_qs)
        slots.update(t_slots)

    if include_ad_promo:
        questions[AD_PROMO_KEY] = AD_PROMO_QUESTION
    if include_quality:
        questions[FACTUAL_QUALITY_KEY] = FACTUAL_QUALITY_QUESTION

    custom_qs = _parse_custom_questions(body.get("custom_questions"))
    for ck, cq in custom_qs.items():
        questions[ck] = cq

    if not questions:
        raise ValueError("Не сформировано ни одного вопроса S1 (включите 'include_taxonomy' или передайте 'custom_questions').")

    # Pre-resolve all DB entities and batch-load blocks + current terms without N+1
    prepared: list[dict[str, Any]] = []
    db_entity_ids: list[int] = []
    for idx, item in enumerate(raw_items):
        if isinstance(item, str):
            item = {"id": f"item-{idx + 1}", "text": item}
        if not isinstance(item, dict):
            raise ValueError(f"items[{idx}]: ожидается объект или строка.")
        has_ent_ref = any(
            item.get(k) not in (None, "")
            for k in ("entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
        )
        if has_ent_ref and not item.get("text"):
            kind, ent = resolve_target_fn(item)
            db_entity_ids.append(ent.pk)
            prepared.append({"idx": idx, "item_id": item.get("id") or f"{kind}:{ent.pk}", "kind": kind, "entity": ent, "raw": item})
        else:
            st = {
                "title": redact_pii_text(str(item.get("title") or ""))[:300],
                "subtitle": redact_pii_text(str(item.get("subtitle") or ""))[:240],
                "lead": redact_pii_text(str(item.get("lead") or ""))[:600],
                "text": redact_pii_text(str(item.get("text") or item.get("lead") or item.get("title") or ""))[:3600],
            }
            prepared.append({"idx": idx, "item_id": item.get("id") or f"text-{idx + 1}", "kind": "raw_text", "entity": None, "state": st, "raw": item})

    blocks_map = load_blocks(db_entity_ids, live_only=False) if db_entity_ids else {}
    existing_terms_by_eid: dict[int, set[int]] = {eid: set() for eid in db_entity_ids}
    if db_entity_ids:
        from edw.models.entity import EntityModel

        through = EntityModel.terms.through
        for eid, tid in through.objects.filter(entity_id__in=db_entity_ids).values_list("entity_id", "term_id"):
            existing_terms_by_eid.setdefault(int(eid), set()).add(int(tid))

    results_out: list[dict[str, Any]] = []
    total_infer_ms = 0.0
    active_backend = ""
    active_model = ""

    for entry in prepared:
        ent = entry["entity"]
        kind = entry["kind"]
        state = build_any_entity_state(kind, ent, blocks=blocks_map.get(ent.pk, [])) if ent is not None else entry["state"]

        # Keep entity_context(None) so PullWorkerBackend cleans up transient sync_decide rows
        with backends.entity_context(None):
            dec = backends.decide_with_chain(state, questions)

        active_backend = dec.backend
        active_model = dec.model or active_model
        total_infer_ms += float(dec.latency_ms or 0.0)

        decoded = compiler.decode(dec, slots, min_confidence=min_conf, noul_threshold=min_conf) if slots else {"terms": []}
        accepted_terms = [
            {
                "term_id": t["term_id"],
                "slug": t["slug"],
                "name": t["name"],
                "confidence": t["confidence"],
            }
            for t in (decoded.get("terms") or [])
            if t.get("accepted")
        ]

        missing_terms: list[dict[str, Any]] = []
        if ent is not None:
            cur_tids = existing_terms_by_eid.get(ent.pk, set())
            missing_terms = [t for t in accepted_terms if t["term_id"] not in cur_tids]

        ad_prob = None
        erid_warn = None
        if include_ad_promo and AD_PROMO_KEY in dec.answers:
            ad_ans = dec.answers[AD_PROMO_KEY]
            if ad_ans.noul is not None:
                ad_prob = round(float(ad_ans.noul), 4)
                if (
                    ent is not None
                    and kind == "publication"
                    and dec.backend != "stub"
                    and ad_prob >= 0.80
                    and not getattr(ent, "erid", "")
                    and not getattr(ent, "is_advertisement", False)
                ):
                    erid_warn = (
                        f"Высокая вероятность рекламного/промо-материала ({int(round(ad_prob * 100))}%), "
                        f"но поле маркировки рекламы erid не заполнено."
                    )

        qual_score = None
        if include_quality and FACTUAL_QUALITY_KEY in dec.answers:
            q_ans = dec.answers[FACTUAL_QUALITY_KEY]
            if q_ans.score is not None:
                qual_score = round(float(q_ans.score), 2)

        custom_out: dict[str, Any] = {}
        for ck in custom_qs:
            cans = dec.answers.get(ck)
            if cans is not None:
                custom_out[ck] = cans.as_dict()

        results_out.append({
            "id": entry["item_id"],
            "entity_kind": kind,
            "entity_id": ent.pk if ent is not None else None,
            "title": state.get("title") or "",
            "accepted_terms": accepted_terms,
            "missing_terms": missing_terms,
            "ad_promo_probability": ad_prob,
            "erid_compliance_warning": erid_warn,
            "factual_quality_score": qual_score,
            "custom_answers": custom_out,
            "latency_ms": round(float(dec.latency_ms or 0.0), 1),
        })

    ontology_hints = collect_ontology_description_hints(roots) if roots else []
    return {
        "count": len(results_out),
        "backend": active_backend,
        "model": active_model,
        "open_world": open_world,
        "min_confidence": min_conf,
        "total_latency_ms": round(total_infer_ms, 1),
        "results": results_out,
        "ontology_empty_description_terms": ontology_hints,
    }


def simulate_form_triage(body: dict[str, Any]) -> dict[str, Any]:
    """Dry-run S1 form triage & routing simulator (zero DB writes, zero SMTP/Webhooks, Zero-PII)."""
    FormDef = _model("FORM_DEFINITION_MODEL")
    slug = str(body.get("slug") or "").strip()
    raw_samples = body.get("samples")
    if not raw_samples and body.get("message"):
        raw_samples = [{"message": body.get("message"), "page_url": body.get("page_url", "")}]
    if not isinstance(raw_samples, list) or not raw_samples:
        raise ValueError("Передайте список 'samples' (1..15 тестовых сообщений для симуляции триажа).")
    if len(raw_samples) > 15:
        raise ValueError("За один вызов симулятора можно проверить не более 15 примеров ('samples' <= 15).")

    field_specs: list[Any] = []
    if slug and FormDef is not None:
        real_form = FormDef.objects.prefetch_related("fields").filter(slug=slug).first()
        if real_form is None:
            raise ValueError(f"Форма со slug='{slug}' не найдена.")
        field_specs = list(real_form.fields.all().order_by("position", "id"))
        sim_form = SimpleNamespace(
            slug=real_form.slug,
            title=real_form.title,
            mail_to=real_form.mail_to,
            ai_triage_enabled=True,
            ai_spam_quarantine_threshold=float(getattr(real_form, "ai_spam_quarantine_threshold", 0.80) or 0.80),
            ai_spam_suspect_threshold=float(getattr(real_form, "ai_spam_suspect_threshold", 0.50) or 0.50),
            ai_routing_term_root=str(getattr(real_form, "ai_routing_term_root", "") or ""),
            routing_rules=copy.deepcopy(getattr(real_form, "routing_rules", None) or {}),
            recipient_list=real_form.recipient_list,
        )
    else:
        default_mail = str(body.get("mail_to") or "team@example.org")
        sim_form = SimpleNamespace(
            slug=slug or "simulated_form",
            title=str(body.get("title") or "Симуляция веб-формы"),
            mail_to=default_mail,
            ai_triage_enabled=True,
            ai_spam_quarantine_threshold=0.80,
            ai_spam_suspect_threshold=0.50,
            ai_routing_term_root="",
            routing_rules={},
            recipient_list=lambda: [a.strip() for a in default_mail.replace(";", ",").split(",") if a.strip()],
        )

    # Apply ephemeral what-if overrides without touching the database
    for ov_key in (
        "ai_spam_quarantine_threshold",
        "ai_spam_suspect_threshold",
        "ai_routing_term_root",
        "routing_rules",
    ):
        if ov_key in body and body[ov_key] is not None:
            setattr(sim_form, ov_key, body[ov_key])

    sim_results: list[dict[str, Any]] = []
    for idx, sample in enumerate(raw_samples):
        if isinstance(sample, str):
            sample_obj: dict[str, Any] = {"message": sample, "page_url": str(body.get("page_url") or "")}
        elif isinstance(sample, dict):
            sample_obj = dict(sample)
        else:
            raise ValueError(f"samples[{idx}]: ожидается строка или объект {{message, page_url, ...}}.")

        page_url = str(sample_obj.pop("page_url", body.get("page_url") or ""))
        sample_id = str(sample_obj.pop("id", f"sample-{idx + 1}"))
        raw_only = bool(sample_obj.pop("raw_only", body.get("raw_only", False)))
        cleaned_fields = sample_obj if "message" in sample_obj or len(sample_obj) > 0 else {"message": ""}

        # When simulating against a concrete multi-field FormDefinition (e.g. consultation booking with required
        # select/age fields + optional textarea), map generic "message" onto the form's textarea field and fill
        # missing required structured fields with realistic schema defaults so bare text probes simulate real browser submissions.
        if field_specs and not raw_only:
            spec_names = {fs.name for fs in field_specs}
            textarea_specs = [fs for fs in field_specs if getattr(fs, "field_type", "") == "textarea"]
            if "message" in cleaned_fields and "message" not in spec_names and textarea_specs:
                msg_val = cleaned_fields.pop("message")
                cleaned_fields.setdefault(textarea_specs[0].name, msg_val)
            for fs in field_specs:
                fn = fs.name
                if fn in cleaned_fields and str(cleaned_fields[fn] or "").strip():
                    continue
                if not getattr(fs, "required", False):
                    continue
                ft = getattr(fs, "field_type", "text")
                fn_low = fn.lower()
                if ft in ("email", "phone", "contact", "hidden", "checkbox") or fn_low in ("name", "fio", "full_name", "parent_name", "contact_name") or fn_low.endswith("_name"):
                    continue
                if ft in ("select", "radio"):
                    choices = fs.parsed_choices() if hasattr(fs, "parsed_choices") else []
                    if choices:
                        cleaned_fields[fn] = choices[0][0]
                    elif getattr(fs, "choices_text", ""):
                        first_line = str(fs.choices_text).splitlines()[0].strip()
                        if first_line:
                            cleaned_fields[fn] = first_line.split("|", 1)[0].strip()
                else:
                    dv = str(getattr(fs, "default_value", "") or "").strip()
                    ph = str(getattr(fs, "placeholder", "") or "").strip()
                    sample_val = dv or re.sub(r"^(?:например|пример)\s*[:—\-]?\s*", "", ph, flags=re.I).strip()
                    if sample_val:
                        cleaned_fields[fn] = sample_val

        tr = triage_form_submission(
            sim_form,
            cleaned_fields,
            field_specs=field_specs,
            page_url=page_url,
        )
        recipients, matched_keys = resolve_routed_recipients(sim_form, tr)
        subj_prefix = format_triage_subject_prefix(tr)
        would_send_smtp = tr["verdict"] != "quarantine"
        sim_results.append({
            "id": sample_id,
            "page_url": page_url,
            "anonymized_text": (tr.get("anonymized_state") or {}).get("text", ""),
            "verdict": tr["verdict"],
            "would_deliver_smtp": would_send_smtp,
            "spam_class": tr["spam_class"],
            "spam_label": tr["spam_label"],
            "combined_spam_probability": tr["combined_spam_probability"],
            "intent": tr["intent"],
            "intent_label": tr["intent_label"],
            "priority": tr["priority"],
            "priority_score": tr["priority_score"],
            "routed_terms": tr["routed_terms"],
            "simulated_recipients": [] if not would_send_smtp else recipients,
            "matched_routing_rules": [] if not would_send_smtp else matched_keys,
            "simulated_subject_prefix": "" if not would_send_smtp else subj_prefix,
            "backend": tr["backend"],
            "model": tr["model"],
            "latency_ms": tr["latency_ms"],
        })

    roots, _ = _resolve_form_routing_roots(sim_form)
    return {
        "dry_run": True,
        "persisted_to_db": False,
        "smtp_sent": False,
        "form_slug": sim_form.slug,
        "effective_thresholds": {
            "quarantine": sim_form.ai_spam_quarantine_threshold,
            "suspect": sim_form.ai_spam_suspect_threshold,
        },
        "effective_routing_rules": sim_form.routing_rules,
        "count": len(sim_results),
        "simulations": sim_results,
        "ontology_empty_description_terms": collect_ontology_description_hints(roots),
    }


def preflight_s1_semantic_audit(kind: str, obj: Any, blocks: list[Any]) -> tuple[dict[str, Any], list[str]]:
    """Run lightweight 2-question S1 semantic audit (`ad_promo` / `erid` & `factual_quality`) for Preflight QA."""
    if kind == "person":
        return {"ran": False, "skipped_reason": "person_profile"}, []

    prose = _extract_blocks_prose(blocks, max_chars=3200)
    lead = str(getattr(obj, "lead", "") or getattr(obj, "geo_summary", "") or "")
    combined_len = len(prose) + len(lead)
    if combined_len < 120:
        return {"ran": False, "skipped_reason": "short_or_directory_page"}, []

    state = build_any_entity_state(kind, obj, blocks=blocks)
    qs = {
        AD_PROMO_KEY: AD_PROMO_QUESTION,
        FACTUAL_QUALITY_KEY: FACTUAL_QUALITY_QUESTION,
    }
    try:
        with backends.entity_context(None):
            dec = backends.decide_with_chain(state, qs)
    except Exception as exc:
        log.warning("Preflight S1 semantic check skipped on error: %s", exc)
        return {"ran": False, "skipped_reason": f"backend_error:{exc}"}, []

    ad_ans = dec.answers.get(AD_PROMO_KEY)
    qual_ans = dec.answers.get(FACTUAL_QUALITY_KEY)
    ad_prob = round(float(ad_ans.noul), 4) if (ad_ans and ad_ans.noul is not None) else 0.0
    qual_score = round(float(qual_ans.score), 2) if (qual_ans and qual_ans.score is not None) else 1.0
    p_level0 = float(((getattr(qual_ans, "probabilities", None) or {}).get("0")) or 0.0)

    erid_val = str(getattr(obj, "erid", "") or "").strip()
    is_ad_marked = bool(erid_val or getattr(obj, "is_advertisement", False))

    s1_warnings: list[str] = []
    # Only emit score-affecting warnings when backed by a calibrated neural S1 model (never offline keyword stub)
    if dec.backend != "stub":
        ad_thresh = 0.80 if kind == "publication" else 0.88
        if ad_prob >= ad_thresh and not is_ad_marked:
            s1_warnings.append(
                f"S1 ОРД-контроль: текст имеет признаки рекламного/промо-материала "
                f"(вероятность S1: {int(round(ad_prob * 100))}%), но маркировка рекламы erid не заполнена."
            )
        if combined_len >= 250 and qual_score < 0.45 and p_level0 >= 0.65:
            s1_warnings.append(
                f"S1 контроль фактологии: низкая плотность проверяемых фактов и цифр "
                f"(оценка S1: {qual_score}/2.0) — общие формулировки снижают цитируемость в генеративном поиске (GEO)."
            )

    summary = {
        "ran": True,
        "backend": dec.backend,
        "model": dec.model,
        "latency_ms": round(float(dec.latency_ms or 0.0), 1),
        "ad_promo_probability": ad_prob,
        "erid_marked": is_ad_marked,
        "factual_quality_score": qual_score,
        "warnings_count": len(s1_warnings),
    }
    return summary, s1_warnings


def audit_missing_s1_facets(
    entities_to_scan: list[tuple[str, Any]],
    blocks_by_eid: dict[int, list[Any]],
    *,
    term_roots: list[str] | None = None,
    min_confidence: float = 0.85,
    limit: int = 12,
) -> dict[str, Any]:
    """Scan up to `limit` entities with S1 to find high-confidence missing EDW `Term` facets."""
    roots = compiler.resolve_roots(term_roots)
    if not roots or not entities_to_scan:
        return {
            "enabled": True,
            "scanned_entities": 0,
            "missing_facet_opportunities": [],
            "ontology_empty_description_terms": [],
        }

    t_qs, t_slots = _compile_open_world_routing_noul(roots, allow_catchall=bool(term_roots), max_routing_questions=28)
    if not t_qs:
        return {
            "enabled": True,
            "scanned_entities": 0,
            "missing_facet_opportunities": [],
            "ontology_empty_description_terms": collect_ontology_description_hints(roots),
        }

    slice_entities = entities_to_scan[: max(1, min(int(limit or 12), 30))]
    eids = [e.pk for _, e in slice_entities]

    from edw.models.entity import EntityModel

    through = EntityModel.terms.through
    existing_by_eid: dict[int, set[int]] = {eid: set() for eid in eids}
    for eid, tid in through.objects.filter(entity_id__in=eids).values_list("entity_id", "term_id"):
        existing_by_eid.setdefault(int(eid), set()).add(int(tid))

    opportunities: list[dict[str, Any]] = []
    backend_used = ""
    model_used = ""
    for kind, ent in slice_entities:
        prose_blks = blocks_by_eid.get(ent.pk, [])
        state = build_any_entity_state(kind, ent, blocks=prose_blks)
        if len(state.get("text") or "") + len(state.get("lead") or "") < 60:
            continue
        with backends.entity_context(None):
            dec = backends.decide_with_chain(state, t_qs)
        backend_used = dec.backend
        model_used = dec.model or model_used
        decoded = compiler.decode(dec, t_slots, min_confidence=min_confidence, noul_threshold=min_confidence)
        cur_tids = existing_by_eid.get(ent.pk, set())
        missing = [
            {
                "term_id": t["term_id"],
                "slug": t["slug"],
                "name": t["name"],
                "confidence": t["confidence"],
            }
            for t in (decoded.get("terms") or [])
            if t.get("accepted") and t["term_id"] not in cur_tids
        ]
        if missing:
            label = getattr(ent, "title", "") or getattr(ent, "name", "") or f"#{ent.pk}"
            opportunities.append({
                "entity_kind": kind,
                "entity_id": ent.pk,
                "entity_title": label,
                "missing_terms_count": len(missing),
                "missing_terms": missing,
            })

    return {
        "enabled": True,
        "backend": backend_used,
        "model": model_used,
        "min_confidence": min_confidence,
        "scanned_entities": len(slice_entities),
        "total_missing_terms": sum(o["missing_terms_count"] for o in opportunities),
        "missing_facet_opportunities": opportunities,
        "ontology_empty_description_terms": collect_ontology_description_hints(roots),
    }
