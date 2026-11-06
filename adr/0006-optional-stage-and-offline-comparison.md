# ADR-0006: one optional component and a bounded offline comparison harness

**Status:** Accepted for the narrow experimental W10 scope after independent review and merge of PR #28 (`6076df6`, 2026-11-06). Not approval of universal plugin composition, mathematical reliability, or official scoring.
**Date:** 2026-11-06
**Base:** main `a3a5534`, W09 accepted only as synthetic experimental scoring.
**Related:** [Issue #27](https://github.com/mmmIlia/caliberr/issues/27),
[ADR-0003](0003-minimal-core-contracts.md), [ADR-0004](0004-direct-model-analysis.md),
[ADR-0005](0005-synthetic-demo-scoring.md).

## Concrete gap and smallest choice

Accepted v1/v2 Core invokes one DirectEvaluator, v3 maps levels to synthetic points. It
cannot carry an independent component's scope/status/disagreement in the same result.
Rewriting Core/legacy checks or building a plugin registry would exceed this task. Choose
one optional typed callable in `evaluate_combined`, and an output-only schema v4 wrapper.
Old evaluate/evaluate_scored and v1/v2/v3 bytes/contracts stay unchanged. No new model prompt,
transport, mathematical verifier, normative rubric or scoring implementation is introduced.

The sequence is existing direct Core + provisional scorer → optional component → final
score gate. `direct` is retained verbatim, including its provisional score, so failures
and comparisons remain inspectable. **Only top-level scoring is the combined proposal.**
We do not edit levels and need no second rubric mapper. A future level-changing mechanism
would require its own explicitly reviewed reconciliation/rescoring contract; not built here.

## Component contract and conservative policy

`ComponentInput={request,decisions}`: original validated request and direct criterion
proposals (empty for standalone use). `AdditionalComponent` has producer plus one callable.
`ComponentResult={producer,input_hash,criterion_ids,scope,status,verdict,detail}`. Producer
has id/version/kind=test_fake or external. Input hash covers the **whole component input**,
including model decisions, so a reply for the same submission but other proposals is stale.
Scope/IDs must refer to the original rubric, IDs unique; producer must match declared source.
Status is ok/unknown/unsupported/tool_error; verdict compatible/conflict only when status=ok.
Scope/detail must be nonempty; JSON/Unicode/size bounds apply. Operational AdapterError/
TimeoutError => tool_error, invalid result => tool_error. Invalid configuration and unexpected
program bugs propagate API, CLI reports safe nonzero failure. Trusted callables enforce
bounded external effects; this is not a sandbox or scheduler for arbitrary plugin code.

`run_component` works without model/scorer. ControlledComponent is explicitly fake, uses
configured outcomes and supported bundle hashes, never verifies math or authorizes grades.
The public port also executes a separately authored test component, not only this built-in fake.

V4 CombinedResult fields: direct (unchanged ScoredResult v3), component (result or null),
scoring (DemoScore or null), scoring_reason, status=ok/rejected/technical_failure/withheld,
component_state=disabled/skipped/executed, schema_version=4, kind=combined_result,
review=needs_review, official_release=false, stage_note. No component => same direct score;
direct rejected/failure => skip component and no score. Compatible => same provisional score;
conflict/unknown/unsupported/tool_error => final scoring=null/withheld with explicit reason.
We withhold the whole total conservatively, even if scope covers one criterion; no fake
verdict becomes teacher policy, mathematical truth or zero. Direct unresolved stays partial.
A direct-only ambiguous false zero remains visible as a known model failure, not success.

## Offline manifest and report, separate version namespace

`caliberr-compare --manifest PATH` / `python -m caliberr.comparison` / `compare_manifest(Path)`
read schema-v1 manifest with id/version/hash, exactly two variants (id/version), 5–10 unique
scenario cases. Each case pins request/bundle/submission hashes and trusted demo rubric hash;
its two ordered source entries name variant ID, mode/path/response hash/component test mode.
Modes: matched_replay, unbound_replay, fake_timeout. No network/endpoint/code loader exists.
Rubric IDs select only the two trusted application factories; JSON never supplies authority.

The runner invokes production ModelEvaluator, evaluate_combined and W09 scorer. Matched
replay retains original receipt checks; unbound and injected timeout remain explicitly
labelled. A variant cannot use another submission's response as matched. Source hashes are
checked against bytes actually consumed as well as the file read. Manifest/config hashes
pin version choices. Another bundle and differently named levels/weights reuse the existing
DemoRubric injection API, not a new loader or duplicated scorer.

Bad manifest shape/version/hash/pairing => InvalidManifest / CLI exit 2, no fabricated report.
Within a valid manifest, missing/bad request, source/hash/receipt, unsupported mode/rubric,
malformed candidate and timeout remain in both-arm rows with explicit error or typed failure.
No rows are silently dropped. Unexpected bugs => API exception / CLI exit 1, no false scores.
CLI exit 0 means a complete report was emitted, **not** that every scenario/model succeeded.

Report schema_version=1, kind=offline_comparison, runner_version=foundation-1; this is not a
Core request schema. It includes manifest/config versions/hashes, per-case complete arm
results/source/provenance/rationale/points, differences (levels,total,status,component),
and summary counts. Level agreement includes valid executions only; total agreement only
non-null totals (null==null is not score agreement). Failures, component errors, unresolved
criteria (only execution-ok unknowns), withheld totals and status changes are separate.
Accuracy/MAE are null: no teacher gold. Counts refer to scenarios, including reused inputs,
not independent student works. Ordering follows manifest and is deterministic; no timestamps
or unstable timings in output. Existing JSON/file caps bound inputs and the report.

## Acceptance and non-claims

Repeat the frozen ten-scenario suite from a clean wheel outside checkout, API==CLI and exact
stdout repeat; demonstrate fake-only on both task families, disabled/compatible/conflict/
unknown/unsupported/error/timeout, foreign results, receipt tampering, and v1/v2/v3 regressions.
No new live inference is required or claimed: original Groq records are replayed; new-series
responses and all additional-component opinions are controlled fakes. No A/B accuracy gain,
mathematical checker, critic, teacher O-01, institutional grade release, web/DB/LMS or generic
plugin framework is established. Independent reviewer acceptance of this same PR remains
necessary; functional code/CI is not mathematical readiness of R1.
