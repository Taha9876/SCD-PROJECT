"""Merge the LoRA adapter into the base model, then export a GGUF for llama.cpp.

    python jobs/finetune/merge_export.py --adapter jobs/finetune/outputs/<run>/adapter --out jobs/finetune/outputs/merged
    # then, with llama.cpp checked out next to the repo:
    python llama.cpp/convert_hf_to_gguf.py jobs/finetune/outputs/merged --outfile scorer-lora.f16.gguf --outtype f16
    ./llama.cpp/build/bin/llama-quantize scorer-lora.f16.gguf models/scorer/scorer-lora.Q4_K_M.gguf Q4_K_M
    gh release create scorer-v1 models/scorer/scorer-lora.Q4_K_M.gguf   # weights live in a release, never in Git
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--adapter", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--config", type=Path, default=Path(__file__).parent / "config.yaml")
    a = p.parse_args()
    base = yaml.safe_load(a.config.read_text(encoding="utf-8"))["base_model"]
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.float16)
    merged = PeftModel.from_pretrained(model, str(a.adapter)).merge_and_unload()
    merged.save_pretrained(a.out, safe_serialization=True)
    AutoTokenizer.from_pretrained(base).save_pretrained(a.out)
    print("merged model written to", a.out)


if __name__ == "__main__":
    main()
