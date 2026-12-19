"""Contrastive distillation dataset exporter & Shadow Agreement Rate analytics.

Combines three signals recorded in ``AIDecisionTrace``:
* ``gold``   — editor-in-chief approved terms & layout on published articles;
* ``silver`` — calibrated soft probabilities from teacher ``Jev`` (Choice/Noul/Score);
* ``shadow`` — predictions of student ``Laya`` (for hard-negative mining & agreement).
"""
from __future__ import annotations

import json
import math
from typing import Any

from django.apps import apps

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
        if tr.gold_at:
            gold_count += 1
        if not (tr.teacher_answers and tr.student_answers):
            continue
        paired += 1
        ag = tr.agreement if tr.agreement is not None else service.agreement(tr.teacher_answers, tr.student_answers)
        if ag is not None:
            q_agreements.append(float(ag))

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


def export_training_dataset(*, limit: int = 500, only_paired_or_gold: bool = False) -> dict[str, Any]:
    """Build contrastive distillation records (`anchor`, `positives`, `hard_negatives`) + summary."""
    Trace = _model("AI_TRACE_MODEL")
    Pub = _model("PUBLICATION_MODEL")
    if Trace is None or Pub is None:
        return {"summary": shadow_summary(), "records": [], "jsonl": ""}

    roots = compiler.resolve_roots()
    _questions, slots = compiler.compile_questions(roots)
    min_conf = float(conf.ai("min_confidence") or 0.55)

    # Latest trace per entity + all Zero-PII form_triage Active-Learning gold traces
    seen_entities: set[int] = set()
    latest_traces = []
    form_triage_traces = []
    for tr in Trace.objects.all().order_by("-created_at"):
        if getattr(tr, "trace_kind", "publication") == "form_triage" or tr.entity_id is None:
            if getattr(tr, "gold_answers", None) and len(form_triage_traces) < limit:
                form_triage_traces.append(tr)
            continue
        if tr.entity_id in seen_entities:
            continue
        if only_paired_or_gold and not (tr.gold_terms or (tr.teacher_answers and tr.student_answers)):
            continue
        seen_entities.add(tr.entity_id)
        latest_traces.append(tr)
        if len(latest_traces) >= limit:
            break

    pubs = {p.pk: p for p in Pub.objects.filter(pk__in=[t.entity_id for t in latest_traces])}
    bmap = load_blocks(list(pubs.keys()), live_only=False)

    records: list[dict[str, Any]] = []
    for tr in latest_traces:
        pub = pubs.get(tr.entity_id)
        if pub is None:
            continue
        blocks = bmap.get(pub.pk, [])
        state = service.build_state(pub, blocks)
        has_gold = bool(tr.gold_terms)
        gold_set = {int(i) for i in (tr.gold_terms or [])}

        positives: list[dict[str, Any]] = []
        hard_negatives: list[dict[str, Any]] = []
        question_targets: dict[str, dict[str, Any]] = {}
        kl_values: list[float] = []

        for qkey, slot in slots.items():
            t_ans = (tr.teacher_answers or {}).get(qkey) or {}
            s_ans = (tr.student_answers or {}).get(qkey) or {}

            if slot.kind == "noul":
                tid = slot.term_ids["yes"]
                tslug = (slot.slugs or {}).get(tid, "")
                t_prob = float(t_ans.get("noul")) if t_ans.get("noul") is not None else None
                s_prob = float(s_ans.get("noul")) if s_ans.get("noul") is not None else None
                is_pos = (tid in gold_set) if has_gold else bool(t_prob is not None and t_prob >= 0.5)
                if has_gold and t_prob is not None:
                    soft_true = 0.80 * (1.0 if is_pos else 0.0) + 0.20 * t_prob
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

                sample_weight = 1.0
                if is_pos:
                    positives.append({
                        "question": qkey,
                        "kind": "noul",
                        "term_id": tid,
                        "slug": tslug,
                        "soft_prob": round(soft_true, 4),
                    })
                    if s_prob is not None and s_prob < 0.5:
                        sample_weight = round(1.0 + min(2.0, max(0.25, kl)), 4)
                elif s_prob is not None and s_prob >= 0.5:
                    div_w = round(max(0.1, kl), 4)
                    sample_weight = round(1.0 + min(2.0, div_w), 4)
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

                q_def = (tr.questions or {}).get(qkey) or {}
                opt_keys = list((q_def.get("criteria") or slot.term_ids).keys())
                sample_weight = 1.0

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
                        sample_weight = round(1.0 + min(2.0, div_w), 4)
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
                            val = 0.75 + 0.25 * tp_val
                        elif has_gold_in_branch:
                            val = 0.25 * tp_val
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

        # Include score questions (e.g. GEO factual quality rubric) when teacher answered them
        for qkey, qdef in (tr.questions or {}).items():
            if qdef.get("type") != "score":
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

        shape_ids = structural.shape_term_ids(structural.shape_slugs(blocks, pub.lead))
        pos_term_ids = {p["term_id"] for p in positives}
        target_layout = tr.gold_layout
        if not target_layout:
            ranked = resolver.rank_layouts(sorted(pos_term_ids | set(shape_ids)), limit=1)
            target_layout = ranked[0]["key"] if ranked else (pub.effective_layout or conf.get("DEFAULT_LAYOUT"))

        records.append({
            "trace_id": tr.pk,
            "entity_id": pub.pk,
            "status": pub.status,
            "term_tree_version": tr.term_tree_version,
            "label_source": "gold" if has_gold else f"silver:{tr.teacher_backend or 'unknown'}",
            "teacher_backend": tr.teacher_backend,
            "student_backend": tr.student_backend,
            "agreement": tr.agreement,
            "mean_kl": round(sum(kl_values) / len(kl_values), 4) if kl_values else None,
            "anchor": state,
            "questions": tr.questions,
            "question_targets": question_targets,
            "positives": positives,
            "hard_negatives": hard_negatives,
            "target_layout": target_layout,
        })

    # Export Zero-PII form_triage Active-Learning gold traces (`choice`, `noul`, and `score`)
    from .form_triage import SPAM_QUESTION_KEY, _infer_spam_subtype_for_gold

    for tr in form_triage_traces:
        q_targets_ft: dict[str, dict[str, Any]] = {}
        pos_ft: list[dict[str, Any]] = []
        gold_ans = getattr(tr, "gold_answers", None) or {}
        anon_st = dict(getattr(tr, "anonymized_state", None) or {})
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
                        "weight": 1.8,
                    }
                    pos_ft.append({"question": qkey, "kind": "choice", "option": ch, "slug": ch})
            elif gtype == "noul" and ga.get("noul") is not None:
                p_yes = min(0.99, max(0.01, float(ga["noul"])))
                is_pos_n = p_yes >= 0.5
                q_targets_ft[qkey] = {
                    "type": "noul",
                    "target": [round(1.0 - p_yes, 4), round(p_yes, 4)],
                    "label": 1 if is_pos_n else 0,
                    "weight": 1.5,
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
                        "weight": 1.2,
                    }
        if q_targets_ft:
            records.append({
                "trace_id": tr.pk,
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
                "questions": q_map,
                "question_targets": q_targets_ft,
                "positives": pos_ft,
                "hard_negatives": [],
                "target_layout": "form",
            })

    jsonl = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    summary = shadow_summary()
    summary["exported_records"] = len(records)
    summary["form_triage_gold_traces"] = len(form_triage_traces)
    summary["total_hard_negatives"] = sum(len(r["hard_negatives"]) for r in records)
    return {
        "summary": summary,
        "records": records,
        "jsonl": jsonl,
    }
