"""T25 end to end: import stage-1 exports and repeat their requests, byte for byte.

    python3 tools/era_check.py --url http://127.0.0.1:8080 --fixtures DIR [--url2 URL]

For each fixture made by tools/stage1_fixtures.py: import it, repeat every recorded request
with its key, body and the caller's current token, and expect stage 1's exact status and
bytes. Then add a stage-2 write (a heron release with its own key), export, import the export
(into --url2 if given, else the same service) and repeat both eras' requests again. Not part
of the image.
"""
import argparse
import json
import os
import urllib.request


def call(url, method, path, body=None, token=None, key=None, raw=None):
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    req = urllib.request.Request(url + path, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if key:
        req.add_header("Idempotency-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def token_for(tokens, caller, path):
    if caller in ("feed", "scanner", "ops"):
        return tokens[caller]
    if path.startswith("/releases") or path.startswith("/advisories"):
        return tokens["feed"]
    if "/scans" in path:
        return tokens["scanner"]
    return tokens["ops"]


def repeat(url, tokens, requests, label):
    bad = []
    for r in requests:
        status, answer = call(url, "POST", r["path"], r["body"],
                              token_for(tokens, r["caller"], r["path"]), r["key"])
        if status != r["status"] or answer.decode("utf-8") != r["answer"]:
            bad.append(f"{r['key']}: expected {r['status']} {r['answer'][:80]}, "
                       f"got {status} {answer[:80]!r}")
    print(f"  {label}: {len(requests) - len(bad)}/{len(requests)} repeated exactly")
    for line in bad:
        print("    ", line)
    return not bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--url2")
    ap.add_argument("--fixtures", required=True)
    a = ap.parse_args()
    ok = True
    for name in ("empty", "mid", "largest"):
        with open(os.path.join(a.fixtures, name + ".json"), "rb") as fh:
            doc = fh.read()
        with open(os.path.join(a.fixtures, name + ".requests.json")) as fh:
            side = json.load(fh)
        status, answer = call(a.url, "POST", "/_test/import", raw=doc)
        print(f"{name}: stage-1 import {status} {answer[:120]!r}")
        if status != 204:
            ok = False
            continue
        tokens = side["tokens"]
        requests = side["requests"]
        ok &= repeat(a.url, tokens, requests, "stage-1 answers after import")
        status, summary = call(a.url, "GET", "/summary", token=tokens["ops"])
        day = json.loads(summary)["day"] if status == 200 else 0
        body = {"ecosystem": "heron", "package": "era-check", "version": "1.0", "day": day}
        new = call(a.url, "POST", "/releases", body, tokens["feed"], f"era2-{name}")
        mine = [{"caller": "feed", "path": "/releases", "body": body, "key": f"era2-{name}",
                 "status": new[0], "answer": new[1].decode("utf-8")}]
        print(f"  stage-2 write: {new[0]} {new[1][:100]!r}")
        status, exported = call(a.url, "GET", "/_test/export")
        target = a.url2 or a.url
        status, answer = call(target, "POST", "/_test/import", raw=exported)
        print(f"  re-export {len(exported) / 1e6:.1f} MB imported into "
              f"{'a second service' if a.url2 else 'the same service'}: {status}")
        ok &= status == 204
        ok &= repeat(target, tokens, requests + mine, "both eras after re-import")
    print("PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
