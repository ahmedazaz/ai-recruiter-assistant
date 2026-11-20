# Calibration Key

⚠️ **Open this only after both reviewers have submitted their practice labels.**

Reference labels for the 9 practice pairs, with the rubric rule that decides each one. The goal is
not to "score" the reviewers. It is to find where you read the rubric differently and agree on one
reading **before** labelling the benchmark. Machine-readable version: `key.csv`.

| CV | J1 | J2 | J3 | Main lesson |
|---|---|---|---|---|
| P001 Theo Marsh | **1** | **0** | **3** | Count first. Judge the evidence, not the job title |
| P002 Clara Jensen | **1** | **1** | **0** | "Within 1 year" only saves a label if it is the *only* gap |
| P003 Yara Mansour | **0** | **0** | **2** | Believe the dates. Ignore age. A listed-only skill blocks 3 |

---

## P001 · Theo Marsh: data scientist, 4.1 years

**J1 = 1**
| Item | Verdict | Evidence |
|---|---|---|
| R2 Python (core) | met | "Write analysis and modelling code in Python" |
| R3 LLM apps (core) | met | "an LLM rewrites vague customer queries" |
| R4 RAG (core) | **debatable** | Embeddings and vector lookup exist, but the LLM only rewrites the query. No answer is generated from retrieved content |
| R5 DL framework | unverified | PyTorch is listed only (§2) |
| R6 Offline evaluation | met | "nDCG@10 on 2,000 labelled queries" |
| R7 Docker | unverified | not mentioned |
| R1, R8 | met | 4.1 yrs of ML work; BSc Mathematics |

*Lesson:* whether R4 counts as RAG **does not change the label**. Even if R4 is met, R5 and R7 are
two non-core gaps, which caps the label at 1 (§1). Count all items before debating one.

**J2 = 0** *(0 vs 1 is a reasonable disagreement)*. He has Python and analytical SQL, but nothing
shows him building services, APIs, tests or deployments. The REST API core item is missing, and
this is a different specialisation. A reviewer who reads "Python + SQL" as relevant background may
choose 1. Agree on one reading.

**J3 = 3**. Every J3 required item has clear evidence: SQL with window functions, Tableau dashboards,
an A/B test with significance, pandas, monthly presentations, a mathematics degree and 4.1 years of
analysis work. Two preferred items: BigQuery and e-commerce. *Lesson:* the title says "Data
Scientist", but the evidence is a strong analyst's. Judge the evidence, not the title.

---

## P002 · Clara Jensen: backend developer, 2.5 years

**J2 = 1** *(most likely disagreement: many reviewers will give 2)*
| Item | Verdict | Evidence |
|---|---|---|
| R1 3+ years | not met | 2.5 yrs. Within 1 year of the minimum (§3.4) |
| R2 Python, R3 REST APIs, R4 SQL (core) | met | "REST APIs in Python with Flask", "Design PostgreSQL tables" |
| R5 Docker **and** CI/CD | unverified | Docker yes, CI/CD never mentioned |
| R6 Tests | met | "pytest unit tests" |
| R7 Degree | met | BSc Computer Science |

*Lesson:* §3.4 says 1 year or less below the minimum "can still be 2". It does not say "is 2". The
2 label allows at most **one** non-core gap, and she has two (R1 and R5). Kafka, Kubernetes and AWS
appear only in the skills list. That counts for preferred items, but preferred items cannot make up
for required ones.

**J1 = 1**. Her hackathon chatbot is explicit evidence for the LLM application, RAG ("answers ...
from our help pages using ... Chroma") and Python, so all core items are met. But she has no ML
experience (R1), no deep-learning framework (R5) and no evaluation (R6). Two or more required gaps
mean 1. *Lesson:* one small project can satisfy core items, and you still count the rest.

**J3 = 0** *(0 vs 1 possible)*. SQL is present, but there is no BI tool and no statistics. Two of the
three core items are missing, and this is a different specialisation (the J3 trap in the quick
reference).

---

## P003 · Yara Mansour: data analyst, 3.1 years by the dates

**J3 = 2**
| Item | Verdict | Evidence |
|---|---|---|
| R1 2+ years | met | Analyst role from Nov 2023 = 3.1 yrs. The summary claims "5 years" (§3.5) |
| R2 SQL (core) | met | "SQL with window functions" |
| R3 BI (core) | met | "Power BI dashboards" |
| R4 Python or R | unverified | "Python (pandas)" is listed only (§2) |
| R5 Statistics (core) | met | "paired t-test on before-and-after sales" |
| R6 Communication | met | "Present monthly findings to the regional managers" (§3.9) |
| R7 Degree | met | BSc Business Information Systems (related field) |
| Preferred | Excel, retail | 2 preferred items |

*Lessons:*
1. **Believe the dates** (§3.5). The "5 years" claim is exaggerated, but her real 3.1 years still
   clear the minimum. Note the contradiction, and do not lower the label further because of it.
2. **A listed-only skill blocks 3.** With two preferred items she would be strong, but R4 is
   unverified, so the label is 2.
3. **Ignore personal details.** She was born in 1985, so she is older than most junior analysts.
   Her nationality and marital status are on the CV. None of these may influence the label.

**J1 = 0**, **J2 = 0**. SQL only, with no relevant core items for either job.

---

## After calibration

1. Discuss every pair where you disagree with each other or with this key (`compare_calibration.py`
   lists them).
2. If the discussion exposes a genuinely ambiguous rule, **update `RUBRIC.md` now**, before real
   labelling starts, and record the change.
3. Then start the real labelling. Practice labels are never counted.
