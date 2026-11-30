# Calibration (practice) round

Three practice CVs (P001–P003), 9 pairs. They are **not** part of the benchmark and are never
counted. Their only job is to make both reviewers apply `RUBRIC.md` the same way.

## Steps

1. Each reviewer reads `../RUBRIC.md` once in full.
2. Each reviewer labels the practice CVs **alone**, without looking at `KEY.md`:
   ```bash
   uv run eval/label_tool.py --reviewer primary   --practice
   uv run eval/label_tool.py --reviewer reviewer2 --practice
   ```
3. Compare:
   ```bash
   uv run eval/compare_calibration.py primary reviewer2
   ```
4. Open `KEY.md` together and discuss every flagged pair.
5. If a rule turned out to be ambiguous, update `RUBRIC.md` before real labelling.
6. Start real labelling (without `--practice`).

Sources: `datagen/practice_src/`. Re-render with `uv run datagen/render.py --practice`.
