# 0003 One exit to the internet (M5), model calls included

**Status:** Accepted
**Context:** Scouts must reach the internet only through M5. Hosted model APIs are also on the internet, and their keys are the most sensitive secret in the system.
**Options:** (1) each agent calls its model provider directly; (2) model calls also go through M5.
**Decision:** (2). M5 serves `POST /fetch` (allow-list, robots.txt per RFC 9309, per-domain token bucket, 6 h cache, sanitiser) and `POST /llm/chat` (host allow-list, keys from the `ideagate-secrets` Secret, per-run hard spend cap). The NetworkPolicy gives internet egress only to pods labelled `ideagate/egress: internet`, which only M5 carries; the fine-tuned model is served inside the cluster.
**Why:** One place to enforce budgets and to strip injected instructions, one pod that holds keys, and a NetworkPolicy that is simple to test (scripts/netpol_test.sh: a KB pod is blocked, M5 reaches the API).
**Cost:** One more hop per model call (a few ms) and M5 becomes critical: it runs with readiness checks and can be scaled.
**AI use:** Drafted by AI, reviewed against guide 9.3.
