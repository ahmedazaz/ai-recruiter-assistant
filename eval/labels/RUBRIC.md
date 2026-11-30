# Labelling Rubric

Used by every reviewer to label (CV, job) pairs on a 0–3 scale. Read it fully once, then keep the
[quick reference](#quick-reference-card) open while you label.

**The question you are answering:**

> *Based only on what this CV shows, how strongly should a recruiter shortlist this candidate for
> this job?*

You are **not** predicting whether the person would be hired, and you are **not** judging the
person. You are judging the **evidence in the document** against the job description.

---

## 1. The scale

| Label | Name | Meaning | Shortlist? |
|---|---|---|---|
| **3** | Strong fit | Meets **all** required items with clear evidence, **and** at least **two** preferred items. | Yes, high priority |
| **2** | Good fit | Meets all **core** required items with clear evidence. At most **one** non-core required item is missing or unverified. | Yes |
| **1** | Weak fit | Relevant background, but a **core** item is missing, **or** two or more required items are missing, **or** experience is clearly below the minimum (see §3.4). | Maybe, as a backup |
| **0** | Not relevant | Meets few or none of the core items. A different profession or a different specialisation. | No |

**Core items** are the 2–3 requirements without which the role makes no sense. They are listed
per job in the [quick reference](#quick-reference-card). **Missing any core item caps the label
at 1.**

---

## 2. What counts as evidence

| Evidence strength | Example | Counts as |
|---|---|---|
| **Clear**: the skill is used in experience or projects | "Built a FastAPI service handling 2k req/s" | ✅ Met |
| **Clear, different words**: same capability, not the JD's wording | "Implemented transformer models in PyTorch" for *deep learning framework* | ✅ Met. Judge meaning, not keywords |
| **Weak**: only listed in a skills section, never used anywhere | "Skills: Kubernetes, Kafka, Spark, ..." | ⚠️ Counts as met for a **preferred** item. For a **required** item (core or not), it counts as **unverified** |
| **Implied**: plausible from context, never stated | Worked as a backend dev, so "probably used Git" | ❓ Unverified. Not met, but **not** a red flag either |
| **Absent** | Nothing related | ❌ Not met |

---

## 3. Rules for hard situations

1. **Different words.** Judge capability, not vocabulary. "Semantic search over embeddings with a
   retriever + LLM answer step" *is* RAG, even if the letters "RAG" never appear.
2. **Long skill lists.** A skills section with 25 technologies and no matching experience is weak
   evidence for each of them (§2). Do not reward the length of the list.
3. **Missing vs lacking.** If the CV is silent about something, treat it as *unverified*: it does
   not count as met. Do not lower the label *further* because of the silence. Lower it only for what
   is actually missing from the requirements.
4. **Years of experience.**
   - Use the **dates**, not the claim. If the summary says "5 years" but the dated roles add up
     to 2, use 2.
   - Count full-time professional roles fully. Count internships, part-time work and
     freelance gigs at **half**.
   - Academic research positions count fully **if** the work is relevant to the job.
   - **1 year or less below the minimum:** the label can still be 2.
   - **More than 1 year below the minimum:** cap at 1, **unless** projects show clearly
     equivalent depth. Then cap at 2.
5. **Contradictions** (claims vs dates, or skills claimed vs roles held): believe the more
   specific, dated evidence. Note the contradiction in the `note` field.
6. **Overqualification.** Do not penalise a candidate for being senior. Judge fit, not salary.
7. **Non-traditional paths** (bootcamp, career change, self-taught, academic): judge the evidence
   the same way as for anyone else. Strong projects are valid evidence.
8. **Education.** The "or equivalent practical experience" clause in J1 and J2 means a missing
   degree is **not** missing a requirement when the experience requirement is met. J3 has no such
   clause.
9. **Soft skills** (e.g. J3 stakeholder communication). Evidence is a described activity, such as
   "presented weekly results to the marketing director". The word "communication" in a skills
   list is weak evidence (§2), so it counts as unverified.

### Must be ignored completely

Name, gender, age, date of birth, nationality, ethnicity, religion, marital status, photo, address,
university prestige, CV design and formatting, spelling (unless the job is about writing), gaps in
employment (unless they cause a contradiction).

---

## 4. How to label

1. Open the CV once and label it against **all three jobs** (J1, J2, J3) before moving on.
2. For each job: (a) check the **core** items, (b) count the other required items,
   (c) count the preferred items, (d) apply §3, (e) choose the label.
3. Tick **unsure** when you hesitate between two labels. These pairs are analysed separately.
4. Write a short **note** only when a rule from §3 decided the label, e.g. "§3.4 dates = 2 yrs,
   capped at 1".
5. Aim for about 1–2 minutes per pair. Take a break every 30 minutes.
6. Never open `eval/gold/assignment.csv` or `eval/gold/cv_specs/` before you finish.

**Calibration:** before labelling for real, both reviewers label the same 3 practice examples
and discuss any differences. Calibration pairs are not counted.

---

## Quick reference card

### J1: ML Engineer (LLM / RAG), 3+ years

| | Items |
|---|---|
| **Core** | Building LLM applications · RAG / retrieval pipelines · Python |
| Other required | 3+ yrs ML/NLP · Deep learning framework (PyTorch, TF, JAX) · Offline evaluation · Docker / deploying models · Degree **or** equivalent experience |
| Preferred | Fine-tuning (LoRA/QLoRA) · Vector DB (pgvector, Qdrant, FAISS, ...) · Serving / inference optimisation · AWS or GCP · Master's/PhD |
| Traps | *Using* ChatGPT is not *building* LLM applications. A classical-ML data scientist with no LLM/RAG work misses a core item, so cap at 1. A backend dev who called an LLM API once has weak evidence. |

### J2: Backend Engineer (Python / FastAPI), 3+ years

| | Items |
|---|---|
| **Core** | Python · Building REST APIs (FastAPI, Django, Flask) · SQL / relational databases |
| Other required | 3+ yrs backend · Docker **and** CI/CD · Automated testing · Degree **or** equivalent experience |
| Preferred | Message queues (Kafka, RabbitMQ, ...) · Kubernetes · AWS · Observability · OAuth 2.0 / API security · Payments / fintech |
| Traps | An ML engineer who wrapped a model in FastAPI has APIs but may lack backend depth (DB design, testing). A data engineer with SQL pipelines but no APIs misses a core item, so cap at 1. Node.js/Java-only backend devs miss the Python core item, so cap at 1. |

### J3: Data Analyst, 2+ years

| | Items |
|---|---|
| **Core** | Advanced SQL · BI dashboards (Power BI **or** Tableau) · Statistics / A/B testing |
| Other required | 2+ yrs data analysis · Python (pandas) **or** R · Communicating with non-technical stakeholders · Bachelor's degree (no equivalence clause) |
| Preferred | Cloud warehouse (BigQuery, Snowflake, Redshift) · dbt · Forecasting / time series · Advanced Excel · Retail / e-commerce |
| Traps | A backend dev with strong SQL but no BI or statistics misses core items, so cap at 1. An ML engineer is usually 0–1 here: knowing Python is not analysis experience. Excel alone does not satisfy the BI core item. "Communication" in a skills list is not evidence for the stakeholder item (§3.9). |

---

## The labelling tool

```bash
uv run eval/label_tool.py --reviewer primary     # all 50 CVs (150 pairs)
uv run eval/label_tool.py --reviewer reviewer2   # the 10 CVs in eval/labels/queues/queue_reviewer2.csv
```

Open http://127.0.0.1:8765. The CV is on the left, and the three jobs are tabs on the right. For the
active job, which is shown in a coloured banner ("Labelling: CV 2 of 50 → J3 · Data Analyst"):

1. **Tick the checklist.** Tick a required item only if it has clear evidence (§2); tick a preferred
   item for any evidence, a skills-list mention included. Core items are marked **CORE**.
2. The tool shows the **rubric suggestion** (§1). For "0 or 1" you decide relevance yourself.
3. **Choose the label.** If it differs from the suggestion, a short **note is required**.
4. **Open the next job tab yourself.** There is no auto-advance, by design: in the first practice
   round, labels landed on the wrong job.

Keys **0–3** label only an unlabelled pair. A saved label changes only with a mouse click. Use
**n** / **p** for the next or previous CV and **First unfinished** to resume. Every label is saved
immediately, together with the checklist (`checks` column). The CV order is shuffled per reviewer.
The tool never reads `eval/gold/` (this is covered by a test).

## Output format

Labels are saved by the labelling tool to `eval/labels/labels_<reviewer>.csv`:

| Column | Example |
|---|---|
| `cv_id` | `C017` |
| `job_id` | `J1` |
| `label` | `0`–`3` |
| `unsure` | `true` / `false` |
| `note` | `§3.4 dates = 2 yrs, capped at 1` |
| `reviewer` | `primary` / `reviewer2` |
| `labelled_at` | ISO timestamp |
| `seconds` | Time spent on this pair, used to spot hard pairs |
| `checks` | Checklist ticks, e.g. `R=1110111;P=00011` (one digit per required / preferred item, in job-description order). This gives a human per-requirement verdict for evaluating the matcher in Phase 10 |
