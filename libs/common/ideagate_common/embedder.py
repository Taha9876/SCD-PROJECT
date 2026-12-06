"""Sentence embeddings and a cross-encoder reranker on ONNX Runtime.

Primary: all-MiniLM-L6-v2 (384-d) and ms-marco-MiniLM-L-6-v2, both int8
quantised ONNX exports, run with onnxruntime + tokenizers (no PyTorch, so the
images stay small). Fallback: a deterministic feature-hashing embedder, used
by unit tests and whenever the model files are absent. The knowledge base
records which embedder built the index and refuses to mix them.
"""

from __future__ import annotations

import hashlib
import logging
import math
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import numpy as np

from . import settings
from .text import tokenize

log = logging.getLogger("ideagate.embedder")

_HERE = Path(__file__).resolve()


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> np.ndarray: ...


def _l2(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (matrix / norms).astype(np.float32)


class HashingEmbedder:
    """Word uni/bi-grams and character trigrams hashed into a fixed space."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _features(self, text: str) -> list[tuple[str, float]]:
        toks = tokenize(text)
        feats = [(t, 1.0) for t in toks]
        feats += [(f"{a}_{b}", 0.7) for a, b in zip(toks, toks[1:], strict=False)]
        for tok in toks:
            padded = f"#{tok}#"
            feats += [(padded[i : i + 3], 0.25) for i in range(len(padded) - 2)]
        return feats

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for feat, weight in self._features(text):
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                out[row, h % self.dim] += weight * (1.0 if (h >> 63) & 1 else -1.0)
        return _l2(out)


def model_dir() -> Path | None:
    candidates = []
    if explicit := settings.env("EMBEDDER_DIR"):
        candidates.append(Path(explicit))
    candidates += [Path("/models"), _HERE.parents[1] / "models"]
    if len(_HERE.parents) > 3:
        candidates.append(_HERE.parents[3] / "models")
    for base in candidates:
        if (base / "minilm" / "model.onnx").exists():
            return base
    return None


class OnnxEmbedder:
    def __init__(self, folder: Path, max_len: int = 256) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_len)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = settings.env_int("ORT_THREADS", 2)
        # Inputs change shape on every call; the default memory arena keeps every
        # size it ever saw and grew the KB pod to ~3.9 GB under load.
        opts.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(str(folder / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}
        self.dim = 384
        self.name = "minilm-l6-v2-int8"

    def embed(self, texts: list[str], batch_size: int = 64) -> np.ndarray:
        chunks = []
        for start in range(0, len(texts), batch_size):
            enc = self.tokenizer.encode_batch([t or " " for t in texts[start : start + batch_size]])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self.session.run(None, feeds)[0]
            m = mask[..., None].astype(np.float32)
            pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            chunks.append(pooled)
        if not chunks:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _l2(np.vstack(chunks))


class OnnxCrossEncoder:
    """Scores (query, passage) pairs; higher means more relevant."""

    def __init__(self, folder: Path, max_len: int = 256) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_len)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = settings.env_int("ORT_THREADS", 2)
        # Inputs change shape on every call; the default memory arena keeps every
        # size it ever saw and grew the KB pod to ~3.9 GB under load.
        opts.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(str(folder / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}
        self.name = "ms-marco-minilm-l6-int8"

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        enc = self.tokenizer.encode_batch([(query, p or " ") for p in passages])
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.input_names:
            feeds["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
        logits = self.session.run(None, feeds)[0].reshape(-1)
        return [float(x) for x in logits]


class LexicalReranker:
    """Fallback reranker: query-term coverage, exact phrase and name matches."""

    name = "lexical"

    def score(self, query: str, passages: list[str]) -> list[float]:
        q = set(tokenize(query))
        q_text = " ".join(tokenize(query, stem=False))
        scores = []
        for p in passages:
            toks = tokenize(p)
            cover = len(q & set(toks)) / max(len(q), 1)
            phrase = 1.0 if q_text and q_text in " ".join(tokenize(p, stem=False)) else 0.0
            scores.append(cover + 0.5 * phrase - 0.02 * math.log1p(len(toks)))
        return scores


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    if settings.env("EMBEDDER", "auto") != "hashing" and (base := model_dir()) is not None:
        try:
            return OnnxEmbedder(base / "minilm")
        except Exception as exc:  # noqa: BLE001
            log.warning("ONNX embedder failed to load (%s); using hashing embedder", exc)
    return HashingEmbedder()


@lru_cache(maxsize=1)
def get_reranker() -> OnnxCrossEncoder | LexicalReranker:
    if settings.env("RERANKER", "auto") != "lexical" and (base := model_dir()) is not None:
        folder = base / "reranker"
        if (folder / "model.onnx").exists():
            try:
                return OnnxCrossEncoder(folder)
            except Exception as exc:  # noqa: BLE001
                log.warning("cross-encoder failed to load (%s); using lexical reranker", exc)
    return LexicalReranker()
