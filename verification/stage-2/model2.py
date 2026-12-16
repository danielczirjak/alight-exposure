"""An executable reading of the stage-2 specification (stage 1 plus stage 2), written from the spec text only.

Used as the oracle for version order, differential histories, plan rules 3 and 4 in slots, the stage-2 starting
policy and loss measurement. Standard library only.
"""
from __future__ import annotations

import functools
import json
import re
from urllib.parse import parse_qs, urlsplit

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
N = r"(?:0|[1-9][0-9]{0,8})"                        # a "number"
PLAIN = re.compile(rf"({N})\.({N})\.({N})")
IDS = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
WREN = re.compile(rf"({N})\.({N})\.({N})(?:-({IDS}))?(?:\+({IDS}))?")
HERON = re.compile(rf"(?:({N})!)?({N}(?:\.{N}){{0,4}})(?:(a|b|rc)({N})|\.(post|dev)({N}))?")
CRANE = re.compile(rf"(?:({N}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
HERON_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}
_END = ((1,), 0)


def _crane_part(text):
    """A crane upstream or revision as a fixed-length sortable tuple of (non-digit run, digit run) pairs."""
    pairs = []
    for nondigit, digits in re.findall(r"([^0-9]*)([0-9]*)", text):
        if not nondigit and not digits:
            continue
        if len(digits) > 9:
            raise ValueError(text)
        run = tuple(0 if c == "~" else 1000 if c == "." else 1001 if c == "+" else 2 + ord(c) for c in nondigit) + (1,)
        pairs.append((run, int(digits or 0)))
    return tuple(pairs) + (_END,) * (66 - len(pairs))


@functools.lru_cache(maxsize=200_000)
def _key(ecosystem, text):
    if ecosystem == "plain":
        m = PLAIN.fullmatch(text)
        return tuple(int(x) for x in m.groups()) if m else None
    if ecosystem == "wren":
        m = WREN.fullmatch(text)
        if not m:
            return None
        core = tuple(int(x) for x in m.groups()[:3])
        if m.group(4) is None:
            return core + ((1, ()),)
        ids = []
        for part in m.group(4).split("."):
            if re.fullmatch(r"[0-9]+", part):
                if not re.fullmatch(N, part):
                    return None
                ids.append((1, int(part), ""))          # numeric is NEWER than alphanumeric
            else:
                ids.append((0, 0, part))
        return core + ((0, tuple(ids)),)
    if ecosystem == "heron":
        m = HERON.fullmatch(text)
        if not m:
            return None
        rel = [int(x) for x in m.group(2).split(".")]
        rel += [0] * (5 - len(rel))
        kind = m.group(3) or m.group(5)
        num = m.group(4) if m.group(3) else m.group(6)
        return (int(m.group(1) or 0), tuple(rel), HERON_RANK[kind], int(num or 0))
    if ecosystem == "crane":
        m = CRANE.fullmatch(text)
        if not m:
            return None
        try:
            return (int(m.group(1) or 0), _crane_part(m.group(2)), _crane_part(m.group(3) or "0"))
        except ValueError:
            return None
    raise AssertionError(ecosystem)


def key(ecosystem, text):
    """A sortable key that is equal exactly for 'the same version'; None if `text` is not a version of `ecosystem`."""
    if not isinstance(text, str) or len(text) > 64:
        return None
    return _key(ecosystem, text)


def is_int(x, lo=None, hi=None):
    return type(x) is int and (lo is None or x >= lo) and (hi is None or x <= hi)


def is_id(x):
    return isinstance(x, str) and ID.fullmatch(x) is not None


def is_name(x):
    return isinstance(x, str) and NAME.fullmatch(x) is not None


def inside(eco, v, ranges):
    at = key(eco, v)
    return any((r["introduced"] is None or at >= key(eco, r["introduced"]))
               and (r["fixed"] is None or at < key(eco, r["fixed"])) for r in ranges)


def fix_by(opened, severity):
    return opened + (7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180)


def valid_windows(w):
    return (isinstance(w, list) and len(w) > 0 and all(is_int(x, 0, 6) for x in w)
            and len(set(w)) == len(w))


def fields(obj, required, optional=()):
    return isinstance(obj, dict) and set(required) <= set(obj) <= set(required) | set(optional)


