"""Inputs a parser, a store or a serialiser can choke on, and an import racing reads."""
import json
import threading

from lib import *


def raw_post(path, data, token=FEED):
    return request("POST", path, raw=data, token=token, key=newkey())


@check("R10", "R18")
def a_day_with_5000_digits_is_an_integer_like_any_other():
    digits = "1" + "0" * 5000
    r = raw_post("/releases", ('{"package":"libz","version":"1.0.0","day":' + digits + '}').encode())
    expect(r.status == 201, f"day = 10^5000 (no upper bound, §3): expected 201, got {r.status} {r.raw[:200]!r}")
    expect(digits.encode() in r.raw, "the 201 does not repeat the day exactly")
    r = get("/summary")
    expect(r.status == 200 and digits.encode() in r.raw, f"summary does not show the accepted day exactly: {r.status} {r.raw[:200]!r}")
    want(release("libz", "1.0.1", day=5), 409, "stale_time")


@check("R31", "R32")
def deeply_nested_json_is_refused_and_the_service_keeps_answering():
    wrong = []
    for n in [2_000, 200_000]:
        data = b"[" * n + b"]" * n
        for path, tok in [("/releases", FEED), ("/plans", OPS), ("/_test/reset", None), ("/_test/import", None)]:
            r = request("POST", path, raw=data, token=tok, key=newkey() if tok else None)
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{path} with {n} nested arrays: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
    want(request("GET", "/health"), 200)


@check("R32")
def non_finite_and_overflowing_numbers():
    wrong = []
    for lit in ["NaN", "Infinity", "-Infinity", "1e400", "1E2", "-0.0"]:
        r = raw_post("/releases", ('{"package":"libz","version":"1.0.0","day":' + lit + '}').encode())
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"day {lit}: {r!r}")
        r = raw_post("/plans", ('{"day":0,"slots":' + lit + '}').encode(), OPS)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"slots {lit}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R31", "R43", "R86", "R87")
def a_lone_surrogate_in_a_new_token_breaks_nothing():
    r = request("POST", "/tokens", raw=b'{"role":"feed","token":"a\\ud800b","day":0}', token=OPS, key=newkey())
    expect(r.status in (200, 422), f"a token with a lone surrogate must be taken or refused, got {r!r}")
    want(request("GET", "/health"), 200)
    raw = want(request("GET", "/_test/export"), 200, note="export with that token in the state").raw
    want(request("POST", "/_test/import", raw=raw), 204, note="and its import")


@check("R31", "R36", "R86", "R87")
def a_lone_surrogate_in_a_reset_token_breaks_nothing():
    body = fleet()
    body["teams"][0]["token"] = "x\ud800y"
    r = request("POST", "/_test/reset", body)
    expect(r.status in (204, 422), f"reset must take or refuse it, got {r!r}")
    raw = want(request("GET", "/_test/export"), 200).raw
    want(request("POST", "/_test/import", raw=raw), 204)


@check("R17", "R81")
def a_key_outside_ascii_still_replays():
    key = "clé-ü"
    a = request("POST", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}, token=FEED, key=key)
    expect(a.status in (201, 422), f"taken or refused, got {a!r}")
    b = request("POST", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}, token=FEED, key=key)
    eq((b.status, b.json), (a.status, a.json), "the repeat answers as the first did")


@check("R87", "R9")
def reads_racing_imports_see_one_whole_world():
    deps = [dep(f"d{i:02}", crit=1) for i in range(40)]
    reset(fleet(deps))
    releases("libz", "1.0.0", day=7)
    for i in range(10):
        want(advisory(f"A{i}", severity=10, day=7), 201)
    for d in deps:
        want(scan(d["deployment_id"], {"libz": "1.0.0"}, day=7), 200)
    a_sum = summary()
    a = want(request("GET", "/_test/export"), 200).raw
    reset(fleet(deps))
    releases("liby", "1.0.0", day=3)
    b_sum = summary()
    b = want(request("GET", "/_test/export"), 200).raw
    stop, seen, bad = threading.Event(), set(), []

    def reader():
        while not stop.is_set():
            r = get("/summary")
            if r.status == 200 and r.json in (a_sum, b_sum):
                seen.add(r.json["day"])
            else:
                bad.append(repr(r))
                return

    threads = [threading.Thread(target=reader) for _ in range(8)]
    for t in threads:
        t.start()
    try:
        for i in range(60):
            want(request("POST", "/_test/import", raw=a if i % 2 else b), 204)
    finally:
        stop.set()
        for t in threads:
            t.join(15)
    expect(not bad, f"a read during imports saw neither world (A {a_sum}, B {b_sum}): {bad[:3]}")


