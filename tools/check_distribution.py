"""Verify distributable resources and keep experiment data outside the package."""

import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath


def check(names: list[str], *, sdist: bool) -> None:
    paths = [PurePosixPath(name) for name in names]
    if sdist:
        paths = [PurePosixPath(*path.parts[1:]) for path in paths]
    directories = {path.parts[0] for path in paths if path.parts}
    assert not directories & {"examples", "experiments", "tests", "docs", "sandbox"}, directories
    root = Path(__file__).resolve().parents[1]
    resources = (*root.glob("caliberr/prompts/*.txt"), *root.glob("caliberr/fixtures/*.json"))
    required = {PurePosixPath(file.relative_to(root)) for file in resources}
    required.add(PurePosixPath("caliberr/py.typed"))
    assert required <= set(paths), required - set(paths)
    if sdist:
        assert PurePosixPath("README.md") in paths
    assert not any(
        path.parts
        and path.parts[0] == "caliberr"
        and path.stem
        in {
            "diagnostics",
            "experiment",
            "experiment_plan",
            "experiment_records",
            "experiment_metrics",
        }
        for path in paths
    )


def main() -> None:
    sdist, wheel = sys.argv[1:]
    with tarfile.open(sdist) as source:
        check(source.getnames(), sdist=True)
    with zipfile.ZipFile(wheel) as distribution:
        names = distribution.namelist()
        check(names, sdist=False)
        (metadata,) = [name for name in names if name.endswith(".dist-info/METADATA")]
        contents = distribution.read(metadata).decode("utf-8")
        assert "Description-Content-Type: text/markdown" in contents
        assert (
            contents.partition("\n\n")[2].strip()
            == (Path(__file__).resolve().parents[1] / "README.md")
            .read_text(encoding="utf-8")
            .strip()
        )
    print("Both distributions contain runtime resources and exclude research artifacts.")


if __name__ == "__main__":
    main()
