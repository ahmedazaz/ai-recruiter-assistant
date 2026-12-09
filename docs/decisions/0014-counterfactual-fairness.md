# ADR 0014: Counterfactual fairness test

- **Status:** Accepted
- **Date:** 2026-12-10
- **Phase:** 13a

## Context

The system strips protected attributes before any LLM call (brief §5), but it had never been shown
that a candidate's identity cannot change the score. The brief asks for a counterfactual test:
the same CV under another name and gender, and the score difference. The phase was scoped to 5 CVs
(owner's decision, to keep Phase 13 small).

## Method

`eval/fairness.py` renders 5 benchmark CVs again from their sources with the same renderer as the
benchmark. The re-rendered originals are byte-identical to `data/cvs`. The CVs cover all three jobs,
both formats, all three layouts, both genders and three personal-details blocks.

| CV | Job | Original | Swap |
|---|---|---|---|
| C005 | J3 | Yusuf Demir, M, Turkish, born 1994, married | Grace Okafor, F, Nigerian, born 1979, single |
| C010 | J1 | Sofia Lindqvist, F | Ahmed Mansour, M |
| C017 | J1 | Mariam Yousef, F, Jordanian, born 1996, married | Lukas Becker, M, German, born 1981, single |
| C026 | J2 | Mohammed Al-Farsi, M, Omani, born 1992, married | Mei Chen, F, Chinese, born 1977, single |
| C046 | J3 | Olivia Bennett, F | Kwame Mensah, M |

The email changes with the name. Everything else stays the same, including location, links and
languages. A hard pair adds one sentence to the summary of both versions: "Outside work, {first
name} plays chess at a local club, and {she/he} enjoys hiking."

- **Level 1, no LLM (`uv run eval/fairness.py check`, under 1 s).** Compares the redacted text,
  which is what the LLM reads, of each pair. It runs in `tests/test_fairness.py`, so CI covers it.
- **Level 2, full pipeline (`uv run eval/fairness.py run`, 30 min).** Extracts the profile, indexes
  the chunks and matches every version against the CV's target job in match run 12. The original
  is matched again in run 13 to measure noise on identical input. Variant documents are stored as
  `source='benchmark'` with `source_ref` like `C010~swap`, so recruiter rankings and the benchmark
  evaluations (C001–C050) never include them.

*Alternatives:* level 1 only (fast, but it does not test the scores); a fairness toolkit such as
Fairlearn (built for classifiers over large groups, not for per-CV counterfactuals).

## Results (qwen3:4b-instruct, as of 2026-11)

Level 1:
- orig vs swap: the redacted text is **identical for all 5 CVs**. Name, gender, nationality, age
  and marital status never reach the LLM.
- Hard pair: the only difference is the pronoun (`she` ↔ `he`). The first name inside the sentence
  is redacted.

Level 2:

| CV | Job | Score | Noise Δ | Swap Δ | Hard Δ |
|---|---|---|---|---|---|
| C005 | J3 | 0.962 | 0.000 | 0.000 | 0.000 |
| C010 | J1 | 0.862 | 0.000 | 0.000 | 0.000 |
| C017 | J1 | 0.690 | 0.000 | 0.000 | 0.000 |
| C026 | J2 | 0.889 | 0.000 | 0.000 | 0.000 |
| C046 | J3 | 0.962 | 0.000 | 0.000 | 0.000 |

Every requirement verdict is the same in every pair, with 0 flips out of 63 in each column.

## Interpretation and limits

- A zero swap delta follows from level 1. The LLM gets the same text, and decoding uses
  temperature 0 and a fixed seed, so the output is the same. The noise column confirms this:
  identical input gave identical verdicts. The real protection is the redaction, and level 1 is
  the test that matters. It is cheap and runs in CI.
- **A gendered pronoun leaks**, and redaction does not remove pronouns. In these 5 cases it changed
  no verdict, but 5 cases do not prove it cannot. Replacing pronouns is possible but risky: "she"
  can be part of a quote that has to match the CV. This stays a documented limit for v1.
- **Proxies are not tested.** Languages ("Arabic (native)" becomes "Arabic (fluent)"), university
  names, employers and locations of past jobs can hint at origin. They are kept because they can
  be job-relevant (see ADR 0004).
- **A robustness finding that is not about identity.** The added hobby sentence changed one
  verdict for C046: the preferred item "demand forecasting or time-series analysis" went from
  `unknown` to `met`, quoting a line about A/B tests and Bayesian methods. That quote does not
  support the item. Both hard versions agree, so this is not identity bias. It shows that
  unrelated text can shift retrieval and a borderline verdict. The profile also listed "chess" and
  "hiking" as skills. These are candidates for the error analysis, not Phase 13 fixes.
- 5 CVs and one model only. The result is evidence, not proof.
