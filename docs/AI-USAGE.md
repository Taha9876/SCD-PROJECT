# AI-usage log

Rules (description 1.3): AI tools are allowed; we are responsible for every
line; this log records what AI wrote, what we changed and why.

> **Members: before submitting, add your own rows** (what you reviewed, rejected,
> rewrote or re-ran yourselves). The rows below are an honest account of how the
> first version was produced; they are not a substitute for your review.

## Tools

| Tool | Used for |
|---|---|
| Claude Code (Anthropic, model Claude Opus 5.5) | First implementation of all modules, tests, Dockerfiles, Kubernetes manifests, CI/CD, scripts, documentation and this report's first draft |

## Log

| Date | Tool | What we asked for | What was changed after running it | Why |
|---|---|---|---|---|
| 2026-12-04 | Claude Code | Read the description and guide; design the module layout, shared schemas (guide Section 2) and the M11 engine | Engine what-if search rewritten so a borderline GO only counts a *stable* GO as a change | The first version proposed changes that left the verdict borderline |
| 2026-12-04 | Claude Code | M5 tool layer, scouts for HN, GitHub and the YC directory | Rate-limiter tests rewritten (no real sleeping); `LOG_LEVEL` parsing hardened | A test asserted a wait that the burst size never produced; CRLF in env broke logging |
| 2026-12-04 | Claude Code | Ingestion: normalise, merge across platforms, chunk, embed | URL canonicalisation keeps identity query strings (HN `item?id=`); aliases skip bare shared hosts | All HN items collapsed into one card through a shared alias |
| 2026-12-05 | Claude Code | Chunk embedding at scale | Chunks committed in batches of 400 cards, resumable | A 30k-chunk build in one transaction was lost when the session ended |
| 2026-12-05 | Claude Code | Niches, trends and gaps (M7) | Problem-post filter made stricter (tool-seeking titles only); trends measured as share over complete months; rising/declining relative | First gaps were "Tell HN" and career posts; 19 of 60 niches showed "declining" from a partial month and star-sorted GitHub data |
| 2026-12-05 | Claude Code | Validators, critic, ideation, orchestrator, gateway | Relevance floors measured on real cross-encoder scores (−6.0); the Evidence gate counts market evidence only | A floor of −1 discarded clearly relevant posts; comparable-build citations wrongly passed the Evidence gate for a beekeeping idea |
| 2026-12-05 | Claude Code | End-to-end tests in one process | Trace flushing and the KB lock no longer cross event loops | The full suite hung after the first test |
| 2026-12-05 | Claude Code | Performance of local runs | One pooled HTTP client per service | Building a TLS context per call cost ~1 s each on Windows (runs 33 s → 15 s) |
| 2026-12-05 | Claude Code | Evaluation harness on the labelled set | M2 commits before responding; harness uses one account and backs off on 429 | Race between registration and the next request; the gateway rate limit correctly refused 32 sign-ups a minute |
| 2026-12-06 | Claude Code | Threshold tuning | T_go 70 → 67.5 applied; engine unit tests pinned to the description's starting values | Agreement 0.516 → 0.548 with no false GO |
| 2026-12-06 | Claude Code | Web UI (React) and component tests | Test setup uses Vitest globals; verdict card full width; mobile nav scrolls | Linked `node_modules` loaded Vitest twice; header wrapped badly on phones |
| 2026-12-06 | Claude Code | Retrieval evaluation (24 queries) | Judgments reviewed card by card (instructor permitted AI review): 6 off-topic cards removed in q06, q08, q13, q21; baseline recomputed | Kubernetes cost query had only general monitoring tools marked relevant |
| 2026-12-06 | Claude Code | Resource measurement | ONNX memory arena off; two concurrent model runs at most; requests/limits from measurements | KB peaked at 3.9 GB under load (now 634 MB) |
| 2026-12-06 | Claude Code | Fine-tuning dataset, scripts, notebook | — | Labels are drafts from the rubric engine; **at least 60 must be checked by hand** (`review.py`) before training results are reported |
| 2026-12-06 | Claude Code | Design decision records, README, report draft | — | Members to review and edit |
| 2026-12-06 | Claude Code | LoRA training on the members' RTX 4060 and the comparison | Batch 1 × 16 accumulation; validator rejects evidence ids invented inside the reason | Batch 2 spilled out of the 8 GB GPU; the Circuit Artist case cited an id not in the evidence |
| 2026-12-06 | Claude Code | Label review (instructor permitted AI labelling) | 32 ideas reviewed (go-03, go-07 GO → PIVOT); 79 fine-tuning test examples reviewed (40 changed) | Drafts said "no risk" for a cancer-drug startup and an app built inside ChatGPT; depth 0 for a Rust browser engine |
| 2026-12-06 | Claude Code | Kubernetes on minikube | Offline image path (local base + host-downloaded wheels); /app emptied in the reused base | Docker's network ran at ~5 KB/s; the reused base carried another project's migrations, so the migrate Job failed and deploy.sh stopped before any rollout |

## What AI did not do

- Labels: with the instructor's permission the labels were reviewed by AI. They are marked `ai-review` everywhere and the report says so; none is presented as a person's judgment.
- It did not change GitHub account settings (billing, visibility, branch protection), and it did not commit under the partner's name: the partner's commits are the partner's own.
- Jenkins runs are still to do (the Jenkins image needs a working network).
