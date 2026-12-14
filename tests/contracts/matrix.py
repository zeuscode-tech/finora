"""Check the reviewed API inventory without regenerating (and losing) its notes."""

from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[2]
METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def inventory(spec):
    return {
        f"{method.upper()} {path}"
        for path, methods in spec["paths"].items()
        for method in methods
        if method in METHODS
    }


def check(spec):
    matrix = (ROOT / "docs/28_API_Implementation_Matrix.md").read_text()
    rows = re.findall(r"^\| `([A-Z]+ /[^`]+)` \| ([^|]+) \|", matrix, re.MULTILINE)
    stated = {key: status for key, status in rows}
    expected = inventory(spec)
    if len(stated) != len(rows) or expected != set(stated):
        raise ValueError(
            f"API matrix drift: {len(rows)-len(stated)} duplicate rows; "
            f"missing {sorted(expected-stated.keys())}; extra {sorted(stated.keys()-expected)}"
        )
    if f"OpenAPI v{spec['info']['version']}" not in matrix:
        raise ValueError("API matrix version is out of date.")
    implemented = sum(status.startswith("Implemented") for status in stated.values())
    print(f"API matrix: {len(expected)} operations, {implemented} marked implemented.")


if __name__ == "__main__":
    check(
        yaml.safe_load(
            (ROOT / "docs/architecture/10_API_Specification.yaml").read_text()
        )
    )
