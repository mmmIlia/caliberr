"""Verify distributable resources and keep experiment data outside the package."""

import sys
import tarfile
import zipfile
from pathlib import PurePosixPath


def check(names: list[str], *, sdist: bool) -> None:
    paths = [PurePosixPath(name) for name in names]
    if sdist:
        paths = [PurePosixPath(*path.parts[1:]) for path in paths]
    directories = {path.parts[0] for path in paths if path.parts}
    assert not directories & {"examples", "experiments", "tests", "docs", "sandbox"}, directories
    required = {
        PurePosixPath("caliberr/prompts/file-grading-8.txt"),
        PurePosixPath("caliberr/prompts/file-grading-9-python.txt"),
        PurePosixPath("caliberr/fixtures/limit_demo_rubric.json"),
        PurePosixPath("caliberr/py.typed"),
    }
    assert required <= set(paths), required - set(paths)


def main() -> None:
    sdist, wheel = sys.argv[1:]
    with tarfile.open(sdist) as source:
        check(source.getnames(), sdist=True)
    with zipfile.ZipFile(wheel) as distribution:
        check(distribution.namelist(), sdist=False)
    print("Both distributions contain runtime resources and exclude research artifacts.")


if __name__ == "__main__":
    main()
