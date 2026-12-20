"""Contrastive distillation dataset exporter & Shadow Agreement Rate analytics.

Combines three signals recorded in ``AIDecisionTrace`` across all 4 portal contours
(``publication``, ``person``, ``layout``, ``form_triage``):
* ``gold``   — human-approved terms, layout profiles & Zero-PII form triage labels;
* ``silver`` — calibrated soft probabilities from teacher ``Jev`` (Choice/Noul/Score);
* ``shadow`` — predictions of student ``Laya`` (for hard-negative mining & agreement).
"""
from __future__ import annotations

import json
import math
from typing import Any

from django.apps import apps
from django.db.models import Count, Max, Q

from .. import conf
from ..blocks.loader import load_blocks
from . import compiler, resolver, service, structural


def _model(key: str):
    name = conf.get(key)
    return apps.get_model(name) if name else None


def _safe_kl_bernoulli(p: float, q: float) -> float:
    eps = 1e-4
    p = min(1.0 - eps, max(eps, float(p)))
    q = min(1.0 - eps, max(eps, float(q)))
    return p * math.log(p / q) + (1.0 - p) * math.log((1.0 - p) / (1.0 - q))


def _safe_kl_categorical(p_map: dict[str, float], q_map: dict[str, float]) -> float:
    eps = 1e-4
    keys = sorted(set(p_map) | set(q_map))
    if not keys:
        return 0.0
    p_vals = [max(eps, float(p_map.get(k, 0.0))) for k in keys]
    q_vals = [max(eps, float(q_map.get(k, 0.0))) for k in keys]
    ps = sum(p_vals)
    qs = sum(q_vals)
    return sum((pv / ps) * math.log((pv / ps) / (qv / qs)) for pv, qv in zip(p_vals, q_vals))


def _scrub_state_pii(state: dict[str, Any]) -> dict[str, Any]:
    """Guarantee Zero-PII across exported anchor states (`publication`, `person`, `layout`, `form_triage`)."""
    from .form_triage import redact_pii_text

    out: dict[str, Any] = {}
    for k, v in (state or {}).items():
        if isinstance(v, str) and k in ("title", "subtitle", "lead", "text"):
            if "\n" in v:
                paras = [redact_pii_text(line) for line in v.splitlines()]
                out[k] = "\n".join(p for p in paras if p)
            else:
                out[k] = redact_pii_text(v)
        else:
            out[k] = v
    return out


def gold_trace_cursor_stats(last_trained_trace_id: int = 0) -> dict[str, Any]:
    """Return total & incremental Gold trace counts across all 4 `trace_kind` contours."""
    Trace = _model("AI_TRACE_MODEL")
    empty = {
        "last_trained_trace_id": int(last_trained_trace_id or 0),
        "max_gold_trace_id": 0,
        "total_gold_traces": 0,
        "new_gold_traces": 0,
        "by_kind": {"publication": 0, "person": 0, "layout": 0, "form_triage": 0},
        "new_by_kind": {"publication": 0, "person": 0, "layout": 0, "form_triage": 0},
    }
    if Trace is None:
        return empty

    gold_q = Q(gold_at__isnull=False) | ~Q(gold_terms=[]) | ~Q(gold_answers={})
    qs = Trace.objects.filter(gold_q)
    agg = qs.aggregate(total=Count("id"), max_id=Max("id"))
    total_gold = int(agg.get("total") or 0)
    max_id = int(agg.get("max_id") or 0)

    by_kind = dict(empty["by_kind"])
    for row in qs.values("trace_kind").annotate(cnt=Count("id")):
        tk = str(row.get("trace_kind") or "publication")
        by_kind[tk] = by_kind.get(tk, 0) + int(row.get("cnt") or 0)

    cursor = int(last_trained_trace_id or 0)
    new_qs = qs.filter(id__gt=cursor)
    new_by_kind = dict(empty["new_by_kind"])
    new_total = 0
    for row in new_qs.values("trace_kind").annotate(cnt=Count("id")):
        tk = str(row.get("trace_kind") or "publication")
        c = int(row.get("cnt") or 0)
        new_by_kind[tk] = new_by_kind.get(tk, 0) + c
        new_total += c

    return {
        "last_trained_trace_id": cursor,
        "max_gold_trace_id": max_id,
        "total_gold_traces": total_gold,
        "new_gold_traces": new_total,
        "by_kind": by_kind,
        "new_by_kind": new_by_kind,
    }


