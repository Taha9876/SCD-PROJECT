# IdeaGate: Idea Generator with Go / No-Go

CS4032 Software Construction and Development, semester project.

IdeaGate helps a student choose a project. It reads startup launches, open-source
repositories and problem posts from public sources, maps them into niches and
gaps, and works two ways:

- **Discover**: from your skills, hours, team, compute and goal it proposes ideas
  built from real gaps, lets a Skeptic argue against them, and validates the survivors.
- **Validate**: you bring an idea; it returns **GO, PIVOT, NO-GO or INSUFFICIENT
  EVIDENCE** with the evidence behind every score, how stable the verdict is, and the
  smallest change that would make it GO.

The verdict never comes from a language model. Models (or, without a key, the rubric
engine) produce six evidence-backed scores; a deterministic, unit-tested engine (M11)
applies the gates, weights and thresholds.

| | |
|---|---|
| Knowledge base | 13,528 cards from Hacker News, GitHub and the YC directory; 31,243 embedded chunks; 58 niches; 98 gaps |
| Retrieval (24 hand-written queries) | hybrid + rerank: Recall@5 0.616, MRR 0.835, nDCG@10 0.637 |
| Verdict on the labelled set (32 ideas, reviewed labels) | agreement 0.613, kappa 0.47, false GO 0 (T_go tuned 70 → 67.5) |
| Fine-tuned scorer (Qwen2.5-1.5B LoRA, 79 reviewed test examples) | MAE 1.08, within 1 point 67 %, valid JSON 100 % (base model: 3.45, 20 %, 68 %) |
| Tests | 84 Python tests (incl. 39 for the Verdict Engine, 6 end-to-end workflows, 7 behaviour tests), retrieval gate, 12 UI component tests |
| Deployment | 13 modules + UI, one container each, on Kubernetes with Postgres, Redis, CronJobs, HPA, NetworkPolicy |

## Architecture

```mermaid
flowchart TB
  U([Student, browser]) --> UI[M1 Web UI - nginx] --> GW[M1 API gateway]
  GW --> M3[M3 Orchestrator<br/>Discover and Validate state machines]
  GW --> M2[(M2 Profile, session, cache<br/>Postgres app + Redis)]
  M3 --> M7[M7 Niche and trend analyst]
  M3 --> M8[M8 Ideator, Gap Analyst, Skeptic]
  M3 --> M9[M9 Four scorers in parallel]
  M9 --> M10[M10 Scoring model<br/>fine-tuned, hosted, rubric engine]
  M3 --> M11[M11 Verdict engine - no LLM]
  M3 --> M12[M12 Critic and guardrails]
  M8 & M9 & M12 --> M6[(M6 Knowledge base<br/>hybrid search + rerank)]
  M4[M4 Scouts] --> M5[M5 Tool layer<br/>the only exit] --> NET((Internet: HN, GitHub, YC))
  M4 --> M6
  M6i[M6i Ingestion job] --> M6
  M8 & M10 -.model calls.-> M5
  M3 & M9 & M10 & M12 -.traces.-> M13[M13 AgenticOps]
```

Every module is its own image and Deployment. Only M5 has a route to the internet
(NetworkPolicy); model calls go through M5 too, so the provider key lives in one pod.

## Quick start (no Docker needed)

```bash
pip install -r requirements-dev.txt
python scripts/fetch_models.py models
python scripts/dev_up.py --exec ingestion -m ingestion snapshot-import data/snapshot/raw_items.jsonl.gz
python scripts/dev_up.py --exec ingestion -m ingestion run      # builds the knowledge base (a few minutes)
python scripts/dev_up.py                                        # starts all 13 modules
curl -X POST http://127.0.0.1:8007/recompute                    # niches, trends and gaps
cd services/ui && npm ci && npm run dev                         # open http://localhost:5173
```

Docker Compose, Kubernetes (minikube + Calico), Jenkins and every other command:
[docs/RUNBOOK.md](docs/RUNBOOK.md).

