"""Text helpers shared by retrieval, the critic and the agents."""

from __future__ import annotations

import hashlib
import re
import unicodedata

STOPWORDS = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could", "do", "does", "for", "from", "has", "have", "how", "i", "if", "in", "into", "is", "it", "its", "just", "like", "me", "more", "most", "my", "no", "not", "of", "on", "or", "our", "out", "so", "some", "such", "than", "that", "the", "their", "them", "then", "there", "these", "they", "this", "to", "too", "up", "us", "use", "used", "using", "via", "was", "we", "were", "what", "when", "where", "which", "who", "why", "will", "with", "would", "you", "your", "yours", "about", "any", "all", "also", "am", "been", "being", "both", "each", "few", "get", "got", "had", "he", "her", "here", "hers", "him", "his", "into", "me", "mine", "much", "must", "nor", "off", "once", "only", "other", "ours", "over", "own", "same", "she", "should", "until", "very", "while", "whom", "yet", "show", "ask", "hn", "tell", "launch", "new", "app", "tool", "tools"]
)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#.\-]*[a-z0-9+#]|[a-z0-9]")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", text).strip()


def _stem(token: str) -> str:
    # Light suffix stripping: enough to join "invoices"/"invoice" and
    # "tracking"/"track" without a stemming library.
    n = len(token)
    if token.endswith("ies") and n >= 5:
        return token[:-3] + "y"
    if token.endswith(("sses", "shes", "ches", "xes", "zes")) and n >= 5:
        return token[:-2]
    if token.endswith("ing") and n >= 6:
        return token[:-3]
    if token.endswith("ed") and n >= 5 and not token.endswith("eed"):
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")) and n >= 4:
        return token[:-1]
    return token


def tokenize(text: str, *, keep_stopwords: bool = False, stem: bool = True) -> list[str]:
    tokens = _TOKEN_RE.findall(normalize(text).lower())
    out = []
    for tok in tokens:
        tok = tok.strip(".-")
        if not tok or (not keep_stopwords and tok in STOPWORDS):
            continue
        out.append(_stem(tok) if stem else tok)
    return out


def content_words(text: str) -> set[str]:
    return {t for t in tokenize(text) if len(t) > 2 and not t.isdigit()}


def overlap(claim: str, evidence: str) -> float:
    """Share of the claim's content words that also appear in the evidence."""
    cw = content_words(claim)
    if not cw:
        return 0.0
    return len(cw & content_words(evidence)) / len(cw)


def jaccard(a: str, b: str) -> float:
    sa, sb = content_words(a), content_words(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def truncate(text: str, limit: int) -> str:
    text = normalize(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", normalize(text))
    return [p.strip() for p in parts if len(p.strip()) > 2]


def stable_id(prefix: str, *parts: str, length: int = 10) -> str:
    digest = hashlib.sha1("\x1f".join(p.strip().lower() for p in parts).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:length]}"


_TRACKING = re.compile(r"^(utm_.*|ref|source|via|fbclid|gclid|mc_cid|mc_eid)$")
SHARED_HOSTS = frozenset({
    "github.com", "gitlab.com", "youtube.com", "youtu.be", "apps.apple.com", "play.google.com", "twitter.com",
    "x.com", "medium.com", "substack.com", "news.ycombinator.com", "linkedin.com", "reddit.com",
    "producthunt.com", "docs.google.com", "drive.google.com", "chrome.google.com", "chromewebstore.google.com",
    "ycombinator.com", "notion.so", "loom.com", "vimeo.com",
})


def canonical_url(url: str) -> str:
    """Lower-case host and path, no scheme or www, no fragment, tracking params removed."""
    url = (url or "").strip()
    url = re.sub(r"^https?://", "", url, flags=re.I)
    url = re.sub(r"^www\.", "", url, flags=re.I)
    url = url.split("#", 1)[0]
    path, _, query = url.partition("?")
    path = path.lower().rstrip("/")
    params = sorted(
        p for p in query.split("&") if p and "=" in p and not _TRACKING.match(p.split("=", 1)[0].lower())
    )
    return path + ("?" + "&".join(params) if params else "")


def is_specific_url(canon: str) -> bool:
    """False for a bare shared host such as "github.com" that many products link to."""
    host, _, rest = canon.partition("/")
    return bool(canon) and (host not in SHARED_HOSTS or bool(rest))


def domain_of(url: str) -> str:
    return canonical_url(url).split("?", 1)[0].split("/", 1)[0]


def normalize_name(name: str) -> str:
    name = normalize(name).lower()
    name = re.sub(r"^(show hn|launch hn|ask hn)\s*[:\-–]\s*", "", name)
    name = re.sub(r"\(yc [a-z]\d+\)", "", name)
    return re.sub(r"[^a-z0-9]+", "", name)
