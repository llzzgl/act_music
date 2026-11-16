"""Run the project's static checks and test suite with one command.

Usage::

    python tools/check.py                 # ruff + compileall + pytest
    python tools/check.py --render        # ... plus a MIDI -> WAV smoke render
    python tools/check.py --skip-tests    # static checks only

The script is the single source of truth referenced by the docs and by the
clean-environment acceptance procedure.
"""

from __future__ import annotations

import argparse
import compileall
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK_TMP = ROOT / "storage" / "worktmp" / "check"
EXCLUDED = re.compile(r"[\\/](\.venv|\.conda|__pycache__|build|dist)[\\/]")
SOURCE_DIRS = ("backend", "tools")


def _prepare_environment() -> None:
    """Keep every temporary file inside the workspace (sandbox-safe)."""
    CHECK_TMP.mkdir(parents=True, exist_ok=True)
    mpl = CHECK_TMP / "matplotlib"
    mpl.mkdir(exist_ok=True)
    os.environ["TMP"] = str(CHECK_TMP)
    os.environ["TEMP"] = str(CHECK_TMP)
    os.environ.setdefault("MPLCONFIGDIR", str(mpl))


def _ruff_executable() -> str | None:
    found = shutil.which("ruff")
    if found:
        return found
    for candidate in (
        ROOT / ".venv" / "Scripts" / "ruff.exe",
        ROOT / ".venv" / "bin" / "ruff",
        ROOT / ".conda" / "envs" / "midi" / "Library" / "bin" / "ruff.exe",
        ROOT / ".conda" / "envs" / "midi" / "bin" / "ruff",
    ):
        if candidate.exists():
            return str(candidate)
    return None


def _run(command: list[str], label: str) -> bool:
    print(f"\n[{label}] {' '.join(command)}")
    completed = subprocess.run(command, cwd=ROOT, check=False)
    if completed.returncode != 0:
        print(f"[{label}] FAILED with exit code {completed.returncode}")
        return False
    print(f"[{label}] ok")
    return True


def _compile() -> bool:
    print("\n[compileall] backend/ and tools/ (pycache cleared first)")
    for directory in SOURCE_DIRS:
        target = ROOT / directory
        if not target.is_dir():
            print(f"[compileall] missing directory {target}")
            return False
        ok = compileall.compile_dir(
            str(target),
            quiet=1,
            force=True,
            rx=EXCLUDED,
        )
        if not ok:
            return False
    print("[compileall] ok")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-ruff", action="store_true")
    parser.add_argument("--skip-compile", action="store_true")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument(
        "--render",
        action="store_true",
        help="also render one MIDI file to WAV through the FluidSynth CLI",
    )
    args = parser.parse_args(argv)

    _prepare_environment()
    results: dict[str, bool] = {}

    if not args.skip_ruff:
        ruff = _ruff_executable()
        if ruff is None:
            print("[ruff] not found; install it with `uv sync` or `uv tool install ruff`")
            results["ruff"] = False
        else:
            results["ruff"] = _run([ruff, "check", "backend", "tools"], "ruff")

    if not args.skip_compile:
        results["compileall"] = _compile()

    if not args.skip_tests:
        results["pytest"] = _run(
            [sys.executable, "-m", "pytest", "-q"], "pytest"
        )

    if args.render:
        results["render"] = _run(
            [
                sys.executable,
                "-m",
                "backend.cli.main",
                "--pattern",
                "arpeggio",
                "--json",
            ],
            "render",
        )

    failed = [name for name, ok in results.items() if not ok]
    print("\nsummary:", ", ".join(f"{name}={'ok' if ok else 'FAILED'}" for name, ok in results.items()))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
