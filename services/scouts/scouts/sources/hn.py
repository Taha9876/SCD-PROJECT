"""Hacker News through the official HN Search API (Algolia).

Show HN posts are launches (products); Ask HN posts are where people state
problems and ask for tools (pain evidence). Bulk mode walks monthly windows
so every month gets its own page and the niche time series stays even.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..base import FetchFailed, PageBudget, RawItemOut, fetch_json

API = "https://hn.algolia.com/api/v1"
FIELDS = "objectID,title,url,points,num_comments,story_text,created_at_i,_tags"


def _item(hit: dict) -> RawItemOut | None:
    if not hit.get("objectID") or not hit.get("title"):
        return None
    tags = [t for t in hit.get("_tags", []) if t in {"show_hn", "ask_hn", "story", "launch_hn"}]
    payload = {
        "id": hit["objectID"], "title": hit["title"], "url": hit.get("url") or "",
        "points": hit.get("points") or 0, "num_comments": hit.get("num_comments") or 0,
        "text": (hit.get("story_text") or "")[:3000], "created_at_i": hit.get("created_at_i"), "tags": tags,
    }
    return RawItemOut("hackernews", str(hit["objectID"]),
                      f"https://news.ycombinator.com/item?id={hit['objectID']}", payload)


class HackerNewsSource:
    name = "hn"

    def __init__(self, months: int = 24, show_min_points: int = 15, ask_min_points: int = 8) -> None:
        self.months = months
        self.show_min_points = show_min_points
        self.ask_min_points = ask_min_points

    def _windows(self) -> list[tuple[int, int]]:
        end = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        out = []
        for _ in range(self.months):
            start = (end - timedelta(days=1)).replace(day=1)
            out.append((int(start.timestamp()), int(end.timestamp())))
            end = start
        return out

    async def bulk(self, budget: PageBudget) -> list[RawItemOut]:
        items: list[RawItemOut] = []
        errors: list[str] = []
        for tag, min_points in (("show_hn", self.show_min_points), ("ask_hn", self.ask_min_points)):
            for start, end in self._windows():
                if not budget.take():
                    return items
                params = {
                    "tags": tag, "hitsPerPage": 1000, "attributesToRetrieve": FIELDS, "attributesToHighlight": "",
                    "numericFilters": f"points>={min_points},created_at_i>={start},created_at_i<{end}",
                }
                try:
                    data = await fetch_json(f"{API}/search_by_date", params, purpose="hn_bulk")
                except FetchFailed as exc:  # one bad month must not lose the rest
                    errors.append(str(exc))
                    continue
                items += [i for h in (data or {}).get("hits", []) if (i := _item(h))]
        if errors and not items:
            raise FetchFailed("; ".join(errors[:3]))
        return items

    async def search(self, query: str, budget: PageBudget, limit: int = 30) -> list[RawItemOut]:
        items: list[RawItemOut] = []
        for tag in ("show_hn", "ask_hn", "story"):
            if not budget.take():
                break
            params = {"query": query, "tags": tag, "hitsPerPage": limit, "attributesToRetrieve": FIELDS,
                      "attributesToHighlight": "", "numericFilters": "points>=3"}
            data = await fetch_json(f"{API}/search", params, purpose="hn_search")
            items += [i for h in (data or {}).get("hits", []) if (i := _item(h))]
        return items
