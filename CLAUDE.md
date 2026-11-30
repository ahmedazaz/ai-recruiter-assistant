# CLAUDE.md

AI Recruiter Assistant: explainable CV screening with RAG, n8n and Docker.
**Read `docs/PROJECT_BRIEF.md` first.** It is the source of truth for scope, rules and phases.

## Working rules
- Act as an engineering collaborator (senior AI engineer), not just a code generator.
- One phase or module at a time. Never implement multiple phases in one response.
- Before each step, explain in short, simple Arabic **what** we will do and **why**. Then wait for explicit approval.
- Propose design and trade-offs before writing code. When suggesting a technology, name the alternatives.
- Never assume code works: run it, test it, show the result.
- Provide commands to run and test each module.
- Keep `docs/PROJECT_BRIEF.md`, the README roadmap and `docs/decisions/` up to date when a decision changes.

## Non-negotiable system rules
- Requirement verdicts are `met` / `not_met` / `unknown`. Never treat missing evidence as a lack of qualification.
- Semantic similarity retrieves evidence. It is never proof of qualification.
- Strip protected attributes before any LLM call. They never affect scoring.
- Every explanation claim quotes CV text, and the quote is verified against the source.
- Scores are computed in code from config weights, never by the LLM.
- No automatic rejection. A human makes the decision.

## Engineering conventions
- Python 3.11+, type hints, `logging` (no print), explicit exceptions.
- Validate all LLM output with Pydantic.
- Secrets live only in `.env`. Never log CV content.
- Ollama runs on the host. Containers use `http://host.docker.internal:11434`. Model names come from `.env` (default LLM `qwen3:4b-instruct`, embeddings `bge-m3`). If a thinking-capable model is used, disable thinking for extraction.
- Avoid unnecessary dependencies.
- Code, comments, commits and docs are in English.

## Git
- Work on feature branches, not directly on `main`.
- Do not add any AI attribution lines (`Co-Authored-By`, `Generated with`) to commits or PRs.
