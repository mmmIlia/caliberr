# ADR-0013 — one project configuration and shared provider boundary

**Status: Proposed.** [Issue #48](https://github.com/mmmIlia/caliberr/issues/48).
The existing v3 file plan remains the execution contract. Project configuration
discovers files by directory convention and compiles that plan in memory.
CLI, callers of `run_project` and the external comparison use the same path.

The native Gemini adapter translates each stage's history around the existing
Dialogue. Both provider formats use the same bounded HTTP worker. The file layer
retains exact outgoing bytes and original replies separately from normalized
messages. A configured 503 retry is bounded by the current exchange deadline.
The scope of tool execution remains with the file engine; a transport retry
never executes a tool.

Explicit points in a frozen bundle must agree with any separately supplied map
before evaluation. Existing trusted mappings remain supported for bundles whose
level points are absent. The scored wire format and Decimal arithmetic are
unchanged.

An independent project runner and a provider SDK would introduce duplicate
execution boundaries. This design retains the injectable file API and legacy
manifests. Historical research executors and their inputs are preserved in
[archive refs](../experiments/README.md); current comparisons use the public API.
