"""Build a macOS-ready source package from the current Git commit.

The package contains every tracked file (with executable bits preserved),
the full ``.git`` history, and the piano SoundFont that is intentionally not
tracked.  Windows-only tool binaries and runtime state are excluded.

Usage:
    python tools/build_package.py [--out release]

The result is ``release/ai-piano-macos-<date>-<sha>.tar.gz`` plus a
``.sha256`` sidecar, suitable for transfer to macOS (``tar -xzf``).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOUNDFONT = ROOT / "assets" / "soundfonts" / "FluidR3Mono_GM.sf3"
PACKAGE_NAME = "ai-piano"


def _git(*args: str) -> bytes:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True
    ).stdout


def _commit_info() -> tuple[str, int]:
    sha = _git("rev-parse", "HEAD").decode().strip()
    epoch = int(_git("show", "-s", "--format=%ct", "HEAD").decode().strip())
    return sha, epoch


def _iter_git_archive() -> list[tuple[str, bytes, int]]:
    raw = _git("archive", "--format=tar", "HEAD")
    entries: list[tuple[str, bytes, int]] = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive.getmembers():
            if member.isdir():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            mode = 0o755 if member.mode & 0o111 else 0o644
            entries.append((member.name, handle.read(), mode))
    return entries


def _iter_git_dir() -> list[tuple[str, bytes, int]]:
    entries: list[tuple[str, bytes, int]] = []
    git_dir = ROOT / ".git"
    for path in sorted(git_dir.rglob("*")):
        if path.is_dir() or path.is_symlink():
            continue
        relative = path.relative_to(git_dir).as_posix()
        if relative == "index" or relative.startswith("index.lock"):
            continue
        mode = 0o755 if relative.startswith("hooks/") and relative.endswith(".sample") else 0o644
        data = path.read_bytes()
        if relative == "config":
            data = data.replace(b"autocrlf = true", b"autocrlf = false")
        entries.append((f".git/{relative}", data, mode))
    return entries


def _write_tar(
    path: Path, entries: list[tuple[str, bytes, int]], mtime: int
) -> list[tuple[str, str]]:
    """Write the payload and return ``(sha256, arcname)`` for every file."""
    hashes: list[tuple[str, str]] = []
    with tarfile.open(path, mode="w") as archive:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name=f"{PACKAGE_NAME}/{name}")
            info.size = len(data)
            info.mode = mode
            info.mtime = mtime
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            archive.addfile(info, io.BytesIO(data))
            hashes.append((hashlib.sha256(data).hexdigest(), name))
    return hashes


def _append_file(path: Path, name: str, data: bytes, mtime: int) -> None:
    with tarfile.open(path, mode="a") as archive:
        info = tarfile.TarInfo(name=f"{PACKAGE_NAME}/{name}")
        info.size = len(data)
        info.mode = 0o644
        info.mtime = mtime
        info.uid = 0
        info.gid = 0
        info.uname = ""
        info.gname = ""
        archive.addfile(info, io.BytesIO(data))


def _gzip(source: Path, target: Path) -> None:
    with source.open("rb") as reader, gzip.open(target, "wb", compresslevel=9) as writer:
        while True:
            chunk = reader.read(1024 * 1024)
            if not chunk:
                break
            writer.write(chunk)
    source.unlink()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "release"))
    parser.add_argument("--keep-tar", action="store_true")
    args = parser.parse_args()

    if not SOUNDFONT.is_file():
        print(f"missing soundfont: {SOUNDFONT}", file=sys.stderr)
        return 1

    sha, epoch = _commit_info()
    date = time.strftime("%Y%m%d", time.localtime(epoch))
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tar_path = out_dir / f"ai-piano-{date}.tar"
    gz_path = out_dir / f"ai-piano-macos-{date}-{sha[:7]}.tar.gz"

    entries = _iter_git_archive()
    entries += _iter_git_dir()
    entries.append(("assets/soundfonts/FluidR3Mono_GM.sf3", SOUNDFONT.read_bytes(), 0o644))

    hashes = _write_tar(tar_path, entries, epoch)

    manifest = "".join(f"{digest}  {name}\n" for digest, name in sorted(hashes, key=lambda item: item[1]))
    manifest_bytes = manifest.encode("utf-8")
    _append_file(tar_path, "MANIFEST.sha256", manifest_bytes, epoch)

    head, _ = _commit_info()
    info = {
        "package": PACKAGE_NAME,
        "format": "tar.gz",
        "target_os": "macOS",
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git_commit": head,
        "file_count": len(hashes),
        "soundfont": SOUNDFONT.name,
        "excludes": [
            ".venv", ".conda", ".uv-cache", "frontend/node_modules",
            "tools/audiveris", "tools/lilypond", "tools/fluidsynth",
            "tools/node", "tools/uv", "tools/downloads",
            "storage/app", "storage/worktmp", "storage/test-artifacts", "storage/audio",
        ],
        "notes": "Runtime SQLite state is intentionally excluded; it is recreated on first start.",
    }
    info_bytes = (json.dumps(info, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _append_file(tar_path, "PACKAGE_INFO.json", info_bytes, epoch)

    _gzip(tar_path, gz_path)
    if not args.keep_tar:
        pass

    digest = _sha256(gz_path)
    sidecar = gz_path.with_suffix(gz_path.suffix + ".sha256")
    sidecar.write_text(f"{digest}  {gz_path.name}\n", encoding="utf-8")

    size_mb = gz_path.stat().st_size / (1024 * 1024)
    print(f"package : {gz_path}")
    print(f"files   : {len(hashes)} (+ manifest, info)")
    print(f"size    : {size_mb:.1f} MB")
    print(f"sha256  : {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
