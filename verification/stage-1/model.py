"""An executable reading of the stage-1 specification, written from the spec text only.

Used as the oracle for the differential checks, for plan validity (R3-R7), for the §14
policy (R90) and for loss measurement (R89). Standard library only.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlsplit

VERSION = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def ver(text):
    m = VERSION.fullmatch(text) if isinstance(text, str) else None
    if not m:
        raise ValueError(text)
    return tuple(int(x) for x in m.groups())


def is_int(x, lo=None, hi=None):
    return type(x) is int and (lo is None or x >= lo) and (hi is None or x <= hi)


def is_id(x):
    return isinstance(x, str) and ID.fullmatch(x) is not None


def is_name(x):
    return isinstance(x, str) and NAME.fullmatch(x) is not None


def is_version(x):
    return isinstance(x, str) and VERSION.fullmatch(x) is not None


def inside(v, ranges):
    at = ver(v)
    return any((r["introduced"] is None or at >= ver(r["introduced"]))
               and (r["fixed"] is None or at < ver(r["fixed"])) for r in ranges)


def fix_by(opened, severity):
    return opened + (7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180)


def valid_windows(w):
    return (isinstance(w, list) and len(w) > 0 and all(is_int(x, 0, 6) for x in w)
            and len(set(w)) == len(w))


def exact(obj, fields):
    return isinstance(obj, dict) and set(obj) == set(fields)


class Refusal(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def invalid():
    return Refusal(422, "validation_failed")


def not_found():
    return Refusal(404, "not_found")


class Model:
    def __init__(self):
        self.load_reset({"teams": [], "deployments": [], "feed_token": "-feed",
                         "scanner_token": "-scanner", "ops_token": "-ops"})

    # ------------------------------------------------------------------ reset
    def load_reset(self, body):
        if not exact(body, ["teams", "deployments", "feed_token", "scanner_token", "ops_token"]):
            raise invalid()
        if not isinstance(body["teams"], list) or not isinstance(body["deployments"], list):
            raise invalid()
        tokens, teams, deps = {}, set(), {}

        def token(t, who):
            if not isinstance(t, str) or not t or t in tokens:
                raise invalid()
            tokens[t] = who

        token(body["feed_token"], "feed")
        token(body["scanner_token"], "scanner")
        token(body["ops_token"], "ops")
        for t in body["teams"]:
            if not exact(t, ["team_id", "token"]) or not is_id(t["team_id"]) or t["team_id"] in teams:
                raise invalid()
            teams.add(t["team_id"])
            token(t["token"], "team:" + t["team_id"])
        for d in body["deployments"]:
            if not exact(d, ["deployment_id", "team_id", "criticality", "windows"]):
                raise invalid()
            if not is_id(d["deployment_id"]) or d["deployment_id"] in deps:
                raise invalid()
            if not isinstance(d["team_id"], str) or d["team_id"] not in teams:
                raise invalid()
            if not is_int(d["criticality"], 1, 5) or not valid_windows(d["windows"]):
                raise invalid()
            deps[d["deployment_id"]] = {"team_id": d["team_id"], "criticality": d["criticality"],
                                        "windows": list(d["windows"]), "packages": {},
                                        "last_scan_day": None}
        self.teams, self.deps = teams, deps
        self.tokens = tokens                      # current token -> caller
        self.held = set(tokens)                   # every token held now or before
        self.releases = {}                        # package -> set of version strings
        self.advisories = {}                      # id -> advisory dict
        self.open = {}                            # (deployment, advisory) -> {opened_day, fix_by}
        self.plans = {}                           # day -> plan
        self.day = 0
        self.memory = {}                          # (caller, key) -> (path, body, status, response)

    # ------------------------------------------------------------------ views
    def deployment(self, did):
        d = self.deps[did]
        return {"deployment_id": did, "team_id": d["team_id"], "criticality": d["criticality"],
                "windows": list(d["windows"]),
                "packages": [{"package": p, "version": v} for p, v in sorted(d["packages"].items())],
                "last_scan_day": d["last_scan_day"]}

    def exposure(self, did, aid):
        a, e = self.advisories[aid], self.open[did, aid]
        return {"deployment_id": did, "advisory_id": aid, "package": a["package"],
                "version": self.deps[did]["packages"][a["package"]],
                "opened_day": e["opened_day"], "fix_by": e["fix_by"],
                "exploited": a["exploited_day"] is not None, "overdue": self.day > e["fix_by"]}

    def exposures(self):
        return [self.exposure(d, a) for d, a in sorted(self.open)]

    def weight(self, did, aid, day):
        a, e = self.advisories[aid], self.open[did, aid]
        x = a["exploited_day"]
        return (self.deps[did]["criticality"] * a["severity"]
                * (10 if x is not None and x <= day else 1) * (5 if day > e["fix_by"] else 1))

    def summary(self):
        ex = self.exposures()
        return {"day": self.day, "open_exposures": len(ex),
                "overdue": sum(e["overdue"] for e in ex),
                "exploited_open": sum(e["exploited"] for e in ex),
                "risk": sum(self.weight(d, a, self.day) for d, a in self.open)}

    def refresh(self, day, did=None, aid=None):
        deps = self.deps if did is None else {did: self.deps[did]}
        advs = self.advisories if aid is None else {aid: self.advisories[aid]}
        holds = set()
        for i, d in deps.items():
            for j, a in advs.items():
                v = d["packages"].get(a["package"])
                if v is not None and inside(v, a["ranges"]):
                    holds.add((i, j))
        for k in [k for k in self.open
                  if (did is None or k[0] == did) and (aid is None or k[1] == aid) and k not in holds]:
            del self.open[k]
        for k in holds:
            if k not in self.open:
                self.open[k] = {"opened_day": day, "fix_by": fix_by(day, self.advisories[k[1]]["severity"])}

    # ------------------------------------------------------------------ plans
    def starting_policy(self, day, slots):
        rows = []
        for did, aid in self.open:
            d, a = self.deps[did], self.advisories[aid]
            if day % 7 not in d["windows"]:
                continue
            running = d["packages"][a["package"]]
            targets = sorted((v for v in self.releases.get(a["package"], ())
                              if ver(v) > ver(running) and not inside(v, a["ranges"])), key=ver)
            if targets:
                rows.append((-self.weight(did, aid, day), did, aid, a["package"], targets[0]))
        out, seen = [], set()
        for _, did, _aid, package, target in sorted(rows):
            if len(out) >= slots:
                break
            if (did, package) in seen:
                continue
            seen.add((did, package))
            out.append({"deployment_id": did, "package": package, "version": target})
        return out

    def plan_problems(self, day, slots, upgrades):
        """Everything wrong with a plan under rules 3 and 4 of §1, as a list of sentences."""
        bad, seen = [], set()
        if len(upgrades) > slots:
            bad.append(f"R6 {len(upgrades)} upgrades with slots={slots}")
        for u in upgrades:
            if not exact(u, ["deployment_id", "package", "version"]):
                bad.append(f"R73 upgrade shape {u}")
                continue
            did, p, v = u["deployment_id"], u["package"], u["version"]
            if did not in self.deps:
                bad.append(f"R3 unknown deployment {did}")
                continue
            d = self.deps[did]
            if day % 7 not in d["windows"]:
                bad.append(f"R3 {did} windows {d['windows']} do not include day {day}")
            if p not in d["packages"]:
                bad.append(f"R4 {did} does not run {p}")
            elif v not in self.releases.get(p, ()):
                bad.append(f"R5 {p} {v} is not released")
            elif ver(v) <= ver(d["packages"][p]):
                bad.append(f"R5 {did} runs {p} {d['packages'][p]}; {v} is not newer")
            if (did, p) in seen:
                bad.append(f"R6 two upgrades for {did} {p}")
            seen.add((did, p))
        if len(upgrades) < slots:
            for did, aid in sorted(self.open):
                d, a = self.deps[did], self.advisories[aid]
                p = a["package"]
                if day % 7 not in d["windows"] or (did, p) in seen:
                    continue
                for v in self.releases.get(p, ()):
                    if ver(v) > ver(d["packages"][p]) and not inside(v, a["ranges"]):
                        bad.append(f"R7 {len(upgrades)}/{slots} slots used, but {did} {p} -> {v} would close {aid}")
                        break
        return bad

    # ------------------------------------------------------------------ requests
    def handle(self, method, target, token, key, raw, planner=None):
        """One request -> (status, parsed response or None)."""
        try:
            return self._handle(method, target, token, key, raw, planner)
        except Refusal as r:
            return r.status, {"error": {"code": r.code, "message": r.code}}

    def _handle(self, method, target, token, key, raw, planner):
        url = urlsplit(target)
        path = url.path
        if path == "/health":
            return 200, {"status": "ok"}
        if path == "/_test/reset":
            try:
                body = json.loads(raw)
            except ValueError:
                raise invalid()
            self.load_reset(body)
            return 204, None
        parts = path.strip("/").split("/")
        route = None
        if method == "GET":
            if parts == ["exposures"]:
                route = ("exposures", {"ops", "team"})
            elif parts == ["summary"]:
                route = ("summary", {"ops"})
            elif len(parts) == 2 and parts[0] == "deployments":
                route = ("deployment", {"ops", "team"})
            elif len(parts) == 2 and parts[0] == "advisories":
                route = ("advisory", {"ops"})
        elif method == "POST":
            single = {"tokens": "ops", "releases": "feed", "advisories": "feed", "plans": "ops"}
            if len(parts) == 1 and parts[0] in single:
                route = (parts[0], {single[parts[0]]})
            elif len(parts) == 3 and parts[0] == "advisories" and parts[2] == "exploited":
                route = ("exploited", {"feed"})
            elif len(parts) == 3 and parts[0] == "deployments" and parts[2] == "scans":
                route = ("scans", {"scanner"})
            elif len(parts) == 3 and parts[0] == "deployments" and parts[2] == "changes":
                route = ("changes", {"ops"})
        if route is None:
            raise not_found()
        caller = self.tokens.get(token)
        if caller is None:
            raise Refusal(401, "unauthenticated")
        kind = "team" if caller.startswith("team:") else caller
        if kind not in route[1]:
            raise Refusal(403, "forbidden")
        team = caller[5:] if kind == "team" else None
        name = route[0]

        def visible(did):
            if did not in self.deps or (team is not None and self.deps[did]["team_id"] != team):
                raise not_found()

        if name == "exposures":
            q = parse_qs(url.query, keep_blank_values=True)
            rows = self.exposures()
            if team is not None:
                rows = [e for e in rows if self.deps[e["deployment_id"]]["team_id"] == team]
            limit = 100
            if "limit" in q:
                s = q["limit"][0]
                if not re.fullmatch(r"[0-9]+", s) or not 1 <= int(s) <= 500:
                    raise invalid()
                limit = int(s)
            if "after" in q:
                ab = q["after"][0].split("/")
                if len(ab) != 2 or not all(is_id(x) for x in ab):
                    raise invalid()
                rows = [e for e in rows if (e["deployment_id"], e["advisory_id"]) > tuple(ab)]
            if "deployment_id" in q:        # query ids are state: after the 422s (ledger rev 2, R35)
                visible(q["deployment_id"][0])
                rows = [e for e in rows if e["deployment_id"] == q["deployment_id"][0]]
            return 200, {"exposures": rows[:limit], "has_more": len(rows) > limit}
        if name == "summary":
            return 200, self.summary()
        if name == "deployment":
            visible(parts[1])
            return 200, {"deployment": self.deployment(parts[1])}
        if name == "advisory":
            if parts[1] not in self.advisories:
                raise not_found()
            return 200, {"advisory": dict(self.advisories[parts[1]])}

        if name == "exploited" and parts[1] not in self.advisories:
            raise not_found()
        if name in ("scans", "changes") and parts[1] not in self.deps:
            raise not_found()
        try:
            body = json.loads(raw)
        except ValueError:
            raise invalid()
        self.validate(name, body)
        if key is None or not 1 <= len(key) <= 200:
            raise invalid()
        mk = (caller, key)
        if mk in self.memory:
            p, b, status, resp = self.memory[mk]
            if p == path and json.dumps(b, sort_keys=True) == json.dumps(body, sort_keys=True):
                return status, json.loads(resp)
            raise Refusal(409, "idempotency_key_reuse")
        try:
            if body["day"] < self.day:
                raise Refusal(409, "stale_time")
            status, resp = self.apply(name, parts, body, planner)
            self.day = max(self.day, body["day"])
        except Refusal as r:
            status, resp = r.status, {"error": {"code": r.code, "message": r.code}}
        self.memory[mk] = (path, body, status, json.dumps(resp))
        return status, resp

    def validate(self, name, b):
        if not isinstance(b, dict):
            raise invalid()
        ok = False
        if name == "releases":
            ok = exact(b, ["package", "version", "day"]) and is_name(b["package"]) and is_version(b["version"])
        elif name == "advisories":
            ok = (exact(b, ["advisory_id", "package", "ranges", "severity", "likelihood", "day"])
                  and is_id(b["advisory_id"]) and is_name(b["package"])
                  and is_int(b["severity"], 0, 100) and is_int(b["likelihood"], 0, 1000)
                  and isinstance(b["ranges"], list) and 1 <= len(b["ranges"]) <= 10)
            if ok:
                for r in b["ranges"]:
                    if not exact(r, ["introduced", "fixed"]):
                        ok = False
                    elif not all(x is None or is_version(x) for x in r.values()):
                        ok = False
                    elif r["introduced"] is not None and r["fixed"] is not None and ver(r["introduced"]) >= ver(r["fixed"]):
                        ok = False
        elif name == "exploited":
            ok = exact(b, ["day"])
        elif name == "scans":
            ok = exact(b, ["day", "packages"]) and isinstance(b["packages"], list)
            if ok:
                ok = all(exact(p, ["package", "version"]) and is_name(p["package"]) and is_version(p["version"])
                         for p in b["packages"])
                ok = ok and len({p["package"] for p in b["packages"]}) == len(b["packages"])
        elif name == "changes":
            ok = ("day" in b and set(b) <= {"day", "criticality", "windows"} and len(b) >= 2
                  and ("criticality" not in b or is_int(b["criticality"], 1, 5))
                  and ("windows" not in b or valid_windows(b["windows"])))
        elif name == "tokens":
            if exact(b, ["role", "token", "day"]):
                ok = b["role"] in ("feed", "scanner")
            elif exact(b, ["team_id", "token", "day"]):
                ok = is_id(b["team_id"])
            ok = ok and isinstance(b["token"], str) and b["token"] != ""
        elif name == "plans":
            ok = exact(b, ["day", "slots"]) and is_int(b["slots"], 0, 1000)
        if not ok or not is_int(b.get("day"), 0):
            raise invalid()

    def apply(self, name, parts, b, planner):
        day = b["day"]
        if name == "releases":
            have = self.releases.get(b["package"], set())
            if b["version"] in have:
                raise Refusal(409, "already_released")
            self.releases.setdefault(b["package"], set()).add(b["version"])
            return 201, {"release": {"package": b["package"], "version": b["version"], "day": day}}
        if name == "advisories":
            if b["advisory_id"] in self.advisories:
                raise Refusal(409, "already_exists")
            a = {"advisory_id": b["advisory_id"], "package": b["package"], "ranges": b["ranges"],
                 "severity": b["severity"], "likelihood": b["likelihood"],
                 "published_day": day, "exploited_day": None}
            self.advisories[b["advisory_id"]] = a
            self.refresh(day, aid=b["advisory_id"])
            return 201, {"advisory": dict(a)}
        if name == "exploited":
            a = self.advisories[parts[1]]
            if a["exploited_day"] is not None:
                raise Refusal(409, "already_exploited")
            a["exploited_day"] = day
            return 200, {"advisory": dict(a)}
        if name == "scans":
            run = {p["package"]: p["version"] for p in b["packages"]}
            for p, v in run.items():
                if v not in self.releases.get(p, ()):
                    raise Refusal(409, "unknown_release")
            d = self.deps[parts[1]]
            d["packages"], d["last_scan_day"] = run, day
            self.refresh(day, did=parts[1])
            return 200, {"deployment": self.deployment(parts[1])}
        if name == "changes":
            d = self.deps[parts[1]]
            for f in ("criticality", "windows"):
                if f in b:
                    d[f] = b[f]
            return 200, {"deployment": self.deployment(parts[1])}
        if name == "tokens":
            if "team_id" in b:
                if b["team_id"] not in self.teams:
                    raise not_found()
                who, shown = "team:" + b["team_id"], {"team_id": b["team_id"], "day": day}
            else:
                who, shown = b["role"], {"role": b["role"], "day": day}
            if b["token"] in self.held:
                raise Refusal(409, "token_taken")
            self.tokens = {t: c for t, c in self.tokens.items() if c != who}
            self.tokens[b["token"]] = who
            self.held.add(b["token"])
            return 200, {"token": shown}
        if name == "plans":
            if day in self.plans:
                raise Refusal(409, "already_planned")
            ups = (planner or self.starting_policy)(day, b["slots"])
            self.plans[day] = {"day": day, "slots": b["slots"], "upgrades": ups}
            return 201, {"plan": self.plans[day]}
        raise AssertionError(name)
