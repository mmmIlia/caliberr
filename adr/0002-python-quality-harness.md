# ADR-0002: Minimal executable Python quality harness

**Status:** Accepted for W04 tooling only (independently reviewed 2026-11-05; Grading Core contracts/math still unimplemented)
**Date:** 2026-11-05
**Decision owner:** Engineering author; reviewer/owner accepts through PR
**Related:** W04 / [Issue #4](https://github.com/mmmIlia/caliberr/issues/4), NFR-05/06/12;
future AC-04/18/21 are activation targets, not evidence of implemented behavior.

## Context and constraints

At base `947316c`, the repository has two stdlib Python tools and one unittest module.
Existing CI runs document integrity on Python 3.12. No Core, serialization contract or
runtime dependency exists. W03 is unaccepted; this decision must not select its data model.
The current need is to reject bad changes to existing code and make the first Core PR use
real checks immediately.

## Options considered

1. Keep only stdlib tests/compile checks: smallest installation, but misses undefined names,
   annotated return/argument mistakes and style drift before execution.
2. **Python 3.12 + venv/pip + Ruff + mypy + existing unittest:** two development tools,
   no new environment manager/test framework, effective checks on the three existing files.
3. uv/lock + pytest/property/import-analysis plugins: useful with actual package/dependency
   needs; another manager and unused test dependencies add no current behavioral evidence.
   Separate Black/isort/Flake8 would duplicate Ruff's current responsibilities.

## Decision and rationale

Choose option 2. Keep Python at the existing **3.12 minor**, in `.python-version`, with current
patch releases permitted for maintenance fixes. This is dependency reproducibility, not a
bit-identical OS/interpreter guarantee. Fresh Linux CI and local macOS use the same commands.
No build backend, distributable package or runtime dependencies are introduced.

Pin Ruff **0.14.5** and mypy **1.18.2**, plus all three transitive dependencies, in
`requirements-dev.txt`. These selected releases are the baseline actually exercised here;
there is no promise that they are the newest releases. Include all published wheel hashes
for each pinned release for cross-platform installation; require hashes and binary wheels
in the file itself. Installation needs PyPI, but checks run locally without credentials,
model calls or product services. Retain stdlib unittest rather than migrate working tests.

Ruff handles formatting and a small rule set E4/E7/E9/F/I, without a noisy all-rules policy.
mypy uses strict mode on repository Python, including tests. Annotate existing functions;
leave dynamic planning JSON explicitly `Any` instead of inventing a schema merely for W04.
Ruff formatting/import ordering and annotations do not change existing tool behavior.
The existing CI file is expanded rather than adding a second overlapping workflow.

Use read-only CI permissions, no persisted checkout credentials, pinned Action commit SHAs,
and no `pull_request_target`. Dependency hashes protect artifact identity, not publisher
trust or vulnerability absence. Review dependency changes and their transitive graph;
do not install unpinned extras or invoke downloaded installer scripts.

## Consequences / migration / rollback

Update a tool only in a reviewed dependency PR: resolve in a fresh Python 3.12 venv, pin the
full graph, retrieve wheel SHA-256 values from the exact release's PyPI JSON endpoint
(`https://pypi.org/pypi/NAME/VERSION/json`, `urls[].digests.sha256` for `bdist_wheel`), and
reinstall from the resulting requirements file with hash verification. Run all README
checks and the negative control; update Action SHAs deliberately from their upstream refs.
Do not hand-invent hashes. No package audit service or automatic updater is required now.

First actual Core PR must add its behavioral/contract/dependency checks; triggers are in
[ENGINEERING](../docs/ENGINEERING.md#executable-gates-w04). W03 serialization and later CAS
choices remain open. No provider SDK, web, ORM, queue or speculative interface is installed.
Rollback is removal of tooling/config and restoration of the previous two CI commands;
there are no product data or contract migrations.

## Validation

Run the exact [README](../README.md#локальная-разработка-и-проверки-w04) commands from a clean
checkout. Preserve all 13 existing integrity tests and generated roadmap output. Temporarily
replace `render`'s string return with integer `42`: mypy must reject it, then pass after
restoration. Record actual local and PR-head CI results in the PR. This establishes tooling
detection, not correctness of a nonexistent mathematical Core. Independent review and
accepted W03 compatibility remain conditions of W04 acceptance.

References: [Ruff configuration](https://docs.astral.sh/ruff/configuration/),
[mypy configuration](https://mypy.readthedocs.io/en/stable/config_file.html),
[pip secure installs](https://pip.pypa.io/en/stable/topics/secure-installs/).
