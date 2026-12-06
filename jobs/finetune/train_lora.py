"""LoRA fine-tuning of a 1-3B instruct model on the scorer dataset (local GPU or Colab).

    pip install -r jobs/finetune/requirements-train.txt
    python jobs/finetune/train_lora.py --config jobs/finetune/config.yaml

Settings (base model, rank, learning rate, epochs, batch size) come from the
config file and are copied into outputs/<run>/run.json together with the loss
history, so every reported number has its settings beside it. The chat
examples are turned into prompt / completion pairs, so the loss is computed on
the scorer's JSON answer only, not on the prompt.
"""

from __future__ import annotations

import argparse
import inspect
import json
import time
from pathlib import Path

import yaml


def to_prompt_completion(example: dict) -> dict:
    msgs = example["messages"]
    return {"prompt": msgs[:-1], "completion": [msgs[-1]]}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--config", type=Path, default=Path(__file__).parent / "config.yaml")
    a = p.parse_args()
    cfg = yaml.safe_load(a.config.read_text(encoding="utf-8"))

    import torch
    from datasets import load_dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer, TrainerCallback
    from trl import SFTConfig, SFTTrainer

    started = time.time()
    data_dir = Path(cfg["data_dir"])
    ds = load_dataset("json", data_files={"train": str(data_dir / "train.jsonl"), "test": str(data_dir / "test.jsonl")})
    ds = ds.map(to_prompt_completion, remove_columns=["messages"])
    tok = AutoTokenizer.from_pretrained(cfg["base_model"])
    tok.pad_token = tok.pad_token or tok.eos_token
    quant = None
    if cfg.get("qlora"):
        from transformers import BitsAndBytesConfig

        quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
    # use_kernels=False: hub kernels (liger) need Triton, which has no Windows build
    model = AutoModelForCausalLM.from_pretrained(cfg["base_model"], quantization_config=quant, dtype=torch.bfloat16,
                                                 device_map={"": 0} if torch.cuda.is_available() else None,
                                                 use_kernels=False)
    lora = LoraConfig(r=cfg["lora"]["rank"], lora_alpha=cfg["lora"]["alpha"], lora_dropout=cfg["lora"]["dropout"],
                      target_modules=cfg["lora"]["target_modules"], task_type="CAUSAL_LM")
    run_name = f"{cfg['run_name']}-{time.strftime('%Y%m%d-%H%M')}"
    out = Path(cfg["output_dir"]) / run_name
    tr = cfg["train"]
    kwargs = {
        "output_dir": str(out), "num_train_epochs": tr["epochs"], "learning_rate": tr["learning_rate"],
        "per_device_train_batch_size": tr["batch_size"], "gradient_accumulation_steps": tr["grad_accum"],
        "per_device_eval_batch_size": tr["batch_size"], "eval_strategy": "epoch", "save_strategy": "epoch",
        "logging_steps": 2, "lr_scheduler_type": "cosine", "warmup_ratio": 0.05, "bf16": True,
        "gradient_checkpointing": bool(tr.get("gradient_checkpointing", True)),
        "load_best_model_at_end": True, "metric_for_best_model": "eval_loss", "save_total_limit": 1,
        "report_to": [], "seed": cfg["seed"],
    }
    # Argument names moved between trl / transformers versions: map the renamed
    # ones and refuse to silently drop anything else.
    params = inspect.signature(SFTConfig.__init__).parameters
    kwargs["max_length" if "max_length" in params else "max_seq_length"] = tr["max_seq_len"]
    if "completion_only_loss" in params:
        kwargs["completion_only_loss"] = True
    if "warmup_ratio" not in params:  # transformers 5: warmup_steps takes a ratio when below 1
        kwargs["warmup_steps"] = kwargs.pop("warmup_ratio")
    unknown = [k for k in kwargs if k not in params]
    if unknown:
        raise SystemExit(f"SFTConfig in this trl version does not accept {unknown}")
    args = SFTConfig(**kwargs)

    class Progress(TrainerCallback):
        def on_log(self, a, state, control, logs=None, **kw):  # noqa: ANN001
            if not logs or not state.max_steps:
                return
            done = state.global_step / state.max_steps
            elapsed = time.time() - started
            eta = elapsed / done - elapsed if done else 0
            print(json.dumps({"step": state.global_step, "of": state.max_steps, "epoch": round(state.epoch or 0, 2),
                              **{k: round(v, 4) for k, v in logs.items() if isinstance(v, float)},
                              "elapsed_min": round(elapsed / 60, 1), "eta_min": round(eta / 60, 1)}), flush=True)

    trainer = SFTTrainer(model=model, args=args, train_dataset=ds["train"], eval_dataset=ds["test"],
                         processing_class=tok, peft_config=lora, callbacks=[Progress()])
    trainer.train()
    trainer.save_model(str(out / "adapter"))
    history = [{k: v for k, v in h.items() if k in ("epoch", "step", "loss", "eval_loss")} for h in trainer.state.log_history]
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
    (out / "run.json").write_text(json.dumps({
        "config": cfg, "history": history, "train_examples": len(ds["train"]), "test_examples": len(ds["test"]),
        "minutes": round((time.time() - started) / 60, 1), "gpu": gpu,
        "peak_gpu_memory_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2) if torch.cuda.is_available() else None,
    }, indent=1), encoding="utf-8")
    print("adapter saved to", out / "adapter", flush=True)


if __name__ == "__main__":
    main()
