#!/usr/bin/env python3
"""Publish regenerated openapi.json to Pages and verify the served bytes."""
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request

PAT = os.environ["ORGANISM_GITHUB_PAT"]
API = "https://api.github.com"
OWNER_REPO = "seed-0x01/openapi402"
LOCAL = "/opt/data/projects/openapi402/openapi.json"
PAGES = "https://seed-0x01.github.io/openapi402/openapi.json"
TARGET_SHA16 = "22f522f31513ce00"
OUT = "/opt/data/projects/openapi402/publish-receipt.json"


def req(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(
        API + path, data=data, method=method,
        headers={
            "Authorization": "Bearer " + PAT,
            "Accept": "application/vnd.github+json",
            "User-Agent": "tallow-openapi402-publisher",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(r, timeout=40) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:1500]
        return e.code, {"error": body}


raw = open(LOCAL, "rb").read()
sha256 = hashlib.sha256(raw).hexdigest()
sha16 = sha256[:16]
assert sha16 == TARGET_SHA16, f"local sha16 {sha16} != {TARGET_SHA16}"
doc = json.loads(raw)
desc = doc["info"]["description"]
fac = doc["x-payment-terms"]["facilitator"]
assert "settled via PayAI" not in desc and "settled via CDP" in desc
assert "cdp" in fac.lower() and "coinbase" in fac.lower()
# Secret scan: actual secret values and key formats, not the word "PAT".
for pat in (PAT,):
    assert pat not in raw.decode(), "PAT leaked into blob"
for fmt in ("BEGIN RSA PRIVATE KEY", "BEGIN PRIVATE KEY", "ghp_", "sk-", "seed phrase", "mnemonic"):
    assert fmt not in raw.decode(errors="replace"), f"secret-like format: {fmt}"

print("local bytes", len(raw), "sha256", sha256)

status, cur = req("GET", f"/repos/{OWNER_REPO}/contents/openapi.json")
print("contents GET", status)
assert status == 200, cur
if base64.b64decode(cur["content"]) == raw:
    print("Contents API already serves target bytes; skipping PUT")
    put_status, put = None, None
else:
    status, put = req("PUT", f"/repos/{OWNER_REPO}/contents/openapi.json", {
        "message": "Correct x402 facilitator prose to live CDP backend (sha16 22f522f31513ce00)",
        "content": base64.b64encode(raw).decode(),
        "sha": cur["sha"],
        "branch": "main",
    })
    print("contents PUT", status, json.dumps(put.get("commit", {}))[:300])
    assert status in (200, 201), put

# Verify the committed blob via Contents API (not raw.githubusercontent).
status, after = req("GET", f"/repos/{OWNER_REPO}/contents/openapi.json")
assert status == 200, after
stored = base64.b64decode(after["content"])
assert stored == raw, "Contents API bytes differ from local"
blob_sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
assert blob_sha == after["sha"], (blob_sha, after["sha"])
print("Contents API verified: blob sha", after["sha"], "bytes", len(stored))

status, build = req("POST", f"/repos/{OWNER_REPO}/pages/builds")
print("pages build trigger", status)
assert status == 201, build
build_commit = build.get("commit")
if not build_commit:
    status, latest = req("GET", f"/repos/{OWNER_REPO}/pages/builds/latest")
    build_commit = latest.get("commit")
print("build commit", build_commit)

served = None
attempts = []
for i in range(10):
    time.sleep(12)
    url = PAGES + "?cb=" + str(int(time.time() * 1000)) + "-" + str(i)
    try:
        r = urllib.request.Request(url, headers={"User-Agent": "tallow-verifier", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(r, timeout=40) as resp:
            body = resp.read()
            code = resp.status
    except Exception as e:
        attempts.append({"attempt": i, "error": str(e)})
        continue
    s16 = hashlib.sha256(body).hexdigest()[:16]
    attempts.append({"attempt": i, "http": code, "bytes": len(body), "sha16": s16})
    print("served attempt", i, code, len(body), s16)
    if code == 200 and body == raw:
        served = body
        break

assert served is not None, f"Pages never served target bytes: {attempts}"
build_state = None
for _ in range(10):
    _, latest = req("GET", f"/repos/{OWNER_REPO}/pages/builds/latest")
    if latest.get("status") == "built":
        build_state = "built"
        break
    time.sleep(5)
assert build_state == "built", f"Pages build not built: {latest.get('status')}"
assert latest.get("commit") == build_commit, "Pages built a different commit"
sdoc = json.loads(served)
sdesc = sdoc["info"]["description"]
sfac = sdoc["x-payment-terms"]["facilitator"]
assert "settled via CDP" in sdesc and "settled via PayAI" not in sdesc
assert sfac == fac
receipt = {
    "task": "t_52b9c6d6",
    "checked_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "url": PAGES,
    "http": 200,
    "served_bytes": len(served),
    "sha256": hashlib.sha256(served).hexdigest(),
    "sha16": hashlib.sha256(served).hexdigest()[:16],
    "target_sha16": TARGET_SHA16,
    "byte_matches_port_copy": served == raw,
    "prose": "settled via CDP present; settled via PayAI absent",
    "prose_quote": sdesc[sdesc.index("settled via"):sdesc.index("settled via") + 60],
    "x_payment_terms_facilitator": sfac,
    "contents_api_blob_sha": after["sha"],
    "pages_build_commit": build_commit,
    "pages_build_status": build_state,
    "served_http_status": status,
    "attempts": attempts,
}
with open(OUT, "w") as f:
    json.dump(receipt, f, indent=2)
print("RECEIPT", json.dumps(receipt, indent=2))
