"""Scan repository files for credential shapes without reading environment values.

Reports contain only rule names, relative paths and line numbers, never matches.
Gzip event archives are scanned after decompression. This is a shape check, not
a guarantee that arbitrary opaque strings cannot be credentials.
"""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
RULES = {
    "provider_key": re.compile(r"\b(?:sk|rk|pk)-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    "aws_access_id": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\b"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "literal_bearer": re.compile(r"Bearer[ \t]+[A-Za-z0-9._~+/-]{24,}"),
    "literal_key_assignment": re.compile(
        r"(?:OPENMINDS_API_KEY|api_key|api_secret)[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_+./=-]{24,}[\"']",
        re.IGNORECASE),
}


def scan(root: Path = ROOT) -> dict:
    findings, unreadable, binary = [], [], []
    scanned = archives = caches = 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts or not path.is_file():
            continue
        if "__pycache__" in relative.parts or path.suffix in {".pyc", ".pyo"}:
            caches += 1
            continue
        if path.is_symlink():
            unreadable.append({"path": relative.as_posix(), "reason": "symlink_not_followed"})
            continue
        try:
            compressed = path.suffix == ".gz"
            handle = gzip.open(path, "rt", encoding="utf-8") if compressed else path.open(encoding="utf-8")
            with handle:
                for number, line in enumerate(handle, 1):
                    for rule, pattern in RULES.items():
                        if pattern.search(line):
                            findings.append({"path": relative.as_posix(), "line": number, "rule": rule})
            archives += int(compressed)
        except UnicodeError:
            binary.append(relative.as_posix())
            continue
        except (OSError, EOFError):
            unreadable.append({"path": relative.as_posix(), "reason": "read_failed"})
            continue
        scanned += 1
    return {
        "status": "passed" if not findings and not unreadable and not binary else "review_required",
        "scope": "all repository text and decompressed gzip; .git and Python bytecode excluded",
        "environment_values_read": False, "matched_text_recorded": False,
        "scanned_files": scanned, "gzip_archives": archives,
        "excluded_python_cache_files": caches, "binary_files": binary,
        "unreadable_files": unreadable, "findings": findings,
        "rules": list(RULES),
        "synthetic_markers": [{"path": "tests/test_agent_adapter.py",
                               "annotation": "module docstring labels all markers as fabricated"}],
        "limitation": "shape scan cannot identify every arbitrary opaque credential",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = scan()
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
