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
                t_noul = t_ans.get("noul")
                s_noul = s_ans.get("noul")
                t_prob = float(t_noul) if t_noul is not None else None
                s_prob = float(s_noul) if s_noul is not None else None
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


SYSTEM_EXCLUDED_TAG_SLUGS: frozenset[str] = frozenset({
    "entity",
    "added-year",
    "added-month",
    "added-day",
    "view-layout",
    "content-shape",
    "shape-length",
    "shape-features",
    "gradient",
    "emocionalnaya-okraska",
    "person-group",
    "person-competency",
    "bannery",
    "custom-logo",
    "instagram",
    "state",
    "publication_wrapper",
    "person_wrapper",
    "poll_wrapper",
    "selectionmaster",
})


def _is_excluded_system_term_slug(slug: str) -> bool:
    s = (slug or "").strip().lower()
    if not s or s in SYSTEM_EXCLUDED_TAG_SLUGS:
        return True
    if s.startswith(("added-year", "added-month", "added-day", "gradient-", "shape-")):
        return True
    return False


def discover_semantic_publication_roots(root_refs: list[str] | None = None) -> list[Any]:
    """Resolve semantic `Term` roots for `Publication` training, filtering out calendar/system facets."""
    from edw.models.term import TermModel

    Pub = _model("PUBLICATION_MODEL")
    explicit = [r.strip() for r in (root_refs or []) if str(r).strip()]
    if explicit:
        return [
            t
            for t in compiler.resolve_roots(explicit, entity_kind="publication")
            if not _is_excluded_system_term_slug(t.slug)
        ]

    configured = [r.strip() for r in (conf.ai("tag_roots") or []) if str(r).strip()]
    if configured:
        return [
            t
            for t in compiler.resolve_roots(configured, entity_kind="publication")
            if not _is_excluded_system_term_slug(t.slug)
        ]

    discovered: list[Any] = []
    seen_ids: set[int] = set()
    top_roots = list(TermModel.objects.filter(parent__isnull=True, active=True).order_by("id"))
    for root in top_roots:
        if _is_excluded_system_term_slug(root.slug):
            continue
        children = [
            c
            for c in TermModel.objects.filter(parent_id=root.pk, active=True).order_by("lft")
            if not _is_excluded_system_term_slug(c.slug)
        ]
        if not children:
            continue
        # If a container root (such as `publication-genre`) holds mixed technical nodes alongside clean
        # semantic sub-folders (such as `zhanr`), unwrap directly to the clean sub-folders.
        raw_children_count = TermModel.objects.filter(parent_id=root.pk, active=True).count()
        if raw_children_count > len(children) and all(
            TermModel.objects.filter(parent_id=c.pk, active=True).exists() for c in children
        ):
            candidates = children
        else:
            candidates = [root]

        for cand in candidates:
            if cand.pk in seen_ids or _is_excluded_system_term_slug(cand.slug):
                continue
            if Pub is not None:
                desc_ids = list(cand.get_descendants(include_self=True).values_list("id", flat=True))
                distinct_active_children = 0
                for ch in TermModel.objects.filter(parent_id=cand.pk, active=True):
                    if _is_excluded_system_term_slug(ch.slug):
                        continue
                    ch_tree_ids = list(ch.get_descendants(include_self=True).values_list("id", flat=True))
                    if Pub.objects.filter(status="published", active=True, terms__id__in=ch_tree_ids).exists():
                        distinct_active_children += 1
                # Require at least 2 populated options on XOR folders, or >=1 populated branch on OR folders
                min_populated = 2 if cand.semantic_rule == TermModel.XOR_RULE else 1
                if distinct_active_children < min_populated:
                    continue
                if not Pub.objects.filter(status="published", active=True, terms__id__in=desc_ids).exists():
                    continue
            seen_ids.add(cand.pk)
            discovered.append(cand)
    return discovered


