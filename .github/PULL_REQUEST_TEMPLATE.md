## Why and what changed
Work item `Wxx` / Issue #...; FR/NFR/AC IDs; previous behavior → working result.

## Design and compatibility
- Boundaries changed, ADR/RFC if material, alternatives and reason for chosen approach.
- Supported and unsupported mathematical scope, assumptions and risks.
- No product-scoring policy invented without teacher/owner authority.

## Owner-facing status and handoff
- **Absolute position:** phase/work item, capabilities implemented vs planned, Issue/PR state.
- **Relative change:** what changed, how/why, benefits, trade-offs, remaining risks.
- **Owner action needed (or explicitly none):** ...
- **Next justified work / blocker:** ...

## Demonstration
- Reproduction steps using a **synthetic** fixture, with expected outcome, CLI/API/browser evidence.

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
