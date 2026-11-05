# First Codex assignment: only after owner reviews foundation

**Assignment:** prepare a reviewable **R0/W02** improvement to the illustrative mathematical task/rubric fixtures and draft the minimal **W03 contract RFC**. Do not write the grading engine or pick arbitrary checkers. This is a task-design PR, not product implementation.

1. Read `README.md`, `AGENTS.md`, `docs/PRODUCT.md`, `docs/DECISIONS.md`, `docs/ARCHITECTURE.md`, `docs/ACCEPTANCE.md`, `docs/ROADMAP.md`. Do **not** consult or import the old Caliber repo.
2. From the three synthetic math tasks described in `docs/ACCEPTANCE.md`, draft explicit **illustrative** rubrics with discrete levels, allowed methods and edge cases. Where teacher judgment is needed (e.g. constant of integration, conditional follow-through, method restrictions), mark as **open**, not arbitrarily normative.
3. Produce a short RFC for the smallest public data contracts and error taxonomy required by W06/W07, with 1–3 design alternatives for public boundary choices. Do not mandate private Python classes or frontend framework.
4. Propose concrete AC links and the first 2–4 **Ready** engineering issues for R1, but leave blocked questions visible. Do not create production code, migrations, provider integrations, external network calls, live datasets or deployments.
5. Run `python3 tools/check_repo.py` and `python3 -m unittest discover -s tests -v`; report results honestly. Create a reviewable PR; do **not** merge without owner approval.

**Done when:** an independent engineer can understand the first user-facing slice without chat history, the rubrics are clearly labeled synthetic vs teacher-approved, and open teacher decisions are enumerated. If no reviewer/approval is available, return a bounded blocked report rather than guessing.
