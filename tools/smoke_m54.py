"""End-to-end smoke for M5.4: chord edit, split window, arrange, staleness."""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000/api/v1"
ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "backend" / "tests" / "fixtures" / "score_images" / "c_major_basic-p1.png"


def call(method: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode()}")
        raise


def upload(song_id: str) -> dict:
    boundary = "----smoke541"
    payload = IMAGE.read_bytes()
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{IMAGE.name}\"\r\n"
        f"Content-Type: image/png\r\n\r\n"
    ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        f"{BASE}/songs/{song_id}/assets",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode())


def main() -> int:
    song = call("POST", "/songs", {"title": "M5.4 smoke"})
    asset = upload(song["id"])
    run = call("POST", f"/songs/{song['id']}/recognitions", {"asset_id": asset["id"]})
    for _ in range(240):
        if run["status"] not in ("queued", "processing"):
            break
        time.sleep(1)
        run = call("GET", f"/recognitions/{run['id']}")
    print("recognition  :", run["status"], run.get("grade"), "manual:", run.get("manual_review_required"))

    chords = call("GET", f"/songs/{song['id']}/chords")
    print("chords       :", [window["symbol"] for window in chords["windows"]])
    print("candidates   :", [(c["symbol"], round(c["score"], 3)) for c in chords["windows"][0]["candidates"]])

    edited = call("PATCH", f"/songs/{song['id']}/chords/0", {"root_pc": 9, "quality": "min"})
    print("after edit   :", edited["windows"][0]["symbol"], edited["windows"][0]["source"])

    split = call("POST", f"/songs/{song['id']}/chords/0/split", {"index": 0, "at_beat": 2.0})
    print("after split  :", [(w["start_beat"], w["duration"]) for w in split["windows"]])

    arrangement = call(
        "POST",
        f"/songs/{song['id']}/arrangements",
        {"pattern": "block", "tempo": 100, "intro_bars": 0, "outro_bars": 0, "render_audio": True},
    )
    print("arrangement  :", arrangement["status"], arrangement["pattern"], arrangement["tempo"], arrangement["score"])

    for kind in ("midi", "audio"):
        with urllib.request.urlopen(f"{BASE}/arrangements/{arrangement['id']}/{kind}", timeout=120) as response:
            print(f"{kind:13}:", response.status, response.headers.get("content-type"), len(response.read()), "bytes")

    call("PATCH", f"/songs/{song['id']}/chords/1", {"root_pc": 0, "quality": "maj"})
    stale = call("GET", f"/arrangements/{arrangement['id']}")
    print("after edit   :", stale["status"], "(expected stale)")
    print("song         :", song["id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
