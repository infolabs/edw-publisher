"""System-One backends, atomic ONNX hot-reload and Uncertainty Routing."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable

import httpx
from django.apps import apps
from django.core.cache import cache

from .. import conf
from .protocol import Answer, DecisionBackend, DecisionResult, Question, Timer

log = logging.getLogger(__name__)
_DECIDE_CTX = threading.local()


def set_current_entity_id(entity_id: int | None) -> None:
    _DECIDE_CTX.entity_id = entity_id


def get_current_entity_id() -> int | None:
    return getattr(_DECIDE_CTX, "entity_id", None)


@contextmanager
def entity_context(entity_id: int | None):
    prev = get_current_entity_id()
    set_current_entity_id(entity_id)
    try:
        yield
    finally:
        set_current_entity_id(prev)


class LayaHttpBackend(DecisionBackend):
    """Laya sidecar (``laya_serve.py``): ``POST /v1/systemone``."""

    key = "laya_http"

    def __init__(self, url: str | None = None, timeout: float | None = None):
        self.url = (url or conf.ai("laya_url")).rstrip("/")
        self.timeout = timeout or conf.ai("laya_timeout")

    def available(self) -> bool:
        try:
            return httpx.get(f"{self.url}/health", timeout=2.0).status_code == 200
        except httpx.HTTPError:
            return False

    def reload_remote(self, *, onnx_path: str = "", ckpt: str = "") -> dict[str, Any]:
        payload = {k: v for k, v in (("onnx_path", onnx_path), ("ckpt", ckpt)) if v}
        resp = httpx.post(f"{self.url}/v1/reload", json=payload, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def decide(self, state, questions):
        payload = {
            "model": conf.ai("laya_model"),
            "state": state,
            "questions": {k: q.as_payload() for k, q in questions.items()},
            "deadline_ms": int(self.timeout * 1000),
        }
        with Timer() as t:
            resp = httpx.post(f"{self.url}/v1/systemone", json=payload, timeout=self.timeout)
            resp.raise_for_status()
        data = resp.json()
        return DecisionResult(
            backend=self.key, model=data.get("model", ""), latency_ms=t.ms, raw={"infer_ms": data.get("infer_ms")},
            answers={k: Answer.from_payload(v) for k, v in (data.get("answers") or {}).items()},
        )


class LayaOnnxBackend(DecisionBackend):
    """In-process ``laya.onnx_agent.ONNXAgent`` with zero-downtime atomic hot-reload."""

    key = "laya_onnx"
    _lock = threading.RLock()
    _agent: Any = None
    _loaded_sig: tuple[str, str, float] | None = None
    _generation: int = 0
    _agent_factory: Callable[..., Any] | None = None

    @classmethod
    def _build_onnx_agent(cls, ckpt: str, onnx_path: str) -> Any:
        if cls._agent_factory is not None:
            return cls._agent_factory(ckpt, onnx_path=onnx_path)
        from laya.onnx_agent import ONNXAgent  # type: ignore

        return ONNXAgent(ckpt, onnx_path=onnx_path)

    @classmethod
    def reload_model(cls, *, ckpt: str | None = None, onnx_path: str | None = None) -> dict[str, Any]:
        """Atomically construct a new ONNXAgent and swap the active reference."""
        eff_ckpt = ckpt if ckpt is not None else (conf.ai("laya_onnx_ckpt") or "")
        eff_onnx = onnx_path if onnx_path is not None else (conf.ai("laya_onnx_path") or "")
        if not eff_onnx or not os.path.exists(eff_onnx):
            raise FileNotFoundError(f"ONNX-файл модели не найден: {eff_onnx!r}")
        mtime = os.path.getmtime(eff_onnx)
        # Build outside the swap pointer so concurrent readers keep using the old agent until ready
        new_agent = cls._build_onnx_agent(eff_ckpt, eff_onnx)
        with cls._lock:
            cls._agent = new_agent
            cls._loaded_sig = (eff_ckpt, eff_onnx, mtime)
            cls._generation += 1
            gen = cls._generation
        return {"generation": gen, "ckpt": eff_ckpt, "onnx_path": eff_onnx, "mtime": mtime}

    def _get_agent(self):
        eff_ckpt = conf.ai("laya_onnx_ckpt") or ""
        eff_onnx = conf.ai("laya_onnx_path") or ""
        mtime = os.path.getmtime(eff_onnx) if (eff_onnx and os.path.exists(eff_onnx)) else 0.0
        sig = (eff_ckpt, eff_onnx, mtime)
        agent = LayaOnnxBackend._agent
        if agent is not None and LayaOnnxBackend._loaded_sig == sig:
            return agent
        with LayaOnnxBackend._lock:
            if LayaOnnxBackend._agent is not None and LayaOnnxBackend._loaded_sig == sig:
                return LayaOnnxBackend._agent
            LayaOnnxBackend.reload_model(ckpt=eff_ckpt, onnx_path=eff_onnx)
            return LayaOnnxBackend._agent

    def available(self) -> bool:
        path = conf.ai("laya_onnx_path")
        return bool(path) and os.path.exists(path)

    def decide(self, state, questions):
        agent = self._get_agent()
        with Timer() as t:
            data = agent.system_one(state, {k: q.as_payload() for k, q in questions.items()})
        answers = data.get("answers", data) if isinstance(data, dict) else {}
        return DecisionResult(
            backend=self.key,
            model=conf.ai("laya_model"),
            latency_ms=t.ms,
            raw={"generation": LayaOnnxBackend._generation},
            answers={k: Answer.from_payload(v) for k, v in answers.items()},
        )


class JevBackend(DecisionBackend):
    """TypeSafe AI Jev through ``typesafe_sdk``. Disabled unless ``jev_enabled``."""

    key = "jev"

    def _api_key(self) -> str:
        return os.environ.get(conf.ai("jev_api_key_env") or "TYPESAFE_API_KEY", "")

    def available(self) -> bool:
        if not conf.ai("jev_enabled") or not self._api_key():
            return False
        try:
            import typesafe_sdk  # noqa: F401
        except ImportError:
            return False
        return True

    def decide(self, state, questions):
        from typesafe_sdk import Choice, Noul, Score, TypeSafeClient

        builders = {"choice": Choice, "noul": Noul, "score": Score}
        sdk_questions = {}
        for key, q in questions.items():
            kwargs: dict[str, Any] = {"instructions": q.instructions}
            if q.criteria is not None:
                kwargs["criteria"] = q.criteria
            sdk_questions[key] = builders[q.type](**kwargs)
        client_kwargs: dict[str, Any] = {"api_key": self._api_key(), "timeout": conf.ai("jev_timeout")}
        if conf.ai("jev_model"):
            client_kwargs["model"] = conf.ai("jev_model")
        with Timer() as t:
            with TypeSafeClient(**client_kwargs) as client:
                resp = client.system_one(state=state, questions=sdk_questions)
        answers = {k: Answer.from_payload(a.model_dump()) for k, a in resp.answers.items()}
        return DecisionResult(backend=self.key, model=getattr(resp, "model", "") or "", latency_ms=t.ms,
                              answers=answers)


class StubBackend(DecisionBackend):
    """Offline keyword heuristic so the editor UI works without any model."""

    key = "stub"

    _GENERIC_STOP_STEMS = frozenset({
        "област",
        "респуб",
        "район",
        "районн",
        "округ",
        "город",
        "городс",
        "систем",
        "портал",
        "проект",
        "работа",
        "докуме",
        "информ",
        "платфо",
        "регион",
    })

    @classmethod
    def _words(cls, text: str) -> set[str]:
        return {
            w[:6]
            for w in re.findall(r"[a-zа-яё0-9]{4,}", text.lower())
            if w[:6] not in cls._GENERIC_STOP_STEMS
        }

    def decide(self, state, questions):
        text = state if isinstance(state, str) else str(state)
        words = self._words(text)
        answers: dict[str, Answer] = {}
        with Timer() as t:
            for key, q in questions.items():
                if q.type == "choice":
                    raw_hits = {
                        opt: len(words & self._words(f"{opt} {desc or ''}"))
                        for opt, desc in (q.criteria or {}).items()
                    }
                    if not raw_hits or max(raw_hits.values()) == 0:
                        n_opts = max(1, len(raw_hits))
                        uniform = {opt: 1.0 / n_opts for opt in raw_hits}
                        answers[key] = Answer(
                            type="choice",
                            choice=None,
                            confidence=0.0,
                            probabilities=uniform,
                        )
                    else:
                        scores = {opt: h + 0.05 for opt, h in raw_hits.items()}
                        total = sum(scores.values()) or 1.0
                        probs = {k: v / total for k, v in scores.items()}
                        best = max(probs, key=probs.get)
                        # Cap single-option stub confidence unless >=2 stems matched
                        conf_val = min(probs[best], 0.45 if raw_hits[best] < 2 and len(raw_hits) == 1 else probs[best])
                        answers[key] = Answer(
                            type="choice",
                            choice=best,
                            confidence=conf_val,
                            probabilities=probs,
                        )
                elif q.type == "noul":
                    hit = len(words & self._words(q.instructions))
                    answers[key] = Answer(type="noul", noul=min(0.9, 0.2 + 0.25 * hit))
                else:
                    levels = len(q.criteria or []) or 2
                    answers[key] = Answer(type="score", score=(levels - 1) / 2, confidence=0.3)
        return DecisionResult(backend=self.key, model="keyword-stub", latency_ms=t.ms, answers=answers)


class PullWorkerBackend(DecisionBackend):
    """Zero-inbound-port bridge to an active outbound System-One pull-worker (`edw-publisher-ai-worker`).

    Activated automatically when ``AI.worker_token`` is set and a live worker has polled
    ``GET /api/publisher/ai/jobs/next/`` within ``AI.pull_worker_heartbeat_ttl`` seconds.
    """

    key = "pull_worker"
    HEARTBEAT_KEY = "edwpub:ai:worker_heartbeat"

    def available(self) -> bool:
        if not conf.ai("worker_token") or not conf.get("AI_JOB_MODEL"):
            return False
        hb = cache.get(self.HEARTBEAT_KEY)
        if not isinstance(hb, dict):
            return False
        ttl = float(conf.ai("pull_worker_heartbeat_ttl") or 20.0)
        return (time.time() - float(hb.get("ts") or 0.0)) <= ttl

    def decide(self, state, questions):
        from edw.models.entity import EntityModel

        job_model_name = conf.get("AI_JOB_MODEL")
        if not job_model_name:
            raise RuntimeError("AI_JOB_MODEL не настроен")
        Job = apps.get_model(job_model_name)

        ctx_eid = get_current_entity_id()
        transient = ctx_eid is None
        anchor_id = ctx_eid or EntityModel.objects.order_by("id").values_list("pk", flat=True).first()
        if not anchor_id:
            raise RuntimeError("В БД нет ни одной сущности Entity для привязки AIJob")

        wait_timeout = float(conf.ai("pull_worker_wait_timeout") or 4.5)
        job = Job.objects.create(
            entity_id=int(anchor_id),
            kind="sync_decide",
            state="queued",
            payload={
                "state": state,
                "questions": {k: q.as_payload() for k, q in questions.items()},
            },
        )
        deadline = time.monotonic() + max(0.3, wait_timeout)
        try:
            done_row: dict[str, Any] | None = None
            with Timer() as t:
                while time.monotonic() < deadline:
                    row = (
                        Job.objects.filter(pk=job.pk)
                        .values("state", "result", "backend", "error", "taken_by")
                        .first()
                    )
                    if row is None:
                        raise RuntimeError(f"AIJob #{job.pk} удалена до получения ответа")
                    st = row["state"]
                    if st == "done":
                        done_row = row
                        break
                    if st == "failed":
                        raise RuntimeError(f"pull-worker ошибка: {row.get('error') or 'unknown'}")
                    time.sleep(0.08)
            if done_row is None:
                raise TimeoutError(f"pull-worker не ответил за {wait_timeout:.1f} с")
            rd = (done_row.get("result") or {}).get("raw_decision") or {}
            ans_map = {
                k: Answer.from_payload(v)
                for k, v in (rd.get("answers") or {}).items()
            }
            return DecisionResult(
                backend=str(rd.get("backend") or done_row.get("backend") or self.key),
                model=str(rd.get("model") or conf.ai("laya_model") or ""),
                latency_ms=t.ms,
                raw={
                    "worker": done_row.get("taken_by") or "",
                    "infer_ms": rd.get("latency_ms"),
                    "job_id": job.pk,
                },
                answers=ans_map,
            )
        finally:
            if transient:
                Job.objects.filter(pk=job.pk).delete()
            else:
                Job.objects.filter(pk=job.pk, state="queued").delete()


BACKENDS: dict[str, type[DecisionBackend]] = {
    cls.key: cls for cls in (LayaHttpBackend, LayaOnnxBackend, PullWorkerBackend, JevBackend, StubBackend)
}


def build(key: str) -> DecisionBackend:
    return BACKENDS[key]()


def answer_confidence_value(ans: Answer) -> float:
    """Calibrated probability mass on the reported decision (`max(p)`)."""
    if ans.type == "choice":
        if ans.probabilities:
            return max((float(v) for v in ans.probabilities.values()), default=0.0)
        return float(ans.confidence or 0.0)
    if ans.type == "noul":
        p = float(ans.noul if ans.noul is not None else 0.5)
        return max(p, 1.0 - p)
    if ans.probabilities:
        return max((float(v) for v in ans.probabilities.values()), default=float(ans.confidence or 0.5))
    return float(ans.confidence if ans.confidence is not None else 0.5)


def uncertain_question_keys(
    result: DecisionResult,
    questions: dict[str, Question],
    threshold: float,
) -> tuple[list[str], float]:
    """Identify questions whose calibrated confidence falls below ``threshold``."""
    confs: list[float] = []
    low_keys: list[str] = []
    for qkey in questions:
        ans = result.answers.get(qkey)
        c = answer_confidence_value(ans) if ans is not None else 0.0
        confs.append(c)
        if threshold > 0.0 and c < threshold:
            low_keys.append(qkey)
    min_conf = min(confs) if confs else 1.0
    return low_keys, min_conf


def _maybe_escalate_uncertain(
    state: Any,
    questions: dict[str, Question],
    primary: DecisionResult,
) -> DecisionResult:
    threshold = float(conf.ai("uncertainty_threshold") or 0.0)
    low_keys, min_conf = uncertain_question_keys(primary, questions, threshold)
    primary.raw = dict(primary.raw or {})
    primary.raw["min_confidence"] = round(min_conf, 4)

    if threshold <= 0.0 or not low_keys:
        primary.raw["uncertainty_escalated"] = False
        return primary

    fallback_key = (conf.ai("uncertainty_fallback_backend") or "").strip()
    if not fallback_key or fallback_key == primary.backend or primary.backend == "stub":
        primary.raw["uncertainty_escalated"] = False
        return primary
    if fallback_key not in BACKENDS:
        primary.raw["uncertainty_escalated"] = False
        return primary

    fb = build(fallback_key)
    if not fb.available():
        primary.raw["uncertainty_escalated"] = False
        primary.raw["escalation_skipped"] = f"{fallback_key}:unavailable"
        return primary

    sub_questions = {k: questions[k] for k in low_keys}
    try:
        fb_res = fb.decide(state, sub_questions)
    except Exception as exc:
        log.warning("Uncertainty escalation to %s failed: %s", fallback_key, exc)
        primary.raw["uncertainty_escalated"] = False
        primary.raw["escalation_error"] = str(exc)
        return primary

    merged_answers = dict(primary.answers)
    merged_answers.update(fb_res.answers)
    orig_backend = primary.backend
    return DecisionResult(
        backend=f"{orig_backend}+{fb_res.backend}",
        model=f"{primary.model}+{fb_res.model}".strip("+"),
        latency_ms=round(primary.latency_ms + fb_res.latency_ms, 2),
        answers=merged_answers,
        raw={
            **primary.raw,
            "uncertainty_escalated": True,
            "escalated_from": orig_backend,
            "escalated_to": fb_res.backend,
            "escalated_questions": sorted(low_keys),
            "primary_min_confidence": round(min_conf, 4),
            "uncertainty_threshold": threshold,
            "fallback_latency_ms": fb_res.latency_ms,
        },
    )


def decide_with_chain(state, questions, chain: list[str] | None = None) -> DecisionResult:
    errors = []
    for key in chain or conf.ai("decision_chain"):
        backend = build(key)
        if not backend.available():
            errors.append(f"{key}: unavailable")
            continue
        try:
            res = backend.decide(state, questions)
            return _maybe_escalate_uncertain(state, questions, res)
        except Exception as exc:  # fall through to the next backend
            log.warning("System-One backend %s failed: %s", key, exc)
            errors.append(f"{key}: {exc}")
    raise RuntimeError("Нет доступного System-One бэкенда: " + "; ".join(errors))
