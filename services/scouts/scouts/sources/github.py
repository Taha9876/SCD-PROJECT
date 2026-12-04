"""GitHub through the official REST search API.

Open-source projects are competitors and show what is being built (supply).
Unauthenticated search allows 10 requests a minute; M5 enforces 9.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..base import FetchFailed, PageBudget, RawItemOut, fetch_json

API = "https://api.github.com/search/repositories"

TOPICS = [
    "saas", "productivity", "developer-tools", "self-hosted", "llm", "ai-agents", "education", "fintech",
    "healthcare", "automation", "analytics", "no-code", "chrome-extension", "devops", "security",
    "e-commerce", "data-visualization", "note-taking", "personal-finance", "accessibility", "open-data",
    "climate", "mobile-app", "game-development", "privacy", "rag", "observability", "hr",
]


def _item(repo: dict) -> RawItemOut | None:
    if not repo.get("id") or repo.get("fork") or repo.get("archived"):
        return None
    payload = {
        "id": repo["id"], "full_name": repo.get("full_name", ""), "name": repo.get("name", ""),
        "description": (repo.get("description") or "")[:600], "homepage": repo.get("homepage") or "",
        "stars": repo.get("stargazers_count", 0), "forks": repo.get("forks_count", 0),
        "open_issues": repo.get("open_issues_count", 0), "topics": repo.get("topics", [])[:12],
        "language": repo.get("language") or "", "created_at": repo.get("created_at"),
        "pushed_at": repo.get("pushed_at"), "license": (repo.get("license") or {}).get("spdx_id"),
    }
    return RawItemOut("github", str(repo["id"]), repo.get("html_url", ""), payload)


class GitHubSource:
    name = "github"

    def __init__(self, topics: list[str] | None = None, min_stars: int = 50, pages_per_topic: int = 1) -> None:
        self.topics = topics or TOPICS
        self.min_stars = min_stars
        self.pages_per_topic = pages_per_topic

    async def bulk(self, budget: PageBudget) -> list[RawItemOut]:
        since = (datetime.now(UTC) - timedelta(days=730)).date().isoformat()
        items: dict[str, RawItemOut] = {}
        errors = []
        for topic in self.topics:
            for page in range(1, self.pages_per_topic + 1):
                if not budget.take():
                    return list(items.values())
                params = {"q": f"topic:{topic} stars:>={self.min_stars} created:>={since}",
                          "sort": "stars", "order": "desc", "per_page": 100, "page": page}
                try:
                    data = await fetch_json(API, params, purpose="github_bulk")
                except FetchFailed as exc:
                    errors.append(str(exc))
                    break
                for repo in (data or {}).get("items", []):
                    if (it := _item(repo)) is not None:
                        items[it.id] = it
        if errors and not items:
            raise FetchFailed("; ".join(errors[:3]))
        return list(items.values())

    async def search(self, query: str, budget: PageBudget, limit: int = 30) -> list[RawItemOut]:
        if not budget.take():
            return []
        params = {"q": f"{query} stars:>=5", "sort": "stars", "order": "desc", "per_page": min(limit, 50)}
        data = await fetch_json(API, params, purpose="github_search")
        return [it for repo in (data or {}).get("items", []) if (it := _item(repo))]
