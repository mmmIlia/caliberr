# Caliberr

Read README, the current GitHub Issue and relevant accepted ADRs. Check the
active branch and upstream refs. Follow [OWNER_PLAYBOOK](docs/OWNER_PLAYBOOK.md)
for authority and [ENGINEERING](docs/ENGINEERING.md) for verification.

Keep the provider-independent Core, strict model validation, scoped tools and
Decimal scoring separate. Reuse the public file engine and its bounded
Dialogue. Keep provider code, experiment plans and gold outside domain logic.
A technical failure or an unknown level never becomes a zero.

Work on one agreed slice. Preserve historical artifacts by immutable refs.
Use synthetic inputs, no live or paid calls without permission, and no
unisolated execution of model code. Never publish credentials or student data.
Test actual public behavior with focused positive and negative cases, then
open one PR for independent review. Report exact evidence and limits in Russian.
