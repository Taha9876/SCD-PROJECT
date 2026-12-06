# 0004 Every agent has a deterministic fallback; the system runs with no model key

**Status:** Accepted
**Context:** We have no paid model budget, the fine-tuned scorer is trained offline, and behaviour tests must run fast, free and without a model.
**Options:** (1) require a hosted model; (2) give each agent a deterministic version built on the knowledge base and use the model when one is configured.
**Decision:** (2). `LLM_PROVIDER=offline` by default. Ideator: ideas from the strongest gaps; Gap Analyst: complaint search; Skeptic: clone and crowded-space objections from `/similar`; scorer: the rubric engine (rules inside each versioned rubric file). With a provider set, the same agents call the model and validate its JSON; recorded replies (cassettes) replay in tests.
**Why:** The whole system, including CI and the evaluation harness, runs end to end with no key (84 Python tests, 6 end-to-end workflows). Fallbacks are traced and counted on the dashboard.
**Cost:** Template ideas read less naturally than model-written ones, and offline scores only follow the rubric rules; this is why the fine-tuned model and a hosted fallback exist.
**AI use:** Drafted by AI.
