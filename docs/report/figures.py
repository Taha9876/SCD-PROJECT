"""Figures for the report: architecture diagram and confusion matrices."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

INK = "#14213d"
MUTED = "#5b6577"
FILL = {"edge": "#e7eefd", "core": "#ffffff", "data": "#fff6e0", "agent": "#eaf6ec", "ops": "#f2ecfb", "risk": "#fde8e8"}


def box(ax, x, y, w, h, title, sub, kind):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                fc=FILL[kind], ec="#9aa7bd", lw=1.0))
    ax.text(x + w / 2, y + h * 0.63, title, ha="center", va="center", fontsize=8.2, fontweight="bold", color=INK)
    ax.text(x + w / 2, y + h * 0.3, sub, ha="center", va="center", fontsize=6.4, color=MUTED, wrap=True)
    return (x, y, w, h)


def arrow(ax, a, b, style="-|>", ls="-", color="#5b6577"):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle=style, mutation_scale=9, lw=0.9, ls=ls, color=color,
                                 shrinkA=2, shrinkB=2))


def architecture(path: Path) -> None:
    fig, ax = plt.subplots(figsize=(10.5, 6.4), dpi=200)
    ax.set_xlim(0, 21)
    ax.set_ylim(0, 13)
    ax.axis("off")
    ax.add_patch(FancyBboxPatch((2.95, 0.05), 17.85, 11.55, boxstyle="round,pad=0.02,rounding_size=0.2",
                                fc="none", ec="#b9c4d6", lw=1.0, ls="--"))
    ax.text(3.2, 11.25, "namespace idea-validator · one container per module", fontsize=7, color=MUTED)
    box(ax, 8.3, 11.9, 4.4, 0.95, "Student (browser)", "", "core")
    ui = box(ax, 8.0, 10.0, 5.0, 1.0, "M1 Web UI + API gateway", "nginx (UI) · FastAPI · JWT · rate limits · SSE", "edge")
    box(ax, 3.2, 8.1, 3.9, 1.15, "M2 Profile, session, cache", "Postgres app + Redis · Alembic", "data")
    m3 = box(ax, 8.0, 8.1, 5.0, 1.15, "M3 Orchestrator", "Discover / Validate state machines", "core")
    box(ax, 13.9, 8.1, 3.0, 1.15, "M12 Critic", "claims · rails · approval", "risk")
    box(ax, 17.3, 8.1, 3.3, 1.15, "M11 Verdict engine", "rules in ConfigMap · no LLM", "risk")
    m8 = box(ax, 3.2, 5.9, 3.6, 1.15, "M8 Idea agents", "Ideator · Gap Analyst · Skeptic", "agent")
    m7 = box(ax, 7.2, 5.9, 3.6, 1.15, "M7 Niche & trends", "k-means niches · trends · gaps", "data")
    m9 = box(ax, 11.2, 5.9, 4.0, 1.15, "M9 Validation agents", "4 scorers in parallel", "agent")
    box(ax, 15.7, 5.9, 4.9, 1.15, "M10 Scoring model", "fine-tuned → hosted → rubric engine", "agent")
    box(ax, 3.2, 3.8, 11.8, 1.15, "M6 Knowledge base (RAG)",
        "13,528 cards · 31,243 chunks · BM25 + exact vectors + RRF + cross-encoder · evidence ids", "data")
    box(ax, 15.8, 3.8, 4.8, 1.15, "M10t Fine-tuning (offline)", "318 examples · LoRA · GGUF", "ops")
    box(ax, 3.2, 2.0, 4.4, 1.1, "M5 Tool layer", "only exit: fetch + model calls", "edge")
    box(ax, 8.2, 2.0, 3.6, 1.1, "M4 Scouts", "HN · GitHub · YC (CronJobs)", "agent")
    box(ax, 12.4, 2.0, 3.8, 1.1, "M6i Ingestion", "dedupe · chunk · embed", "data")
    box(ax, 3.2, 0.25, 17.4, 0.95, "M13 AgenticOps", "traces from every module · budgets · registry · eval harness · drift · dashboard", "ops")
    box(ax, 0.15, 2.0, 2.55, 1.1, "Internet", "HN · GitHub · YC · LLM API", "core")
    box(ax, 0.15, 0.25, 2.55, 0.95, "M14 Platform", "Actions · Jenkins", "ops")

    def mid_bottom(b):
        return (b[0] + b[2] / 2, b[1])

    arrow(ax, (10.5, 11.9), (10.5, 11.0), style="<|-|>")
    arrow(ax, mid_bottom(ui), (10.5, 9.25), style="<|-|>")
    arrow(ax, (8.0, 8.7), (7.1, 8.7), style="<|-|>")
    arrow(ax, (13.0, 8.7), (13.9, 8.7), style="<|-|>")
    arrow(ax, (16.9, 8.7), (17.3, 8.7))
    for b in (m8, m7, m9):
        arrow(ax, mid_bottom(m3), (b[0] + b[2] / 2, b[1] + b[3]), style="<|-|>")
    arrow(ax, (15.2, 6.45), (15.7, 6.45))
    arrow(ax, (18.6, 7.05), (18.9, 8.1))
    for x in (5.0, 9.0, 13.2):
        arrow(ax, (x, 5.9), (x, 4.95), style="<|-|>")
    arrow(ax, (18.2, 4.95), (18.2, 5.9))
    arrow(ax, (8.2, 2.55), (7.6, 2.55), style="<|-|>")
    arrow(ax, (11.8, 2.55), (12.4, 2.55))
    arrow(ax, (14.3, 3.1), (14.3, 3.8))
    arrow(ax, (3.2, 2.55), (2.7, 2.55), style="<|-|>")
    arrow(ax, (2.7, 0.72), (3.2, 0.72))
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    architecture(Path(__file__).parent / "architecture.png")
