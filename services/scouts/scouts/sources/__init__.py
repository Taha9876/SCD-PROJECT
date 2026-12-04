from .github import GitHubSource
from .hn import HackerNewsSource
from .yc import YCSource

SOURCES = {"hn": HackerNewsSource, "github": GitHubSource, "yc": YCSource}

__all__ = ["SOURCES", "GitHubSource", "HackerNewsSource", "YCSource"]