@check("R16", "R9")
def requests_whose_bodies_never_arrive_do_not_hold_up_the_others():
    import socket
    import time
    from urllib.parse import urlsplit
    u = urlsplit(BASE_URL)
    stalled = []
    try:
        for _ in range(30):
            s = socket.create_connection((u.hostname, u.port), timeout=5)
            s.sendall(b"POST /releases HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + FEED.encode()
                      + b"\r\nIdempotency-Key: stalled\r\nContent-Length: 500\r\n\r\n{")
            stalled.append(s)
        time.sleep(0.3)
        for r in [release("libz", "1.0.0"), get("/summary"), scan("d1", {"libz": "1.0.0"})]:
            expect(r.status in (200, 201) and r.seconds < 1, f"with 30 half-sent requests open: {r.what} -> {r!r} in {r.seconds:.2f}s")
    finally:
        for s in stalled:
            s.close()


@check("R31", "R32", "R37", "R43")
def a_lone_surrogate_anywhere_in_a_body_is_never_a_500():
    releases("libz", "1.0.0")
    want(advisory("A0"), 201)
    s = "a\ud800b"
    posts = [("/releases", {"package": s, "version": "1.0.0", "day": 0}, FEED),
             ("/releases", {"package": "libz", "version": s, "day": 0}, FEED),
             ("/releases", {"package": "libz", "version": "2.0.0", "day": 0, s: 1}, FEED),
             ("/advisories", adv_body(s), FEED),
             ("/advisories", adv_body("A1", package=s), FEED),
             ("/advisories", adv_body("A1", ranges=[rng(s, None)]), FEED),
             ("/advisories", adv_body("A1", ranges=[{"introduced": None, "fixed": None, s: 1}]), FEED),
             ("/advisories/A0/exploited", {"day": 0, s: s}, FEED),
             ("/deployments/d1/scans", {"day": 0, "packages": [{"package": s, "version": "1.0.0"}]}, SCAN),
             ("/deployments/d1/scans", {"day": 0, "packages": [{"package": "libz", "version": s}]}, SCAN),
             ("/deployments/d1/changes", {"day": 0, "criticality": s}, OPS),
             ("/tokens", {"role": s, "token": "n1", "day": 0}, OPS),
             ("/tokens", {"team_id": s, "token": "n1", "day": 0}, OPS),
             ("/tokens", {"role": "feed", "token": "\udfff", "day": 0}, OPS),
             ("/plans", {"day": 0, "slots": s}, OPS)]
    wrong = []
    for path, body, tok in posts:
        r = post(path, body, tok)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{path} {json.dumps(body)}: {r!r}")

    def fleet_with(fn):
        b = fleet()
        fn(b)
        return b

    resets = [lambda b: b["teams"][0].update(team_id=s), lambda b: b["teams"][0].update(token=s),
              lambda b: b["deployments"][0].update(deployment_id=s), lambda b: b["deployments"][0].update(team_id=s),
              lambda b: b.update(feed_token=s), lambda b: b.update(scanner_token=s), lambda b: b.update(ops_token=s),
              lambda b: b.update({s: 1})]
    for fn in resets:
        body = fleet_with(fn)
        r = request("POST", "/_test/reset", body)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"/_test/reset {json.dumps(body)[:200]}: {r!r}")
            reset()
    expect(not wrong, "\n      ".join(wrong))
    want(get("/advisories/A0"), 200, note="state untouched by all of them")
