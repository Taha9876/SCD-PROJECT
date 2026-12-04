"""The YC company directory through the open yc-oss dataset.

One file (rebuilt daily from YC's public directory) lists every launched
company with its one-liner, description, industry, batch and status.
"""

from __future__ import annotations

from ideagate_common.text import content_words

from ..base import PageBudget, RawItemOut, fetch_json

ALL = "https://yc-oss.github.io/api/companies/all.json"
KEEP = ("id", "name", "slug", "website", "one_liner", "industry", "subindustry", "industries", "tags",
        "batch", "status", "team_size", "launched_at", "stage", "regions", "isHiring", "top_company")


def _item(company: dict) -> RawItemOut | None:
    if not company.get("id") or not company.get("name"):
        return None
    payload = {k: company.get(k) for k in KEEP}
    payload["long_description"] = (company.get("long_description") or "")[:1500]
    url = f"https://www.ycombinator.com/companies/{company.get('slug') or company['id']}"
    return RawItemOut("ycombinator", str(company["id"]), url, payload)


class YCSource:
    name = "yc"

    async def _all(self, budget: PageBudget) -> list[dict]:
        if not budget.take():
            return []
        data = await fetch_json(ALL, purpose="yc_bulk", max_bytes=20_000_000)
        return data if isinstance(data, list) else []

    async def bulk(self, budget: PageBudget) -> list[RawItemOut]:
        return [it for c in await self._all(budget) if (it := _item(c))]

    async def search(self, query: str, budget: PageBudget, limit: int = 30) -> list[RawItemOut]:
        # The directory is one cached file; matching happens here, not upstream.
        words = content_words(query)
        scored = []
        for company in await self._all(budget):
            text = " ".join(str(company.get(k) or "") for k in ("name", "one_liner", "long_description", "industry"))
            hits = len(words & content_words(text))
            if hits >= max(1, len(words) // 2):
                scored.append((hits, company))
        scored.sort(key=lambda x: (-x[0], str(x[1].get("name"))))
        return [it for _, c in scored[:limit] if (it := _item(c))]
