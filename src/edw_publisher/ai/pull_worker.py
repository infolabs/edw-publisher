"""Standalone System-One AI pull-worker for remote GPU/inference nodes (zero Django dependency).

Polls ``GET /api/publisher/ai/jobs/next/`` over HTTPS / private network with a Bearer
token, runs low-latency System-One inference against either a loopback HTTP sidecar
(``--laya-url http://127.0.0.1:8911``) or an in-process ONNX runner
(``--onnx-ckpt`` + ``--onnx-path``) with zero-downtime Double-Buffered Hot-Swap,
Self-Healing Auto-Rollback on SHA-256 / load errors, and isolated GPU background
distillation subprocesses (``kind="distill_train"``).
Zero inbound ports need to be opened on the inference worker node.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 35.0,
) -> dict[str, Any]:
    hdrs = {"Accept": "application/json", "User-Agent": "edw-publisher-laya-worker/0.4.0"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def compute_onnx_sha256(onnx_path: str) -> str:
    """Compute combined SHA-256 across `<model>.onnx` and optional external `<model>.onnx.data`."""
    h = hashlib.sha256()
    p = Path(onnx_path)
    if not p.is_file():
        raise FileNotFoundError(f"ONNX file not found: {onnx_path}")
    for candidate in (p, Path(str(p) + ".data")):
        if candidate.is_file():
            with open(candidate, "rb") as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
    return h.hexdigest()


DEFAULT_HF_REPO = "EagerBeager/laya-edw-s1"


def resolve_hf_onnx_bundle(
    repo_id: str = DEFAULT_HF_REPO,
    *,
    variant: str = "fp32",
    revision: str = "main",
    cache_dir: str = "",
    snapshot_fn: Callable[..., str] | None = None,
) -> tuple[str, str, str]:
    """Download & SHA-256-verify an ONNX System-One checkpoint from Hugging Face Hub.

    Downloads only the tokenizer, config, and the selected ONNX variant (`fp32` or `int8`),
    skipping the duplicate PyTorch `model.safetensors` weights to save ~1.23 GB of bandwidth.
    Returns ``(ckpt_dir, onnx_file, version_tag)``.
    """
    clean_repo = (repo_id or DEFAULT_HF_REPO).strip()
    norm_variant = (variant or "fp32").strip().lower()
    if norm_variant not in ("fp32", "int8"):
        raise ValueError(f"Unsupported --hf-onnx-variant {variant!r}; expected 'fp32' or 'int8'.")

    onnx_rel = "onnx/laya_s1_quant.onnx" if norm_variant == "int8" else "onnx/laya_s1_fp32.onnx"
    onnx_glob = onnx_rel if norm_variant == "int8" else f"{onnx_rel}*"
    allow_patterns = [
        "rl_agent_config.json",
        "encoder/*",
        "tokenizer/*",
        "onnx/manifest.json",
        onnx_glob,
    ]

    if snapshot_fn is None:
        try:
            from huggingface_hub import snapshot_download  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "huggingface_hub is required for --hf-repo; install with: pip install 'edw-publisher[onnx]'"
            ) from exc
        snapshot_fn = snapshot_download

    dl_kwargs: dict[str, Any] = {
        "repo_id": clean_repo,
        "revision": (revision or "main").strip(),
        "allow_patterns": allow_patterns,
    }
    if cache_dir:
        dl_kwargs["cache_dir"] = cache_dir

    snap_dir = Path(snapshot_fn(**dl_kwargs))
    onnx_file = snap_dir / onnx_rel
    if not onnx_file.is_file():
        raise FileNotFoundError(f"ONNX file {onnx_rel!r} not found in snapshot {snap_dir}")

    version_str = (revision or "main").strip()
    manifest_file = snap_dir / "onnx" / "manifest.json"
    if manifest_file.is_file():
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        version_str = str(manifest.get("version") or version_str)
        art_key = "onnx_int8" if norm_variant == "int8" else "onnx_fp32"
        expected_sha = str(((manifest.get("artifacts") or {}).get(art_key) or {}).get("combined_bundle_sha256") or "").strip()
        if expected_sha:
            actual_sha = compute_onnx_sha256(str(onnx_file))
            if actual_sha.lower() != expected_sha.lower():
                raise ValueError(
                    f"SHA-256 verification failed for {clean_repo} ({art_key}): "
                    f"expected {expected_sha[:16]}..., got {actual_sha[:16]}..."
                )

    version_tag = f"{clean_repo}@{version_str}-{norm_variant}"
    return str(snap_dir), str(onnx_file), version_tag


_CANON_STATE_KEYS = ("title", "subtitle", "lead", "text")
_CANON_CHOICE_ORDERS: dict[str, tuple[str, ...]] = {
    "spam_class": ("legitimate", "commercial_promo", "flood_gibberish", "toxic_abuse"),
    "intent": ("project_lead", "news_tip", "appeal_support", "partnership_general"),
}


def _canonicalize_payload(state: Any, questions: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Undo PostgreSQL `jsonb` key sorting so `state` and `choice` options match training order."""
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


