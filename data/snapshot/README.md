# Card snapshot

`raw_items.jsonl.gz`: the 13,750 raw items the scouts fetched on 2026-12-04/05
(Hacker News Search API, GitHub REST search, the yc-oss YC directory dataset)
that passed normalisation. Items the rules dropped (hiring threads, career
questions, awesome-lists, repositories without a description) are not kept.

Loading it rebuilds the same knowledge base, so the system never depends on a
website being up:

    python -m ingestion snapshot-import data/snapshot/raw_items.jsonl.gz
    python -m ingestion run          # 13,528 cards, ~31k chunks (embedding takes a few minutes on CPU)
    curl -X POST http://analyst:8000/recompute

Each line keeps only public fields a card needs (name, public text, public
URL, counts and dates); no user names or private data.
