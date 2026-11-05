# Vocabulary — use only where it reduces ambiguity

| Term | Meaning and where it appears |
| --- | --- |
| **PRD** | Product Requirements Document → [PRODUCT](PRODUCT.md), the why/users/scope |
| **FR / NFR** | Functional / Non-Functional Requirement → [REQUIREMENTS](REQUIREMENTS.md) |
| **SRS** | Software Requirements Specification → combined product, requirements, contracts and tests |
| **AC / AT** | Acceptance Criteria / Acceptance Tests → [ACCEPTANCE](ACCEPTANCE.md), executable test evidence later |
| **DoR / DoD** | Definition of Ready / Done → [ENGINEERING](ENGINEERING.md), stage gates not vibes |
| **RFC / ADR** | Request for Comments / Architecture Decision Record → review options then record accepted technical choice in `adr/` |
| **RTM** | Requirements Traceability Matrix → `FR/NFR → AC → work item → Issue/PR → test`; verified in project checks as work progresses |
| **WBS** | Work Breakdown Structure → ordered slices in `planning/work_items.json` and generated [Roadmap](ROADMAP.md) |
| **CI/CD** | Continuous Integration / Delivery → automated checks; CI alone does not imply safe release |
| **Kanban/WIP** | Work-status board / Work in Progress limits → GitHub Issues / optional GitHub Project; status not maintained twice |
| **API/SDK** | Application Programming Interface / Software Development Kit → Core boundaries and checker plugins |
| **AST/IR** | Abstract Syntax Tree / Intermediate Representation → math claims and parsed steps; not automatically faithful to original student text |
| **CAS/SMT** | Computer Algebra System / Satisfiability Modulo Theories → scoped subject checks, e.g., SymPy/Z3; not universal proof |
| **PRT** | Potential Response Tree → STACK-like conditional subject scoring policy |
| **DAG** | Directed Acyclic Graph → execution plan and constrained dependency graph |
| **RAG** | Retrieval-Augmented Generation → optional task knowledge retrieval with source provenance |
| **HITL** | Human In The Loop → teacher editing/approving AI proposal |
| **H1/H2/H3** | Grading correctness / total teacher time / deployment-demand hypotheses |
| **MAE** | Mean Absolute Error → one research metric, not sufficient for high-stakes readiness |
| **PRM/SFT** | Process Reward Model / Supervised Fine-Tuning → future only with independent expert data |
| **LMS/LTI** | Learning Management System / Learning Tools Interoperability → optional integration adapters |
| **BYOK** | Bring Your Own Key → optional model-provider configuration |
| **R0–R6** | Functional deliveries in [Roadmap](ROADMAP.md); one product. Active stage has a **specific** contract (e.g. [R1](releases/R1_BASELINE_GRADER.md)), not just repeated general FR/AC |
| **R1-AC01…** | Stage-specific acceptance conditions; unique to a release. A Wxx Issue additionally has its **own** observable acceptance examples. Do not invent new expansions of FR/NFR for each stage |
| **C01–C20** | Research capability IDs in [CAPABILITIES](CAPABILITIES.md); slot does not mean implemented |
| **A–G** | Experimental arms in [EVALUATION](EVALUATION.md), **same research labels**, clean A baseline instead of old code |
