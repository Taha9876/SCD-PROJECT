"""Download the ONNX embedder and reranker used by the knowledge base.

    python scripts/fetch_models.py [target_dir]   (default: ./models)

Both are int8-quantised exports (about 23 MB each). The files are not
committed; Docker builds for kb, ingestion and analyst run this script.
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

FILES = {
    "minilm/model.onnx": "https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/main/onnx/model_quantized.onnx",
    "minilm/tokenizer.json": "https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/main/tokenizer.json",
    "reranker/model.onnx": "https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/onnx/model_quantized.onnx",
    "reranker/tokenizer.json": "https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/tokenizer.json",
}


def main() -> None:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "models")
    for rel, url in FILES.items():
        dest = target / rel
        if dest.exists() and dest.stat().st_size > 0:
            print(f"have {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"get  {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "IdeaGate-model-fetch/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(dest.with_suffix(".part"), "wb") as fh:
            while chunk := resp.read(1 << 16):
                fh.write(chunk)
        dest.with_suffix(".part").replace(dest)
        print(f"     {dest.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