def _accepted_terms_from_answers(answers: dict[str, dict], slots: dict[str, compiler.TermSlot],
                                 min_conf: float, noul_threshold: float = 0.5) -> set[int]:
    out: set[int] = set()
    for qkey, slot in slots.items():
        ans = answers.get(qkey)
        if not ans:
            continue
        if slot.kind == "choice":
            ch = ans.get("choice")
            if ch in slot.term_ids:
                probs = ans.get("probabilities") or {}
                prob = float(probs.get(ch, ans.get("confidence") or 0.0))
                if prob >= min_conf:
                    out.add(slot.term_ids[ch])
        elif slot.kind == "choice_multi":
            probs = ans.get("probabilities") or {}
            n_opts = max(1, len(slot.term_ids))
            thr = max(0.32, (1.0 / n_opts) * 1.6)
            for opt_key, tid in slot.term_ids.items():
                if float(probs.get(opt_key, 0.0)) >= thr:
                    out.add(tid)
        elif slot.kind == "noul" and ans.get("noul") is not None:
            if float(ans["noul"]) >= noul_threshold:
                out.add(slot.term_ids["yes"])
    return out


def shadow_summary() -> dict[str, Any]:
    """Compute live Shadow Agreement Rate, term micro-F1, and layout top-1 match rate."""
    Trace = _model("AI_TRACE_MODEL")
    if Trace is None:
        return {"traces_total": 0, "paired_traces": 0}

    traces = list(Trace.objects.all().order_by("-created_at")[:500])
    total = len(traces)
    if not total:
        return {
            "traces_total": 0,
            "paired_traces": 0,
            "gold_traces": 0,
            "mean_question_agreement": None,
            "term_f1": None,
            "layout_top1_agreement": None,
        }

    roots = compiler.resolve_roots()
    _questions, slots = compiler.compile_questions(roots)
    slot_term_universe = {
        tid for slot in slots.values() for tid in slot.term_ids.values()
    }
    min_conf = float(conf.ai("min_confidence") or 0.55)

    paired = 0
    gold_count = 0
    q_agreements: list[float] = []
    tp = fp = fn = 0
    layout_hits = 0
    layout_compared = 0

    entity_ids = list({t.entity_id for t in traces if t.entity_id})
    bmap = load_blocks(entity_ids, live_only=False) if entity_ids else {}

    for tr in traces:
        if tr.gold_at or tr.gold_terms or getattr(tr, "gold_answers", None):
            gold_count += 1
        if not (tr.teacher_answers and tr.student_answers):
            continue
        paired += 1
        ag = tr.agreement if tr.agreement is not None else service.agreement(tr.teacher_answers, tr.student_answers)
        if ag is not None:
            q_agreements.append(float(ag))

        if getattr(tr, "trace_kind", "publication") != "publication":
            continue

        student_terms = _accepted_terms_from_answers(tr.student_answers, slots, min_conf)
        if tr.gold_terms:
            ref_terms = set(int(i) for i in tr.gold_terms) & slot_term_universe
        else:
            ref_terms = _accepted_terms_from_answers(tr.teacher_answers, slots, min_conf)

        tp += len(student_terms & ref_terms)
        fp += len(student_terms - ref_terms)
        fn += len(ref_terms - student_terms)

        blocks = bmap.get(tr.entity_id, [])
        shape_ids = structural.shape_term_ids(structural.shape_slugs(blocks, ""))
        stu_ranked = resolver.rank_layouts(sorted(student_terms | set(shape_ids)), limit=1)
        stu_layout = stu_ranked[0]["key"] if stu_ranked else conf.get("DEFAULT_LAYOUT")

        if tr.gold_layout:
            ref_layout = tr.gold_layout
        else:
            ref_ranked = resolver.rank_layouts(sorted(ref_terms | set(shape_ids)), limit=1)
            ref_layout = ref_ranked[0]["key"] if ref_ranked else conf.get("DEFAULT_LAYOUT")

        if stu_layout and ref_layout:
            layout_compared += 1
            if stu_layout == ref_layout:
                layout_hits += 1

    denom = 2 * tp + fp + fn
    term_f1 = round((2 * tp) / denom, 3) if denom > 0 else (1.0 if paired > 0 else None)
    mean_q = round(sum(q_agreements) / len(q_agreements), 3) if q_agreements else None
    layout_acc = round(layout_hits / layout_compared, 3) if layout_compared > 0 else None

    return {
        "traces_total": total,
        "paired_traces": paired,
        "gold_traces": gold_count,
        "mean_question_agreement": mean_q,
        "term_f1": term_f1,
        "layout_top1_agreement": layout_acc,
        "micro_counts": {"tp": tp, "fp": fp, "fn": fn},
    }


