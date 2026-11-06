## Why and what changed
Work item `Wxx` / Issue #...; applicable global FR/NFR/AC, **release-specific Rxx-AC and task-specific scenarios**; previous *observed* behavior → working result. Links alone do not prove acceptance.

## Design and compatibility
- Boundaries changed, ADR/RFC if material, alternatives and reason for chosen approach.
- Supported and unsupported mathematical scope, assumptions and risks.
- No product-scoring policy invented without teacher/owner authority.

## Owner-facing status and handoff
- **Source preflight:** main SHA, Issue/ADR/release spec/CI actually read; inaccessible sources and contradictions explicitly stated.
- **Absolute position:** phase/work item, capabilities proposed vs implemented vs independently checked vs measured, Issue/PR state.
- **Relative change:** what changed, how/why, benefits, trade-offs, remaining risks.
- **Owner action needed (or explicitly none):** ...
- **Next justified work / blocker:** ...

## Demonstration
- Reproduction steps using a **synthetic** fixture, with actual input/expected vs observed output and CLI/API/browser evidence; state what does *not* yet work. Reference concrete stage/task acceptance.

## Actual verification (do not mark unrun as passed)
| Check | Command or CI URL | PASS / FAIL / NOT RUN and reason |
| --- | --- | --- |
| Documentation integrity | `python3 tools/check_repo.py` | |
| Unit/property/contracts | | |
| Negative/UNKNOWN/tool_error | | |
| Integration/browser E2E if affected | | |
| Security/data isolation if affected | | |
| Expert-gold eval if measured | | |

## Definition of Done
- [ ] Acceptance criteria satisfied with executable evidence
- [ ] Reviewer independent of author checked failure modes and design
- [ ] Trace/versions, security and privacy reviewed
- [ ] Docs/ADR/work item links updated; no misleading H1/production claims
- [ ] Owner approval for scoring semantics, paid providers, personal data, deployment or official release when applicable

**Do not merge just because CI passes.**
