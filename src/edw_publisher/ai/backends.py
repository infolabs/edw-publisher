"""System-One backends and the fallback chain."""
from __future__ import annotations

import logging
import os
import re
from typing import Any

import httpx

from .. import conf
from .protocol import Answer, DecisionBackend, DecisionResult, Question, Timer

log = logging.getLogger(__name__)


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
    """In-process ``laya.onnx_agent.ONNXAgent`` (needs the ``laya`` package)."""

    key = "laya_onnx"
    _agent = None

    def _get_agent(self):
        if LayaOnnxBackend._agent is None:
            from laya.onnx_agent import ONNXAgent  # type: ignore

            LayaOnnxBackend._agent = ONNXAgent(conf.ai("laya_onnx_ckpt"), onnx_path=conf.ai("laya_onnx_path"))
        return LayaOnnxBackend._agent

    def available(self) -> bool:
        return bool(conf.ai("laya_onnx_path")) and os.path.exists(conf.ai("laya_onnx_path"))

    def decide(self, state, questions):
        with Timer() as t:
            data = self._get_agent().system_one(state, {k: q.as_payload() for k, q in questions.items()})
        answers = data.get("answers", data) if isinstance(data, dict) else {}
        return DecisionResult(backend=self.key, model=conf.ai("laya_model"), latency_ms=t.ms,
                              answers={k: Answer.from_payload(v) for k, v in answers.items()})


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

    @staticmethod
    def _words(text: str) -> set[str]:
        return {w[:6] for w in re.findall(r"[a-zа-яё0-9]{4,}", text.lower())}

    def decide(self, state, questions):
        text = state if isinstance(state, str) else str(state)
        words = self._words(text)
        answers: dict[str, Answer] = {}
        with Timer() as t:
            for key, q in questions.items():
                if q.type == "choice":
                    scores = {opt: len(words & self._words(f"{opt} {desc or ''}")) + 0.01
                              for opt, desc in (q.criteria or {}).items()}
                    total = sum(scores.values()) or 1.0
                    probs = {k: v / total for k, v in scores.items()}
                    best = max(probs, key=probs.get) if probs else None
                    answers[key] = Answer(type="choice", choice=best, confidence=probs.get(best, 0) if best else 0,
                                          probabilities=probs)
                elif q.type == "noul":
                    hit = len(words & self._words(q.instructions))
                    answers[key] = Answer(type="noul", noul=min(0.9, 0.2 + 0.2 * hit))
                else:
                    levels = len(q.criteria or []) or 2
                    answers[key] = Answer(type="score", score=(levels - 1) / 2, confidence=0.3)
        return DecisionResult(backend=self.key, model="keyword-stub", latency_ms=t.ms, answers=answers)


BACKENDS = {cls.key: cls for cls in (LayaHttpBackend, LayaOnnxBackend, JevBackend, StubBackend)}


def build(key: str) -> DecisionBackend:
    return BACKENDS[key]()


def decide_with_chain(state, questions, chain: list[str] | None = None) -> DecisionResult:
    errors = []
    for key in chain or conf.ai("decision_chain"):
        backend = build(key)
        if not backend.available():
            errors.append(f"{key}: unavailable")
            continue
        try:
            return backend.decide(state, questions)
        except Exception as exc:  # fall through to the next backend
            log.warning("System-One backend %s failed: %s", key, exc)
            errors.append(f"{key}: {exc}")
    raise RuntimeError("Нет доступного System-One бэкенда: " + "; ".join(errors))
