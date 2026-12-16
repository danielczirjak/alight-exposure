"""§5 callers, permissions and token rotation."""
from lib import *

ENDPOINTS = [
    # method, path, body, callers allowed
    ("POST", "/releases", {"package": "libz", "version": "9.9.9", "day": 0}, {FEED}),
    ("POST", "/advisories", adv_body("A9"), {FEED}),
    ("POST", "/advisories/A1/exploited", {"day": 0}, {FEED}),
    ("POST", "/deployments/d1/scans", {"day": 0, "packages": []}, {SCAN}),
    ("POST", "/deployments/d1/changes", {"day": 0, "criticality": 2}, {OPS}),
    ("POST", "/tokens", {"role": "feed", "token": "brand-new", "day": 0}, {OPS}),
    ("POST", "/plans", {"day": 0, "slots": 1}, {OPS}),
    ("GET", "/deployments/d1", None, {OPS, T1}),
    ("GET", "/exposures", None, {OPS, T1, T2}),
    ("GET", "/advisories/A1", None, {OPS}),
    ("GET", "/summary", None, {OPS}),
]


@check("R39")
def missing_or_unknown_token_is_401_everywhere():
    for method, path, body, _ in ENDPOINTS:
        for headers in [{}, {"Authorization": "Bearer nobody"}, {"Authorization": "Bearer "},
                        {"Authorization": "tok-ops-without-scheme"}, {"Authorization": "Basic dG9rLW9wcw=="},
                        {"Authorization": "Bearer tok-ops-x"}]:
            want(request(method, path, body, key=newkey(), headers=headers), 401, "unauthenticated",
                 f"{method} {path} with {headers}")


@check("R40", "R41")
def permission_matrix():
    wrong = []
    for method, path, body, allowed in ENDPOINTS:
        for token in [FEED, SCAN, OPS, T1, T2]:
            reset()
            releases("libz", "1.0.0")
            want(advisory("A1"), 201)
            r = request(method, path, body, token=token, key=newkey() if method == "POST" else None)
            if token in allowed:
                if r.status not in (200, 201):
                    wrong.append(f"{method} {path} as {token}: expected success, got {r!r}")
            elif (token, path) == (T2, "/deployments/d1"):
                if (r.status, r.code) != (404, "not_found"):
                    wrong.append(f"another team's deployment: expected 404, got {r!r}")
            elif (r.status, r.code) != (403, "forbidden"):
                wrong.append(f"{method} {path} as {token}: expected 403 forbidden, got {r!r}")
    expect(not wrong, "\n      ".join(wrong))


@check("R42")
def another_teams_deployment_is_404():
    want(get("/deployments/d3", T1), 404, "not_found")
    want(get("/deployments/d1", T2), 404, "not_found")
    want(get("/exposures?deployment_id=d3", T1), 404, "not_found")
    want(get("/exposures?deployment_id=d1", T2), 404, "not_found")
    want(get("/deployments/d3", T2), 200)


@check("R43", "R46")
def rotate_each_caller():
    r = want(rotate("feed-2", day=12, role="feed"), 200)
    eq(r.json, {"token": {"role": "feed", "day": 12}}, "feed answer (interpretation I4), token not repeated")
    want(release("libz", "1.0.0", day=12, token=FEED), 401, "unauthenticated")
    want(release("libz", "1.0.0", day=12, token="feed-2"), 201)
    r = want(rotate("scan-2", day=12, role="scanner"), 200)
    eq(r.json, {"token": {"role": "scanner", "day": 12}}, "scanner answer (I4)")
    want(scan("d1", {}, day=12, token=SCAN), 401, "unauthenticated")
    want(scan("d1", {}, day=12, token="scan-2"), 200)
    r = want(rotate("team1-2", day=12, team_id="t1"), 200)
    eq(r.json, {"token": {"team_id": "t1", "day": 12}}, "team answer exactly as in §5")
    want(get("/deployments/d1", T1), 401, "unauthenticated")
    want(get("/deployments/d1", "team1-2"), 200)
    want(get("/deployments/d3", "team1-2"), 404, "not_found", "still t1 only")
    want(get("/deployments/d3", T2), 200, note="t2 unaffected")
    want(get("/summary", "team1-2"), 403, "forbidden")


@check("R44")
def unknown_team_is_404():
    want(rotate("x-new", team_id="ghost"), 404, "not_found")


@check("R45")
def held_or_ever_held_tokens_are_taken():
    for who in [{"role": "feed"}, {"role": "scanner"}, {"team_id": "t1"}]:
        for taken in [FEED, SCAN, OPS, T1, T2]:
            want(rotate(taken, **who), 409, "token_taken", f"{taken} for {who}")
    want(rotate("feed-2", role="feed"), 200)
    want(rotate(FEED, role="feed"), 409, "token_taken", "the caller's own former token")
    want(rotate(FEED, team_id="t2"), 409, "token_taken", "someone else's former token")
    want(rotate("feed-3", role="feed"), 200)
    want(rotate("feed-2", role="scanner"), 409, "token_taken", "a middle former token")
    want(rotate("feed-3", role="feed"), 409, "token_taken", "the token it holds now, new key")


@check("R45", "R46")
def refused_rotation_changes_no_token():
    want(rotate(SCAN, role="feed"), 409, "token_taken")
    want(release("libz", "1.0.0"), 201, note="feed still has its token")
    want(scan("d1", {}), 200, note="scanner still has its token")


@check("R43")
def token_body_shapes():
    bad = [{"token": "n1", "day": 0},
           {"role": "feed", "team_id": "t1", "token": "n1", "day": 0},
           {"role": "ops", "token": "n1", "day": 0},
           {"role": "team", "token": "n1", "day": 0},
           {"role": "Feed", "token": "n1", "day": 0},
           {"role": None, "token": "n1", "day": 0},
           {"role": ["feed"], "token": "n1", "day": 0},
           {"team_id": 1, "token": "n1", "day": 0},
           {"team_id": "bad id", "token": "n1", "day": 0},
           {"role": "feed", "day": 0},
           {"role": "feed", "token": "", "day": 0},
           {"role": "feed", "token": 5, "day": 0},
           {"role": "feed", "token": "n1"},
           {"role": "feed", "token": "n1", "day": 0, "extra": 1}]
    wrong = []
    for b in bad:
        r = post("/tokens", b)
        if (r.status, r.code) != (422, "validation_failed"):
            wrong.append(f"{b}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
    want(release("libz", "1.0.0"), 201, note="feed token untouched by the refused bodies")
