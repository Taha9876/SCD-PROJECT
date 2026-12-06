# 0001 The verdict comes from code; models only score with evidence

**Status:** Accepted
**Context:** The description requires the language model never to output the verdict, and the verdict to be explainable, repeatable and testable. LLM judges drift unless the rubric is locked and evidence is required.
**Options:** (1) ask a model for the verdict; (2) model scores, model combines them; (3) model scores with evidence ids, a deterministic engine (M11) applies gates, weights, thresholds, sensitivity and what-if.
**Decision:** (3). Scores carry evidence ids and a versioned rubric id; M11 is plain Python with its rules in the `verdict-config` ConfigMap. A model's score may move the rubric engine's computed score by at most 1.5 points (guard band), and an output citing an id that is not in its evidence is rejected, retried once, then replaced by the rubric engine.
**Why:** Same input gives the same verdict (unit test `test_same_input_same_output`); the worked example of description 5.4 is reproduced exactly (70.5 GO, 69.87 after the Feasibility −20 % run, 73.5 stable GO after Competition +1). Replaying a stored run gives the same verdict.
**Cost:** The engine cannot use judgment outside its rules; borderline ideas are reported as BORDERLINE instead of being decided by a model.
**AI use:** Drafted by AI; the gate order, guard band and tests were checked against the description by us.