class SidecarRunner:
    def __init__(self, laya_url: str, model: str = "convaiinnovations/laya-multilingual", timeout: float = 30.0):
        self.laya_url = laya_url.rstrip("/")
        self.model = model
        self.active_version_tag = model
        self.timeout = timeout

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        c_state, c_questions = _canonicalize_payload(state, questions)
        t0 = time.perf_counter()
        out = _http_json(
            f"{self.laya_url}/v1/systemone",
            method="POST",
            payload={
                "model": self.model,
                "state": c_state,
                "questions": c_questions,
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
    """In-process ONNX System-One runner with atomic Double-Buffered Hot-Swap."""

    def __init__(
        self,
        ckpt: str,
        onnx_path: str,
        model: str = "convaiinnovations/laya-multilingual",
        threads: int = 8,
        max_len: int = 384,
        head_max_len: int = 192,
        *,
        version_tag: str = "",
        agent_builder: Callable[[str, str, int], Any] | None = None,
    ):
        self._lock = threading.RLock()
        self.ckpt = ckpt
        self.onnx_path = onnx_path
        self.threads = max(1, int(threads))
        self.max_len = max_len
        self.head_max_len = head_max_len
        self._agent_builder = agent_builder
        self.model = version_tag or model
        self.active_version_tag = version_tag or model
        self.generation = 1
        self.agent, _ = self._build_and_warmup_agent(ckpt, onnx_path)

    def _build_and_warmup_agent(self, ckpt: str, onnx_path: str) -> tuple[Any, float]:
        t0 = time.perf_counter()
        if self._agent_builder is not None:
            new_agent = self._agent_builder(ckpt, onnx_path, self.threads)
        else:
            import onnxruntime as ort  # type: ignore
            from laya.onnx_agent import ONNXAgent  # type: ignore

            new_agent = ONNXAgent(ckpt, onnx_path=onnx_path)
            so = ort.SessionOptions()
            so.intra_op_num_threads = self.threads
            new_agent.session = ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])

        new_agent.system_one(
            {"title": "Warmup", "subtitle": "", "lead": "", "text": "Warmup"},
            {"w": {"type": "noul", "instructions": "Warmup?"}},
            max_len=self.max_len,
            head_max_len=self.head_max_len,
        )
        warmup_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return new_agent, warmup_ms

    def hot_swap(
        self,
        *,
        version_tag: str,
        ckpt_path: str,
        onnx_path: str,
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        """Stage, verify SHA-256, warm up in second buffer, and atomically swap active ONNX session."""
        clean_tag = (version_tag or "").strip()
        if not clean_tag:
            raise ValueError("Empty version_tag for hot_swap")
        eff_onnx = (onnx_path or self.onnx_path).strip()
        eff_ckpt = (ckpt_path or self.ckpt).strip()
        if not eff_onnx or not os.path.isfile(eff_onnx):
            raise FileNotFoundError(f"ONNX artifact missing on worker: {eff_onnx!r}")
        if eff_ckpt and not os.path.exists(eff_ckpt):
            raise FileNotFoundError(f"Checkpoint directory missing on worker: {eff_ckpt!r}")

        if expected_sha256:
            actual_sha = compute_onnx_sha256(eff_onnx)
            if actual_sha.lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"ONNX SHA-256 mismatch for {clean_tag}: "
                    f"expected {expected_sha256[:16]}..., got {actual_sha[:16]}..."
                )

        # Fast path: same physical ONNX file already loaded in memory (e.g. initial baseline tag adoption)
        if os.path.abspath(eff_onnx) == os.path.abspath(self.onnx_path) and os.path.abspath(eff_ckpt) == os.path.abspath(self.ckpt):
            with self._lock:
                self.active_version_tag = clean_tag
                self.model = clean_tag
            return {"swapped": True, "adopted_existing": True, "version_tag": clean_tag, "warmup_ms": 0.0}

        # Build & warm up in isolated staging buffer so active inference never blocks or breaks on bad weights
        staged_agent, warmup_ms = self._build_and_warmup_agent(eff_ckpt, eff_onnx)
        with self._lock:
            self.agent = staged_agent
            self.ckpt = eff_ckpt
            self.onnx_path = eff_onnx
            self.active_version_tag = clean_tag
            self.model = clean_tag
            self.generation += 1
        return {
            "swapped": True,
            "adopted_existing": False,
            "version_tag": clean_tag,
            "warmup_ms": warmup_ms,
            "generation": self.generation,
        }

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        c_state, c_questions = _canonicalize_payload(state, questions)
        with self._lock:
            agent = self.agent
            active_model = self.active_version_tag
        t0 = time.perf_counter()
        res = agent.system_one(
            c_state,
            c_questions,
            max_len=self.max_len,
            head_max_len=self.head_max_len,
        )
        ms = round((time.perf_counter() - t0) * 1000, 1)
        answers = res.get("answers", res) if isinstance(res, dict) else {}
        return {
            "backend": "laya_worker_onnx",
            "model": active_model,
            "latency_ms": ms,
            "answers": answers,
        }


