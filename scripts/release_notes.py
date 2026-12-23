"""Print the CHANGELOG section of one version, or fail when it is missing."""

from __future__ import annotations

import re
import sys
from pathlib import Path


def section(version: str, text: str) -> str:
    match = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if not match or not match.group(1).strip():
        raise SystemExit(f"CHANGELOG.md has no notes for {version}")
    return match.group(1).strip()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    changelog = Path(__file__).parent.parent / "CHANGELOG.md"
    print(section(sys.argv[1], changelog.read_text(encoding="utf-8")))
