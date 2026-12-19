"""System-One protocol shared by Laya (HTTP / ONNX) and TypeSafe Jev.

Both speak the same contract (verified 15.12.2026 on Laya 0.3.20 sidecar and
typesafe-sdk 0.7.5):

* ``choice`` — ``criteria`` is a mapping ``option_key -> description``;
* ``noul``   — binary probability, optional ``criteria``;
* ``score``  — ``criteria`` is an ordered list of levels.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Question:
    type: str  # choice | noul | score
    instructions: str
    criteria: Any = None

    def as_payload(self) -> dict:
        data: dict[str, Any] = {"type": self.type, "instructions": self.instructions}
        if self.criteria is not None:
            data["criteria"] = self.criteria
            if self.type == "choice" and isinstance(self.criteria, dict):
                data["option_order"] = list(self.criteria.keys())
        return data


_CANON_STATE_KEYS = ("title", "subtitle", "lead", "text")
_CANON_CHOICE_ORDERS: dict[str, tuple[str, ...]] = {
    "spam_class": ("legitimate", "commercial_promo", "flood_gibberish", "toxic_abuse"),
    "intent": ("project_lead", "news_tip", "appeal_support", "partnership_general"),
}


def canonicalize_s1_payload(state: Any, questions: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Restore deterministic insertion order after PostgreSQL `jsonb` (`(len, alpha)`) storage."""
    if isinstance(state, dict):
        c_state: dict[str, Any] = {}
        for k in _CANON_STATE_KEYS:
            if k in state:
                c_state[k] = state[k]
        for k, v in state.items():
            if k not in c_state:
                c_state[k] = v
    else:
        c_state = state

    c_questions: dict[str, Any] = {}
    for qkey, raw_q in (questions or {}).items():
        if not isinstance(raw_q, dict):
            c_questions[qkey] = raw_q
            continue
        q = dict(raw_q)
        opt_order = q.pop("option_order", None)
        crit = q.get("criteria")
        if q.get("type") == "choice" and isinstance(crit, dict):
            order = opt_order or _CANON_CHOICE_ORDERS.get(qkey)
            if order:
                reordered = {k: crit[k] for k in order if k in crit}
                for k, v in crit.items():
                    if k not in reordered:
                        reordered[k] = v
                q["criteria"] = reordered
        c_questions[qkey] = q
    return c_state, c_questions


@dataclass
class Answer:
    type: str
    choice: str | None = None
    noul: float | None = None
    score: float | None = None
    confidence: float | None = None
    probabilities: dict | None = None

    @classmethod
    def from_payload(cls, data: dict) -> "Answer":
        return cls(
            type=data.get("type", ""),
            choice=data.get("choice"),
            noul=data.get("noul"),
            score=data.get("score"),
            confidence=data.get("confidence"),
            probabilities={str(k): v for k, v in (data.get("probabilities") or {}).items()} or None,
        )

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class DecisionResult:
    backend: str
    answers: dict[str, Answer]
    latency_ms: float
    model: str = ""
    raw: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "backend": self.backend, "model": self.model, "latency_ms": round(self.latency_ms, 1),
            "answers": {k: a.as_dict() for k, a in self.answers.items()},
            "raw": self.raw,
        }


class DecisionBackend:
    key = "base"

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:  # pragma: no cover
        raise NotImplementedError

    def available(self) -> bool:
        return True


class Timer:
    def __enter__(self):
        self.start = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.ms = (time.perf_counter() - self.start) * 1000
