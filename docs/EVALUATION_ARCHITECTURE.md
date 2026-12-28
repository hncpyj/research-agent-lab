# Evaluation architecture

Three kinds of check, each placed where the error it catches is still cheap to
fix. They differ in who decides.

| Layer | Who decides |
|---|---|
| 1. Mechanical verification | Code, no model |
| 2. Retry loop | Model, shown its own failures |
| 3. Blocking gate | Human |

---

## 1. Mechanical verification

The model may claim anything; a claim counts only when code can confirm it.

- **Constraint violations must be real quotes.** `gap_analysis._evaluate_compliance`
  accepts a `VIOLATES:` line only if the quoted sentence appears verbatim in the
  user's constraints. Anything else is recorded as fabricated.
- **Variable mappings must exist and mean the right thing.** Each `MATCH` must be
  in the dataset vocabulary, and its meaning must clear `MAPPING_MIN_SIMILARITY`
  against what the question needs.
- **Decision rules must be computable before any result exists.**
  `analysis_plan.validate_test` checks every parameter against the block
  registry, requires `SUPPORT_IF` / `REJECT_IF` to reference only outputs the
  block produces, and proves exhaustively that the two cannot both be true
  (`_both_can_hold`).

**Silence is a failure.** `degradation._PhaseGuard` requires a step to call
`ok()`; an early return, an exception or a forgotten call is recorded as
`critical`. Success is what has to be stated, so a new code path cannot fail
silently by construction.

## 2. Retry loops

Where a failure is the model's to fix, it is shown the failure and asked again.
Bounded, so it does not grind.

| Where | Rounds | Fed back |
|---|---|---|
| `gap_analysis._run_check_rounds` | 3 | Rejected questions and why |
| `analysis_plan.PlanWriter.write` | 2 | `"Your previous plan had these problems; fix them: …"` |
| `self_bugfix_agent`, `error_diagnostics` | — | Execution tracebacks |

## 3. Blocking gates

Failures that retrying cannot fix stop the pipeline and wait for a person.

```
hypotheses → plan → study_protocol → intent_fidelity → methodology_review
→ build_manifest → scientific_conformance → software_preflight
→ verified_ready → assembly → run → results → result_conformance
→ claims → report → review
```

| Gate | What it establishes |
|---|---|
| Intent Fidelity | The study still answers the question that was asked |
| Methodology Review | The design can support the claim it is set up to make |
| Scientific Conformance | The code implements the approved protocol |
| Software Preflight | The environment can run it, before compute is spent |
| Result Conformance | Every approved test produced the fields its decision rule reads |
| Quality Review | Report-stage peer review (`memory/PEER_REVIEW_GUIDE.md`) |

Each writes a versioned artifact with its own status, so a gate's history is
auditable rather than overwritten.

**Placement is part of the design.** `quality_review.pre_execution_check` runs a
fast, LLM-free subset after code generation and before execution, so a
wrong-domain codebase is caught before compute is spent on it.

---

## Both mechanisms, one run

Session `20ea24d8`, 2026-10-27:

- **Retry fixed what it could.** The analysis plan went 10 problems → 2 → 0 once
  the prompt stopped offering blocks the data could not run.
- **A gate caught what retry never could.** Result Conformance failed: *the
  approved decision rule needs mean_first, mean_second, which is absent.* For
  `co2_growth_abs`, 0 of 215 countries had a confidence interval excluding zero,
  so the `rising` class was empty at every threshold from 0 to 0.05. A human
  decided to drop the test; the session then ran to a report.

Retry alone would have spun on that forever. Gates alone would have made a
person hand-fix ten mechanical parameter errors.
