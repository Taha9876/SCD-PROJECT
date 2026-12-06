"""Compare scorers on the hand-checked test examples (guide 6.3).

    python jobs/finetune/evaluate.py \
        --backend engine \
        --backend base=http://127.0.0.1:8081/v1 \
        --backend finetuned=http://127.0.0.1:8082/v1 \
        --backend hosted            # uses LLM_PROVIDER / LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
        --backend hf-base --backend hf-ft=jobs/finetune/outputs/<run>/adapter   # transformers on a local GPU
        --labels human|draft        # draft = agreement with the teacher's labels (before people check them)

For each backend: mean absolute error against the human score, share within
1 point, valid-JSON rate, share of cited ids that are real (present in the
example's evidence), mean latency and cost per score. Only examples marked
checked by a person are used; the table goes to eval/results/finetune_comparison.json.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent / "data"
PRICES = {"engine": (0.0, 0.0), "base": (0.0, 0.0), "finetuned": (0.0, 0.0)}


def ids_in(prompt: str) -> set[str]:
    return set(re.findall(r"\[(card_[0-9a-f]+#c\d+)\]", prompt))


def parse(text: str) -> dict[str, Any] | None:
    text = re.sub(r"^```[a-z]*\n?|```$", "", text.strip())
    try:
        data = json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return None
    return data if isinstance(data, dict) and "score" in data else None


def call_openai(url: str, model: str, messages: list[dict[str, str]], key: str = "") -> tuple[str, int, int]:
    import httpx  # only needed for served models; the training environment may not have it

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    r = httpx.post(f"{url.rstrip('/')}/chat/completions", headers=headers, timeout=120,
                   json={"model": model, "messages": messages, "temperature": 0, "max_tokens": 220})
    r.raise_for_status()
    body = r.json()
    usage = body.get("usage", {})
    return body["choices"][0]["message"]["content"] or "", usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)


class HFModel:
    """Base model (and optional LoRA adapter) generating locally with transformers."""

    def __init__(self, base: str, adapter: str | None) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(base)
        model = AutoModelForCausalLM.from_pretrained(base, dtype=torch.bfloat16, device_map={"": 0}, use_kernels=False)
        if adapter:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, adapter)
        self.model = model.eval()

    def __call__(self, messages: list[dict[str, str]]) -> tuple[str, int, int]:
        enc = self.tok.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt",
                                           return_dict=True).to(self.model.device)
        prompt_len = enc["input_ids"].shape[1]
        with self.torch.no_grad():
            out = self.model.generate(**enc, max_new_tokens=200, do_sample=False, pad_token_id=self.tok.eos_token_id)
        new = out[0][prompt_len:]
        return self.tok.decode(new, skip_special_tokens=True), int(prompt_len), int(new.shape[0])


def engine_score(example: dict[str, Any]) -> str:
    # The rubric engine's draft is stored as the assistant turn before any human edit.
    return example["draft"]


def run_backend(name: str, target: str | None, examples: list[dict[str, Any]], label_key: str = "human_score",
                base: str = "Qwen/Qwen2.5-1.5B-Instruct") -> dict[str, Any]:
    errs, within, valid, real_ids, total_ids, lat, cost = [], 0, 0, 0, 0, [], 0.0
    details: list[dict[str, Any]] = []
    local = HFModel(base, target if name == "hf-ft" else None) if name.startswith("hf") else None
    for k, ex in enumerate(examples):
        prompt_msgs = ex["messages"][:-1]
        started = time.perf_counter()
        if name == "engine":
            text, tin, tout = engine_score(ex), 0, 0
        elif local is not None:
            text, tin, tout = local(prompt_msgs)
        elif name == "hosted":
            text, tin, tout = call_openai(os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
                                          os.environ.get("LLM_MODEL", "gpt-4o-mini"), prompt_msgs,
                                          os.environ.get("LLM_API_KEY", ""))
            cost += (tin * 0.15 + tout * 0.6) / 1e6
        else:
            text, tin, tout = call_openai(target or "", "scorer", prompt_msgs)
        lat.append((time.perf_counter() - started) * 1000)
        out = parse(text)
        row = {"example_id": ex["example_id"], "dimension": ex["dimension"], "label": ex[label_key],
               "raw": text[:400]}
        details.append(row)
        if out is None or not isinstance(out.get("score"), int | float):
            row["valid"] = False
            continue
        valid += 1
        row.update(valid=True, score=float(out["score"]), evidence_ids=out.get("evidence_ids", []))
        allowed = ids_in(prompt_msgs[-1]["content"])
        cited = [i for i in out.get("evidence_ids", []) if isinstance(i, str)]
        total_ids += len(cited)
        real_ids += sum(1 for i in cited if i in allowed)
        err = abs(float(out["score"]) - float(ex[label_key]))
        errs.append(err)
        within += err <= 1.0
        row["error"] = err
        if (k + 1) % 20 == 0:
            print(f"  {name}: {k + 1}/{len(examples)}", file=sys.stderr, flush=True)
    n = len(examples)
    return {"backend": name, "examples": n, "mae": round(sum(errs) / len(errs), 3) if errs else None,
            "within_1": round(within / n, 3) if n else None, "valid_json": round(valid / n, 3) if n else None,
            "real_evidence_ids": round(real_ids / total_ids, 3) if total_ids else None,
            "latency_ms": round(sum(lat) / len(lat), 1) if lat else None,
            "cost_per_score_usd": round(cost / n, 6) if n else 0.0, "details": details}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--backend", action="append", required=True, help="engine | hosted | name=openai_compatible_url")
    p.add_argument("--out", type=Path, default=Path("eval/results/finetune_comparison.json"))
    p.add_argument("--labels", choices=["human", "draft"], default="human")
    p.add_argument("--base", default="Qwen/Qwen2.5-1.5B-Instruct")
    a = p.parse_args()
    rows = [json.loads(line) for line in (DATA / "examples.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    for r in rows:
        r["draft"] = r.get("draft") or r["messages"][-1]["content"]
        r["draft_score"] = json.loads(r["draft"])["score"]
    if a.labels == "human":
        examples = [r for r in rows if r["split"] == "test" and r.get("checked_by") and r.get("human_score") is not None]
        label_key = "human_score"
    else:
        examples = [r for r in rows if r["split"] == "test"]
        label_key = "draft_score"
    if not examples:
        print("no hand-checked test examples yet: run review.py first (or use --labels draft)", file=sys.stderr)
        return 1
    table = []
    for spec in a.backend:
        name, _, target = spec.partition("=")
        table.append(run_backend(name, target or None, examples, label_key, a.base))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"examples": len(examples), "labels": a.labels, "table": table}, indent=1),
                     encoding="utf-8")
    print(f"{'backend':10s} {'MAE':>6s} {'<=1':>6s} {'JSON':>6s} {'ids':>6s} {'ms':>8s} {'$/score':>9s}")
    for t in table:
        t = {k: v for k, v in t.items() if k != "details"}
        print(f"{t['backend']:10s} {t['mae']!s:>6s} {t['within_1']!s:>6s} {t['valid_json']!s:>6s} "
              f"{t['real_evidence_ids']!s:>6s} {t['latency_ms']!s:>8s} {t['cost_per_score_usd']:>9.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
