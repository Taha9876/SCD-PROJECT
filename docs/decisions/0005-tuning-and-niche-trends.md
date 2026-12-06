# 0005 Tune T_go only; measure niche trends as a share of all activity

**Status:** Accepted
**Context:** On the labelled set (32 ideas, draft labels) the starting thresholds gave agreement 0.516 and no false GO; most ideas people would call GO scored 64-68. Separately, the first trend statistics marked 19 of 60 niches "declining" because the current month was partial and GitHub search (sorted by stars) favours older repositories.
**Options:** Tuning: grid over T_go, T_no, floor and confidence cut with a false GO costing two points, ties to the starting values; or also re-weight presets. Trends: raw counts, or each niche's share of all activity over complete months, with rising/declining relative to the other niches.
**Decision:** T_go 70 → 67.5 (agreement 0.548, kappa 0.40, false GO still 0); weights unchanged. Trends use shares over the last 12 complete months; rising = top fifth of growth (and at least +15 %), declining = bottom fifth.
**Why:** The smallest change that improved agreement without a false GO, and a trend measure that is not moved by how the data was collected (now 12 rising, 24 flat, 10 saturated, 12 declining).
**Cost:** 32 labels are few; the tuned value must be re-checked when both members have labelled the set independently.
**AI use:** Drafted by AI; the labels are drafts until the members relabel them.
