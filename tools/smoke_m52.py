"""End-to-end smoke test of the M5.2 workbench API/UI."""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8000"
API = f"{BASE}/api/v1"
IMAGE = Path(__file__).resolve().parents[1] / "backend/tests/fixtures/score_images/c_major_basic-p1.png"


def main() -> None:
    song = requests.post(f"{API}/songs", json={"title": "M5.2 UI check"}, timeout=30).json()
    with IMAGE.open("rb") as handle:
        asset = requests.post(
            f"{API}/songs/{song['id']}/assets",
            files={"file": ("c_major_basic.png", handle, "image/png")},
            timeout=60,
        ).json()
    run = requests.post(
        f"{API}/songs/{song['id']}/recognitions",
        json={"asset_id": asset["id"]},
        timeout=30,
    ).json()
    while run["status"] in {"queued", "processing"}:
        time.sleep(1.5)
        run = requests.get(f"{API}/recognitions/{run['id']}", timeout=30).json()

    detail = requests.get(f"{API}/songs/{song['id']}", timeout=30).json()
    xml = requests.get(f"{API}/songs/{song['id']}/score/musicxml", timeout=30).text
    page = urllib.request.urlopen(f"{BASE}/app/", timeout=30)

    print("status        :", run["status"])
    print("grade         :", run["grade"], "manual:", run["manual_review_required"])
    print("issues        :", [issue["kind"] for issue in run["issues"]])
    print("warnings      :", run["warnings"])
    print("musicxml      :", len(xml), "chars;", xml[:38])
    print("detail grade  :", detail["latest_recognition"]["grade"])
    print("workbench page:", page.status, len(page.read()), "bytes")
    print("song_id       :", song["id"])


if __name__ == "__main__":
    main()
