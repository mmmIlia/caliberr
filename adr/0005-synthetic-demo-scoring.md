# ADR-0005: W09 · test-only scoring result, separate from legacy analysis

**Status:** Accepted — ограниченный synthetic-only W09 scope принят владельцем и merge PR #24 (`a3a5534`, 2026-11-06). Не teacher approval и не математическая/полная R1 приёмка.
**Date:** 2026-11-06
**Related:** [Issue #23](https://github.com/mmmIlia/caliberr/issues/23),
[ADR-0003](0003-minimal-core-contracts.md), [ADR-0004](0004-direct-model-analysis.md).

## Choice and authority

Do not change GradingProposal.score=None in v1/v2, accept TEACHER_APPROVED JSON, or
put points in the prompt. A separate output-only schema v3 wraps the unchanged analysis
and a typed synthetic scoring report. Alternative: mutate legacy proposal shape/score
would break recorded bytes; a general approval service exceeds W09. Existing v1/v2
request decoders/round-trips remain unchanged, schema_version=3 is not a request format.

`evaluate_scored(request, evaluator=..., demo_rubric=...)` validates request and trusted
DemoRubric before any evaluator effect, invokes existing Core once, maps its validated levels.
No caller-selected demo rubric => scoring=null/no_demo_authority, analysis remains useful.
This is **trusted Python code injection for tests**, not arbitrary-code sandboxing or a
teacher credential. There is no JSON map/authority loader. CLI --demo-scoring selects one
fixed packaged limit-demo map bound to exact bundle id/version/hash and original criteria/
level IDs/maxima. It cannot select a user path/map. Changed bundle, even with a new valid hash,
does not gain the built-in authority. Student/model text never selects the scoring rule.
Application code can explicitly inject a different validated synthetic test map, not teacher approval.
The real approved-rubric loader and institutional authority/O-01 remain absent.

## Exact output contract

ScoredResult fields: schema_version=3, kind=scored_result, analysis (unchanged v1/v2
EvaluationResult), scoring (DemoScore or null), scoring_reason (input_rejected/invalid_demo_rubric/technical_failure/no_demo_authority or null),
review=needs_review, official_release=false. Analysis proposal.score remains null;
only scoring.total carries experimental points. No official-grade field is added.

DemoScore: rubric_ref={id,version,hash}, criteria=[{criterion_id,level_id,points,max_points}],
total (decimal string or null), max_total (decimal string), completeness=complete/partial,
authority=synthetic_test_only, scorer_version=decimal-demo-1. Rubric hash covers its bundle_ref and entire points map.
The nested analysis trace binds request/model/prompt/response; scoring.rubric_ref binds
arithmetic policy. All rows follow the original criteria order and retain analysis rationale.
This v3 is an output envelope, not a trusted serialization of DemoRubric input/approval.

For 2/2/2, fixed L-P/L-T/L-C map 0→0,1→1,2→2:
`scoring={rubric_ref:...,criteria:[{criterion_id:"L-P",level_id:"2",points:"2",max_points:"2"},...],total:"6",max_total:"6",completeness:"complete",authority:"synthetic_test_only"}`.
1/2/2 gives "5"; 0/0/0 gives "0" (not verified mathematical zero).
One null level => its points=null, total=null, completeness=partial; independently known
rows may remain, but no subtotal is labelled total. Technical failure => scoring=null,
scoring_reason=technical_failure, preserving failure/review/null in analysis. Input or
map validation failure => rejected analysis, no scoring/effects. No map => scoring=null.
Unexpected implementation bugs propagate API; CLI keeps existing safe exit 1 boundary.

Canonical points strings: nonnegative fixed-point, no sign/exponents/NaN/Infinity/leading
integer zeros or trailing fractional zeros; "0" is valid, "0.0"/"-0"/"1e2" invalid.
At most 128 digits per amount. Legacy decimal strings are not rewritten; a demo map must
match the bound bundle maxima exactly and use canonical scoring amounts.
Summation uses Decimal with sufficient integer/carry/fraction precision and fixed exponent
limits independent of caller context; no float conversion, normalization rounding or
context-default sum. Result e.g. 10^30+0.01 is "1000000000000000000000000000000.01".
Output encoding uses existing canonical JSON over typed dataclasses; decimal values remain
strings and round-trip via load_json/canonical_json, not JSON floats.

## Limits

Deterministic mapping cannot correct a model's wrong levels: recorded ambiguous text can
produce demo 0/6. Review/demo-only and retained negative math observations are mandatory.
No checker, critic, offsets, orchestration, W10 runner, DB, web or official release.

CLI --replay-response explicitly selects RecordedProvider instead of HTTP (mutually exclusive
with endpoint/network opt-in). It reads bounded local bytes through normal ModelEvaluator
validation; stderr labels replay, original producer identity/hash is retained for historical
reproducibility, not proof of a fresh network call. Missing file => adapter_error; malformed
bytes => malformed_reply. No scoring rules enter the provider payload.

## Targeted replay integrity amendment (independent review #5803614107)

Exact RecordedProvider now binds current payload to sibling provider_request.json and checks
both byte hashes against the model trace in sibling result.json (legacy v2 or nested v3).
Missing/malformed sidecars fail closed; inconsistent payload/response/producer gives adapter_error.
No silent fallback. Alternative stderr-only marking cannot protect API consumers; permitting
all arbitrary bytes as matched was the reproduced defect. No cryptographic registry is added.

Explicit UnboundRecordedProvider / CLI --unbound-replay-response preserves intentional
fake/contract injection without claimed pairing. It is mutually exclusive with bound replay,
endpoint and network opt-in. Candidate validation and synthetic scoring authority remain intact.
Proposed v3 output additionally carries analysis_origin={kind,binding}, analysis_scope=
pre_scoring_snapshot and readable stage_note. kind: injected/live_transport/recorded_replay/
unbound_replay; binding: unverified/not_applicable/not_checked/matched/mismatch/unavailable.
Matched means consistency with the selected local record, not authentication by Groq or math truth.
Changed submissions (even valid rehashes) cannot use foreign replies as matched replay.

The embedded legacy analysis remains byte-identical and predates the separate scoring stage;
its historical "no ... scoring ran" note is scoped by the new fields. Old recorded v3 bytes
are preserved, while regenerated v3 adds metadata; v1/v2 encoding is unchanged. This is an
amendment to this still-Proposed output contract, not a silent change to an accepted v1/v2.
Adapter provenance is a per-call snapshot; early/budget failures cannot inherit an old match.
No Core, prompt, teacher approval or mathematical mechanism was changed. Full record forgery
(request+response+receipt coherently replaced) is outside local hash consistency, explicitly
not solved by this mechanism. Execution from trusted Python code is not sandboxed.

ModelEvaluator snapshots adapter origin per execution (including failed calls), while early
Core rejection has no matched origin. Effectful evaluator/provider instances are per-run
for concurrency; immutable domain analysis records are unchanged. No generic routing/registry
or new intellectual mechanism is introduced.

CLI unbound replay requires --demo-scoring so v3 JSON always exposes its unverified origin;
legacy v1/v2 JSON is unchanged. For legacy API calls, ModelEvaluator.origin exposes provenance
programmatically without changing the historical analysis.

Receipts with an explicit unbound/injected origin cannot be promoted to matched by replaying
the newly recorded files. Only known live-transport or already matched origin is eligible;
legacy v2/v3 receipts without the new field remain supported, not cryptographically authenticated.
