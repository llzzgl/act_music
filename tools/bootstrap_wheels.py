"""Offline-ish wheel bootstrapper for this project's venv.

pip cannot be used in this sandbox (its temporary directories are denied), so this
script resolves pure-python / win_amd64 wheels from the PyPI JSON API, downloads
them, and extracts them straight into the target site-packages directory.

Usage:
    python tools/bootstrap_wheels.py <site-packages-dir> <package[==version]> [<package> ...]
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

PYPI_JSON = "https://pypi.org/pypi/{name}/json"
USER_AGENT = "ai-piano-poc-bootstrap/1.0"


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _abi_tag() -> str:
    """CPython ABI tag of the interpreter running this script, e.g. cp311."""
    return f"cp{sys.version_info.major}{sys.version_info.minor}"


def _pick_wheel(release_files: list[dict]) -> dict | None:
    """Pick a wheel compatible with the running CPython (never another ABI)."""
    abi = _abi_tag()
    wheels = [f for f in release_files if f["filename"].endswith(".whl")]
    if not wheels:
        return None
    order = [
        lambda f: f"{abi}-{abi}-win_amd64" in f["filename"],
        lambda f: "py3-none-win_amd64" in f["filename"],
        lambda f: "py2.py3-none-win_amd64" in f["filename"],
        lambda f: "py3-none-any" in f["filename"],
        lambda f: "py2.py3-none-any" in f["filename"],
        lambda f: f"{abi}-abi3-win_amd64" in f["filename"],
        lambda f: f"{abi}-none-win_amd64" in f["filename"],
    ]
    for pred in order:
        for f in wheels:
            if pred(f) and not f.get("yanked", False):
                return f
    return None


def _req_names(requires_dist: list[str] | None) -> list[str]:
    names: list[str] = []
    for raw in requires_dist or []:
        # Optional extras are not needed for our runtime.
        if "extra ==" in raw:
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", raw.strip())
        if m:
            names.append(_normalize(m.group(1)))
    return names


def _is_installed(name: str) -> bool:
    """True when the running interpreter already provides this distribution/module."""
    try:
        importlib.metadata.version(name)
        return True
    except importlib.metadata.PackageNotFoundError:
        pass
    return importlib.util.find_spec(name.replace("-", "_")) is not None


def _split_spec(raw: str) -> tuple[str, str | None]:
    raw = raw.strip()
    if "==" in raw:
        name, version = raw.split("==", 1)
        return _normalize(name), version.strip()
    return _normalize(raw), None


def install(target: Path, wanted: list[str]) -> None:
    target.mkdir(parents=True, exist_ok=True)
    queue = [_split_spec(p) for p in wanted]
    done: set[str] = set()

    while queue:
        name, pinned = queue.pop(0)
        if name in done:
            continue
        done.add(name)

        meta = _get_json(PYPI_JSON.format(name=name))
        version = pinned or meta["info"]["version"]
        files = meta["releases"].get(version, [])
        if pinned and not files:
            raise RuntimeError(f"{name}=={pinned} has no release files on PyPI")
        wheel = _pick_wheel(files)
        if wheel is None:
            raise RuntimeError(f"no compatible wheel for {name}=={version}")

        print(f"[wheel] {name}=={version} -> {wheel['filename']}")
        req = urllib.request.Request(wheel["url"], headers={"User-Agent": USER_AGENT})
        data = urllib.request.urlopen(req, timeout=300).read()

        with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
            for member in zf.infolist():
                # Skip the .data scripts/headers trees; nothing here needs them.
                if ".data/" in member.filename:
                    continue
                zf.extract(member, target)

        for dep in _req_names(meta["info"].get("requires_dist")):
            if dep not in done and not _is_installed(dep):
                queue.append((dep, None))


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    target = Path(sys.argv[1]).resolve()
    install(target, sys.argv[2:])
    print("done ->", target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
