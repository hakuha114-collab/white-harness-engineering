#!/usr/bin/env python3
"""Run repository-local Harness 2.0 checks."""

from __future__ import annotations

import os
import py_compile
import subprocess
import sys
import tempfile
from pathlib import Path


# Keep the subprocess and the parent on the same physical macOS temp path.
if sys.platform == "darwin":
    os.environ["TMPDIR"] = str(Path(tempfile.gettempdir()).resolve())
    tempfile.tempdir = None

ROOT = Path(__file__).resolve().parents[1]
PYTHON_FILES = [
    *sorted((ROOT / "runtime").glob("*.py")),
    *sorted((ROOT / "scripts").glob("*.py")),
    *sorted((ROOT / "scripts").glob("*/*.py")),
]


def compile_python() -> None:
    with tempfile.TemporaryDirectory(prefix="white-harness-compile-") as temp:
        for index, path in enumerate(PYTHON_FILES):
            target = Path(temp) / f"{index}-{path.stem}.pyc"
            py_compile.compile(str(path), cfile=str(target), doraise=True)


def run_unittest() -> None:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=ROOT,
        check=True,
        env=env,
    )


def run_gate_samples() -> None:
    samples = [
        ["scripts/check-spec/check_spec.py", "tests/fixtures/SPEC_PASS.md", "--json"],
        ["scripts/check-design/check_design.py", "tests/fixtures/DESIGN_PASS.md", "--json"],
        ["scripts/check-risk/check_risk.py", "tests/fixtures/RISK_PASS.md", "--json"],
        [
            "scripts/check-review-pass/check_review_pass.py",
            "tests/fixtures/review_pass.md",
            "--review-config",
            "tests/fixtures/review_engine_disabled.json",
            "--json",
        ],
        ["scripts/check-test-coverage/check_test_coverage.py", "tests/fixtures/coverage_pass.json", "--json"],
    ]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    for sample in samples:
        subprocess.run(
            [sys.executable, *sample],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
            env=env,
        )


def main() -> int:
    compile_python()
    run_unittest()
    run_gate_samples()
    print("self-check PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