A hosted model is optional: set `LLM_PROVIDER=openai` (any OpenAI-compatible API) or
`anthropic`, plus `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`. Without it every agent
uses its deterministic fallback ([decision 0004](docs/decisions/0004-deterministic-fallbacks.md)).

## Modules

| Module | Folder | What it does |
|---|---|---|
| M1 Web UI | `services/ui` | React + Vite; live run view, verdict card, challenge, what-if, compare, ops; API address set at runtime |
| M1 API gateway | `services/gateway` | the only entrance: JWT login, per-user rate limits, validation, SSE relay |
| M2 Profile, session, cache | `services/profile` | routes → services → repositories; Alembic; verdict cache keyed by profile, rubric, engine and index versions |
| M3 Orchestrator | `services/orchestrator` | Discover and Validate state machines; parallel scorers; retries, timeouts; budget stop and approval; clarifying questions only when they change the verdict; re-runs only affected scorers; replay |
| M4 Scouts | `services/scouts` | HN, GitHub, YC directory; CronJobs and on-demand deep search; per-source failure handling |
| M5 Tool layer | `services/tools` | allow-list, robots.txt (RFC 9309), rate limits, cache, prompt-injection sanitiser, model proxy with spend cap |
| M6 Knowledge base | `services/kb` | BM25 + exact vector search, RRF, cross-encoder rerank, filters, evidence ids, freshness |
| M6i Ingestion | `jobs/ingestion` | normalise, merge across platforms, chunk, embed (repeatable, resumable), snapshot |
| M7 Analyst | `services/analyst` | spherical k-means niches, c-TF-IDF names, monthly series, rising/flat/saturated/declining, gaps, gate features |
| M8 Idea agents | `services/ideation` | Ideator, Gap Analyst, Skeptic, what-if proposals |
| M9 Validators | `services/validators` | demand, competition + differentiation, feasibility + learning, risk; computed features |
| M10 Scoring model | `services/scorer`, `services/model-server` | fine-tuned → hosted → rubric engine, schema validation, retry once, guard band |
| M10t Fine-tuning | `jobs/finetune` | dataset (318 examples, split by idea), review tool, LoRA training, GGUF export, comparison |
| M11 Verdict engine | `services/verdict` | gates, weights, thresholds, confidence, sensitivity (14 runs), what-would-make-GO; rules in a ConfigMap |
| M12 Critic | `services/critic` | claim check against evidence, objection review, input rail, approval gate |
| M13 AgenticOps | `services/agentops` | traces per run, replay, budgets, prompt/rubric registry, drift reports, dashboard |
| M14 Platform | `.github/workflows`, `Jenkinsfile`, `k8s/`, `jenkins/` | PR checks, delivery, Kubernetes |

## Repository layout

```
services/      one folder per module (code, Dockerfile, requirements, tests)
jobs/          ingestion, evaluation, finetune
libs/common/   shared schemas, service scaffolding, tracing, HTTP client, cache, embedder
config/        verdict rules, budgets, source policy, feature lexicons, clarifying questions
rubrics/       one versioned rubric per dimension (anchors 0-5, examples, rules)
prompts/       versioned agent prompts
eval/          labelled ideas, retrieval queries + gate, behaviour tests, results
k8s/           kustomize base and minikube overlay, jobs, model server
scripts/       dev runner, deploy, secrets, image build/push, smoke, NetworkPolicy test, measurements
data/snapshot/ raw items, so the KB can be rebuilt without the internet
docs/          report, decision records, AI-usage log, contribution table, runbook, screenshots
schemas/       JSON Schema for every shared record
```

## Status and known limits

- The labelled ideas, the 79 fine-tuning test examples and the retrieval judgments were
  drafted and then reviewed by an AI reviewer with the instructor's permission; they are
  marked `ai-review`, not human labels.
- Kubernetes ran on minikube (screenshots in `docs/screenshots/k8s`); the Jenkins and
  GitHub Actions screenshots are still to be taken (checklist in the runbook).
