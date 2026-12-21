"""Re-exports standalone System-One pull-worker from `edw.ai.pull_worker` (`edw-ai-worker`)."""
from __future__ import annotations

import edw.ai.pull_worker as _core_worker
from edw.ai.pull_worker import (
    DEFAULT_HF_REPO,
    DistillationSubprocessManager,
    InProcessOnnxRunner,
    SidecarRunner,
    compute_onnx_sha256,
    main,
    parse_site_targets,
    resolve_ai_api_base,
    resolve_hf_onnx_bundle,
)

_http_json = _core_worker._http_json


def run_once(site_url: str, token: str, runner, **kwargs):
    # Forward `_http_json` monkeypatches in unit tests transparently to `edw.ai.pull_worker`
    orig = _core_worker._http_json
    if _http_json is not orig:
        _core_worker._http_json = _http_json
        try:
            return _core_worker.run_once(site_url, token, runner, **kwargs)
        finally:
            _core_worker._http_json = orig
    return _core_worker.run_once(site_url, token, runner, **kwargs)


__all__ = [
    "DEFAULT_HF_REPO",
    "DistillationSubprocessManager",
    "InProcessOnnxRunner",
    "SidecarRunner",
    "_http_json",
    "compute_onnx_sha256",
    "main",
    "parse_site_targets",
    "resolve_ai_api_base",
    "resolve_hf_onnx_bundle",
    "run_once",
]

if __name__ == "__main__":
    raise SystemExit(main())
