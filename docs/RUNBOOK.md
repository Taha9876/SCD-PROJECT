# Runbook

Commands for running, deploying, checking and recovering IdeaGate, and the
checklist of evidence the submission needs (description Section 6).

## 1. Local, without Docker (fastest loop)

```bash
pip install -r requirements-dev.txt
python scripts/fetch_models.py models                              # ONNX embedder + reranker, ~46 MB
python scripts/dev_up.py --exec ingestion -m ingestion snapshot-import data/snapshot/raw_items.jsonl.gz
python scripts/dev_up.py --exec ingestion -m ingestion run         # 13.5k cards, ~31k chunks (minutes on CPU)
python scripts/dev_up.py                                           # all 13 modules on ports 8000-8013
curl -X POST http://127.0.0.1:8007/recompute                       # niches, trends, gaps
cd services/ui && npm ci && npm run dev                            # UI on http://localhost:5173
python scripts/smoke_test.py                                       # end-to-end check through the gateway
```

## 2. Docker Compose (development)

```bash
cp .env.example .env            # set POSTGRES_PASSWORD and JWT_SECRET
docker compose up -d --build
docker compose --profile jobs run --rm kb-bootstrap
open http://localhost:8080
```

## 3. Kubernetes (minikube with Calico)

```bash
scripts/minikube_up.sh          # cluster, ingress, metrics-server, images, secrets, deploy, KB bootstrap Job
kubectl get pods -n idea-validator
echo "$(minikube -p ideagate ip) ideagate.local" | sudo tee -a /etc/hosts
```

Update to a new commit: `scripts/build_images.sh <sha> && scripts/deploy.sh <sha>` (waits for every
rollout, rolls back the failing deployment and exits 1).

### Rollout and rollback (screenshot evidence)

```bash
kubectl set image deploy/verdict verdict=ideagate/verdict:broken -n idea-validator   # a bad release
kubectl rollout status deploy/verdict -n idea-validator --timeout=60s                # stalls: ImagePullBackOff, old pods keep serving (maxUnavailable 0)
kubectl rollout undo deploy/verdict -n idea-validator
kubectl rollout status deploy/verdict -n idea-validator
kubectl rollout history deploy/verdict -n idea-validator
```

### NetworkPolicy test

```bash
scripts/netpol_test.sh          # kb pod: BLOCKED; tools (M5) pod: REACHED; kb via M5 /fetch: 200
```

### Requests and limits from measurements

```bash
scripts/measure_resources.sh http://ideagate.local/api 5   # load + `kubectl top pods` every 15 s
```
Rule: request = p95 CPU and peak memory at steady load; limit = 2-3x peak. The values in
`k8s/base/apps/*.yaml` come from the local measurement in `eval/results/resources-local.json`
(6 simulated users); re-run on the cluster and adjust.

## 4. Jenkins

```bash
docker compose -f jenkins/docker-compose.yml up -d       # http://localhost:8081
```
Create a Pipeline job from SCM (this repository, `Jenkinsfile`), add the credentials
`ideagate-kubeconfig` (secret file) and optionally `ideagate-registry`. It polls SCM every
2 minutes and runs the evaluation nightly (`RUN_EVAL` runs it on demand).
For the failing-run screenshot: push a commit that breaks a verdict test, or build with a
non-existent tag so `deploy.sh` rolls back.

## 5. GitHub settings (screenshots)

1. Settings → Branches → add rule for `main`: require a pull request, 1 approval, and the
   status checks `Lint and type checks`, `Unit and workflow tests (incl. Verdict Engine)`,
   `UI component tests`, `Retrieval quality gate`, `Docker build and image scan (*)`,
   `Kubernetes manifest validation`; block force pushes.
2. One issue per task, linked to its pull request; small branches; conventional commits.
3. Merge conflict on purpose: two branches change the same line of `config/budgets.yaml`
   (e.g. `max_cost_usd`), open both pull requests, merge one, resolve the other in GitHub's
   conflict editor, screenshot it.
4. Failing Actions run: a pull request that lowers a rubric rule so `test_verdict_engine.py`
   fails (then fix it in the same pull request for the green run).

## 6. Fine-tuning

```bash
python scripts/dev_up.py --exec finetune jobs/finetune/build_dataset.py --ideas 70   # done: 318 examples
python jobs/finetune/review.py --who member1 --limit 40                              # each member checks 30-40
# train on Colab: jobs/finetune/colab_train.ipynb  -> models/scorer/scorer-lora.Q4_K_M.gguf (release asset)
llama-server -m base.Q4_K_M.gguf --port 8081 & llama-server -m models/scorer/scorer-lora.Q4_K_M.gguf --port 8082 &
python jobs/finetune/evaluate.py --backend engine --backend base=http://127.0.0.1:8081/v1 \
       --backend finetuned=http://127.0.0.1:8082/v1 [--backend hosted]
```
Then deploy `k8s/model-server.yaml` and set `FT_MODEL_URL=http://model-server:8080/v1`.

## 7. Evaluation and replay

```bash
python scripts/dev_up.py --exec evaluation -m evaluation run --base-url http://127.0.0.1:8000
python scripts/dev_up.py --exec evaluation -m evaluation tune --report eval/results/evaluation_latest.json
python scripts/dev_up.py --exec agentops -m agentops.replay <run_id> --user <user_id>
curl -X POST http://127.0.0.1:8013/drift/run -H 'Content-Type: application/json' -d '{}'
```

## 8. Screenshot checklist (description 6.3)

| Screenshot | Status |
|---|---|
| Interface: sign-in, profile, Validate, verdict card, challenge, what-if version 2, approval prompt, INSUFFICIENT EVIDENCE, Discover, compare, ops, dark, phone | done (`docs/screenshots/ui/`) |
| AgenticOps dashboard | done (`15-agentops-dashboard.png`) |
| Protected main and a pull request with required checks | to do (section 5) |
| Merge-conflict pull request | to do |
| Green and failing GitHub Actions run | to do |
| Green and failing Jenkins run | to do |
| All pods running; rollout and rollback | to do (section 3) |
| NetworkPolicy test | to do (`scripts/netpol_test.sh`) |
| A trace, a drift report | trace: `GET /ops/runs/<id>/trace`; drift: `eval/results/drift-*.json` |
| Retrieval result, fine-tuning comparison | retrieval done; fine-tuning after training |
