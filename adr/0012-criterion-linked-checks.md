# ADR-0012 — criterion-linked Python checks

**Status: Proposed.** [Issue #61](https://github.com/mmmIlia/caliberr/issues/61),
FR-05/08/15/17. Extends the experimental file configuration in
[ADR-0010](0010-linear-file-stages.md).

A v3 group can set `"check_contract": "criterion-checks-1"` with one tool-enabled
grading stage and `python_execute` scoped to the evaluation. The stage declares
`checks` instead of `code`, with one to four claim, criterion ID and code entries.
All entries pass argument validation before the interpreter starts. A batch uses
the existing session and one timeout, aggregate code and output limits, and one
tool-event reservation. The tool event retains the arguments and separate ordered
results. Ordinary Python exceptions are reported per entry.

The final JSON in the same Dialogue includes a private audit per criterion.
References identify successful checks in that criterion by one-based call index
and position. The original response and tool events remain in the trace. The
validated response projects the existing four fields into the strict candidate
parser and Decimal scorer. The extension records model assertions and tool output.
It does not establish that the code checks the stated claim or that the reasoning
justifies a level.

A second analysis stage would add an exchange and separate the fact from grading.
This opt-in contract instead captures the target before each computation and
validates references within one Dialogue. Existing configurations retain their
prompts, tool contract and recorded artifacts.
