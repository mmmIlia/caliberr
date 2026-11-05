# Teacher experience · progressive, real vertical slices

**Product principle:** every few Core increments must be inspectable by a human in a browser. This is a headless engine with a usable view, not a showcase for unrelated pages.

## MVP-1 (early, after direct Core)

One teacher demo screen: (1) task text; (2) structured rubric with explicit version; (3) student typed answer with LaTeX preview; (4) Run button with bounded request state; (5) proposed per-criterion levels and rationale; (6) explicit `unknown` / `needs_review` / error without false zero; (7) source-run/model/version and “synthetic / live” clearly identified. No student account or institutional release required yet.

## MVP-2 (meaningful assessment)

Two-column original solution / structured explanation, highlighting exact source spans and claim provenance. Display alternatives, methods, milestones, formal checker verdict and assumptions, root/dependent errors, rubric policy attribution and partial-credit reasoning. Teacher can edit a level and reason and see deterministic totals; changes recorded separately from model proposal. A beautifully designed screen cannot hide lack of verified support.

## Teacher studio and pilot

Batch queue, filters for unresolved, quick accept/edit, versioned teacher decision, export, appeal trail (if in pilot), accessible keyboard navigation, responsive layout, latency and error visibility. Prefer reusing shared components within **new** codebase only, not porting old UI. Design system and exact framework remain an engineer proposal until acceptance.

## Acceptance / usability

For each milestone, show at least one complete browser journey with screenshots or Playwright evidence and the exact data fixture. Wrong task/rubric, disconnected provider, unsupported math and corrupted source span must be visible and recoverable. Measure H2 *total teacher work* on permitted pilot data; do not call UX improved without observation.
