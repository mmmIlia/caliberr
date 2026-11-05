# ADR-0001: Clean start, independent grading product

**Status:** Accepted (owner direction)
**Date:** 2026-11-05
**Decision owner:** Product owner
**Related:** D-01, D-02, FR-04, NFR-06

## Context

The previous Caliber project has a thin one-shot grader and substantial historical documentation, while the new target has distinct mathematical interpretation, verification, causal policy and assurance responsibilities. Owner explicitly requested a **new repo `caliberr`, independent of the old code and legacy instructions**.

## Options

A. Reuse old repo and gradually refactor: avoids reimplementing platform features, but preserves coupled historical assumptions and document ambiguity.
B. New codebase, import old modules selectively: saves portions of code, but requires auditing/migration.
C. New independent repository and contracts: clear start, easier coherent architecture, but forces reimplementation of any required platform controls.

## Decision

**C.** Do not import old repository content or depend on its packages/schemas. Research concepts may be independently implemented. Even code with good legacy behavior must be independently re-designed and tested if included in the new product.

## Consequences

No backward compatibility or historical student record migration is required. **Do not mistake this for permission to omit authorization, immutable state, auditing or release safety**. The new system must implement those deliberately with tests. Avoid premature framework selection; see proposed future ADR for tech stack.

## Validation

Fresh repo file inventory contains no old application source, no git submodules, no student data, and only new authoritative docs; Core contracts have no legacy ID reliance.
