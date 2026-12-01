# ADR 0010: classic Python execution and repository layout

**Status:** accepted. Supersedes the earlier version of this ADR (installable package, `pyproject.toml`, `mypy --strict`, CI), which is archived
with its tests in `bin/customer-data-onboarding/`.

**Context:** the project is run and studied from a checkout, not shipped as a library. A packaging toolchain (build backend, console script, type checker,
coverage plugin) adds concepts a reader must learn before running anything.

| Decision | Reason |
|---|---|
| Run with `python3 onboard.py <command>` (or `python3 -m src <command>`, or a numbered `python3 scripts/NN_*.py`) | one obvious way to start; works from any directory because `workspace()` resolves the repository root |
| `requirements.txt` instead of `pyproject.toml`; `python3 onboard.py install` | plain `pip install -r`, nothing to build |
| `onboard.py` uses only the standard library for `install`, `check`, `up`, `down`, `status`, `logs`, `tf`, `stage` | these must work before the dependencies exist |
| `src/` is the application package (`from src.x import ...`); `scripts/` are thin stage entry points that put the repository root on `sys.path` | the numbered stages of the blueprint stay runnable on their own |
| SQL lives in `src/warehouse/sql/` and is loaded as package data | the code and its DDL change together |
| Reviewed configuration (including customer mappings) in `config/`, generated data in `data/` (git-ignored) | different lifecycles; mappings and approvals deserve review |
| No type-checker, linter or test runner is part of the layout | the previous arrangement, with `mypy --strict`, ruff, bandit, 97 tests and CI, is parked in `bin/` (git-ignored) |

**Kept from the earlier standards, because they are code rather than tooling:** validated tenant codes and SQL identifiers (`db.check_ident`), SQL composed
only through `db.T` / `db.qn`, `SecretStr` for secrets, one cached boto3 client factory, `logging` for diagnostics and `console.echo` for step results,
deterministic and idempotent steps.

**Consequence:** the restructured tree was only smoke-tested (every module imports, `onboard.py` commands start); the full oracle and test run was done
in the previous arrangement. Re-run `python3 onboard.py simulate reconcile` after a full pipeline run to confirm results in this layout.
