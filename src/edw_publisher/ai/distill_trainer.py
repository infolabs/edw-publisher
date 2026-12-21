"""Re-exports GPU Continuous Distillation Trainer from `edw.ai.distill_trainer` (`edw-distill-trainer`)."""
from __future__ import annotations

from edw.ai.distill_trainer import (
    INPUTS,
    benchmark_onnx_cpu,
    build_items,
    evaluate_items_gpu,
    export_and_quantize_onnx,
    load_records,
    main,
    run_distillation,
    sample_experience_replay,
    save_finetuned_checkpoint,
    stratified_split,
)

__all__ = [
    "INPUTS",
    "benchmark_onnx_cpu",
    "build_items",
    "evaluate_items_gpu",
    "export_and_quantize_onnx",
    "load_records",
    "main",
    "run_distillation",
    "sample_experience_replay",
    "save_finetuned_checkpoint",
    "stratified_split",
]

if __name__ == "__main__":
    raise SystemExit(main())