def _build_page_description_lookup() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(by_slug, by_lower_title)` concise section descriptions from `Page` without mutating DB."""
    Page = _model("PAGE_MODEL")
    by_slug: dict[str, str] = {}
    by_title: dict[str, str] = {}
    if Page is None:
        return by_slug, by_title
    for pg in Page.objects.filter(active=True):
        raw = (
            getattr(pg, "geo_summary", "")
            or getattr(pg, "lead", "")
            or getattr(pg, "meta_description", "")
            or ""
        ).strip()
        if not raw:
            continue
        clean = " ".join(raw.split())
        if len(clean) > 160:
            clean = clean[:157].rsplit(" ", 1)[0].rstrip(".,;:")
        s = (getattr(pg, "slug", "") or "").strip().lower()
        t = (getattr(pg, "title", "") or "").strip().lower()
        if s and s not in by_slug:
            by_slug[s] = clean
        if t and t not in by_title:
            by_title[t] = clean
    return by_slug, by_title


def export_published_corpus_dataset(
    *,
    root_refs: list[str] | None = None,
    limit: int = 2000,
    max_neg_noul_per_doc: int = 4,
    include_top_rubric_choice: bool = True,
    track: str = "editorial_full",
    entity_id_offset: int = 0,
    seed_traces: bool = False,
) -> dict[str, Any]:
    """Bootstrap a Zero-PII System-One training dataset directly from already-published `Publication` archives.

    Designed for newly deployed or migrated `edw-publisher` portals where human editors already
    curated `Publication.terms` and `section_path`, before `AIDecisionTrace` accumulates interactive logs:
    1. Auto-discovers semantic `Term` axes while excluding calendar/system facets (`added-year/month/day`,
       `entity`, `view-layout`, `content-shape`, `gradient`, `emocionalnaya-okraska`, `bannery`, etc.);
    2. Enriches empty `Term.description` prompts in-memory from matching `Page` section descriptions
       (`slug` or `title` match) without mutating the portal database;
    3. Emits `XOR` `choice` targets, top-level `OR` rubric `choice` targets, and sibling-prioritized
       balanced `noul` targets (`all positives + <= max_neg_noul_per_doc negatives`) with strict Zero-PII scrubbing;
    4. Optionally seeds idempotent `AIDecisionTrace` Gold rows when `seed_traces=True`.
    """
    import hashlib
    from django.utils import timezone
    from edw.models.term import TermModel

    Pub = _model("PUBLICATION_MODEL")
    Trace = _model("AI_TRACE_MODEL")
    if Pub is None:
        return {"summary": {"exported_records": 0, "roots": []}, "records": [], "jsonl": ""}

    roots = discover_semantic_publication_roots(root_refs)
    if not roots:
        return {"summary": {"exported_records": 0, "roots": []}, "records": [], "jsonl": ""}

    by_slug_desc, by_title_desc = _build_page_description_lookup()

    def _term_rich_desc(term_obj: Any) -> str:
        own = (getattr(term_obj, "description", "") or "").strip()
        if own:
            return own
        s = (getattr(term_obj, "slug", "") or "").strip().lower()
        n = (getattr(term_obj, "name", "") or "").strip().lower()
        return by_slug_desc.get(s) or by_title_desc.get(n) or ""

    # Preload semantic term hierarchy maps
    all_sem_terms: dict[int, Any] = {}
    parent_of: dict[int, int | None] = {}
    slug_to_tids: dict[str, list[int]] = {}
    root_ids = [int(r.pk) for r in roots]
    for r in roots:
        for t in r.get_descendants(include_self=True).filter(active=True):
            if _is_excluded_system_term_slug(t.slug):
                continue
            tid = int(t.pk)
            all_sem_terms[tid] = t
            parent_of[tid] = int(t.parent_id) if t.parent_id else None
            ts = (t.slug or "").strip().lower()
            if ts:
                slug_to_tids.setdefault(ts, []).append(tid)

    # Compile standard runtime questions & enrich prompt descriptions in-memory from Page descriptions
    q_objs, slots = compiler.compile_questions(roots, with_quality=False, entity_kind="publication")
    base_questions: dict[str, dict[str, Any]] = {}
    slot_parent_folder: dict[str, int | None] = {}
    for qkey, qobj in q_objs.items():
        q_dict = qobj.as_payload()
        slot = slots.get(qkey)
        if slot is not None:
            if slot.kind in ("choice", "choice_multi") and isinstance(q_dict.get("criteria"), dict):
                new_crit: dict[str, str] = {}
                for opt_k, old_desc in q_dict["criteria"].items():
                    tid = slot.term_ids.get(opt_k)
                    t_obj = all_sem_terms.get(tid) if tid else None
                    extra = _term_rich_desc(t_obj) if t_obj is not None else ""
                    if extra and extra not in old_desc:
                        new_crit[opt_k] = f"{old_desc}. {extra}" if not old_desc.endswith(".") else f"{old_desc} {extra}"
                    else:
                        new_crit[opt_k] = old_desc
                q_dict["criteria"] = new_crit
            elif slot.kind == "noul":
                tid = slot.term_ids.get("yes")
                t_obj = all_sem_terms.get(tid) if tid else None
                slot_parent_folder[qkey] = parent_of.get(tid) if tid else None
                if t_obj is not None and not (t_obj.description or "").strip():
                    extra = _term_rich_desc(t_obj)
                    if extra:
                        old_inst = str(q_dict.get("instructions") or "")
                        needle = f"«{t_obj.name}»"
                        if needle in old_inst:
                            q_dict["instructions"] = old_inst.replace(needle, f"«{t_obj.name}. {extra}»", 1)
        base_questions[qkey] = q_dict

    # Build optional top-level rubric `choice` descriptors for multi-branch OR roots (e.g. `publication-subject`, `microrubric`)
    or_rubric_choices: list[dict[str, Any]] = []
    if include_top_rubric_choice:
        for r in roots:
            if r.semantic_rule != TermModel.OR_RULE:
                continue
            top_branches = [
                ch
                for ch in TermModel.objects.filter(parent_id=r.pk, active=True).order_by("lft")
                if not _is_excluded_system_term_slug(ch.slug)
            ]
            if len(top_branches) < 3:
                continue
            branch_map: list[tuple[str, Any, set[int]]] = []
            crit_map: dict[str, str] = {}
            for ch in top_branches:
                opt_k = ch.slug or f"t{ch.pk}"
                subtree_ids = {
                    int(x)
                    for x in ch.get_descendants(include_self=True).filter(active=True).values_list("id", flat=True)
                    if int(x) in all_sem_terms
                }
                desc_txt = _term_rich_desc(ch)
                crit_map[opt_k] = f"{ch.name}: {desc_txt}" if desc_txt else ch.name
                branch_map.append((opt_k, ch, subtree_ids))
            is_micro = "микро" in (r.name or "").lower() or "micro" in (r.slug or "").lower()
            prompt_txt = (
                f"К какому специальному редакционному формату («{r.name}») относится материал?"
                if is_micro
                else f"К какой основной тематической рубрике («{r.name}») относится публикация?"
            )
            or_rubric_choices.append(
                {
                    "qkey": f"rubric_choice_{r.pk}",
                    "question": {"type": "choice", "instructions": prompt_txt, "criteria": crit_map},
                    "branches": branch_map,
                }
            )

    pubs = list(
        Pub.objects.filter(status="published", active=True)
        .prefetch_related("terms")
        .order_by("id")[: max(1, int(limit))]
    )
    pub_ids = [int(p.pk) for p in pubs]
    bmap = load_blocks(pub_ids, live_only=False) if pub_ids else {}
    tver = compiler.tree_version(root_ids)

    records: list[dict[str, Any]] = []
    seeded_traces = 0
    total_q_items = 0

    for pub in pubs:
        raw_tids = {int(t.pk) for t in pub.terms.all() if int(t.pk) in all_sem_terms}
        # Include section_path slug hits when editors routed an article via section tree
        sec_path = str(getattr(pub, "section_path", "") or "").strip("/")
        if sec_path:
            for seg in sec_path.split("/"):
                seg_clean = seg.strip().lower()
                for mapped_tid in slug_to_tids.get(seg_clean, ()):
                    raw_tids.add(mapped_tid)

        if not raw_tids:
            continue

        # Expand upward to semantic ancestors for folder/branch matching while preserving exact set for leaf nouls
        expanded_tids = set(raw_tids)
        for tid in list(raw_tids):
            cur = parent_of.get(tid)
            while cur is not None and cur in all_sem_terms:
                expanded_tids.add(cur)
                cur = parent_of.get(cur)

        blocks = bmap.get(int(pub.pk), [])
        state = _scrub_state_pii(service.build_state(pub, blocks))
        if not (state.get("title") or state.get("text") or state.get("lead")):
            continue

        q_out: dict[str, dict[str, Any]] = {}
        q_targets: dict[str, dict[str, Any]] = {}
        positives: list[dict[str, Any]] = []

        # 1. Standard XOR `choice` & `choice_multi` slots
        noul_pos_keys: list[str] = []
        noul_neg_keys: list[str] = []
        active_parent_folders: set[int] = set()

        for qkey, slot in slots.items():
            if slot.kind == "choice":
                opts = list(slot.term_ids.keys())
                if len(opts) < 2:
                    continue
                matched_opt = next((ok for ok in opts if slot.term_ids[ok] in expanded_tids), None)
                if matched_opt is None:
                    continue
                w_idx = opts.index(matched_opt)
                rem = 0.04 / max(1, len(opts) - 1)
                q_out[qkey] = base_questions[qkey]
                q_targets[qkey] = {
                    "type": "choice",
                    "options": opts,
                    "target": [round(0.96 if i == w_idx else rem, 5) for i in range(len(opts))],
                    "label": int(w_idx),
                    "weight": 1.5,
                }
                tid = slot.term_ids[matched_opt]
                positives.append({
                    "question": qkey,
                    "kind": "choice",
                    "option": matched_opt,
                    "term_id": tid,
                    "slug": (slot.slugs or {}).get(tid, matched_opt),
                    "soft_prob": 0.96,
                })
            elif slot.kind == "noul":
                tid = slot.term_ids["yes"]
                # Positive if this exact term (or one of its descendants) is assigned to the article
                is_pos = tid in expanded_tids
                if is_pos:
                    noul_pos_keys.append(qkey)
                    pf = slot_parent_folder.get(qkey)
                    if pf is not None:
                        active_parent_folders.add(pf)
                else:
                    noul_neg_keys.append(qkey)

        # 2. Top-level OR rubric / microrubric `choice` questions
        for rc in or_rubric_choices:
            rc_key = rc["qkey"]
            branches = rc["branches"]
            opts = [b[0] for b in branches]
            hit_indices = [idx for idx, (_ok, _ch, sub_ids) in enumerate(branches) if expanded_tids & sub_ids]
            if not hit_indices:
                continue
            n_opts = len(opts)
            if len(hit_indices) == 1:
                w_idx = hit_indices[0]
                rem = 0.04 / max(1, n_opts - 1)
                q_out[rc_key] = rc["question"]
                q_targets[rc_key] = {
                    "type": "choice",
                    "options": opts,
                    "target": [round(0.96 if i == w_idx else rem, 5) for i in range(n_opts)],
                    "label": int(w_idx),
                    "weight": 1.65,
                }
                ch_obj = branches[w_idx][1]
                positives.append({
                    "question": rc_key,
                    "kind": "choice",
                    "option": opts[w_idx],
                    "term_id": int(ch_obj.pk),
                    "slug": ch_obj.slug,
                    "soft_prob": 0.96,
                })
            else:
                k_sel = len(hit_indices)
                pos_mass = (1.0 / n_opts) if k_sel >= n_opts else (0.94 / k_sel)
                neg_mass = 0.0 if k_sel >= n_opts else (0.06 / max(1, n_opts - k_sel))
                raw_d = [max(1e-4, pos_mass if i in hit_indices else neg_mass) for i in range(n_opts)]
                ns = sum(raw_d) or 1.0
                dist = [round(v / ns, 5) for v in raw_d]
                q_out[rc_key] = rc["question"]
                q_targets[rc_key] = {
                    "type": "choice",
                    "multi_hot": True,
                    "gold_labels": hit_indices,
                    "allow_empty": False,
                    "options": opts,
                    "target": dist,
                    "label": int(hit_indices[0]),
                    "weight": 1.55,
                }

        # 3. Balanced `noul` questions: all positives + sibling-prioritized deterministic negatives
        for qkey in noul_pos_keys:
            slot = slots[qkey]
            tid = slot.term_ids["yes"]
            q_out[qkey] = base_questions[qkey]
            q_targets[qkey] = {
                "type": "noul",
                "target": [0.02, 0.98],
                "label": 1,
                "weight": 1.45,
            }
            positives.append({
                "question": qkey,
                "kind": "noul",
                "term_id": tid,
                "slug": (slot.slugs or {}).get(tid, ""),
                "soft_prob": 0.98,
            })

        neg_cap = max(0, int(max_neg_noul_per_doc))
        if neg_cap > 0 and noul_neg_keys:
            # Prioritize sibling sub-rubrics under the same parent folder (hardest semantic contrast),
            # then deterministically hash-rank remaining negatives per article so coverage is uniform across corpus.
            def _neg_rank(
                nk: str,
                _active: set[Any] = active_parent_folders,
                _pk: Any = pub.pk,
            ) -> tuple[int, str]:
                is_sibling = 0 if slot_parent_folder.get(nk) in _active else 1
                digest = hashlib.sha1(f"{_pk}:{nk}".encode("utf-8")).hexdigest()
                return (is_sibling, digest)

            chosen_negs = sorted(noul_neg_keys, key=_neg_rank)[:neg_cap]
            for qkey in chosen_negs:
                is_sib = slot_parent_folder.get(qkey) in active_parent_folders
                q_out[qkey] = base_questions[qkey]
                q_targets[qkey] = {
                    "type": "noul",
                    "target": [0.98, 0.02],
                    "label": 0,
                    "weight": 1.25 if is_sib else 1.0,
                }

        if not q_targets:
            continue

        lead_txt = getattr(pub, "lead", "") or ""
        shape_ids = structural.shape_term_ids(structural.shape_slugs(blocks, lead_txt))
        ranked_ly = resolver.rank_layouts(sorted(raw_tids | set(shape_ids)), target="publication", limit=1)
        target_layout = (
            getattr(pub, "layout_key", "")
            or (ranked_ly[0]["key"] if ranked_ly else "")
            or getattr(pub, "effective_layout", "")
            or conf.get("DEFAULT_LAYOUT")
        )

        if seed_traces and Trace is not None:
            exists_gold = Trace.objects.filter(
                entity_id=pub.pk,
                trace_kind="publication",
                gold_at__isnull=False,
            ).exists()
            if not exists_gold:
                Trace.objects.create(
                    entity_id=pub.pk,
                    trace_kind="publication",
                    term_tree_version=tver,
                    questions=q_out,
                    gold_terms=sorted(raw_tids),
                    gold_layout=str(target_layout or ""),
                    gold_at=timezone.now(),
                    teacher_backend="editorial_archive",
                )
                seeded_traces += 1

        total_q_items += len(q_targets)
        records.append({
            "trace_id": int(entity_id_offset) + int(pub.pk),
            "trace_kind": "publication",
            "track": track,
            "entity_id": int(entity_id_offset) + int(pub.pk),
            "source_entity_id": int(pub.pk),
            "status": "published",
            "term_tree_version": tver,
            "label_source": "gold:published_corpus",
            "teacher_backend": "editorial_archive",
            "student_backend": None,
            "agreement": None,
            "mean_kl": None,
            "anchor": state,
            "questions": q_out,
            "question_targets": q_targets,
            "positives": positives,
            "hard_negatives": [],
            "target_layout": target_layout,
        })

    jsonl = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    summary = {
        "exported_records": len(records),
        "total_question_items": total_q_items,
        "roots": [{"id": int(r.pk), "slug": r.slug, "name": r.name, "rule": int(r.semantic_rule)} for r in roots],
        "page_descriptions_matched": len(by_slug_desc),
        "track": track,
        "entity_id_offset": int(entity_id_offset),
        "seeded_traces": seeded_traces,
    }
    return {
        "summary": summary,
        "records": records,
        "jsonl": jsonl,
    }
