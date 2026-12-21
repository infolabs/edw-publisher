"""Pluggable embedding backends for edw_publisher.knowledge (BSD-3-Clause).

Supports:
- ``HttpEmbedder``: lightweight loopback/remote HTTP client talking to ``edw_publisher.knowledge.serve``
  (keeps heavy ONNX weights in a single daemon process instead of duplicating across Gunicorn workers).
- ``OnnxEmbedder``: direct ``onnxruntime`` + ``tokenizers`` runner supporting both:
    * ``pro`` preset — causal decoder embedders such as ``Qwen3-Embedding-0.6B-ONNX`` (INT8 quantized,
      left-padding, dynamic empty ``past_key_values``, last-token EOS pooling, ``1024`` dims);
    * ``light`` preset — bidirectional encoder embedders such as ``multilingual-e5-small`` (INT8,
      right-padding, masked mean pooling, ``384`` dims).
- ``NoopEmbedder``: zero-RAM fallback for pure ``lexical`` mode.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import struct
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from django.core.cache import cache

from . import get_portal_knowledge_settings

logger = logging.getLogger(__name__)

try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover
    np = None  # type: ignore


QWEN3_QUERY_INSTRUCT = (
    "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"
)


def l2_normalize_list(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 1e-12:
        return [0.0 for _ in vec]
    inv = 1.0 / norm
    return [x * inv for x in vec]


def pack_vector_f16(vec: Any) -> bytes:
    """Pack an L2-normalized float vector into compact IEEE-754 float16 bytes."""
    if np is not None:
        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(arr))
        if norm > 1e-12:
            arr = arr / norm
        return arr.astype(np.float16).tobytes()
    vals = l2_normalize_list([float(x) for x in vec])
    return struct.pack(f"<{len(vals)}e", *vals)


def unpack_vector_f32(raw: bytes | memoryview) -> Any:
    """Unpack IEEE-754 float16 bytes into a 1D float32 array (NumPy if available, else list)."""
    buf = bytes(raw)
    if np is not None:
        return np.frombuffer(buf, dtype=np.float16).astype(np.float32)
    dim = len(buf) // 2
    return list(struct.unpack(f"<{dim}e", buf))


def batch_cosine_scores(query_f16: bytes, matrix_f16_rows: list[bytes], dim: int) -> list[float]:
    """Compute cosine similarities between one L2-normalized query and N float16 vectors."""
    if not matrix_f16_rows or not query_f16 or dim <= 0:
        return []
    expected_bytes = dim * 2
    if len(query_f16) != expected_bytes:
        return [0.0] * len(matrix_f16_rows)

    if np is not None:
        q = np.frombuffer(query_f16, dtype=np.float16).astype(np.float32)
        valid_idx: list[int] = []
        valid_bufs: list[bytes] = []
        for idx, b in enumerate(matrix_f16_rows):
            raw = bytes(b)
            if len(raw) == expected_bytes:
                valid_idx.append(idx)
                valid_bufs.append(raw)
        out = [0.0] * len(matrix_f16_rows)
        if not valid_bufs:
            return out
        joined = b"".join(valid_bufs)
        mat = np.frombuffer(joined, dtype=np.float16).reshape(len(valid_bufs), dim).astype(np.float32)
        sims = (mat @ q).tolist()
        for pos, score in zip(valid_idx, sims):
            out[pos] = float(score)
        return out

    q_list = unpack_vector_f32(query_f16)
    scores: list[float] = []
    for b in matrix_f16_rows:
        raw = bytes(b)
        if len(raw) != expected_bytes:
            scores.append(0.0)
            continue
        row = unpack_vector_f32(raw)
        scores.append(float(sum(a * c for a, c in zip(q_list, row))))
    return scores


class BaseEmbedder:
    model_name: str = "none"
    dim: int = 0

    def is_available(self) -> bool:
        return False

    def embed_f16(self, texts: list[str], *, is_query: bool = False) -> list[bytes] | None:
        return None


class NoopEmbedder(BaseEmbedder):
    pass


class OnnxEmbedder(BaseEmbedder):
    """Local CPU ONNX embedder supporting Qwen3-Embedding (`pro`) and E5/BERT (`light`)."""

    _CANDIDATE_ONNX_FILES = (
        "onnx/model_quantized.onnx",
        "onnx/model_int8.onnx",
        "onnx/model_q4.onnx",
        "onnx/model.onnx",
        "model_quantized.onnx",
        "model_int8.onnx",
        "model.onnx",
    )

    def __init__(
        self,
        model_dir: str | Path,
        *,
        preset: str = "pro",
        model_name: str = "",
        dim: int = 0,
        max_length: int = 384,
        threads: int = 6,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.preset = (preset or "pro").strip().lower()
        self.max_length = max(64, int(max_length))
        self.threads = max(1, int(threads))
        self._session = None
        self._tokenizer = None
        self._lock = threading.Lock()
        self._init_error: str = ""

        cfg_path = self.model_dir / "config.json"
        cfg: dict[str, Any] = {}
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                cfg = {}

        model_type = str(cfg.get("model_type") or "").lower()
        hidden_size = int(cfg.get("hidden_size") or (1024 if self.preset == "pro" else 384))
        self.dim = int(dim) if int(dim or 0) > 0 else hidden_size
        self.dim = min(self.dim, hidden_size)
        self.model_name = (
            model_name
            or ("qwen3-embedding-0.6b-int8" if ("qwen" in model_type or self.preset == "pro") else "multilingual-e5-small-int8")
        )
        self._is_qwen_causal = "qwen" in model_type or self.preset == "pro"
        self._pad_token_id = int(cfg.get("eos_token_id") or cfg.get("pad_token_id") or 151643)
        self._out_name = ""
        self._input_names: set[str] = set()
        self._kv_inputs: list[tuple[str, int, int]] = []

    def _resolve_onnx_path(self) -> Path | None:
        if not self.model_dir.exists():
            return None
        if self.model_dir.is_file() and self.model_dir.suffix == ".onnx":
            return self.model_dir
        for rel in self._CANDIDATE_ONNX_FILES:
            cand = self.model_dir / rel
            if cand.is_file():
                return cand
        found = sorted(self.model_dir.rglob("*.onnx"))
        return found[0] if found else None

    def _ensure_loaded(self) -> bool:
        if self._session is not None and self._tokenizer is not None:
            return True
        if self._init_error:
            return False
        with self._lock:
            if self._session is not None and self._tokenizer is not None:
                return True
            if self._init_error:
                return False
            try:
                import onnxruntime as ort  # type: ignore
                from tokenizers import Tokenizer  # type: ignore
            except Exception as exc:
                self._init_error = f"onnxruntime/tokenizers unavailable: {exc}"
                logger.warning("Knowledge OnnxEmbedder disabled: %s", self._init_error)
                return False

            onnx_path = self._resolve_onnx_path()
            if onnx_path is None:
                self._init_error = f"No .onnx file found in {self.model_dir}"
                logger.warning("Knowledge OnnxEmbedder: %s", self._init_error)
                return False

            tok_root = onnx_path.parent if (onnx_path.parent / "tokenizer.json").is_file() else self.model_dir
            tok_path = tok_root / "tokenizer.json"
            if not tok_path.is_file():
                self._init_error = f"No tokenizer.json found in {tok_root}"
                logger.warning("Knowledge OnnxEmbedder: %s", self._init_error)
                return False

            try:
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.threads
                opts.inter_op_num_threads = 1
                opts.enable_cpu_mem_arena = True
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                sess = ort.InferenceSession(str(onnx_path), sess_options=opts, providers=["CPUExecutionProvider"])
                raw_tok = Tokenizer.from_file(str(tok_path))
                if hasattr(raw_tok, "no_padding"):
                    raw_tok.no_padding()
                elif hasattr(raw_tok, "padding"):
                    raw_tok.padding = None
                if hasattr(raw_tok, "no_truncation"):
                    raw_tok.no_truncation()
                elif hasattr(raw_tok, "truncation"):
                    raw_tok.truncation = None
                tok = (
                    raw_tok.compile()
                    if hasattr(raw_tok, "compile") and not hasattr(raw_tok, "encode")
                    else raw_tok
                )

                self._input_names = {i.name for i in sess.get_inputs()}
                self._out_name = sess.get_outputs()[0].name
                kv_specs: list[tuple[str, int, int]] = []
                for inp in sess.get_inputs():
                    if inp.name.startswith("past_key_values."):
                        shp = inp.shape
                        n_heads = int(shp[1]) if len(shp) > 1 and isinstance(shp[1], int) else 8
                        h_dim = int(shp[3]) if len(shp) > 3 and isinstance(shp[3], int) else 128
                        kv_specs.append((inp.name, n_heads, h_dim))
                self._kv_inputs = kv_specs
                if kv_specs:
                    self._is_qwen_causal = True
                self._session = sess
                self._tokenizer = tok
                logger.info(
                    "Loaded Knowledge OnnxEmbedder model=%s path=%s dim=%d causal=%s kv=%d",
                    self.model_name,
                    onnx_path,
                    self.dim,
                    self._is_qwen_causal,
                    len(kv_specs),
                )
                return True
            except Exception as exc:
                self._init_error = f"Failed loading ONNX model: {exc}"
                logger.exception("Knowledge OnnxEmbedder failed to initialize")
                return False

    def is_available(self) -> bool:
        return self._ensure_loaded()

    def embed_f16(self, texts: list[str], *, is_query: bool = False) -> list[bytes] | None:
        if not texts:
            return []
        if np is None or not self._ensure_loaded():
            return None
        # Sub-batch at <= 2 sequences so ONNX Runtime's fast CPU memory arena stays bounded (~800 MiB)
        if len(texts) > 2:
            out_all: list[bytes] = []
            for start in range(0, len(texts), 2):
                sub = self._embed_subbatch_f16(texts[start : start + 2], is_query=is_query)
                if sub is None:
                    return None
                out_all.extend(sub)
            return out_all
        return self._embed_subbatch_f16(texts, is_query=is_query)

    def _embed_subbatch_f16(self, texts: list[str], *, is_query: bool = False) -> list[bytes] | None:
        assert self._session is not None and self._tokenizer is not None

        prepared: list[str] = []
        for t in texts:
            clean = (t or "").strip()[:8000] or " "
            if self._is_qwen_causal:
                prepared.append(f"{QWEN3_QUERY_INSTRUCT}{clean}" if is_query else clean)
            elif "e5" in self.model_name.lower():
                prefix = "query: " if is_query else "passage: "
                prepared.append(f"{prefix}{clean}")
            else:
                prepared.append(clean)

        encs = [self._tokenizer.encode(s) for s in prepared]
        bsz = len(encs)

        if self._is_qwen_causal:
            seqs: list[list[int]] = []
            for e in encs:
                ids = list(e.ids[: self.max_length])
                if not ids:
                    ids = [self._pad_token_id]
                elif ids[-1] != self._pad_token_id:
                    ids = ids[: self.max_length - 1] + [self._pad_token_id]
                seqs.append(ids)
            max_len = max(len(s) for s in seqs)
            input_ids = np.full((bsz, max_len), self._pad_token_id, dtype=np.int64)
            attn_mask = np.zeros((bsz, max_len), dtype=np.int64)
            pos_ids = np.zeros((bsz, max_len), dtype=np.int64)
            for b, s in enumerate(seqs):
                L = len(s)
                off = max_len - L
                input_ids[b, off:] = s
                attn_mask[b, off:] = 1
                pos_ids[b, off:] = np.arange(L, dtype=np.int64)

            feed: dict[str, Any] = {"input_ids": input_ids}
            if "attention_mask" in self._input_names:
                feed["attention_mask"] = attn_mask
            if "position_ids" in self._input_names:
                feed["position_ids"] = pos_ids
            kv_cache_tensors: dict[tuple[int, int], Any] = {}
            for kv_name, n_heads, h_dim in self._kv_inputs:
                key = (n_heads, h_dim)
                if key not in kv_cache_tensors:
                    kv_cache_tensors[key] = np.zeros((bsz, n_heads, 0, h_dim), dtype=np.float32)
                feed[kv_name] = kv_cache_tensors[key]

            hidden = self._session.run([self._out_name], feed)[0]
            vecs = hidden[:, -1, : self.dim] if hidden.ndim == 3 else hidden[:, : self.dim]
        else:
            seqs = [list(e.ids[: self.max_length]) or [0] for e in encs]
            max_len = max(len(s) for s in seqs)
            input_ids = np.zeros((bsz, max_len), dtype=np.int64)
            attn_mask = np.zeros((bsz, max_len), dtype=np.int64)
            for b, s in enumerate(seqs):
                L = len(s)
                input_ids[b, :L] = s
                attn_mask[b, :L] = 1
            feed = {"input_ids": input_ids}
            if "attention_mask" in self._input_names:
                feed["attention_mask"] = attn_mask
            if "token_type_ids" in self._input_names:
                feed["token_type_ids"] = np.zeros((bsz, max_len), dtype=np.int64)
            if "position_ids" in self._input_names:
                feed["position_ids"] = np.broadcast_to(
                    np.arange(max_len, dtype=np.int64)[None, :], (bsz, max_len)
                ).copy()
            hidden = self._session.run([self._out_name], feed)[0]
            if hidden.ndim == 3:
                mask_f = attn_mask[:, :, None].astype(np.float32)
                summed = (hidden * mask_f).sum(axis=1)
                counts = np.clip(mask_f.sum(axis=1), 1e-9, None)
                vecs = (summed / counts)[:, : self.dim]
            else:
                vecs = hidden[:, : self.dim]

        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        vecs = vecs / np.clip(norms, 1e-12, None)
        f16 = vecs.astype(np.float16)
        return [f16[i].tobytes() for i in range(bsz)]


class HttpEmbedder(BaseEmbedder):
    """Client for ``edw_publisher.knowledge.serve`` loopback/remote embedding daemon."""

    _circuit_down_until: float = 0.0

    def __init__(
        self,
        base_url: str,
        *,
        model_name: str = "qwen3-embedding-0.6b-int8",
        dim: int = 1024,
        timeout: float = 1.8,
        cache_seconds: int = 300,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:8915").rstrip("/")
        self.model_name = model_name or "qwen3-embedding-0.6b-int8"
        self.dim = int(dim or 1024)
        self.timeout = float(timeout or 1.8)
        self.cache_seconds = int(cache_seconds or 300)

    def health(self) -> dict[str, Any] | None:
        if time.monotonic() < HttpEmbedder._circuit_down_until:
            return None
        req = urllib.request.Request(f"{self.base_url}/health", headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=max(self.timeout, 2.5)) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok"):
                    if data.get("model"):
                        self.model_name = str(data["model"])
                    if data.get("dim"):
                        self.dim = int(data["dim"])
                    return data
        except ConnectionRefusedError:
            HttpEmbedder._circuit_down_until = time.monotonic() + 3.0
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), ConnectionRefusedError):
                HttpEmbedder._circuit_down_until = time.monotonic() + 3.0
        except Exception:
            pass
        return None

    def is_available(self) -> bool:
        return self.health() is not None

    def embed_f16(self, texts: list[str], *, is_query: bool = False) -> list[bytes] | None:
        if not texts:
            return []
        if time.monotonic() < HttpEmbedder._circuit_down_until:
            return None

        # Fast Redis cache hit for single-query searches
        cache_key = ""
        if is_query and len(texts) == 1 and self.cache_seconds > 0:
            norm_q = " ".join((texts[0] or "").strip().lower().split())
            digest = hashlib.sha1(f"{self.model_name}:{self.dim}:{norm_q}".encode("utf-8")).hexdigest()
            cache_key = f"edwpub:kb:qvec:{digest}"
            cached = cache.get(cache_key)
            if isinstance(cached, bytes) and len(cached) == self.dim * 2:
                return [cached]

        payload = json.dumps(
            {"texts": texts, "is_query": bool(is_query), "dim": self.dim},
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/embed",
            data=payload,
            headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
            method="POST",
        )
        # Allow longer timeout for document chunk indexing (`not is_query`) than interactive single-query searches
        eff_timeout = max(self.timeout, 25.0) if (not is_query or len(texts) > 1) else self.timeout
        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), ConnectionRefusedError):
                HttpEmbedder._circuit_down_until = time.monotonic() + 3.0
            return None
        except (TimeoutError, OSError, ValueError):
            return None

        if not body.get("ok"):
            return None
        if body.get("model"):
            self.model_name = str(body["model"])
        if body.get("dim"):
            self.dim = int(body["dim"])

        b64_list = body.get("vectors_b64_f16")
        if isinstance(b64_list, list) and len(b64_list) == len(texts):
            out = [base64.b64decode(item) for item in b64_list]
        elif isinstance(body.get("vectors"), list) and len(body["vectors"]) == len(texts):
            out = [pack_vector_f16(v) for v in body["vectors"]]
        else:
            return None

        if cache_key and len(out) == 1:
            try:
                cache.set(cache_key, out[0], self.cache_seconds)
            except Exception:
                pass
        return out


_SINGLETON_ONNX: dict[str, OnnxEmbedder] = {}
_SINGLETON_LOCK = threading.Lock()


def get_embedder(cfg: dict[str, Any] | None = None) -> BaseEmbedder:
    """Resolve the active embedding backend from knowledge settings."""
    cfg = cfg or get_portal_knowledge_settings()
    mode = str(cfg.get("mode") or "auto").lower()
    if not cfg.get("enabled") or mode in ("off", "lexical"):
        return NoopEmbedder()

    backend = str(cfg.get("embedding_backend") or "http").strip().lower()
    model_name = str(cfg.get("embedding_model_name") or "qwen3-embedding-0.6b-int8")
    dim = int(cfg.get("embedding_dim") or 1024)

    if backend == "http":
        return HttpEmbedder(
            str(cfg.get("embedding_url") or os.environ.get("KNOWLEDGE_EMBED_URL") or "http://127.0.0.1:8915"),
            model_name=model_name,
            dim=dim,
            timeout=float(cfg.get("embedding_timeout") or 1.8),
            cache_seconds=int(cfg.get("query_cache_seconds") or 300),
        )

    if backend == "local_onnx":
        model_dir = str(cfg.get("embedding_model_dir") or os.environ.get("KNOWLEDGE_MODEL_DIR") or "").strip()
        if not model_dir:
            return NoopEmbedder()
        preset = str(cfg.get("embedding_preset") or "pro")
        key = f"{model_dir}:{preset}:{dim}"
        with _SINGLETON_LOCK:
            inst = _SINGLETON_ONNX.get(key)
            if inst is None:
                inst = OnnxEmbedder(model_dir, preset=preset, model_name=model_name, dim=dim)
                _SINGLETON_ONNX[key] = inst
            return inst

    return NoopEmbedder()
