"""Standalone System-One AI pull-worker for remote GPU/inference nodes (zero Django dependency).

Polls ``GET /api/publisher/ai/jobs/next/`` over HTTPS / private network with a Bearer
token, runs low-latency System-One inference against either a loopback HTTP sidecar
(``--laya-url http://127.0.0.1:8911``) or an in-process ONNX runner
(``--onnx-ckpt`` + ``--onnx-path``), and submits ``POST /api/publisher/ai/jobs/<id>/result/``.
Zero inbound ports need to be opened on the inference worker node.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import time
import urllib.error
import urllib.request
from typing import Any


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None,
               payload: dict[str, Any] | None = None, timeout: float = 35.0) -> dict[str, Any]:
    hdrs = {"Accept": "application/json", "User-Agent": "edw-publisher-laya-worker/0.2.0"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class SidecarRunner:
    def __init__(self, laya_url: str, model: str = "convaiinnovations/laya-multilingual", timeout: float = 30.0):
        self.laya_url = laya_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        out = _http_json(
            f"{self.laya_url}/v1/systemone",
            method="POST",
            payload={
                "model": self.model,
                "state": state,
                "questions": questions,
                "deadline_ms": int(self.timeout * 1000),
            },
            timeout=self.timeout + 5.0,
        )
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "backend": "laya_worker",
            "model": out.get("model", self.model),
            "latency_ms": float(out.get("infer_ms") or ms),
            "answers": out.get("answers") or {},
        }


class InProcessOnnxRunner:
    def __init__(self, ckpt: str, onnx_path: str, model: str = "convaiinnovations/laya-multilingual"):
        from laya.onnx_agent import ONNXAgent  # type: ignore

        self.agent = ONNXAgent(ckpt, onnx_path=onnx_path)
        self.model = model

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        res = self.agent.system_one(state, questions)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        answers = res.get("answers", res) if isinstance(res, dict) else {}
        return {
            "backend": "laya_worker_onnx",
            "model": self.model,
            "latency_ms": ms,
            "answers": answers,
        }


def run_once(site_url: str, token: str, runner, *, worker_id: str = "") -> tuple[bool, int | None]:
    """Claim and process at most one queued ``AIJob``. Returns ``(processed, job_id)``."""
    base = site_url.rstrip("/")
    auth_headers = {
        "Authorization": f"Bearer {token}",
        "X-Worker": worker_id or socket.gethostname()[:64],
    }
    polled = _http_json(f"{base}/api/publisher/ai/jobs/next/", headers=auth_headers, timeout=15.0)
    job = polled.get("job")
    if not job:
        return False, None

    job_id = int(job["id"])
    try:
        result_payload = runner.infer(job["state"], job["questions"])
    except Exception as exc:
        _http_json(
            f"{base}/api/publisher/ai/jobs/{job_id}/result/",
            method="POST",
            headers=auth_headers,
            payload={"error": f"{type(exc).__name__}: {exc}"},
            timeout=15.0,
        )
        return True, job_id

    _http_json(
        f"{base}/api/publisher/ai/jobs/{job_id}/result/",
        method="POST",
        headers=auth_headers,
        payload=result_payload,
        timeout=15.0,
    )
    return True, job_id


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="System-One AI pull-worker for edw-publisher")
    p.add_argument("--site-url", default=os.environ.get("EDW_PUBLISHER_SITE_URL", "http://127.0.0.1:8010"))
    p.add_argument("--token", default=os.environ.get("AI_WORKER_TOKEN", ""))
    p.add_argument("--laya-url", default=os.environ.get("LAYA_URL", "http://127.0.0.1:8911"))
    p.add_argument("--onnx-ckpt", default="")
    p.add_argument("--onnx-path", default="")
    p.add_argument("--model", default="convaiinnovations/laya-multilingual")
    p.add_argument("--worker-id", default=os.environ.get("AI_WORKER_ID", f"s1-worker-{socket.gethostname()}"))
    p.add_argument("--poll-seconds", type=float, default=1.5)
    p.add_argument("--once", action="store_true", help="Обработать одну доступную задачу и завершиться.")
    p.add_argument("--max-jobs", type=int, default=0, help="Остановиться после N задач (0 = без лимита).")
    args = p.parse_args(argv)

    if not args.token:
        raise SystemExit("error: --token or AI_WORKER_TOKEN is required")

    if args.onnx_ckpt and args.onnx_path:
        runner = InProcessOnnxRunner(args.onnx_ckpt, args.onnx_path, model=args.model)
    else:
        runner = SidecarRunner(args.laya_url, model=args.model)

    processed_total = 0
    while True:
        try:
            did_work, job_id = run_once(args.site_url, args.token, runner, worker_id=args.worker_id)
            if did_work:
                processed_total += 1
                print(f"[laya-worker] job #{job_id} processed (total={processed_total})", flush=True)
                if args.once or (args.max_jobs and processed_total >= args.max_jobs):
                    return 0
                continue
            if args.once:
                print("[laya-worker] queue empty", flush=True)
                return 0
        except urllib.error.URLError as exc:
            if args.once:
                raise SystemExit(f"[laya-worker] connection error: {exc}") from exc
            print(f"[laya-worker] transient poll error: {exc}", flush=True)
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
