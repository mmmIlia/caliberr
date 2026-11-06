#!/usr/bin/env python3
"""Fail fast on documentary drift; does NOT validate mathematical grading code."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = [
    "README.md",
    "AGENTS.md",
    "docs/PRODUCT.md",
    "docs/DECISIONS.md",
    "docs/ARCHITECTURE.md",
    "docs/REQUIREMENTS.md",
    "docs/CAPABILITIES.md",
    "docs/ROADMAP.md",
    "docs/EVALUATION.md",
    "docs/ENGINEERING.md",
    "docs/ACCEPTANCE.md",
    "docs/SECURITY.md",
    "docs/UX.md",
    "docs/GLOSSARY.md",
    "docs/SOURCES.md",
    "docs/OWNER_PLAYBOOK.md",
    "docs/TECH_CHOICES.md",
    "adr/0001-clean-start.md",
    "planning/work_items.json",
    "tools/build_plan.py",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/01-engineering.md",
    ".github/workflows/docs-integrity.yml",
]
LINK = re.compile(r'(?<!!)\[[^\]\n]+\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
FR = re.compile(r"\bFR-(\d{2})\b")
NFR = re.compile(r"\bNFR-(\d{2})\b")
CAP = re.compile(r"\bC(?:0[1-9]|1\d|20)\b")


def relative_links_broken(path: Path) -> list[str]:
    problems: list[str] = []
    text = path.read_text(encoding="utf-8")
    for raw in LINK.findall(text):
        if raw.startswith(("http://", "https://", "mailto:", "#")):
            continue
        local = unquote(raw.split("#")[0])
        if not local:
            continue
        if (
            not (path.parent / local).resolve().is_file()
            and not (path.parent / local).resolve().is_dir()
        ):
            problems.append(f"{path.relative_to(ROOT)}: broken relative link {raw}")
    return problems


def validate_plan(items: list[dict[str, Any]]) -> list[str]:
    errs: list[str] = []
    ids = [x.get("id") for x in items]
    expected = [f"W{i:02d}" for i in range(1, len(ids) + 1)]
    if ids != expected:
        errs.append("Ordered work IDs must be sequential W01–Wnn without gaps/duplicates")
    known = set()
    phases = {f"R{i}" for i in range(7)}
    from_phase = [
        int(x.get("phase", "RX")[-1]) for x in items if re.fullmatch(r"R[0-6]", x.get("phase", ""))
    ]
    if len(from_phase) != len(items) or from_phase != sorted(from_phase):
        errs.append("Phase assignment must be R0–R6 and nondecreasing")
    for item in items:
        wid = item.get("id", "missing-id")
        if item.get("phase") not in phases:
            errs.append(f"{wid}: invalid phase")
        if not all(
            item.get(k) for k in ("name_ru", "why_ru", "outcome_ru", "capabilities", "requirements")
        ):
            errs.append(f"{wid}: missing why/outcome/capability/requirements or Russian owner copy")
        if item.get("track") not in ("engine", "later_product"):
            errs.append(f"{wid}: invalid track")
        if item.get("track") == "later_product" and item.get("phase") != "R6":
            errs.append(f"{wid}: later product must not be in R0–R5")
        if item.get("track") == "engine" and item.get("phase") == "R6":
            errs.append(f"{wid}: engine phase must be R0–R5")
        if "execution" in item:
            errs.append(f"{wid}: execution state duplicates GitHub Issue status; remove from plan")
        issue_url = item.get("issue_url")
        if issue_url is not None and not re.fullmatch(
            r"https://github\.com/mmmIlia/caliberr/issues/[1-9]\d*", issue_url
        ):
            errs.append(f"{wid}: invalid GitHub issue URL")
        for dep in item.get("depends_on", []):
            if dep not in known:
                errs.append(f"{wid}: dependency {dep} is missing, future or cyclic")
        for cap in item.get("capabilities", []):
            if not re.fullmatch(r"C(0[1-9]|1[0-9]|20)", cap):
                errs.append(f"{wid}: invalid capability {cap}")
        for fr in item.get("requirements", []):
            if not re.fullmatch(r"FR-(0[1-9]|1[0-8])", fr):
                errs.append(f"{wid}: invalid requirement {fr}")
        known.add(wid)
    return errs


def validate_releases(releases: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[str]:
    """Every work item must be represented by exactly one owner-visible delivery."""
    errors: list[str] = []
    expected = [f"R{i}" for i in range(7)]
    if [r.get("id") for r in releases] != expected:
        errors.append("Functional releases must be exactly R0..R6, ordered and unique")
    required = ("name_ru", "before_ru", "after_ru", "demo_ru", "experiment_ru", "limitations_ru")
    for release in releases:
        rid = release.get("id", "unknown")
        spec_path = release.get("spec_path")
        if rid == "R1" or "spec_path" in release:
            if not isinstance(spec_path, str) or not spec_path.strip():
                errors.append(f"{rid}: required release specification link is missing")
            else:
                target = (ROOT / spec_path).resolve()
                release_dir = (ROOT / "docs" / "releases").resolve()
                if (
                    not target.is_relative_to(release_dir)
                    or target.suffix != ".md"
                    or not target.is_file()
                ):
                    errors.append(f"{rid}: release specification link is missing")
        if not all(isinstance(release.get(k), str) and release[k].strip() for k in required):
            errors.append(f"{rid}: missing demonstrated result, mechanisms evidence or limitations")
        estimate = release.get("estimate_codex_assignments")
        if (
            not isinstance(estimate, list)
            or len(estimate) != 2
            or any(type(n) is not int or n < 1 for n in estimate)
            or estimate[0] > estimate[1]
        ):
            errors.append(f"{rid}: invalid rough engineering assignment range")
        if not any(item.get("phase") == rid for item in items):
            errors.append(f"{rid}: release contains no work items")
    return errors


def forbidden_paths(root: Path) -> list[str]:
    # Application modules are expected once implementation starts. Only private data must be absent.
    restricted = ("student_data", "private", "real_submissions", "secrets")
    return [x for x in restricted if (root / x).exists()]


def audit() -> list[str]:
    errors: list[str] = []
    for name in REQUIRED:
        if not (ROOT / name).is_file():
            errors.append(f"Missing required file: {name}")
    if errors:
        return errors
    for path in ROOT.rglob("*.md"):
        if ".git" in path.parts:
            continue
        errors.extend(relative_links_broken(path))
    data = json.loads((ROOT / "planning" / "work_items.json").read_text(encoding="utf-8"))
    items = data["items"]
    errors.extend(validate_plan(items))
    errors.extend(validate_releases(data.get("releases", []), items))
    from build_plan import render

    if (ROOT / "docs/ROADMAP.md").read_text(encoding="utf-8") != render(items, data["releases"]):
        errors.append("ROADMAP.md has drifted: run python3 tools/build_plan.py")
    req_text = (ROOT / "docs/REQUIREMENTS.md").read_text(encoding="utf-8")
    caps_text = (ROOT / "docs/CAPABILITIES.md").read_text(encoding="utf-8")
    for i in range(1, 19):
        token = f"FR-{i:02d}"
        if token not in req_text:
            errors.append(f"Missing functional requirement {token}")
    for i in range(1, 13):
        token = f"NFR-{i:02d}"
        if token not in req_text:
            errors.append(f"Missing nonfunctional requirement {token}")
    acceptance_text = (ROOT / "docs/ACCEPTANCE.md").read_text(encoding="utf-8")
    for i in range(1, 19):
        token = f"FR-{i:02d}"
        if token not in acceptance_text:
            errors.append(f"Functional requirement lacks explicit acceptance coverage: {token}")
    for i in range(1, 21):
        token = f"C{i:02d}"
        if token not in caps_text:
            errors.append(f"Missing capability {token}")
    acceptance = (ROOT / "docs/ACCEPTANCE.md").read_text(encoding="utf-8")
    for i in range(1, 22):
        token = f"AC-{i:02d}"
        if token not in acceptance:
            errors.append(f"Missing acceptance case {token}")
    for i in range(7):
        if f"R{i}" not in (ROOT / "docs/ROADMAP.md").read_text(encoding="utf-8"):
            errors.append(f"Roadmap missing R{i}")
    for name in forbidden_paths(ROOT):
        errors.append(f"Forbidden student-data/private directory tracked at repo root: {name}")
    return errors


def main() -> None:
    errors = audit()
    if errors:
        print("DOCUMENTATION CHECK FAILED")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print(
        "OK: required docs, local links, R0–R6 functional deliveries, ordered W01–W33 dependencies, C01–C20, FR/NFR, AC and generated roadmap"
    )
    print(
        "Note: no application code, quality, live GitHub state or mathematical performance was tested."
    )


if __name__ == "__main__":
    main()