def export_training_dataset(
    *,
    limit: int = 500,
    only_paired_or_gold: bool = False,
    only_gold: bool = False,
    since_trace_id: int = 0,
) -> dict[str, Any]:
    """Build Zero-PII contrastive distillation records across `publication`, `person`, `layout`, and `form_triage`."""
    from edw.models.entity import EntityModel

    Trace = _model("AI_TRACE_MODEL")
    if Trace is None:
        return {"summary": shadow_summary(), "records": [], "jsonl": ""}

    # Cache compiled `(questions_payload_map, slots)` per `(entity_kind, layout_target)`
    compiled_cache: dict[tuple[str, str], tuple[dict[str, dict], dict[str, compiler.TermSlot]]] = {}

    def _get_compiled(ekind: str, ltarget: str = "") -> tuple[dict[str, dict], dict[str, compiler.TermSlot]]:
        ckey = (ekind, ltarget if ekind == "layout" else "")
        if ckey not in compiled_cache:
            rts = compiler.resolve_roots(entity_kind=ekind, layout_target=ckey[1])
            qs_obj, sl_obj = compiler.compile_questions(
                rts,
                with_quality=(ekind != "layout"),
                entity_kind=ekind,
                layout_target=ckey[1],
            )
            compiled_cache[ckey] = ({k: q.as_payload() for k, q in qs_obj.items()}, sl_obj)
        return compiled_cache[ckey]

    qs = Trace.objects.all().order_by("-created_at", "-id")
    if since_trace_id > 0:
        qs = qs.filter(id__gt=int(since_trace_id))

    seen_entities: set[int] = set()
    latest_traces = []
    form_triage_traces = []
    for tr in qs:
        tk = getattr(tr, "trace_kind", "publication") or "publication"
        if tk == "form_triage" or tr.entity_id is None:
            if getattr(tr, "gold_answers", None) and len(form_triage_traces) < limit:
                form_triage_traces.append(tr)
            continue
        if tr.entity_id in seen_entities:
            continue
        has_gold_tr = bool(tr.gold_at or tr.gold_terms)
        if only_gold and not has_gold_tr:
            continue
        if only_paired_or_gold and not (has_gold_tr or (tr.teacher_answers and tr.student_answers)):
            continue
        seen_entities.add(tr.entity_id)
        latest_traces.append(tr)
        if len(latest_traces) >= limit:
            break

    ent_ids = [t.entity_id for t in latest_traces if t.entity_id]
    entities_by_id: dict[int, Any] = {}
    for ent in EntityModel.objects.filter(pk__in=ent_ids):
        real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
        entities_by_id[ent.pk] = real
    bmap = load_blocks(list(entities_by_id.keys()), live_only=False) if entities_by_id else {}

    records: list[dict[str, Any]] = []
    exported_by_kind: dict[str, int] = {"publication": 0, "person": 0, "layout": 0, "form_triage": 0}
    max_gold_id = 0

    for tr in latest_traces:
        real_ent = entities_by_id.get(tr.entity_id)
        if real_ent is None:
            continue
        entity_kind = service.infer_entity_kind(real_ent, getattr(tr, "trace_kind", "") or "")
        trace_bucket = entity_kind if entity_kind in ("person", "layout") else "publication"
        layout_target = str(getattr(real_ent, "target", "publication") or "publication") if entity_kind == "layout" else ""
        fresh_q_map, slots = _get_compiled(entity_kind, layout_target)

        blocks = [] if entity_kind == "layout" else bmap.get(real_ent.pk, [])
        raw_state = service.build_state(real_ent, blocks)
        state = _scrub_state_pii(raw_state)

        has_gold = bool(tr.gold_at or tr.gold_terms)
        if has_gold and int(tr.pk) > max_gold_id:
            max_gold_id = int(tr.pk)
        gold_set = {int(i) for i in (tr.gold_terms or [])}

        questions_out: dict[str, dict] = dict(tr.questions or {})
        positives: list[dict[str, Any]] = []
        hard_negatives: list[dict[str, Any]] = []
        question_targets: dict[str, dict[str, Any]] = {}
        kl_values: list[float] = []

        for qkey, slot in slots.items():
            if qkey not in questions_out and qkey in fresh_q_map:
                questions_out[qkey] = fresh_q_map[qkey]
            q_def = questions_out.get(qkey) or fresh_q_map.get(qkey) or {}
            t_ans = (tr.teacher_answers or {}).get(qkey) or {}
            s_ans = (tr.student_answers or {}).get(qkey) or {}

            if slot.kind == "noul":
                tid = slot.term_ids["yes"]
                tslug = (slot.slugs or {}).get(tid, "")
                t_prob = float(t_ans.get("noul")) if t_ans.get("noul") is not None else None
                s_prob = float(s_ans.get("noul")) if s_ans.get("noul") is not None else None
                if not has_gold and t_prob is None:
                    continue
                is_pos = (tid in gold_set) if has_gold else bool(t_prob is not None and t_prob >= 0.5)
                if has_gold and t_prob is not None:
                    soft_true = 0.85 * (1.0 if is_pos else 0.0) + 0.15 * t_prob
                elif has_gold:
                    soft_true = 1.0 if is_pos else 0.0
                else:
                    soft_true = t_prob if t_prob is not None else 0.0
                soft_true = min(0.995, max(0.005, float(soft_true)))
                if s_prob is not None and (has_gold or t_prob is not None):
                    kl = _safe_kl_bernoulli(soft_true, s_prob)
                    kl_values.append(kl)
                else:
                    kl = 0.0

                sample_weight = 1.35 if has_gold else 1.0
                if is_pos:
                    positives.append({
                        "question": qkey,
                        "kind": "noul",
                        "term_id": tid,
                        "slug": tslug,
                        "soft_prob": round(soft_true, 4),
                    })
                    if s_prob is not None and s_prob < 0.5:
                        sample_weight = round(1.5 + min(2.0, max(0.25, kl)), 4)
                elif s_prob is not None and s_prob >= 0.5:
                    div_w = round(max(0.1, kl), 4)
                    sample_weight = round(1.3 + min(2.0, div_w), 4)
                    hard_negatives.append({
                        "question": qkey,
                        "kind": "noul_false_positive",
                        "term_id": tid,
                        "slug": tslug,
                        "student_prob": round(s_prob, 4),
                        "teacher_prob": round(t_prob, 4) if t_prob is not None else 0.0,
                        "divergence_weight": div_w,
                    })
                question_targets[qkey] = {
                    "type": "noul",
                    "target": [round(1.0 - soft_true, 5), round(soft_true, 5)],
                    "label": 1 if is_pos else 0,
                    "weight": sample_weight,
                }

            elif slot.kind == "choice":
                t_probs = t_ans.get("probabilities") or {}
                s_probs = s_ans.get("probabilities") or {}
                if t_probs and s_probs:
                    kl = _safe_kl_categorical(t_probs, s_probs)
                    kl_values.append(kl)
                else:
                    kl = 0.0

                chosen_opt = None
                if has_gold:
                    for opt_key, tid in slot.term_ids.items():
                        if tid in gold_set:
                            chosen_opt = opt_key
                            break
                if chosen_opt is None and t_ans.get("choice") in slot.term_ids:
                    chosen_opt = t_ans["choice"]

                opt_keys = list((q_def.get("criteria") or slot.term_ids).keys())
                sample_weight = 1.4 if has_gold else 1.0

                if chosen_opt and chosen_opt in slot.term_ids:
                    pos_tid = slot.term_ids[chosen_opt]
                    positives.append({
                        "question": qkey,
                        "kind": "choice",
                        "option": chosen_opt,
                        "term_id": pos_tid,
                        "slug": (slot.slugs or {}).get(pos_tid, chosen_opt),
                        "soft_prob": round(float(t_probs.get(chosen_opt, t_ans.get("confidence") or 1.0)), 4),
                        "distribution": {k: round(float(v), 4) for k, v in t_probs.items()} if t_probs else None,
                    })
                    stu_choice = s_ans.get("choice")
                    if stu_choice and stu_choice != chosen_opt and stu_choice in slot.term_ids:
                        neg_tid = slot.term_ids[stu_choice]
                        div_w = round(max(0.25, kl), 4)
                        sample_weight = round(1.5 + min(2.0, div_w), 4)
                        hard_negatives.append({
                            "question": qkey,
                            "kind": "xor_sibling_confusion",
                            "wrong_option": stu_choice,
                            "correct_option": chosen_opt,
                            "term_id": neg_tid,
                            "slug": (slot.slugs or {}).get(neg_tid, stu_choice),
                            "student_prob": round(float(s_probs.get(stu_choice, s_ans.get("confidence") or 0.5)), 4),
                            "divergence_weight": div_w,
                        })

                if opt_keys and (chosen_opt in opt_keys or t_probs):
                    raw_dist = []
                    has_gold_in_branch = has_gold and any(slot.term_ids.get(ok) in gold_set for ok in opt_keys)
                    for ok in opt_keys:
                        tp_val = float(t_probs.get(ok, 0.0)) if t_probs else (1.0 if ok == chosen_opt else 0.0)
                        if has_gold_in_branch and chosen_opt == ok:
                            val = 0.80 + 0.20 * tp_val
                        elif has_gold_in_branch:
                            val = 0.20 * tp_val
                        else:
                            val = tp_val
                        raw_dist.append(max(1e-4, val))
                    norm_s = sum(raw_dist) or 1.0
                    dist = [round(v / norm_s, 5) for v in raw_dist]
                    lbl_idx = int(max(range(len(dist)), key=dist.__getitem__))
                    question_targets[qkey] = {
                        "type": "choice",
                        "options": opt_keys,
                        "target": dist,
                        "label": lbl_idx,
                        "weight": sample_weight,
                    }

            elif slot.kind == "choice_multi":
                t_probs = t_ans.get("probabilities") or {}
                s_probs = s_ans.get("probabilities") or {}
                opt_keys = list((q_def.get("criteria") or slot.term_ids).keys())
                n_opts = len(opt_keys)
                if n_opts < 2:
                    continue

                gold_opts = [ok for ok in opt_keys if slot.term_ids.get(ok) in gold_set] if has_gold else []
                gold_indices = [idx for idx, ok in enumerate(opt_keys) if ok in gold_opts]

                if has_gold and gold_opts:
                    k_sel = len(gold_opts)
                    pos_mass = (1.0 / n_opts) if k_sel >= n_opts else (0.94 / k_sel)
                    neg_mass = 0.0 if k_sel >= n_opts else (0.06 / max(1, n_opts - k_sel))
                    raw_dist = []
                    for ok in opt_keys:
                        base_v = pos_mass if ok in gold_opts else neg_mass
                        if t_probs:
                            base_v = 0.85 * base_v + 0.15 * float(t_probs.get(ok, 0.0))
                        raw_dist.append(max(1e-4, base_v))
                    norm_s = sum(raw_dist) or 1.0
                    dist = [round(v / norm_s, 5) for v in raw_dist]
                    lbl_idx = max(gold_indices, key=lambda idx: dist[idx])
                    sample_weight = 1.6

                    for ok in gold_opts:
                        pos_tid = slot.term_ids[ok]
                        positives.append({
                            "question": qkey,
                            "kind": "choice_multi",
                            "option": ok,
                            "term_id": pos_tid,
                            "slug": (slot.slugs or {}).get(pos_tid, ok),
                            "soft_prob": round(pos_mass, 4),
                        })
                    stu_choice = s_ans.get("choice")
                    if stu_choice and stu_choice not in gold_opts and stu_choice in slot.term_ids:
                        neg_tid = slot.term_ids[stu_choice]
                        sample_weight = 2.1
                        hard_negatives.append({
                            "question": qkey,
                            "kind": "multi_label_confusion",
                            "wrong_option": stu_choice,
                            "correct_option": ",".join(gold_opts),
                            "term_id": neg_tid,
                            "slug": (slot.slugs or {}).get(neg_tid, stu_choice),
                            "student_prob": round(float(s_probs.get(stu_choice, s_ans.get("confidence") or 0.5)), 4),
                            "divergence_weight": 0.5,
                        })
                    question_targets[qkey] = {
                        "type": "choice",
                        "multi_hot": True,
                        "gold_labels": gold_indices,
                        "allow_empty": bool(slot.allow_empty),
                        "options": opt_keys,
                        "target": dist,
                        "label": int(lbl_idx),
                        "weight": sample_weight,
                    }
                elif has_gold and slot.allow_empty:
                    # Explicit maximum-entropy abstention on optional multi-choice branch (e.g. generic layout)
                    dist = [round(1.0 / n_opts, 5) for _ in range(n_opts)]
                    question_targets[qkey] = {
                        "type": "choice",
                        "multi_hot": True,
                        "gold_labels": [],
                        "allow_empty": True,
                        "options": opt_keys,
                        "target": dist,
                        "label": 0,
                        "weight": 0.65,
                    }

        # Include score questions (e.g. GEO factual quality rubric) when teacher answered them
        for qkey, qdef in questions_out.items():
            if not isinstance(qdef, dict) or qdef.get("type") != "score":
                continue
            t_ans = (tr.teacher_answers or {}).get(qkey) or {}
            k_levels = len(qdef.get("criteria") or [])
            if k_levels < 2:
                continue
            t_probs = t_ans.get("probabilities") or {}
            if t_probs:
                raw_dist = [max(1e-4, float(t_probs.get(str(i), 0.0))) for i in range(k_levels)]
            elif t_ans.get("score") is not None:
                sc = float(t_ans["score"])
                raw_dist = [max(1e-4, math.exp(-1.5 * ((i - sc) ** 2))) for i in range(k_levels)]
            else:
                continue
            norm_s = sum(raw_dist) or 1.0
            dist = [round(v / norm_s, 5) for v in raw_dist]
            question_targets[qkey] = {
                "type": "score",
                "target": dist,
                "label": int(max(range(len(dist)), key=dist.__getitem__)),
                "weight": 1.0,
            }

        if not question_targets:
            continue

        if entity_kind == "layout":
            target_layout = getattr(real_ent, "key", "") or tr.gold_layout or ""
            ent_status = "active" if getattr(real_ent, "active", True) else "inactive"
            track_name = "portal_layout_gold"
        elif entity_kind == "person":
            target_layout = getattr(real_ent, "effective_layout", "") or tr.gold_layout or "person"
            ent_status = "published" if getattr(real_ent, "is_published", False) else "draft"
            track_name = "portal_person_gold"
        else:
            lead_txt = getattr(real_ent, "lead", "") or ""
            shape_ids = structural.shape_term_ids(structural.shape_slugs(blocks, lead_txt))
            pos_term_ids = {p["term_id"] for p in positives if "term_id" in p}
            target_layout = tr.gold_layout
            if not target_layout:
                ranked = resolver.rank_layouts(sorted(pos_term_ids | set(shape_ids)), target=entity_kind, limit=1)
                target_layout = ranked[0]["key"] if ranked else (
                    getattr(real_ent, "effective_layout", "") or conf.get("DEFAULT_LAYOUT")
                )
            ent_status = getattr(real_ent, "status", "published" if getattr(real_ent, "is_published", True) else "draft")
            track_name = "editorial_full"

        exported_by_kind[trace_bucket] = exported_by_kind.get(trace_bucket, 0) + 1
        records.append({
            "trace_id": tr.pk,
            "trace_kind": trace_bucket,
            "track": track_name,
            "entity_id": real_ent.pk,
            "status": ent_status,
            "term_tree_version": tr.term_tree_version,
            "label_source": f"gold:{trace_bucket}" if has_gold else f"silver:{tr.teacher_backend or 'unknown'}",
            "teacher_backend": tr.teacher_backend,
            "student_backend": tr.student_backend,
            "agreement": tr.agreement,
            "mean_kl": round(sum(kl_values) / len(kl_values), 4) if kl_values else None,
            "anchor": state,
            "questions": {k: questions_out[k] for k in question_targets if k in questions_out},
            "question_targets": question_targets,
            "positives": positives,
            "hard_negatives": hard_negatives,
            "target_layout": target_layout,
        })

    # Export Zero-PII form_triage Active-Learning gold traces (`choice`, `noul`, and `score`)
    from .form_triage import SPAM_QUESTION_KEY, _infer_spam_subtype_for_gold

    for tr in form_triage_traces:
        if int(tr.pk) > max_gold_id:
            max_gold_id = int(tr.pk)
        q_targets_ft: dict[str, dict[str, Any]] = {}
        pos_ft: list[dict[str, Any]] = []
        gold_ans = getattr(tr, "gold_answers", None) or {}
        anon_st = _scrub_state_pii(dict(getattr(tr, "anonymized_state", None) or {}))
        anon_st["title"] = "Обращение через веб-форму сайта"
        anon_st["subtitle"] = ""
        q_map = dict(tr.questions or {})

        for qkey, ga in gold_ans.items():
            qdef = q_map.get(qkey) or {}
            gtype = ga.get("type") or qdef.get("type")
            if gtype == "choice" and isinstance(qdef.get("criteria"), dict):
                opts = list(qdef["criteria"].keys())
                ch = ga.get("choice")
                if qkey == SPAM_QUESTION_KEY and ch and ch != "legitimate":
                    ch = _infer_spam_subtype_for_gold(anon_st, {})
                if ch in opts:
                    w_idx = opts.index(ch)
                    rem = 0.03 / max(1, len(opts) - 1)
                    q_targets_ft[qkey] = {
                        "type": "choice",
                        "options": opts,
                        "target": [0.97 if i == w_idx else rem for i in range(len(opts))],
                        "label": w_idx,
                        "weight": 2.0,
                    }
                    pos_ft.append({"question": qkey, "kind": "choice", "option": ch, "slug": ch})
            elif gtype == "noul" and ga.get("noul") is not None:
                p_yes = min(0.99, max(0.01, float(ga["noul"])))
                is_pos_n = p_yes >= 0.5
                q_targets_ft[qkey] = {
                    "type": "noul",
                    "target": [round(1.0 - p_yes, 4), round(p_yes, 4)],
                    "label": 1 if is_pos_n else 0,
                    "weight": 1.6,
                }
                if is_pos_n:
                    pos_ft.append({"question": qkey, "kind": "noul", "slug": qkey})
            elif gtype == "score" and isinstance(qdef.get("criteria"), list):
                k_lv = len(qdef["criteria"])
                probs_map = ga.get("probabilities") or {}
                if k_lv >= 2 and probs_map:
                    raw_d = [max(1e-4, float(probs_map.get(str(i), 0.0))) for i in range(k_lv)]
                    ns = sum(raw_d) or 1.0
                    dist_s = [round(v / ns, 4) for v in raw_d]
                    q_targets_ft[qkey] = {
                        "type": "score",
                        "target": dist_s,
                        "label": int(max(range(len(dist_s)), key=dist_s.__getitem__)),
                        "weight": 1.3,
                    }
        if q_targets_ft:
            exported_by_kind["form_triage"] = exported_by_kind.get("form_triage", 0) + 1
            records.append({
                "trace_id": tr.pk,
                "trace_kind": "form_triage",
                "entity_id": 9_500_000 + int(tr.pk),
                "track": "form_triage_contrastive",
                "status": "gold_form_triage",
                "term_tree_version": tr.term_tree_version,
                "label_source": "gold:form_triage",
                "teacher_backend": "human_editor",
                "student_backend": tr.student_backend,
                "agreement": tr.agreement,
                "mean_kl": None,
                "anchor": anon_st,
                "questions": {k: q_map[k] for k in q_targets_ft if k in q_map},
                "question_targets": q_targets_ft,
                "positives": pos_ft,
                "hard_negatives": [],
                "target_layout": "form",
            })

    jsonl = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    summary = shadow_summary()
    summary["exported_records"] = len(records)
    summary["exported_by_kind"] = exported_by_kind
    summary["form_triage_gold_traces"] = exported_by_kind.get("form_triage", 0)
    summary["max_gold_trace_id"] = max_gold_id
    summary["total_hard_negatives"] = sum(len(r["hard_negatives"]) for r in records)
    return {
        "summary": summary,
        "records": records,
        "jsonl": jsonl,
    }