class DistillationSubprocessManager:
    """Non-blocking background trainer launcher so live CPU ONNX inference never stalls during GPU training."""

    def __init__(self, trainer_script: str = "", extra_args: list[str] | None = None):
        default_script = str(Path(__file__).resolve().with_name("distill_trainer.py"))
        self.trainer_script = trainer_script or os.environ.get("S1_DISTILL_TRAINER_SCRIPT", default_script)
        self.extra_args = list(extra_args or ())
        self._proc: subprocess.Popen | None = None
        self._active_job_id: int | None = None

    def is_busy(self) -> bool:
        if self._proc is None:
            return False
        rc = self._proc.poll()
        if rc is None:
            return True
        self._proc = None
        self._active_job_id = None
        return False

    def launch(self, *, site_url: str, token: str, worker_id: str, job_id: int, job_payload: dict[str, Any]) -> None:
        if not os.path.isfile(self.trainer_script):
            raise FileNotFoundError(f"Distillation trainer script not found: {self.trainer_script}")
        env = dict(os.environ)
        env["AI_WORKER_TOKEN"] = token
        cmd = [
            sys.executable,
            self.trainer_script,
            "--site-url",
            site_url,
            "--worker-id",
            worker_id,
            "--job-id",
            str(job_id),
            "--job-json",
            json.dumps(job_payload or {}, ensure_ascii=False),
            *self.extra_args,
        ]
        self._proc = subprocess.Popen(cmd, env=env)
        self._active_job_id = job_id


def _sync_desired_model(
    base_url: str,
    auth_headers: dict[str, str],
    runner: Any,
    desired: Any,
    failed_versions: set[str] | None = None,
) -> None:
    if not isinstance(desired, dict) or not hasattr(runner, "hot_swap"):
        return
    d_tag = str(desired.get("version_tag") or "").strip()
    d_onnx = str(desired.get("onnx_path") or "").strip()
    if not d_tag or not d_onnx:
        return
    if d_tag == getattr(runner, "active_version_tag", ""):
        return
    if failed_versions is not None and d_tag in failed_versions:
        return

    d_ckpt = str(desired.get("ckpt_path") or "").strip()
    d_sha = str(desired.get("sha256") or "").strip()
    try:
        swap_res = runner.hot_swap(
            version_tag=d_tag,
            ckpt_path=d_ckpt,
            onnx_path=d_onnx,
            expected_sha256=d_sha,
        )
        print(
            f"[laya-worker] Hot-Swap OK -> {d_tag} (warmup={swap_res.get('warmup_ms')} ms)",
            flush=True,
        )
        _http_json(
            f"{base_url}/api/publisher/ai/models/report-health/",
            method="POST",
            headers={**auth_headers, "X-Worker-Model": runner.active_version_tag},
            payload={
                "version_tag": d_tag,
                "ok": True,
                "warmup_ms": swap_res.get("warmup_ms", 0.0),
            },
            timeout=15.0,
        )
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        print(f"[laya-worker] Hot-Swap FAILED for {d_tag} (keeping {runner.active_version_tag}): {err_msg}", flush=True)
        if failed_versions is not None:
            failed_versions.add(d_tag)
        try:
            _http_json(
                f"{base_url}/api/publisher/ai/models/report-health/",
                method="POST",
                headers=auth_headers,
                payload={"version_tag": d_tag, "ok": False, "error": err_msg},
                timeout=15.0,
            )
        except Exception as rep_exc:
            print(f"[laya-worker] report-health warning: {rep_exc}", flush=True)


