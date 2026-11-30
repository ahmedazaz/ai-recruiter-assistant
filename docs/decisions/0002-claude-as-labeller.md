# ADR 0002: Claude labels the benchmark

- **Status:** Accepted
- **Date:** 2026-11-30
- **Phase:** 3
- **Changes:** brief Q2, Q10 and Q11

## Context

The plan (Q2, Q10) was for a person to label all 150 (CV, job) pairs blind, with a friend
labelling 20–30 pairs for agreement. In the calibration round (9 practice pairs) the primary
reviewer applied the rubric correctly, but often missed evidence that sat in experience bullets
and ticked skills that only appeared in the skills list. Labelling 150 pairs by hand at that
level of care was not realistic in the time available, and no second reviewer was available.

## Decision

Claude labels all 150 pairs, using the same procedure the human labelling tool enforces:

1. One verdict per requirement (`met` / `not_met` / `unknown`) in
   `eval/labels/claude/Cxxx.yaml`.
2. Every `met` verdict quotes the CV. `eval/claude_labels.py` checks each quote against the text
   extracted from the rendered PDF/DOCX, the same way the system will read it.
3. The rubric (`eval/labels/RUBRIC.md` §1, `label_tool.suggest_label`) computes the allowed label
   range from the verdicts. A label outside that range needs a written note.
4. The result is `eval/labels/labels_claude.csv`. This is the ground truth for Phase 3 onwards.

The dev/test split (20 / 30 CVs) is unchanged.

### Reading rules applied

Approved by the project owner before labelling:
- "Present" in a CV means November 2026.
- A candidate from a different specialisation gets 0. An adjacent background gets 1 (for example,
  an ML engineer who builds Python services with Docker gets 1 for J2; one without services gets 0).
- Excel listed in the skills section counts for J3 P4 (preferred).
- SQL that is only listed in the skills section is `unknown` for a required item.

Applied by Claude during labelling, without prior approval:
- A quantitative degree (finance, industrial engineering, actuarial science, MIS) counts as a
  related field for J3. General business administration does not.
- Economics is not a related field for J1 R8.
- Mathematics is not CS-related for J2 R7.

### Comparison with the generator's intended labels

| Measure | Result |
|---|---|
| Exact match | 141 / 150 |
| Off by one | 9 |
| Off by two or more | 0 |
| Quadratic weighted kappa | 0.971 |

The 9 disagreements were reviewed by the project owner and kept as Claude labelled them:
- Keyword-stuffed CVs whose real experience is in another field: Claude 0, intended 1
  (C019×J1, C021×J3, C022×J1, C048×J2).
- ML engineers applying for J3: Claude 0, intended 1 (C017×J3, C031×J3).
- An ML engineer with containerised Python services applying for J2: Claude 1, intended 0 (C041×J2).
- One preferred item decides 3 vs 2: Claude 3, intended 2. C006×J2 (an accounting platform with
  bank feeds counted as fintech) and C025×J3 (an Azure SQL warehouse counted as a cloud data
  warehouse, because the JD names BigQuery and Snowflake only as examples).

## Alternatives considered

- **Human labels for all 150 pairs (original plan).** Independent of the generator, but too slow,
  and the calibration round showed missed evidence.
- **A different LLM as labeller (the old Q2 fallback).** More independent from the generator, but
  the local models (4B–8B) are much weaker at reading CVs carefully, and a hosted model from
  another vendor would mean sending data out and adding another dependency.
- **Intended labels from the generator's specs.** No labelling work, but they describe what the
  CV was meant to show, not what the rendered CV actually says.

## Limitations

These must be reported with every result:
- **Same model family.** Claude wrote the CV specs, the CVs and the intended labels, and also
  labelled them. The kappa of 0.971 shows that Claude is consistent with itself. It is **not**
  evidence that the labels are correct, and shared blind spots will not show up in it.
- **No independent human agreement score.** The Q2 target (kappa > 0.6 between two reviewers) was
  not measured.
- **Not fully blind.** During the session Claude saw one CV spec (C020) and the calibration key
  before labelling. The calibration CVs (P001–P009) are not part of the benchmark.
- The owner's practice labels (`eval/labels/calibration/labels_primary.csv`) are kept out of the
  benchmark and are not committed.
- The pipeline under evaluation uses Qwen and bge-m3, not Claude, so the labeller and the system
  are different models. The risk above is about the labels, not about leakage into the system.

## Consequences

- Phase 3 can be closed once the dataset is frozen as `dataset-v1`.
- If a person later labels a sample (for example 20–30 test pairs), their agreement with
  `labels_claude.csv` should be reported, and it would replace the self-consistency number above
  as the main quality signal for the labels.
