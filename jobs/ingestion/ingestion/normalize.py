"""Turn one raw item from a source into a card draft (or a reason to drop it)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ideagate_common.text import canonical_url, is_specific_url, normalize, truncate

# A problem post must ask for a tool or describe a workflow problem, not a
# career question or a discussion prompt (checked on the title).
TOOLS = r"(tool|app|apps|service|software|library|platform|solution|extension|plugin|product|saas|site|website|way)s?"
PAIN = re.compile(
    rf"\b(is there (a|an|any)( good| simple| free| open[- ]source| self[- ]hosted)? {TOOLS}|"
    rf"(an? |any )?alternatives? (to|for)|"
    r"how do (you|i|people|teams|companies) (track|manage|organi[sz]e|handle|automate|keep track|monitor|deal with|"
    r"find|share|sync|back ?up|store|plan|schedule|budget|test|deploy|search|collaborate|document|measure|learn|"
    r"chase|collect|get paid|avoid|prevent|remember|stay on top of|keep up with|choose|compare)|"
    rf"what {TOOLS} do (you|people) use|what do you use (to|for)|"
    rf"looking for (a|an|any)( good)? {TOOLS}|"
    rf"any (good )?{TOOLS} (for|to|that)|"
    r"wish there (was|were)|why is there no|tired of|frustrat\w*|struggl\w* (with|to)|pain (point|in the)|"
    rf"recommend(ations?)? (for )?(a|an)? ?{TOOLS}|"
    r"what('s| is) (the |a )?(best|standard|easiest|simplest|recommended|cheapest) (way|method|tool|approach|setup|"
    r"stack|practice|option)s? (to|for)|"
    r"what do (you|people|teams) use (for|to|these days)|"
    r"how (to|do you|do i|can i|should i) (set up|get rid of|convert|turn|automate|migrate|replace|reduce|cut|"
    r"avoid|stop|fix|self[- ]host|host|run)|"
    r"cost (me|us) \$)",
    re.I,
)
NOT_PAIN = re.compile(
    r"\b(who is hiring|who wants to be hired|freelancer\? seeking|seeking freelancer|what are you working on|"
    r"hiring|resume|salary|visa|layoffs?|interview|job offer|unemploy\w*|career|best thing you read|"
    r"what are you reading|books? (on|about|to read)|reading list|burn ?out|mental health|give back|tell hn|"
    r"my job|get a job|job search|"
    r"should i (quit|learn|move|take)|advice on (my|life))\b",
    re.I,
)
NOT_PRODUCT_REPO = re.compile(r"^(awesome[-_]|.*[-_]list$|.*interview|.*roadmap|.*tutorial|.*course|.*book)", re.I)


@dataclass
class CardDraft:
    name: str
    summary: str
    kind: str
    source: str
    platform_url: str
    product_url: str
    published_at: datetime | None
    text: str = ""
    problem: str = ""
    customer: str = ""
    niche_tags: list[str] = field(default_factory=list)
    stage: str = "unknown"
    funding_usd: float | None = None
    signals: dict[str, float] = field(default_factory=dict)
    aliases: list[str] = field(default_factory=list)


class Dropped(Exception):
    pass


def _ts(value: Any) -> datetime | None:
    if value in (None, "", 0):
        return None
    if isinstance(value, int | float):
        return datetime.fromtimestamp(float(value), UTC)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _strip_html(text: str) -> str:
    text = re.sub(r"<p>|<br\s*/?>", "\n", text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&#x27;", "'").replace("&quot;", '"').replace("&amp;", "&").replace("&#x2F;", "/")
    text = text.replace("&gt;", ">").replace("&lt;", "<")
    return normalize(text)


def _split_title(title: str) -> tuple[str, str]:
    title = re.sub(r"^(show hn|launch hn|ask hn)\s*[:\-–]\s*", "", normalize(title), flags=re.I)
    title = re.sub(r"\s*\(YC [A-Z]\d+\)", "", title)
    for sep in (" – ", " — ", " - ", ": ", " | "):
        if sep in title:
            name, rest = title.split(sep, 1)
            if 1 <= len(name.split()) <= 6:
                return name.strip(), rest.strip()
    return title, title


def _customer_from_yc(payload: dict[str, Any]) -> str:
    industry = (payload.get("industry") or "").lower()
    sub = payload.get("subindustry") or ""
    if industry.startswith("b2b"):
        return "businesses" + (f" ({sub.split('->')[-1].strip()})" if sub else "")
    if industry.startswith("consumer"):
        return "consumers"
    if industry.startswith("healthcare"):
        return "patients and healthcare providers"
    if industry.startswith("education"):
        return "students and educators"
    if industry.startswith("fintech"):
        return "people and businesses managing money"
    if industry.startswith("government"):
        return "public sector"
    return industry or ""


def from_yc(payload: dict[str, Any], url: str) -> CardDraft:
    name = normalize(payload.get("name") or "")
    one_liner = normalize(payload.get("one_liner") or "")
    if not name or not (one_liner or payload.get("long_description")):
        raise Dropped("no name or description")
    tags = [t.lower() for t in (payload.get("industries") or []) + (payload.get("tags") or []) if t]
    status = (payload.get("status") or "unknown").lower()
    website = payload.get("website") or ""
    return CardDraft(
        name=name,
        summary=one_liner or truncate(payload.get("long_description") or "", 200),
        kind="product",
        source="ycombinator",
        platform_url=url,
        product_url=website or url,
        published_at=_ts(payload.get("launched_at")),
        text=normalize(payload.get("long_description") or ""),
        customer=_customer_from_yc(payload),
        niche_tags=list(dict.fromkeys(tags))[:10],
        stage=f"{status}/{(payload.get('stage') or 'unknown').lower()}",
        signals={
            "team_size": float(payload.get("team_size") or 0),
            "active": 1.0 if status == "active" else 0.0,
            "top_company": 1.0 if payload.get("top_company") else 0.0,
            "funded": 1.0,
        },
        aliases=[a for a in (website, url) if a],
    )


def from_hn(payload: dict[str, Any], url: str) -> CardDraft:
    tags = payload.get("tags") or []
    title = payload.get("title") or ""
    text = _strip_html(payload.get("text") or "")
    points = float(payload.get("points") or 0)
    comments = float(payload.get("num_comments") or 0)
    published = _ts(payload.get("created_at_i"))
    if "ask_hn" in tags:
        if NOT_PAIN.search(title) or not PAIN.search(title):
            raise Dropped("Ask HN post is not a problem statement")
        clean = re.sub(r"^ask hn\s*[:\-–]\s*", "", normalize(title), flags=re.I)
        return CardDraft(
            name=truncate(clean, 120), summary=clean, kind="complaint", source="hackernews",
            platform_url=url, product_url=url, published_at=published, text=text,
            problem=truncate(f"{clean} {text}", 600), signals={"points": points, "comments": comments},
            aliases=[url],
        )
    name, summary = _split_title(title)
    if len(name) < 2:
        raise Dropped("no product name")
    product = payload.get("url") or url
    return CardDraft(
        name=truncate(name, 120), summary=summary, kind="product", source="hackernews",
        platform_url=url, product_url=product, published_at=published, text=text,
        signals={"points": points, "comments": comments}, aliases=[a for a in (product, url) if a],
    )


def from_github(payload: dict[str, Any], url: str) -> CardDraft:
    name = payload.get("name") or ""
    desc = normalize(payload.get("description") or "")
    if not desc or len(desc) < 12:
        raise Dropped("repository without a description")
    if NOT_PRODUCT_REPO.match(name) or "awesome-list" in (payload.get("topics") or []):
        raise Dropped("list or learning repository, not a product")
    homepage = payload.get("homepage") or ""
    topics = [t.lower() for t in payload.get("topics") or []]
    return CardDraft(
        name=name, summary=desc, kind="repo", source="github", platform_url=url,
        product_url=homepage if homepage.startswith("http") else url,
        published_at=_ts(payload.get("created_at")),
        text=f"{desc} Topics: {', '.join(topics)}. Language: {payload.get('language') or 'n/a'}.",
        niche_tags=topics[:10], stage="open-source",
        signals={
            "stars": float(payload.get("stars") or 0), "forks": float(payload.get("forks") or 0),
            "open_issues": float(payload.get("open_issues") or 0),
            "pushed_days_ago": _days_since(payload.get("pushed_at")),
        },
        aliases=[a for a in (homepage, url) if a and a.startswith("http")],
    )


def _days_since(value: Any) -> float:
    ts = _ts(value)
    return round((datetime.now(UTC) - ts).days, 0) if ts else -1.0


NORMALIZERS = {"ycombinator": from_yc, "hackernews": from_hn, "github": from_github}


def normalize_raw(source: str, payload: dict[str, Any], url: str) -> CardDraft:
    fn = NORMALIZERS.get(source)
    if fn is None:
        raise Dropped(f"no normaliser for source {source}")
    draft = fn(payload, url)
    draft.aliases = list(dict.fromkeys(c for a in draft.aliases if is_specific_url(c := canonical_url(a))))
    return draft
