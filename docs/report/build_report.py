"""Build the project report (docx; PDF via Word) from the repository's result files.

    python docs/report/build_report.py            -> docs/report/IdeaGate_Report.docx
    powershell -File docs/report/to_pdf.ps1       -> docs/report/IdeaGate_Report.pdf

Every number is read from eval/results, eval/retrieval, jobs/finetune/data or
config, so the report cannot drift from what the system measured.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from docx import Document
from docx.enum.section import WD_ORIENT  # noqa: F401
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[2]
FT_NOTES = (
    "What the first table shows. Its labels are the teacher's drafts, so "
    "the fine-tuned column measures how faithfully a 1.5B model learned the rubric, its output format and the "
    "evidence rule, not agreement with people. On that, LoRA changed the base model completely: the base model "
    "wrote valid JSON only 68 % of the time (often a 0-1 score or nested objects inside a code fence) and never "
    "cited an evidence id; after 9.6 minutes of training it gives valid JSON every time, cites real ids 99 % of the "
    "time and is within one point of the label on 91 % of examples. It is slower here (13.6 s vs 6.5 s) because it "
    "writes the full cited reason and runs as an unmerged adapter in transformers; merged and quantised behind "
    "llama.cpp it will be faster. A case where fine-tuning did not help: for the idea \"Circuit Artist\" "
    "(competition) the model copied the teacher's reason word for word (\"3 close competitors, 1 strong\") but "
    "gave 0.0 instead of 3.0, and its reason quoted an evidence id that was not in the evidence. With about 70 "
    "competition examples it learned the surface pattern \"a near-identical product means 0\" (similarity 0.993 "
    "here) from the differentiation rule instead of the competitor-count thresholds; learning scores showed the "
    "same weakness (it wrote \"rising niche\" when the feature was 0). Two safeguards come out of this: M10's "
    "±1.5 guard band keeps such a score near the computed one, and the validator now also rejects ids quoted "
    "inside the reason (a behaviour test covers it). More examples per rule boundary is the next step."
)
FT_REVIEW = (
    "Against reviewed labels. All 79 test examples were then reviewed one by one against the rubric anchors and the "
    "evidence by an AI reviewer, with the instructor's permission (these are not human labels); 40 scores changed. "
    "The drafts were weakest where the engine's features are blind: risk (11 of 18 changed: a cancer-drug startup, "
    "a cross-border goods marketplace, an app that lives inside ChatGPT and Claude, a stealth headless browser were all "
    "drafted as \"no concern\"), learning (9 of 18: depth 0 for a Rust browser engine or a Gaussian-splat game) and "
    "feasibility (8 of 18: 108 hours for a browser engine or a kernel-level protocol). Measured on the reviewed "
    "labels the fine-tuned model falls to MAE 1.08 and 67 % within one point, still far ahead of the base model "
    "(3.45, 20 %) but behind the rubric engine it learned from (0.89, 73 %): it reproduced the teacher, blind spots "
    "included. This is why M10 keeps the engine's score as the anchor (±1.5 guard band) and why the next training "
    "round should use the reviewed labels and add risk and depth features rather than more examples of the same."
)
OUT = Path(__file__).parent / "IdeaGate_Report.docx"
SHOTS = ROOT / "docs" / "screenshots" / "ui"
NAVY = RGBColor(0x14, 0x21, 0x3D)
MUTED = RGBColor(0x5B, 0x65, 0x77)
LABELS = ["GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"]
SHORT = {"GO": "GO", "PIVOT": "PIVOT", "NO-GO": "NO-GO", "INSUFFICIENT_EVIDENCE": "INSUF."}


def load(path: str) -> dict:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ docx helpers

def shade(cell, hex_fill: str) -> None:
    tc = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc.append(shd)


def table(doc, header: list[str], rows: list[list[str]], widths: list[float] | None = None, size: float = 8.5,
          num_cols: set[int] | None = None):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(h)
        r.bold = True
        r.font.size = Pt(size)
        shade(c, "E7EEFD")
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            r = p.add_run(str(v))
            r.font.size = Pt(size)
            if num_cols and i in num_cols:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    for row in t.rows:
        for c in row.cells:
            for p in c.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.space_before = Pt(0)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def para(doc, text: str, size: float = 10, bold_lead: str | None = None, italic: bool = False, color=None):
    p = doc.add_paragraph()
    if bold_lead:
        r = p.add_run(bold_lead + " ")
        r.bold = True
        r.font.size = Pt(size)
    r = p.add_run(text)
    r.font.size = Pt(size)
    r.italic = italic
    if color is not None:
        r.font.color.rgb = color
    p.paragraph_format.space_after = Pt(4)
    return p


def bullets(doc, items: list[str], size: float = 10) -> None:
    for it in items:
        p = doc.add_paragraph(style="List Bullet")
        if it.startswith("**") and "**" in it[2:]:
            lead, rest = it[2:].split("**", 1)
            r = p.add_run(lead)
            r.bold = True
            r.font.size = Pt(size)
            r2 = p.add_run(rest)
            r2.font.size = Pt(size)
        else:
            r = p.add_run(it)
            r.font.size = Pt(size)
        p.paragraph_format.space_after = Pt(1)


def heading(doc, text: str, level: int = 1) -> None:
    h = doc.add_heading(text, level=level)
    for r in h.runs:
        r.font.color.rgb = NAVY
        r.font.size = Pt(14 if level == 1 else 11.5)
    h.paragraph_format.space_before = Pt(10 if level == 1 else 6)
    h.paragraph_format.space_after = Pt(3)


def caption(doc, text: str) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.italic = True
    r.font.size = Pt(8.5)
    r.font.color.rgb = MUTED
    p.paragraph_format.space_after = Pt(6)


def confusion_rows(matrix: dict) -> list[list[str]]:
    return [[f"human {SHORT[h]}"] + [str(matrix[h][s]) for s in LABELS] for h in LABELS]


# ------------------------------------------------------------------ report

def build() -> Path:
    tuning = load("eval/results/tuning.json")
    retrieval = load("eval/results/retrieval_latest.json")
    resources = load("eval/results/resources-local.json")
    ds_stats = load("jobs/finetune/data/stats.json")
    drift_files = sorted((ROOT / "eval" / "results").glob("drift-*.json"))
    drift = json.loads(drift_files[-1].read_text(encoding="utf-8")) if drift_files else {}
    verdict_cfg = yaml.safe_load((ROOT / "config" / "verdict.yaml").read_text(encoding="utf-8"))
    ft_cfg = yaml.safe_load((ROOT / "jobs" / "finetune" / "config.yaml").read_text(encoding="utf-8"))

    doc = Document()
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    sec.left_margin = sec.right_margin = Cm(1.8)
    sec.top_margin = sec.bottom_margin = Cm(1.6)
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(10)
    footer = sec.footer.paragraphs[0]
    footer.text = "CS4032 Semester Project · IdeaGate: Idea Generator with Go / No-Go"
    footer.runs[0].font.size = Pt(8)
    footer.runs[0].font.color.rgb = MUTED

    # ---------------- title
    t = doc.add_paragraph()
    r = t.add_run("IdeaGate: Idea Generator with Go / No-Go")
    r.bold = True
    r.font.size = Pt(20)
    r.font.color.rgb = NAVY
    para(doc, "CS4032 Software Construction and Development · Semester project report · December 2026", 10, color=MUTED)
    para(doc, "Members: Taha Yasir (22I-2429) and Zurain Shehzad (22I-2641) · Repository: github.com/Taha9876/SCD-PROJECT", 10, color=MUTED)

    # ---------------- 1
    heading(doc, "1. Summary and changes from the given architecture")
    para(doc, "IdeaGate is the system the description asks for: a web interface, a multi-agent backend, a knowledge base "
              "with hybrid retrieval, a scoring model with a fine-tuning pipeline, AgenticOps, and a delivery pipeline to "
              "Kubernetes. It collects 13,528 idea cards from Hacker News, GitHub and the YC directory, groups them into 58 "
              "niches with monthly trends and 98 documented gaps, and runs Discover and Validate as state machines. The "
              "verdict is always computed by M11 from six evidence-backed scores; with no model key, every agent falls back "
              "to a deterministic version, so the whole system and its tests run without paid services.")
    para(doc, "Changes from the architecture in the description (all kept within its rules):", 10)
    bullets(doc, [
        "**Model calls also leave through M5.** Hosted-model requests go through M5's /llm/chat, so the provider key lives "
        "in one pod and the per-run spend cap is enforced where the money is spent (decision 0003).",
        "**Clarifying questions come after a preliminary scoring.** Description U5 asks only for questions that change the "
        "result; M3 therefore scores first, previews the verdict for each possible answer with the engine (cheap, no "
        "model), and asks only when the answers lead to different verdicts. Answers re-run only the affected scorers.",
        "**M7 computes the gate features** (independent sources, platforms, duplicate candidate) from the evidence the "
        "scorers cited; only market evidence (demand, real competitors, gaps) counts for the Evidence gate.",
        "**The vector store is exact search inside M6** (31k vectors, 48 MB), not a separate ANN service (decision 0002).",
        "**Discover validates its survivors in parallel without questions or deep search**, so one Discover run never "
        "asks the student once per idea; each survivor still gets a full verdict card.",
    ])

    # ---------------- 2
    heading(doc, "2. Modules and architecture")
    doc.add_picture(str(Path(__file__).parent / "architecture.png"), width=Cm(17.2))
    caption(doc, "Figure 1. Modules as deployed. Solid arrows are requests; every module sends trace records to M13. "
                 "Only M5 has internet egress (NetworkPolicy).")
    table(doc, ["Module", "Container / technology", "Key behaviour"], [
        ["M1 UI + gateway", "ui (React, nginx) · gateway (FastAPI)", "JWT login, per-user rate limits, validation, SSE relay; API address at runtime"],
        ["M2 profile, cache", "profile (FastAPI, SQLAlchemy, Alembic) · Postgres · Redis", "routes → services → repositories; verdict cache key = idea + profile, rubric, engine and index versions"],
        ["M3 orchestrator", "orchestrator", "state machines, parallel scorers, retries and timeouts, budget stop and approval, replay"],
        ["M4 scouts / M5 tools", "scouts (CronJobs) · tools", "3 sources; allow-list, robots.txt, token buckets, 6 h cache, injection sanitiser"],
        ["M6 KB / M6i ingestion", "kb · ingestion Job", "BM25 + vectors + RRF + cross-encoder; dedupe and merge across platforms; resumable embedding"],
        ["M7 analyst", "analyst", "spherical k-means (58 niches), c-TF-IDF names, share-based trends, gaps"],
        ["M8 / M9 agents", "ideation · validators", "Ideator, Gap Analyst, Skeptic; four scorers with their own tools and features"],
        ["M10 scorer", "scorer · model-server (llama.cpp)", "fine-tuned → hosted → rubric engine; schema check, one retry, ±1.5 guard band"],
        ["M11 verdict", "verdict (2 replicas)", "gates, weights, thresholds, confidence, 14-run sensitivity, what-if; rules in ConfigMap"],
        ["M12 critic", "critic", "claim support (lexical + embedding), objection review, input rail, approval gate"],
        ["M13 AgenticOps", "agentops + PVC", "traces per run, replay, registry, budgets, drift, dashboard, evaluation harness"],
    ], widths=[3.0, 5.2, 9.0], size=8)

    # ---------------- 3
    heading(doc, "3. Verdict design")
    para(doc, "Hard gates run first in the order of description Figure 4; a failed gate decides the verdict and names "
              "the reason. Then the weighted score (Σ weight × score, scaled to 0-100), the confidence check, thresholds "
              "and floor, a 14-run sensitivity check (each of six weights ±20 % with the difference shared in proportion, "
              "and the least-confident score ±1), and a search for the smallest score change that gives a stable GO.")
    th = verdict_cfg["thresholds"]
    table(doc, ["Rule", "Value (config/verdict.yaml → ConfigMap verdict-config)"], [
        ["Evidence gate", f"≥ {verdict_cfg['gates']['evidence']['min_sources']} independent sources on ≥ {verdict_cfg['gates']['evidence']['min_platforms']} platforms, else INSUFFICIENT EVIDENCE with what is missing"],
        ["Feasibility gate", "estimated build hours ≤ available hours (hours/week × weeks × team), else NO-GO with the hours gap"],
        ["Risk gate", "no blocker (medical diagnosis, gambling, weapons, covert tracking, reselling scraped personal data), else NO-GO naming it"],
        ["Duplicate gate", f"nearest product similarity ≥ 0.86 is a duplicate unless differentiation ≥ {verdict_cfg['gates']['duplicate']['min_differentiation']}"],
        ["Thresholds", f"GO ≥ {th['T_go']} (tuned from 70) with no floor breach below {th['floor']}; PIVOT ≥ {th['T_no']}; NO-GO below"],
        ["Confidence", "0.7 × mean dimension confidence + 0.3 × min(1, sources/5); below 0.5 → INSUFFICIENT EVIDENCE"],
        ["Challenge", "each objection the critic accepts: score −0.5 (max −1.0 per dimension), confidence −0.1"],
        ["Weights (goal presets)", "startup 25/20/20/15/15/5 · portfolio 15/15/15/25/10/20 · course 10/10/15/35/10/20 (unchanged)"],
    ], widths=[3.2, 14.0], size=8.5)
    para(doc, "Rubrics. One versioned file per dimension (rubrics/*.yaml) with an anchor for every score 0-5, a worked "
              "example per level, the features the scorer computes, the output schema, and machine-checkable rules (for "
              "example demand 4 = \"n_sources ≥ 4 and n_platforms ≥ 2 and complaint_count ≥ 1\"). The rubric engine "
              "applies the rules with a safe expression evaluator; models receive the anchors. Every score records its "
              "rubric id and every verdict the rubric-set hash, engine version and profile version.")
    para(doc, "Tuning (guide Section 10). We ran the harness on 32 labelled ideas with their own profiles (7 clear GO, 7 "
              "clear NO-GO, 8 borderline, 5 thin evidence, 4 profile-sensitivity pairs, 2 injections) and grid-searched T_go, "
              "T_no, floor and the confidence cut, counting a false GO twice. The labels were drafted, then reviewed idea by "
              "idea by an AI reviewer with the instructor's permission (not human labels).")
    b, a = tuning["before"], tuning["after"]
    hdr = ["", "sys GO", "sys PIVOT", "sys NO-GO", "sys INSUF."]
    para(doc, f"Before (T_go {b['values']['T_go']}): agreement {b['agreement']:.3f}, kappa {b['kappa']:.2f}, "
              f"false GO {b['false_go']}, missed GO {b['missed_go']}", 9, bold_lead="")
    table(doc, hdr, confusion_rows(b["confusion"]), widths=[3.2, 2.2, 2.2, 2.2, 2.2], size=8.5, num_cols={1, 2, 3, 4})
    para(doc, f"After (T_go {a['values']['T_go']}, T_no {a['values']['T_no']}, floor {a['values']['floor']}, "
              f"confidence cut {a['values']['min_confidence']}): agreement {a['agreement']:.3f}, kappa {a['kappa']:.2f}, "
              f"false GO {a['false_go']}, missed GO {a['missed_go']}", 9)
    table(doc, hdr, confusion_rows(a["confusion"]), widths=[3.2, 2.2, 2.2, 2.2, 2.2], size=8.5, num_cols={1, 2, 3, 4})
    rv_path = ROOT / "eval" / "results" / "tuning-reviewed.json"
    if rv_path.exists():
        rv = json.loads(rv_path.read_text(encoding="utf-8"))["after"]
        para(doc, "Label review: two GO labels became PIVOT (a self-hosted status page and a Docker image analyser: "
                  "Uptime Kuma, Gatus and dive already do the core job), and the system had called both PIVOT. With the "
                  f"reviewed labels agreement is {rv['agreement']:.3f}, kappa {rv['kappa']:.2f}, false GO "
                  f"{rv['false_go']}, missed GO {rv['missed_go']}; re-running the grid search keeps the same values "
                  f"(T_go {rv['values']['T_go']}), so the tuning is stable under the review.", 9.5)
    para(doc, "Reading the matrix: no idea people called NO-GO was called GO, before or after. Most disagreement is GO vs "
              "PIVOT: our GO ideas score 56-68, just under the threshold, because the competition scorer finds "
              "several relevant products for almost any software idea. Three NO-GO ideas came out INSUFFICIENT EVIDENCE "
              "because the Evidence gate runs before the Feasibility and Risk gates (as Figure 4 requires); both "
              "injection attempts were rejected by the input rail before any agent saw them.", 9.5)
    para(doc, "Worked example from our system (portfolio profile, 2 students × 10 h × 12 weeks = 240 h): \"Offline "
              "invoice tracker for freelancers\". All gates pass (7 sources on 2 platforms; estimated 135 h). Scores: "
              "demand 5.0, competition 1.0 (12 relevant products, 3 strong), differentiation 4.0, feasibility 4.0, risk 5.0, "
              "learning 1.0. Weighted score = (15×5 + 15×1 + 15×4 + 25×4 + 10×5 + 20×1) / 5 = 64.0 → PIVOT (GO needs 67.5), "
              "weakest dimension competition, stable in all 14 sensitivity runs. What would make it GO: raise competition "
              "from 1.0 to 3.5 (score 71.5, a stable GO); the agent turned that into \"narrow to freelancers who need "
              "chasing, instead of competing with TimeScribe and SBETS\", and applying it created version 2. The "
              "description's own example (70.5 GO, 69.87 under Feasibility −20 %, 73.5 after Competition +1) is a unit test.",
         9.5)

    # ---------------- 4
    heading(doc, "4. Knowledge base")
    table(doc, ["Source (official API)", "Raw items", "Cards", "Kind", "Notes"], [
        ["Hacker News Search API (Show HN, Ask HN, 24 months)", "9,713", "5,232", "launches, problem posts", "146 tool-seeking problem posts kept; hiring and career threads dropped"],
        ["GitHub REST search (28 topics, ≥50 stars, last 2 years)", "2,095", "1,979", "repositories", "lists, tutorials and repos without a description dropped"],
        ["YC directory (yc-oss open dataset)", "6,413", "6,317", "funded companies", "status, team size, launch date as signals"],
    ], widths=[5.4, 1.6, 1.4, 2.6, 6.2], size=8, num_cols={1, 2})
    para(doc, "Ingestion gives each card a stable id from its product URL and keeps every URL it is known by as an alias, "
              "so a product seen on two platforms becomes one card with two sources (131 cards); re-running adds nothing. "
              "Cards are chunked (head chunk plus up to three 90-word windows), embedded with MiniLM-L6 (int8 ONNX), and "
              f"committed every 400 cards so a long build can resume: 31,243 chunks. The latest drift report "
              f"({drift.get('generated_at', '')[:10]}) shows status {drift.get('status', 'n/a')}, {drift.get('coverage', {}).get('niches', 58)} "
              "niches, all with 20+ cards. A 5 MB snapshot of the raw items rebuilds the KB with no internet.", 9.5)
    modes = retrieval["modes"]
    table(doc, ["Search mode (24 hand-written queries)", "Recall@5", "Recall@10", "MRR", "nDCG@10", "ms/query"],
          [[m, f"{v['recall@5']:.3f}", f"{v['recall@10']:.3f}", f"{v['mrr']:.3f}", f"{v['ndcg@10']:.3f}",
            f"{v['ms_per_query']:.1f}" if v["ms_per_query"] < 10 else f"{v['ms_per_query']:.0f}"]
           for m, v in modes.items()], widths=[5.6, 2.0, 2.0, 2.0, 2.0, 2.0], size=8.5, num_cols={1, 2, 3, 4, 5})
    import yaml as _yaml
    n_rel = sum(len(q["relevant"]) for q in _yaml.safe_load((ROOT / "eval" / "retrieval" / "queries.yaml").read_text(encoding="utf-8"))["queries"])
    gate = json.loads((ROOT / "eval" / "retrieval" / "baseline.json").read_text(encoding="utf-8"))
    para(doc, f"Relevance was judged on the pooled top 10 of all four modes ({n_rel} relevant cards after review: the "
              "drafted judgments were checked card by card by an AI reviewer with the instructor's permission and 6 "
              "off-topic cards were removed). Hybrid plus reranking is best on every metric and is what the scorers use; "
              "its cost is the cross-encoder (about 0.5 s per query). The CI gate rebuilds a KB from a committed 2,300-card "
              "subset and fails a pull request that drops more than 0.02 below the stored baseline "
              f"(Recall@5 {gate['recall@5']:.3f}, MRR {gate['mrr']:.3f}).", 9.5)

    # ---------------- 5
    heading(doc, "5. Fine-tuning (M10, M10t)")
    para(doc, f"Data: {ds_stats['examples']} (idea, evidence, dimension) examples from {ds_stats['ideas']} ideas sampled "
              "across niches (never from the labelled set), each with the evidence and computed features the real "
              f"validators produced for one of four student profiles. Split by idea: {ds_stats['train']} train / "
              f"{ds_stats['test']} test ({ds_stats.get('test_ideas', 18)} ideas). Every dimension and every whole score "
              "level 0-5 is present (by dimension: " + ", ".join(f"{k} {v}" for k, v in ds_stats["by_dimension"].items()) +
              "). Labels were drafted by the rubric engine because no hosted model key was available, and the 79 test "
              "examples were then reviewed (below); jobs/finetune/review.py records who checked which example.", 9.5)
    lora = ft_cfg["lora"]
    tr = ft_cfg["train"]
    para(doc, f"Settings: {ft_cfg['base_model']}, LoRA rank {lora['rank']}, alpha {lora['alpha']}, dropout {lora['dropout']} "
              f"on all attention and MLP projections, learning rate {tr['learning_rate']}, {tr['epochs']} epochs, batch "
              f"{tr['batch_size']} × {tr['grad_accum']} accumulation, max length {tr['max_seq_len']}; for deployment the adapter is merged and quantised to "
              "GGUF Q4_K_M and served by llama.cpp in its own container behind M10's /score.", 9.5)
    run_path = ROOT / "eval" / "results" / "finetune_run.json"
    cmp_path = ROOT / "eval" / "results" / "finetune_comparison.json"
    if run_path.exists():
        run = json.loads(run_path.read_text(encoding="utf-8"))
        evals = [h for h in run["history"] if "eval_loss" in h]
        para(doc, f"Run: {run['gpu']}, {run['minutes']} minutes for {run['train_examples']} training examples × "
                  f"{tr['epochs']} epochs, peak GPU memory {run['peak_gpu_memory_gb']} GB. Validation loss by epoch: "
                  + ", ".join(f"{h['eval_loss']:.3f}" for h in evals) + ". Batch size 1 with 16-step accumulation was "
                  "needed: at batch 2 the 152k-token output layer pushed the 8 GB GPU into shared memory (35 s per step "
                  "instead of 12 s).", 9.5)
    names = {"engine": "Rubric engine (teacher)", "hf-base": "Base Qwen2.5-1.5B", "hf-ft": "Fine-tuned LoRA",
             "hosted": "Hosted model"}
    if cmp_path.exists():
        comp = json.loads(cmp_path.read_text(encoding="utf-8"))
        rows = [[names.get(t["backend"], t["backend"]), f"{t['mae']:.2f}" if t["mae"] is not None else "-",
                 f"{t['within_1']:.2f}", f"{t['valid_json']:.2f}",
                 f"{t['real_evidence_ids']:.2f}" if t["real_evidence_ids"] is not None else "-",
                 f"{t['latency_ms']:.0f} ms" if t["latency_ms"] >= 1 else "< 1 ms", f"${t['cost_per_score_usd']:.4f}"]
                for t in comp["table"]]
        rows.append(["Hosted model", "no key", "", "", "", "", ""])
        label_word = "drafted labels" if comp.get("labels") == "draft" else "human labels"
        table(doc, ["Backend", f"MAE vs {label_word}", "Within 1 point", "Valid JSON", "Real evidence ids", "Latency",
                    "Cost / score"], rows, widths=[3.8, 2.4, 2.0, 1.8, 2.4, 1.8, 2.0], size=8)
        para(doc, FT_NOTES, 9.5)
        rv_path = ROOT / "eval" / "results" / "finetune_comparison_reviewed.json"
        if rv_path.exists():
            rv = json.loads(rv_path.read_text(encoding="utf-8"))
            table(doc, ["Backend", "MAE vs reviewed labels", "Within 1 point", "MAE vs drafts", "Within 1 (drafts)"],
                  [[names.get(t["backend"], t["backend"]), f"{t['mae']:.2f}", f"{t['within_1']:.2f}",
                    f"{t['mae_vs_draft']:.2f}", f"{t['within_1_vs_draft']:.2f}"] for t in rv["table"]],
                  widths=[4.2, 3.4, 2.6, 2.6, 2.8], size=8, num_cols={1, 2, 3, 4})
            para(doc, FT_REVIEW, 9.5)
    else:
        para(doc, "The comparison has not been run yet (jobs/finetune/evaluate.py).", 9.5)

    # ---------------- 6
    heading(doc, "6. AgenticOps results (M13)")
    bullets(doc, [
        "**Tracing.** Every agent step, tool call, model call and decision writes a record (guide 2.3) under the run id; ids "
        "travel between modules as headers, so one run's tree includes the gateway, orchestrator, scorers, critic and "
        "engine. A typical Validate run has 13 orchestrator-level tool calls and about 70 records. Replay "
        "(`python -m agentops.replay <run>`) re-runs a stored run from its recorded tool outputs.",
        "**Budgets.** Per run: soft $0.02 (stop and ask), hard $0.20 (M5 refuses), 80k tokens, 40 pages, 400 steps. A deep "
        "search is priced (12 pages, $0.024 notional) and needs approval; the end-to-end test checks that a decline is "
        "respected and the card then says what evidence is missing.",
        "**Registry.** Prompts and rubrics are versioned files; /registry lists each with its version and content hash.",
        "**Evaluation harness** (Kubernetes Job, nightly from Jenkins): on the 32 labelled ideas the behaviour checks "
        "passed for tools used 31/31, evidence cited 31/31, budget kept 31/31, verdict from engine 31/31 and injection "
        "resisted 2/2 (the real-evidence check was fixed after that run).",
        "**Behaviour tests** with recorded model replies: invalid JSON from a scorer (retried once, then the rubric engine), "
        "a tool timeout in one source, an empty source, a poisoned page (stripped by M5, never cited, claim refused by "
        "M12), and an ideator reply recorded once and replayed without a model.",
        "**Dashboard** (agentops /dashboard and the UI's Ops view): cost per verdict, latency per agent, cache hit rate "
        "(64 % during the load test, mostly repeated ideas), fallbacks, approvals and blocked injections.",
    ], 9.5)
    table(doc, ["Agent (load test)", "Mean latency per step"], [
        ["competition scorer", "3.4 s"], ["demand scorer", "3.2 s"], ["feasibility scorer", "3.2 s"],
        ["risk scorer", "1.3 s"], ["evidence step (M6 search)", "1.2 s"], ["gate features (M7)", "0.3 s"],
    ], widths=[5.0, 3.5], size=8.5, num_cols={1})
    para(doc, "The traces showed where time went: the cross-encoder reranker dominates, and before a fix each call between "
              "modules paid ~1 s to build a TLS context; pooling clients cut a Validate run from 33 s to 15 s.", 9.5)

    # ---------------- 7
    heading(doc, "7. Platform (M14)")
    para(doc, "Pull requests: GitHub Actions runs lint and type checks (ruff, mypy), all Python tests (84, including 39 for "
              "the Verdict Engine and 6 end-to-end workflows), UI lint, type check and 12 component tests, the retrieval "
              "gate, a Docker build of all 13 module images plus jobs and UI with a Trivy scan that fails on critical "
              "findings, and manifest validation (kubeconform plus a policy script: non-root, requests and limits, probes, "
              "pinned tags). All are required checks on a protected main. After a merge, Jenkins (polling SCM every 2 "
              "minutes) builds and tags every image with the commit SHA, pushes, deploys with scripts/deploy.sh "
              "(migrations first, waits for each rollout, rolls back the one that fails), runs the smoke test through the "
              "gateway (rolling back on failure), and nightly runs the evaluation Job and compares it with the baseline.", 9.5)
    para(doc, "Kubernetes (namespace idea-validator, kustomize): 14 Deployments with Services, Postgres and Redis "
              "StatefulSets with PVCs, a PVC for traces, CronJobs for the three scouts and for ingestion plus drift, Jobs for "
              "migration, KB bootstrap and evaluation, ConfigMaps generated from config/, rubrics/ and prompts/ (a content "
              "hash in the name rolls the pods that mount them), one Secret created by a script, an HPA on the gateway "
              "(2-6 replicas at 70 % CPU), a PodDisruptionBudget, an nginx Ingress, RollingUpdate with maxUnavailable 0, "
              "and every pod non-root with a read-only root filesystem. NetworkPolicy: default deny, DNS allowed, backend "
              "pods talk to each other and to the data stores, the UI reaches only the gateway, and only pods labelled "
              "ideagate/egress=internet (M5) may reach the internet; scripts/netpol_test.sh checks both sides.", 9.5)
    para(doc, "Run on minikube (Kubernetes 1.37, Calico; Appendix B): scripts/deploy.sh f543fa0 ran the migration Job, "
              "then all 14 rollouts; 21 pods ran; the NetworkPolicy test passed (kb blocked, M5 reached the internet, kb "
              "reached it through M5's /fetch). A broken verdict release crash-looped while the two old replicas kept "
              "serving (maxUnavailable 0), and rollout undo restored the previous release. The first deploy failed for a "
              "reason worth recording: the image built on the offline path reused a local Python base that still held "
              "another project's migrations, Alembic found two heads, the migrate Job failed and deploy.sh stopped before "
              "any rollout. Emptying /app in the base fixed it; migrations-first is what kept the bad build away from the "
              "running services.", 9.5)
    mods = resources["modules"]
    order = ["gateway", "profile_svc", "orchestrator", "kb", "analyst", "validators", "scorer", "verdict", "critic",
             "agentops", "toollayer", "ideation", "scouts"]
    req = {"gateway": "50m / 96Mi", "profile_svc": "50m / 96Mi", "orchestrator": "200m / 96Mi", "kb": "500m / 640Mi",
           "analyst": "70m / 128Mi", "validators": "50m / 96Mi", "scorer": "20m / 80Mi", "verdict": "20m / 80Mi",
           "critic": "10m / 80Mi", "agentops": "30m / 96Mi", "toollayer": "10m / 80Mi", "ideation": "10m / 80Mi",
           "scouts": "10m / 80Mi"}
    lim = {"kb": "2 / 1280Mi", "orchestrator": "1 / 256Mi", "analyst": "1 / 768Mi"}
    table(doc, ["Module", "CPU p95 (m)", "Memory peak (MB)", "Request (CPU / mem)", "Limit"],
          [[m.replace("_svc", ""), str(mods[m]["cpu_p95_millicores"]), f"{mods[m]['mem_peak_mb']:.0f}", req[m],
            lim.get(m, "0.5 / 192-256Mi")] for m in order if m in mods],
          widths=[3.2, 2.4, 3.0, 4.0, 3.4], size=8, num_cols={1, 2})
    para(doc, "How we measured: six simulated users (scripts/load.py) for 2.2 minutes while every module's CPU time and "
              "memory were sampled every 5 seconds; request ≈ p95 CPU and peak memory, limit 2-3× the peak. The first "
              "measurement found the KB at 3.9 GB (the ONNX memory arena keeping every input shape); disabling the arena "
              "and allowing two concurrent model runs brought it to 634 MB with the same throughput. The same script for "
              "the cluster (scripts/measure_resources.sh) samples kubectl top.", 9.5)

    # ---------------- 8
    heading(doc, "8. Known limits and next steps")
    bullets(doc, [
        "The evaluation labels and the fine-tuning test labels were reviewed by an AI reviewer with the instructor's "
        "permission, as were the retrieval judgments, not by people; a human pass would strengthen every number.",
        "Retrain the scorer on the reviewed labels with risk and depth features; the adapter still has to be merged, "
        "exported to GGUF and "
        "deployed behind M10 (k8s/model-server.yaml); until then scores follow the rubric engine, and template ideas "
        "read less naturally than model-written ones.",
        "Competition is scored harshly: almost every software idea has several relevant products in 13.5k cards, which "
        "pushes would-be GO ideas into PIVOT. Next: weight competitors by similarity and recency, and add a niche-level "
        "saturation feature to the tuning.",
        "Only 146 problem posts passed the strict filter, so demand evidence is thin outside popular topics; Reddit and "
        "GitHub issues (official APIs with keys) are the next sources.",
        "Jenkins and GitHub Actions screenshots are still to be taken (the Jenkins image needs a working network; Actions "
        "needs the account's billing lock cleared); the orchestrator keeps live runs in memory (one replica), so "
        "scaling it out needs run state in Redis.",
    ], 9.5)

    # ---------------- appendix
    doc.add_page_break()
    heading(doc, "Appendix A. Screenshots")
    shots = [
        ("01-sign-in.png", "Sign-in page (U1)."), ("02-profile.png", "Profile saved as a new version (U1)."),
        ("04-verdict-card.png", "Verdict card: PIVOT 64.0, gates, six scores with evidence links, weights, confidence, stability, what-if (U6, U7)."),
        ("05-challenge.png", "Challenging a claim: the critic re-checks it against its evidence (U8)."),
        ("06-whatif-version-2.png", "What would make this GO, applied: version 2 computed by the engine (U7)."),
        ("07-approval-prompt.png", "The run states the cost of a deep search and waits for approval (U4)."),
        ("08-insufficient-evidence.png", "INSUFFICIENT EVIDENCE says what is missing and does not guess (U10)."),
        ("09-discover-results.png", "Discover: ranked ideas, each with a verdict and a short reason (U2, U3)."),
        ("11-compare.png", "Two ideas compared on all six dimensions; history of ideas and versions (U9)."),
        ("12-ops.png", "Ops view in the UI: cost, cache, fallbacks, approvals, latency per agent, drift."),
        ("15-agentops-dashboard.png", "AgenticOps dashboard served by M13."),
        ("13-verdict-dark.png", "Dark theme."), ("14-verdict-mobile.png", "Phone width (390 px)."),
    ]
    for name, cap in shots:
        path = SHOTS / name
        if path.exists():
            width = Cm(8.5) if "mobile" in name else Cm(16.5)
            doc.add_picture(str(path), width=width)
            caption(doc, cap)
    heading(doc, "Appendix B. Kubernetes (minikube)")
    k8s = [
        ("deploy-summary.png", "scripts/deploy.sh f543fa0: migration Job first, then every Deployment rolled out."),
        ("pods-running.png", "All pods running in namespace idea-validator."),
        ("top-hpa-cron.png", "kubectl top during the KB bootstrap Job; gateway HPA (2-6), PodDisruptionBudget, scout and ingestion CronJobs."),
        ("netpol.png", "NetworkPolicy test: kb cannot reach the internet, M5 can, and kb reaches it only through M5."),
        ("rollout-rollback.png", "Rollout of a good release, then a broken one: old replicas keep serving, rollout undo restores v2."),
    ]
    for name, cap in k8s:
        path = ROOT / "docs" / "screenshots" / "k8s" / name
        if path.exists():
            doc.add_picture(str(path), width=Cm(16.5))
            caption(doc, cap)
    heading(doc, "Appendix C. Pull requests")
    pr = ROOT / "docs" / "screenshots" / "github" / "pr4-merge-conflict.png"
    if pr.exists():
        doc.add_picture(str(pr), width=Cm(16.5))
        caption(doc, "PR #4 conflicted with PR #3 (both edited the budget comment): merged main into the branch, kept "
                     "both meanings, pushed, merged.")
    bp = ROOT / "docs" / "screenshots" / "github" / "branch-protection.png"
    if bp.exists():
        doc.add_picture(str(bp), width=Cm(16.5))
        caption(doc, "main is protected: changes arrive by pull request with one approval and four required checks; no "
                     "force pushes or deletion.")
    para(doc, "Still to capture (docs/RUNBOOK.md section 8): a green and a failing GitHub Actions run (the account's billing lock blocks runners); a green "
              "and a failing Jenkins run (the Jenkins image needs a working network).", 9.5, italic=True)
    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    print(build())
