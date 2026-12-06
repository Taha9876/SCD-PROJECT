# 0002 Hybrid search with reranking over an exact in-memory vector index

**Status:** Accepted
**Context:** Scorers need evidence that matches both exact product names ("Notion", "SQLite") and paraphrased problems ("chasing unpaid invoices"). The KB holds 13,528 cards and 31,243 chunks.
**Options:** (1) vector only; (2) keyword (BM25) only; (3) hybrid with reciprocal rank fusion; (4) hybrid plus a cross-encoder reranker. For storage: an ANN service (Qdrant, pgvector HNSW) or exact cosine over a NumPy matrix.
**Decision:** (4), with exact search: chunk embeddings (MiniLM-L6, int8 ONNX, 384-d) are stored next to each chunk in the `kb` database and loaded into one 48 MB matrix; the top 20 fused candidates are reranked by ms-marco MiniLM.
**Why:** On our 24 hand-written queries (eval/results/retrieval_latest.json): Recall@5 0.508 keyword, 0.531 vector, 0.577 hybrid, **0.608 hybrid + rerank**; MRR 0.812 / 0.788 / 0.799 / **0.889**. Exact search over 31k vectors takes about 5 ms, so an ANN service would add a container and approximation for no gain at this size.
**Cost:** Reranking costs about 0.9 s per query on 2 CPU threads and is the largest share of a Validate run's time; under load it also needed a cap of two concurrent model runs (KB peak memory 3.9 GB → 634 MB). Relevance judgments were pooled from these four systems, which favours them over systems not in the pool.
**AI use:** Drafted by AI; the queries and relevance judgments must be re-checked by both members.
