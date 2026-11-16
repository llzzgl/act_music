"""Thin, testable wrapper around the Audiveris command-line interface.

Audiveris is an external native/Java tool, not a Python package: the Python
binding story is deliberately not used here.  The wrapper builds an argument
list (never a shell string), gives the process an isolated writable home, and
checks the produced ``.mxl`` file instead of trusting the exit code alone.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TIMEOUT = 240
DEFAULT_WORK_DIR = PROJECT_ROOT / "storage" / "worktmp" / "audiveris"

ENGINE_NAME = "audiveris"


class AudiverisError(RuntimeError):
    """Raised when Audiveris is missing, fails, or produces no MusicXML."""


@dataclass(frozen=True)
class AudiverisRun:
    image: Path
    output_dir: Path
    exit_code: int
    command: tuple[str, ...]
    stdout: str
    stderr: str
    duration_seconds: float
    mxl_path: Path | None
    log_path: Path | None
    engine_version: str

    def as_dict(self) -> dict[str, object]:
        return {
            "exit_code": self.exit_code,
            "command": list(self.command),
            "duration_seconds": round(self.duration_seconds, 3),
            "mxl_path": str(self.mxl_path) if self.mxl_path else None,
            "log_path": str(self.log_path) if self.log_path else None,
            "engine_version": self.engine_version,
        }


def _java_executable(root: Path) -> Path | None:
    """Return the JVM shipped with Audiveris on this platform, if present.

    The Windows/Linux packages use ``runtime/bin/java[.exe]``; the macOS
    ``.app`` bundle (jpackage layout) puts it under
    ``runtime/Contents/Home/bin/java``.
    """
    for relative in (
        Path("runtime") / "bin" / "java.exe",
        Path("runtime") / "bin" / "java",
        Path("runtime") / "Contents" / "Home" / "bin" / "java",
    ):
        candidate = root / relative
        if candidate.is_file():
            return candidate
    return None


def find_audiveris_root() -> Path:
    """Locate an Audiveris distribution without assuming a system install."""
    candidates: list[Path] = []
    env_home = os.environ.get("AUDIVERIS_HOME")
    if env_home:
        candidates.append(Path(env_home))
    candidates.extend(
        [
            PROJECT_ROOT / "tools" / "audiveris",
            PROJECT_ROOT / "tools" / "audiveris" / "SourceDir" / "Audiveris",
            Path("/Applications/Audiveris.app") / "Contents",
            Path("/opt/audiveris"),
            Path.home() / "Audiveris",
            Path(r"C:\Program Files\Audiveris"),
            Path(r"C:\Program Files (x86)\Audiveris"),
        ]
    )
    for candidate in candidates:
        if (candidate / "app").is_dir() and _java_executable(candidate):
            return candidate.resolve()
    raise AudiverisError(
        "Audiveris not found. Set AUDIVERIS_HOME to a distribution that contains "
        "'app/' and a bundled Java runtime (see docs/omr.md). On macOS, point it "
        "at '/Applications/Audiveris.app/Contents'."
    )


def audiveris_version(root: Path | None = None) -> str:
    """Read the version from the distribution jar manifest (no process spawn)."""
    base = root or find_audiveris_root()
    jars = sorted((base / "app").glob("audiveris*.jar"))
    for jar in jars:
        try:
            with zipfile.ZipFile(jar) as archive:
                manifest = archive.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
        except (KeyError, OSError, zipfile.BadZipFile):
            continue
        for key in ("Implementation-Version", "Bundle-Version", "Specification-Version"):
            match = re.search(rf"^{key}:\s*([^\r\n]+)", manifest, re.MULTILINE)
            if match:
                return match.group(1).strip()
        match = re.search(r"audiveris-([0-9][0-9.]*?)\.jar", jar.name)
        if match:
            return match.group(1).rstrip(".")
    return "unknown"


def run_batch(
    image: str | Path,
    output_dir: str | Path,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    work_dir: str | Path | None = None,
) -> AudiverisRun:
    """Run Audiveris in batch/export mode and return the produced ``.mxl``."""
    root = find_audiveris_root()
    image_path = Path(image).expanduser().resolve()
    if not image_path.exists():
        raise AudiverisError(f"input image does not exist: {image_path}")
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)

    work = Path(work_dir).resolve() if work_dir else DEFAULT_WORK_DIR
    appdata = work / "appdata"
    localappdata = work / "localappdata"
    java_tmp = work / "tmp"
    for directory in (appdata, localappdata, java_tmp):
        directory.mkdir(parents=True, exist_ok=True)

    java = _java_executable(root)
    if java is None:  # pragma: no cover - guarded by find_audiveris_root()
        raise AudiverisError(f"the Audiveris package at {root} has no bundled Java runtime")
    command = [
        str(java),
        "-Djava.awt.headless=true",
        f"-Djava.io.tmpdir={java_tmp}",
        "-cp",
        str(root / "app" / "*"),
        "Audiveris",
        "-batch",
        "-export",
        "-output",
        str(out),
        str(image_path),
    ]
    env = dict(os.environ)
    env["APPDATA"] = str(appdata)
    env["LOCALAPPDATA"] = str(localappdata)
    env.setdefault("JAVA_TOOL_OPTIONS", "")

    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudiverisError(
            f"Audiveris timed out after {timeout}s while processing {image_path.name}"
        ) from exc
    duration = time.monotonic() - started

    log_path = out / f"{image_path.stem}-audiveris.log"
    log_path.write_text(
        "COMMAND: " + " ".join(command) + "\n\nSTDOUT\n" + completed.stdout + "\n\nSTDERR\n" + completed.stderr,
        encoding="utf-8",
    )
    mxl = _find_musicxml(out, image_path.stem)
    run = AudiverisRun(
        image=image_path,
        output_dir=out,
        exit_code=completed.returncode,
        command=tuple(command),
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_seconds=duration,
        mxl_path=mxl,
        log_path=log_path,
        engine_version=audiveris_version(root),
    )
    if completed.returncode != 0 or mxl is None:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()[-3:]
        raise AudiverisError(
            "Audiveris did not produce MusicXML "
            f"(exit {completed.returncode}): " + " | ".join(tail)
        )
    return run


def _find_musicxml(output_dir: Path, stem: str) -> Path | None:
    candidates = sorted(output_dir.glob("*.mxl"), key=lambda path: path.stat().st_mtime)
    if not candidates:
        return None
    exact = [path for path in candidates if path.stem.startswith(stem)]
    return (exact or candidates)[-1]


def ensure_available() -> str:
    """Return the engine version, raising a clear error when it is missing."""
    root = find_audiveris_root()
    if _java_executable(root) is None:
        raise AudiverisError("the Audiveris package is missing its bundled Java runtime")
    return audiveris_version(root)
