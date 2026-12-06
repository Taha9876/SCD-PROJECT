"""LoRA fine-tuning of a 1-3B instruct model on the scorer dataset (run on a free GPU).

    pip install -r jobs/finetune/requirements-train.txt
    python jobs/finetune/train_lora.py --config jobs/finetune/config.yaml

Settings (base model, rank, learning rate, epochs, batch size) come from the
config file and are copied into outputs/<run>/run.json together with the
validation loss per epoch, so every reported number has its settings beside it.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--config", type=Path, default=Path(__file__).parent / "config.yaml")
    a = p.parse_args()
    cfg = yaml.safe_load(a.config.read_text(encoding="utf-8"))

    import torch
    from datasets import load_dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import SFTConfig, SFTTrainer

    data_dir = Path(cfg["data_dir"])
    ds = load_dataset("json", data_files={"train": str(data_dir / "train.jsonl"), "test": str(data_dir / "test.jsonl")})
    tok = AutoTokenizer.from_pretrained(cfg["base_model"])
    tok.pad_token = tok.pad_token or tok.eos_token
    quant = None
    if cfg.get("qlora"):
        from transformers import BitsAndBytesConfig

        quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(cfg["base_model"], quantization_config=quant,
                                                 torch_dtype=torch.bfloat16, device_map="auto")
    lora = LoraConfig(r=cfg["lora"]["rank"], lora_alpha=cfg["lora"]["alpha"], lora_dropout=cfg["lora"]["dropout"],
                      target_modules=cfg["lora"]["target_modules"], task_type="CAUSAL_LM")
    run_name = f"{cfg['run_name']}-{time.strftime('%Y%m%d-%H%M')}"
    out = Path(cfg["output_dir"]) / run_name
    args = SFTConfig(
        output_dir=str(out), num_train_epochs=cfg["train"]["epochs"], learning_rate=cfg["train"]["learning_rate"],
        per_device_train_batch_size=cfg["train"]["batch_size"], gradient_accumulation_steps=cfg["train"]["grad_accum"],
        per_device_eval_batch_size=cfg["train"]["batch_size"], eval_strategy="epoch", save_strategy="epoch",
        logging_steps=5, lr_scheduler_type="cosine", warmup_ratio=0.05, bf16=True, max_seq_length=cfg["train"]["max_seq_len"],
        load_best_model_at_end=True, metric_for_best_model="eval_loss", report_to=[], seed=cfg["seed"],
        assistant_only_loss=True,
    )
    trainer = SFTTrainer(model=model, args=args, train_dataset=ds["train"], eval_dataset=ds["test"],
                         processing_class=tok, peft_config=lora)
    trainer.train()
    trainer.save_model(str(out / "adapter"))
    history = [{k: v for k, v in h.items() if k in ("epoch", "loss", "eval_loss")} for h in trainer.state.log_history]
    (out / "run.json").write_text(json.dumps({"config": cfg, "history": history,
                                              "train_examples": len(ds["train"]), "test_examples": len(ds["test"])},
                                             indent=1), encoding="utf-8")
    print("adapter saved to", out / "adapter")


if __name__ == "__main__":
    main()
