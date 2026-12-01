# ADR 0010: engineering standards and repository layout

**Status:** accepted · **Context:** the first version worked but mixed library code, entry-point scripts and fixtures, located SQL and config through
the source tree, built SQL with f-strings, and had no static analysis gate.

| Decision | Reason |
|---|---|
| `src/` layout, one installable package, `onboarding` console script | one way to run everything; works from a wheel (verified by installing into a clean virtualenv) |
| Steps are modules (`onboarding.steps.*`); `scripts/NN_*.py` are one-line wrappers | the blueprint's numbered scripts survive, logic is importable and testable, no `sys.path` hacks |
| Simulation lives in `onboarding.simulation`, driven by `onboarding simulate` | the oracle and the fixtures share code with production steps and are versioned together |
| SQL as package data (`warehouse/sql`), config in `config/`, runtime data in `data/` | code, reviewed configuration and generated data have different lifecycles; mappings and approvals belong in git review |
| All SQL through `db.T` / `db.qn` with identifier validation; tenant codes validated | removes the injection surface from configuration and file-derived names (bandit: 50 medium findings to 0) |
| `SecretStr` for salt and passwords | secrets cannot leak through `repr`, logs or `model_dump` |
| `mypy --strict`, ruff (wide rule set), bandit, coverage floor 85% across subprocesses | static gates in CI; the integration tests exercise the real CLI so coverage must follow subprocesses |
| Unit tests need no services; integration tests need PostgreSQL; AWS tests use an in-process AWS-compatible server | fast feedback and a clear cost for each layer |
| Terraform mirrors the boto3 bootstrap, with a parity test | infrastructure as code for anything shared, without letting names drift |
| `logging` for diagnostics; `console.echo` only for the one-line step results | output is a contract (docs and tests rely on it), diagnostics are filterable |

**Consequences:** moving files changed every documented path (`incoming/` → `data/incoming/`, `mappings/` → `config/mappings/`, `fixtures/` →
`onboarding simulate`). The CHANGELOG lists it. Behaviour and results are unchanged: the oracle, idempotency and order-independence tests pass
identically before and after.