def run_once(
    site_url: str,
    token: str,
    runner,
    *,
    worker_id: str = "",
    trainer_mgr: DistillationSubprocessManager | None = None,
    failed_versions: set[str] | None = None,
    allow_hot_swap: bool = True,
) -> tuple[bool, int | None]:
    """Synchronize desired active ONNX version and claim/process at most one queued ``AIJob``."""
    base = site_url.rstrip("/")
    eff_worker = worker_id or socket.gethostname()[:64]
    training_busy = trainer_mgr.is_busy() if trainer_mgr is not None else False
    active_model = getattr(runner, "active_version_tag", getattr(runner, "model", "")) or ""

    auth_headers = {
        "Authorization": f"Bearer {token}",
        "X-Worker": eff_worker,
        "X-Worker-Model": str(active_model)[:80],
        "X-Worker-Training": "1" if training_busy else "0",
    }
    polled = _http_json(f"{base}/api/publisher/ai/jobs/next/", headers=auth_headers, timeout=15.0)

    if allow_hot_swap:
        _sync_desired_model(base, auth_headers, runner, polled.get("desired_model"), failed_versions=failed_versions)
        auth_headers["X-Worker-Model"] = str(getattr(runner, "active_version_tag", active_model))[:80]

    job = polled.get("job")
    if not job:
        return False, None

    job_id = int(job["id"])
    job_kind = str(job.get("kind") or "analyze")

    if job_kind == "distill_train":
        if trainer_mgr is None:
            trainer_mgr = DistillationSubprocessManager()
        try:
            trainer_mgr.launch(
                site_url=base,
                token=token,
                worker_id=eff_worker,
                job_id=job_id,
                job_payload=job.get("payload") or {},
            )
            print(
                f"[laya-worker] launched background distillation job #{job_id} "
                f"({(job.get('payload') or {}).get('version_tag', '')})",
                flush=True,
            )
        except Exception as exc:
            _http_json(
                f"{base}/api/publisher/ai/jobs/{job_id}/result/",
                method="POST",
                headers=auth_headers,
                payload={"error": f"{type(exc).__name__}: {exc}"},
                timeout=15.0,
            )
        return True, job_id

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


