"""initial application schema (users, profiles, ideas, versions, verdicts, runs)

Revision ID: 0001
Revises:
Create Date: 2026-12-04
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("hash", sa.String(100), nullable=False),
        sa.Column("created_at", TS),
    )
    op.create_index("ix_users_email", "users", ["email"])
    op.create_table(
        "profiles",
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("skills", sa.JSON), sa.Column("hours", sa.Float), sa.Column("weeks", sa.Float),
        sa.Column("team", sa.Integer), sa.Column("compute", sa.String(20)), sa.Column("goal", sa.String(20)),
        sa.Column("interests", sa.JSON), sa.Column("learning_goals", sa.JSON),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"), sa.Column("updated_at", TS),
    )
    op.create_table(
        "ideas",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False), sa.Column("source", sa.String(20)),
        sa.Column("created_at", TS),
    )
    op.create_index("ix_ideas_user_id", "ideas", ["user_id"])
    op.create_table(
        "idea_versions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("idea_id", sa.String(40), sa.ForeignKey("ideas.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False), sa.Column("text", sa.JSON, nullable=False),
        sa.Column("change_note", sa.Text), sa.Column("created_at", TS),
        sa.UniqueConstraint("idea_id", "version", name="uq_idea_version"),
    )
    op.create_index("ix_idea_versions_idea_id", "idea_versions", ["idea_id"])
    op.create_table(
        "verdicts",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("version_id", sa.Integer, sa.ForeignKey("idea_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", sa.String(40)), sa.Column("stage", sa.String(20)),
        sa.Column("verdict", sa.String(30), nullable=False), sa.Column("stability", sa.String(20)),
        sa.Column("score", sa.Float), sa.Column("confidence", sa.Float), sa.Column("body", sa.JSON, nullable=False),
        sa.Column("created_at", TS),
    )
    op.create_index("ix_verdicts_version_id", "verdicts", ["version_id"])
    op.create_index("ix_verdicts_run_id", "verdicts", ["run_id"])
    op.create_index("ix_verdicts_verdict", "verdicts", ["verdict"])
    op.create_index("ix_verdicts_created_at", "verdicts", ["created_at"])
    op.create_table(
        "dimension_scores",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("verdict_id", sa.Integer, sa.ForeignKey("verdicts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("dimension", sa.String(30), nullable=False), sa.Column("score", sa.Float),
        sa.Column("conf", sa.Float), sa.Column("evidence", sa.JSON),
    )
    op.create_index("ix_dimension_scores_verdict_id", "dimension_scores", ["verdict_id"])
    op.create_table(
        "runs",
        sa.Column("id", sa.String(40), primary_key=True), sa.Column("user_id", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(20)), sa.Column("status", sa.String(30)), sa.Column("idea_id", sa.String(40)),
        sa.Column("summary", sa.JSON), sa.Column("cost_usd", sa.Float),
        sa.Column("created_at", TS), sa.Column("updated_at", TS),
    )
    op.create_index("ix_runs_user_id", "runs", ["user_id"])
    op.create_table(
        "approvals",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(40), nullable=False), sa.Column("action", sa.String(60)),
        sa.Column("decision", sa.String(20)), sa.Column("estimate_usd", sa.Float), sa.Column("created_at", TS),
    )
    op.create_index("ix_approvals_run_id", "approvals", ["run_id"])
    op.create_table(
        "traces_index",
        sa.Column("run_id", sa.String(40), primary_key=True), sa.Column("cost", sa.Float),
        sa.Column("latency", sa.Float), sa.Column("status", sa.String(30)), sa.Column("steps", sa.Integer),
        sa.Column("created_at", TS),
    )
    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("idea_id", sa.String(40), sa.ForeignKey("ideas.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turns", sa.JSON),
    )
    op.create_index("ix_conversations_idea_id", "conversations", ["idea_id"])


def downgrade() -> None:
    for table in ("conversations", "traces_index", "approvals", "runs", "dimension_scores", "verdicts",
                  "idea_versions", "ideas", "profiles", "users"):
        op.drop_table(table)