def slots_taken(upgrades):
    shared = {(u["ecosystem"], u["package"], key(u["ecosystem"], u["version"]))
              for u in upgrades if u["ecosystem"] != "plain"}
    return sum(1 for u in upgrades if u["ecosystem"] == "plain") + len(shared)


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

    def load_reset(self, body):
        if not fields(body, ["teams", "deployments", "feed_token", "scanner_token", "ops_token"]):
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
            if not fields(t, ["team_id", "token"]) or not is_id(t["team_id"]) or t["team_id"] in teams:
                raise invalid()
            teams.add(t["team_id"])
            token(t["token"], "team:" + t["team_id"])
        for d in body["deployments"]:
            if not fields(d, ["deployment_id", "team_id", "criticality", "windows"]):
                raise invalid()
            if not is_id(d["deployment_id"]) or d["deployment_id"] in deps:
                raise invalid()
            if not isinstance(d["team_id"], str) or d["team_id"] not in teams:
                raise invalid()
            if not is_int(d["criticality"], 1, 5) or not valid_windows(d["windows"]):
                raise invalid()
            deps[d["deployment_id"]] = {"team_id": d["team_id"], "criticality": d["criticality"],
                                        "windows": list(d["windows"]), "packages": {},
                                        "last_scan_day": None, "freezes": []}
        self.teams, self.deps = teams, deps
        self.tokens = tokens
        self.held = set(tokens)
        self.releases = {}                        # (eco, name) -> {key: {"text": as released, "yanked": bool}}
        self.advisories = {}
        self.open = {}                            # (deployment, advisory) -> {opened_day, fix_by}
        self.plans = {}
        self.day = 0
        self.memory = {}

    # ------------------------------------------------------------------ views
    def deployment(self, did):
        d = self.deps[did]
        return {"deployment_id": did, "team_id": d["team_id"], "criticality": d["criticality"],
                "windows": list(d["windows"]),
                "packages": [{"ecosystem": e, "package": p, "version": v} for (e, p), v in sorted(d["packages"].items())],
                "last_scan_day": d["last_scan_day"]}

    def exposure(self, did, aid):
        a, e = self.advisories[aid], self.open[did, aid]
        return {"deployment_id": did, "advisory_id": aid, "ecosystem": a["ecosystem"], "package": a["package"],
                "version": self.deps[did]["packages"][a["ecosystem"], a["package"]],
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
                v = d["packages"].get((a["ecosystem"], a["package"]))
                if v is not None and inside(a["ecosystem"], v, a["ranges"]):
                    holds.add((i, j))
        for k in [k for k in self.open
                  if (did is None or k[0] == did) and (aid is None or k[1] == aid) and k not in holds]:
            del self.open[k]
        for k in holds:
            if k not in self.open:
                self.open[k] = {"opened_day": day, "fix_by": fix_by(day, self.advisories[k[1]]["severity"])}

    # ------------------------------------------------------------------ plans
    def frozen(self, did, day):
        return any(a <= day <= b for a, b in self.deps[did]["freezes"])

    def candidates(self, did, eco, package, day):
        """The releases rule 3 lets a plan on `day` move (did, eco, package) to, oldest first: (key, text)."""
        d = self.deps[did]
        running = d["packages"].get((eco, package))
        if running is None or day % 7 not in d["windows"] or self.frozen(did, day):
            return []
        at = key(eco, running)
        return sorted((k, r["text"]) for k, r in self.releases.get((eco, package), {}).items() if k > at and not r["yanked"])

    def starting_policy(self, day, slots):
        rows = []
        for did, aid in self.open:
            a = self.advisories[aid]
            closing = [t for _, t in self.candidates(did, a["ecosystem"], a["package"], day)
                       if not inside(a["ecosystem"], t, a["ranges"])]
            if closing:
                rows.append((-self.weight(did, aid, day), did, aid, a["ecosystem"], a["package"], closing))
        out, seen = [], set()
        for _, did, _aid, eco, package, closing in sorted(rows):
            if (did, eco, package) in seen:
                continue
            for target in closing:
                u = {"deployment_id": did, "ecosystem": eco, "package": package, "version": target}
                if slots_taken(out + [u]) <= slots:
                    out.append(u)
                    seen.add((did, eco, package))
                    break
        return out

    def plan_problems(self, day, slots, upgrades):
        """Everything wrong with a plan under rules 3 and 4 (slots, freezes, yanks), as a list of sentences."""
        bad, seen = [], set()
        for u in upgrades:
            if not fields(u, ["deployment_id", "ecosystem", "package", "version"]):
                return [f"T4 upgrade shape {u}"]
            did, eco, p, v = u["deployment_id"], u["ecosystem"], u["package"], u["version"]
            if did not in self.deps:
                bad.append(f"R3 unknown deployment {did}")
                continue
            d = self.deps[did]
            if day % 7 not in d["windows"]:
                bad.append(f"R3 {did} windows {d['windows']} do not include day {day}")
            if self.frozen(did, day):
                bad.append(f"T24 {did} is frozen on day {day} (freezes {d['freezes']})")
            k = key(eco, v) if eco in ECOSYSTEMS else None
            rel = self.releases.get((eco, p), {}).get(k)
            if (eco, p) not in d["packages"]:
                bad.append(f"R4 {did} does not run {eco} {p}")
            elif rel is None:
                bad.append(f"R5 {eco} {p} {v} is not released")
            elif rel["yanked"]:
                bad.append(f"T22 {eco} {p} {v} is yanked")
            elif k <= key(eco, d["packages"][eco, p]):
                bad.append(f"R5 {did} runs {eco} {p} {d['packages'][eco, p]}; {v} is not newer")
            elif rel["text"] != v:
                bad.append(f"T10 the plan writes {eco} {p} {v!r}; the release is {rel['text']!r} (J2)")
            if (did, eco, p) in seen:
                bad.append(f"R6 two upgrades for {did} {eco} {p}")
            seen.add((did, eco, p))
        if bad:
            return bad
        used = slots_taken(upgrades)
        if used > slots:
            bad.append(f"T19 the plan takes {used} slots with slots={slots}: {upgrades[:6]}")
        if used < slots:
            for did, aid in sorted(self.open):
                a = self.advisories[aid]
                eco, p = a["ecosystem"], a["package"]
                if (did, eco, p) in seen:
                    continue
                for _, t in self.candidates(did, eco, p, day):
                    if not inside(eco, t, a["ranges"]):
                        bad.append(f"T20 {used}/{slots} slots used, but {did} {eco} {p} -> {t} would close {aid}")
                        break
        return bad

    # ------------------------------------------------------------------ requests
    def handle(self, method, target, token, idem, raw, planner=None):
        try:
            return self._handle(method, target, token, idem, raw, planner)
        except Refusal as r:
            return r.status, {"error": {"code": r.code, "message": r.code}}

    def _handle(self, method, target, token, idem, raw, planner):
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
            single = {"tokens": {"ops"}, "releases": {"feed"}, "advisories": {"feed"}, "plans": {"ops"},
                      "yanks": {"feed"}, "freezes": {"team", "ops"}}
            if len(parts) == 1 and parts[0] in single:
                route = (parts[0], single[parts[0]])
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
            if "ecosystem" in q:
                if q["ecosystem"][0] not in ECOSYSTEMS:
                    raise invalid()
                rows = [e for e in rows if e["ecosystem"] == q["ecosystem"][0]]
            if "after" in q:
                ab = q["after"][0].split("/")
                if len(ab) != 2 or not all(is_id(x) for x in ab):
                    raise invalid()
                rows = [e for e in rows if (e["deployment_id"], e["advisory_id"]) > tuple(ab)]
            if "deployment_id" in q:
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
        if idem is None or not 1 <= len(idem) <= 200:
            raise invalid()
        mk = (caller, idem)
        if mk in self.memory:
            p, b, status, resp = self.memory[mk]
            if p == path and json.dumps(b, sort_keys=True) == json.dumps(body, sort_keys=True):
                return status, json.loads(resp)
            raise Refusal(409, "idempotency_key_reuse")
        try:
            if body["day"] < self.day:
                raise Refusal(409, "stale_time")
            status, resp = self.apply(name, parts, body, team, planner)
            self.day = max(self.day, body["day"])
        except Refusal as r:
            status, resp = r.status, {"error": {"code": r.code, "message": r.code}}
        self.memory[mk] = (path, body, status, json.dumps(resp))
        return status, resp

    def validate(self, name, b):
        if not isinstance(b, dict):
            raise invalid()
        eco = b.get("ecosystem", "plain")
        ok = False
        if name in ("releases", "yanks"):
            ok = (fields(b, ["package", "version", "day"], ["ecosystem"]) and eco in ECOSYSTEMS and isinstance(eco, str)
                  and is_name(b["package"]) and key(eco, b["version"]) is not None)
        elif name == "advisories":
            ok = (fields(b, ["advisory_id", "package", "ranges", "severity", "likelihood", "day"], ["ecosystem"])
                  and isinstance(eco, str) and eco in ECOSYSTEMS
                  and is_id(b["advisory_id"]) and is_name(b["package"])
                  and is_int(b["severity"], 0, 100) and is_int(b["likelihood"], 0, 1000)
                  and isinstance(b["ranges"], list) and 1 <= len(b["ranges"]) <= 10)
            if ok:
                for r in b["ranges"]:
                    if not fields(r, ["introduced", "fixed"]):
                        ok = False
                    elif not all(x is None or key(eco, x) is not None for x in r.values()):
                        ok = False
                    elif r["introduced"] is not None and r["fixed"] is not None and key(eco, r["introduced"]) >= key(eco, r["fixed"]):
                        ok = False
        elif name == "exploited":
            ok = fields(b, ["day"])
        elif name == "scans":
            ok = fields(b, ["day", "packages"]) and isinstance(b["packages"], list)
            if ok:
                seen = set()
                for p in b["packages"]:
                    e = p.get("ecosystem", "plain") if isinstance(p, dict) else None
                    if not (fields(p, ["package", "version"], ["ecosystem"]) and isinstance(e, str) and e in ECOSYSTEMS
                            and is_name(p["package"]) and key(e, p["version"]) is not None) or (e, p["package"]) in seen:
                        ok = False
                        break
                    seen.add((e, p["package"]))
        elif name == "changes":
            ok = (fields(b, ["day"], ["criticality", "windows"]) and len(b) >= 2
                  and ("criticality" not in b or is_int(b["criticality"], 1, 5))
                  and ("windows" not in b or valid_windows(b["windows"])))
        elif name == "tokens":
            if fields(b, ["role", "token", "day"]):
                ok = b["role"] in ("feed", "scanner")
            elif fields(b, ["team_id", "token", "day"]):
                ok = is_id(b["team_id"])
            ok = ok and isinstance(b["token"], str) and b["token"] != ""
        elif name == "plans":
            ok = fields(b, ["day", "slots"]) and is_int(b["slots"], 0, 1000)
        elif name == "freezes":
            ok = (fields(b, ["deployment_id", "from", "until", "day"]) and is_id(b["deployment_id"])
                  and is_int(b["day"], 0) and is_int(b["from"]) and is_int(b["until"])
                  and b["from"] >= b["day"] and b["until"] >= b["from"])
        if not ok or not is_int(b.get("day"), 0):
            raise invalid()

    def apply(self, name, parts, b, team, planner):
        day, eco = b["day"], b.get("ecosystem", "plain")
        if name == "releases":
            have = self.releases.setdefault((eco, b["package"]), {})
            k = key(eco, b["version"])
            if k in have:
                raise Refusal(409, "already_released")
            have[k] = {"text": b["version"], "yanked": False}
            return 201, {"release": {"ecosystem": eco, "package": b["package"], "version": b["version"], "day": day}}
        if name == "yanks":
            rel = self.releases.get((eco, b["package"]), {}).get(key(eco, b["version"]))
            if rel is None:
                raise Refusal(409, "unknown_release")
            if rel["yanked"]:
                raise Refusal(409, "already_yanked")
            rel["yanked"] = True
            return 200, {"yank": {"ecosystem": eco, "package": b["package"], "version": rel["text"], "day": day}}
        if name == "freezes":
            d = self.deps.get(b["deployment_id"])
            if d is None or (team is not None and d["team_id"] != team):
                raise not_found()
            d["freezes"].append((b["from"], b["until"]))
            return 201, {"freeze": {"deployment_id": b["deployment_id"], "from": b["from"], "until": b["until"], "day": day}}
        if name == "advisories":
            if b["advisory_id"] in self.advisories:
                raise Refusal(409, "already_exists")
            a = {"advisory_id": b["advisory_id"], "ecosystem": eco, "package": b["package"], "ranges": b["ranges"],
                 "severity": b["severity"], "likelihood": b["likelihood"], "published_day": day, "exploited_day": None}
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
            run = {(p.get("ecosystem", "plain"), p["package"]): p["version"] for p in b["packages"]}
            for (e, p), v in run.items():
                if key(e, v) not in self.releases.get((e, p), {}):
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