def parse_site_targets(
    primary_url: str,
    primary_token: str,
    *,
    extra_sites: list[str] | None = None,
    sites_file: str = "",
) -> list[tuple[str, str, bool]]:
    """Build ordered ``[(site_url, token, allow_hot_swap), ...]`` targets for multi-portal sharing.

    Only the primary portal (index 0) is permitted to trigger ONNX model hot-swaps so
    co-hosted secondary tenants safely share inference without mutating worker weights.
    """
    targets: list[tuple[str, str, bool]] = []
    if primary_url and primary_token:
        targets.append((primary_url.rstrip("/"), primary_token.strip(), True))

    for spec in (extra_sites or []):
        raw = (spec or "").strip()
        if not raw:
            continue
        sep = "::" if "::" in raw else ("|" if "|" in raw else "")
        if not sep:
            raise ValueError(f"Invalid --extra-site spec (expected URL::TOKEN): {raw[:32]!r}")
        s_url, s_tok = raw.split(sep, 1)
        if s_url.strip() and s_tok.strip():
            targets.append((s_url.strip().rstrip("/"), s_tok.strip(), False))

    if sites_file:
        entries = json.loads(Path(sites_file).read_text(encoding="utf-8"))
        for idx, item in enumerate(entries):
            s_url = str(item.get("site_url") or "").strip().rstrip("/")
            s_tok = str(item.get("token") or "").strip()
            if not s_tok and item.get("token_file"):
                s_tok = Path(str(item["token_file"])).read_text(encoding="utf-8").strip()
            if s_url and s_tok:
                allow_swap = bool(item.get("allow_hot_swap", len(targets) == 0 and idx == 0))
                targets.append((s_url, s_tok, allow_swap))

    return targets


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="System-One AI pull-worker for edw-publisher (single or multi-site)")
    p.add_argument("--site-url", default=os.environ.get("EDW_PUBLISHER_SITE_URL", "http://127.0.0.1:8010"))
    p.add_argument("--token", default=os.environ.get("AI_WORKER_TOKEN", ""))
    p.add_argument(
        "--extra-site",
        action="append",
        default=[],
        help="Дополнительный портал в формате https://site2.example.org::TOKEN (общий ONNX в ОЗУ без дублирования).",
    )
    p.add_argument(
        "--sites-file",
        default=os.environ.get("EDW_PUBLISHER_SITES_FILE", ""),
        help="JSON-файл со списком [{site_url, token | token_file, allow_hot_swap}] для мультипортального режима.",
    )
    p.add_argument("--laya-url", default=os.environ.get("LAYA_URL", "http://127.0.0.1:8911"))
    p.add_argument("--onnx-ckpt", default="")
    p.add_argument("--onnx-path", default="")
    p.add_argument(
        "--hf-repo",
        default=os.environ.get("LAYA_HF_REPO", ""),
        help=f"Автоматически скачать и проверить по SHA-256 ONNX-чекпоинт с Hugging Face (например {DEFAULT_HF_REPO}).",
    )
    p.add_argument(
        "--hf-onnx-variant",
        choices=("fp32", "int8"),
        default=os.environ.get("LAYA_HF_ONNX_VARIANT", "fp32"),
        help="Вариант ONNX при загрузке из --hf-repo: 'fp32' (точная калибровка ECE, по умолчанию) или 'int8' (~872 МБ).",
    )
    p.add_argument("--hf-revision", default=os.environ.get("LAYA_HF_REVISION", "main"))
    p.add_argument("--hf-cache-dir", default=os.environ.get("LAYA_HF_CACHE_DIR", ""))
    p.add_argument("--model", default="EagerBeager/laya-edw-s1")
    p.add_argument("--trainer-script", default=os.environ.get("S1_DISTILL_TRAINER_SCRIPT", ""))
    p.add_argument("--worker-id", default=os.environ.get("AI_WORKER_ID", f"s1-worker-{socket.gethostname()}"))
    p.add_argument("--poll-seconds", type=float, default=1.5)
    p.add_argument("--once", action="store_true", help="Обработать одну доступную задачу и завершиться.")
    p.add_argument("--max-jobs", type=int, default=0, help="Остановиться после N задач (0 = без лимита).")
    args = p.parse_args(argv)

    env_extras = [s for s in os.environ.get("EDW_PUBLISHER_EXTRA_SITES", "").split(",") if s.strip()]
    targets = parse_site_targets(
        args.site_url,
        args.token,
        extra_sites=[*(args.extra_site or []), *env_extras],
        sites_file=args.sites_file,
    )
    if not targets:
        raise SystemExit("error: --token / AI_WORKER_TOKEN or --sites-file is required")

    if args.onnx_ckpt and args.onnx_path:
        runner = InProcessOnnxRunner(args.onnx_ckpt, args.onnx_path, model=args.model)
    elif args.hf_repo:
        ckpt_dir, onnx_file, ver_tag = resolve_hf_onnx_bundle(
            args.hf_repo,
            variant=args.hf_onnx_variant,
            revision=args.hf_revision,
            cache_dir=args.hf_cache_dir,
        )
        print(f"[laya-worker] Resolved HF ONNX bundle -> {ver_tag}", flush=True)
        runner = InProcessOnnxRunner(ckpt_dir, onnx_file, model=args.model, version_tag=ver_tag)
    else:
        runner = SidecarRunner(args.laya_url, model=args.model)

    trainer_mgr = DistillationSubprocessManager(trainer_script=args.trainer_script)
    failed_versions: set[str] = set()

    processed_total = 0
    while True:
        any_work_in_cycle = False
        for t_url, t_tok, t_allow_swap in targets:
            try:
                did_work, job_id = run_once(
                    t_url,
                    t_tok,
                    runner,
                    worker_id=args.worker_id,
                    trainer_mgr=trainer_mgr if t_allow_swap else None,
                    failed_versions=failed_versions if t_allow_swap else None,
                    allow_hot_swap=t_allow_swap,
                )
                if did_work:
                    any_work_in_cycle = True
                    processed_total += 1
                    print(f"[laya-worker] [{t_url}] job #{job_id} processed (total={processed_total})", flush=True)
                    if args.once or (args.max_jobs and processed_total >= args.max_jobs):
                        return 0
            except urllib.error.URLError as exc:
                if args.once and len(targets) == 1:
                    raise SystemExit(f"[laya-worker] connection error ({t_url}): {exc}") from exc
                print(f"[laya-worker] transient poll error ({t_url}): {exc}", flush=True)
        if any_work_in_cycle:
            continue
        if args.once:
            print("[laya-worker] queue empty", flush=True)
            return 0
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
