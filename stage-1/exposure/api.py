"""Request handling in the spec's check order (§4):

token -> permission -> path ids -> body (incl. Idempotency-Key) -> repeated key -> stale_time
-> state. Responses from the repeated-key step on are remembered for the caller's key and
committed with the state change in one transaction. One lock serialises every request.
"""
import json
import os
import threading
from urllib.parse import parse_qs, unquote

from . import transfer, validate as v
from .errors import ApiError, invalid, not_found
from .model import Advisory, Deployment, State, team_caller
from .planner import DEFAULT_POLICY, make_plan
from .store import Store

OK = 200
CREATED = 201


def encode(body) -> bytes:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class Request:
    __slots__ = ("method", "segments", "query", "headers", "body")

    def __init__(self, method, path, query, headers, body):
        self.method = method
        self.segments = [unquote(s) for s in path.split("/")[1:]] if path.startswith("/") else []
        self.query = query
        self.headers = headers   # lower-case name -> value
        self.body = body


class Service:
    def __init__(self, data_path: str):
        self.store = Store(data_path)
        self.state = self.store.load()
        self.lock = threading.Lock()
        # Only the environment selects the spec's §14 policy (for measurement); the default
        # planner is used otherwise.
        self.policy = "starting" if os.environ.get("EXPOSURE_PLANNER") == "starting" \
            else DEFAULT_POLICY

    # ---------- entry ----------

    def handle(self, method: str, path: str, query: str, headers: dict, body: bytes):
        """Returns (status, body bytes or None)."""
        req = Request(method, path, query, headers, body)
        seg = req.segments
        if method == "GET" and seg == ["health"]:
            return OK, encode({"status": "ok"})
        route = self._route(method, seg)
        if route is None:
            return 404, encode(not_found("no such endpoint").body())
        with self.lock:
            try:
                return route(req)
            except ApiError as err:
                return err.status, encode(err.body())
            except Exception:
                # Never leave memory ahead of disk: reload what was committed.
                self.state = self.store.load()
                raise

    def _route(self, method, seg):
        n = len(seg)
        if method == "POST":
            if seg == ["_test", "reset"]:
                return self.reset
            if seg == ["_test", "import"]:
                return self.import_
            if seg == ["releases"]:
                return self.post_release
            if seg == ["advisories"]:
                return self.post_advisory
            if n == 3 and seg[0] == "advisories" and seg[2] == "exploited":
                return self.post_exploited
            if n == 3 and seg[0] == "deployments" and seg[2] == "scans":
                return self.post_scan
            if n == 3 and seg[0] == "deployments" and seg[2] == "changes":
                return self.post_change
            if seg == ["tokens"]:
                return self.post_token
            if seg == ["plans"]:
                return self.post_plan
        elif method == "GET":
            if seg == ["_test", "export"]:
                return self.export
            if n == 2 and seg[0] == "deployments":
                return self.get_deployment
            if n == 2 and seg[0] == "advisories":
                return self.get_advisory
            if seg == ["exposures"]:
                return self.get_exposures
            if seg == ["summary"]:
                return self.get_summary
        return None

    # ---------- check-order helpers ----------

    def _caller(self, req, allowed):
        header = req.headers.get("authorization")
        caller = None
        if header is not None and header.startswith("Bearer "):
            caller = self.state.caller_of.get(header[len("Bearer "):])
        if caller is None:
            raise ApiError(401, "unauthenticated", "missing or unknown token")
        role = "team" if caller.startswith("team:") else caller
        if role not in allowed:
            raise ApiError(403, "forbidden", "this caller may not make this call")
        return caller

    @staticmethod
    def _key(req):
        key = req.headers.get("idempotency-key")
        if key is None or not 1 <= len(key) <= 200:
            raise invalid("Idempotency-Key header of 1 to 200 characters is required")
        return key

    def _mutate(self, req, caller, key, body, decide):
        """Repeated key, stale_time, then `decide(day)` -> (status, body). Remember and commit."""
        state = self.state
        path = "/" + "/".join(req.segments)
        digest = v.digest_of(body)
        held = state.remembered.get((caller, key))
        if held is not None:
            if held[0] == path and held[1] == digest:
                return held[2], held[3]
            raise ApiError(409, "idempotency_key_reuse",
                           "this key was used with another body or path")
        day = body["day"]
        try:
            if day < state.highest_day:
                raise ApiError(409, "stale_time", "day is before the highest accepted day")
            status, answer = decide(day)
            state.highest_day = max(state.highest_day, day)
        except ApiError as err:
            status, answer = err.status, err.body()
            state.dirty.clear()   # refusals decide before they change anything
        data = encode(answer)
        entry = ((caller, key), (path, digest, status, data))
        state.remembered[entry[0]] = entry[1]
        self.store.commit(state, entry)
        return status, data

    def _path_deployment(self, caller, dep_id):
        dep = self.state.deployment_of(caller, dep_id)
        if dep is None:
            raise not_found(f"no deployment {dep_id!r}")
        return dep

    def _path_advisory(self, adv_id):
        adv = self.state.advisories.get(adv_id)
        if adv is None:
            raise not_found(f"no advisory {adv_id!r}")
        return adv

    # ---------- /_test ----------

    def reset(self, req):
        body = v.parse_json(req.body)
        validate_reset(body)
        state = State.from_reset(body)
        self.store.replace_all(state)
        self.state = state
        return 204, None

    def export(self, req):
        return OK, transfer.export_document(self.state)

    def import_(self, req):
        state = transfer.import_document(req.body)
        self.store.replace_all(state)
        self.state = state
        return 204, None

    # ---------- feed ----------

    def post_release(self, req):
        caller = self._caller(req, {"feed"})
        key = self._key(req)
        body = v.obj(v.parse_json(req.body), ("package", "version", "day"))
        package = v.package(body["package"])
        v.version(body["version"])
        version = body["version"]
        v.day(body["day"])

        def decide(day):
            if self.state.is_released(package, version):
                raise ApiError(409, "already_released", f"{package} {version} is released")
            self.state.add_release(package, version, day)
            return CREATED, {"release": {"package": package, "version": version, "day": day}}
        return self._mutate(req, caller, key, body, decide)

    def post_advisory(self, req):
        caller = self._caller(req, {"feed"})
        key = self._key(req)
        body = v.obj(v.parse_json(req.body), ("advisory_id", "package", "ranges", "severity",
                                              "likelihood", "day"))
        adv_id = v.ident(body["advisory_id"], "advisory_id")
        package = v.package(body["package"])
        v.ranges(body["ranges"])
        severity = v.int_in(body["severity"], 0, 100, "severity")
        likelihood = v.int_in(body["likelihood"], 0, 1000, "likelihood")
        v.day(body["day"])

        def decide(day):
            if adv_id in self.state.advisories:
                raise ApiError(409, "already_exists", f"advisory {adv_id} exists")
            adv = Advisory(adv_id, package, body["ranges"], severity, likelihood, day)
            self.state.publish(adv)
            return CREATED, {"advisory": adv.to_json()}
        return self._mutate(req, caller, key, body, decide)

    def post_exploited(self, req):
        caller = self._caller(req, {"feed"})
        adv = self._path_advisory(req.segments[1])
        key = self._key(req)
        body = v.obj(v.parse_json(req.body), ("day",))
        v.day(body["day"])

        def decide(day):
            if adv.exploited_day is not None:
                raise ApiError(409, "already_exploited", "advisory is already flagged")
            self.state.flag_exploited(adv, day)
            return OK, {"advisory": adv.to_json()}
        return self._mutate(req, caller, key, body, decide)

    def get_advisory(self, req):
        self._caller(req, {"ops"})
        adv = self._path_advisory(req.segments[1])
        return OK, encode({"advisory": adv.to_json()})

    # ---------- scanner and deployments ----------

    def post_scan(self, req):
        caller = self._caller(req, {"scanner"})
        dep = self._path_deployment(caller, req.segments[1])
        key = self._key(req)
        body = v.obj(v.parse_json(req.body), ("day", "packages"))
        v.day(body["day"])
        listed = body["packages"]
        if not isinstance(listed, list):
            raise invalid("packages must be a list")
        packages = {}
        for item in listed:
            v.obj(item, ("package", "version"), where="package entry")
            name = v.package(item["package"])
            v.version(item["version"])
            if name in packages:
                raise invalid(f"package {name} is listed twice")
            packages[name] = item["version"]

        def decide(day):
            for name, version in packages.items():
                if not self.state.is_released(name, version):
                    raise ApiError(409, "unknown_release", f"{name} {version} is not released")
            self.state.scan(dep, packages, day)
            return OK, {"deployment": dep.to_json()}
        return self._mutate(req, caller, key, body, decide)

    def post_change(self, req):
        caller = self._caller(req, {"ops"})
        dep = self._path_deployment(caller, req.segments[1])
        key = self._key(req)
        body = v.obj(v.parse_json(req.body), ("day",), ("criticality", "windows"))
        v.day(body["day"])
        if "criticality" not in body and "windows" not in body:
            raise invalid("a change needs criticality or windows")
        crit = v.criticality(body["criticality"]) if "criticality" in body else None
        windows = v.windows(body["windows"]) if "windows" in body else None

        def decide(day):
            self.state.change(dep, crit, windows)
            return OK, {"deployment": dep.to_json()}
        return self._mutate(req, caller, key, body, decide)

    def get_deployment(self, req):
        caller = self._caller(req, {"ops", "team"})
        dep = self._path_deployment(caller, req.segments[1])
        return OK, encode({"deployment": dep.to_json()})

    def get_exposures(self, req):
        caller = self._caller(req, {"ops", "team"})
        params = parse_qs(req.query, keep_blank_values=True)
        for name, values in params.items():
            if name in ("deployment_id", "limit", "after") and len(values) != 1:
                raise invalid(f"{name} may be given once")
        limit = 100
        if "limit" in params:
            text = params["limit"][0]
            if not (text.isascii() and text.isdigit()) or not 1 <= int(text) <= 500:
                raise invalid("limit must be an integer from 1 to 500")
            limit = int(text)
        after = None
        if "after" in params:
            parts = params["after"][0].split("/")
            if len(parts) != 2 or not all(v.ID_RE.fullmatch(p) for p in parts):
                raise invalid("after must be <deployment_id>/<advisory_id>")
            after = (parts[0], parts[1])
        state = self.state
        if "deployment_id" in params:
            only = self._path_deployment(caller, params["deployment_id"][0])
            dep_ids = [only.deployment_id]
        elif caller.startswith("team:"):
            dep_ids = [d for d in state.deployment_order
                       if team_caller(state.deployments[d].team_id) == caller]
        else:
            dep_ids = state.deployment_order
        return OK, encode(page_exposures(state, dep_ids, after, limit))

    def get_summary(self, req):
        self._caller(req, {"ops"})
        return OK, encode(self.state.summary())

    # ---------- ops ----------

    def post_token(self, req):
        caller = self._caller(req, {"ops"})
        key = self._key(req)
        raw = v.parse_json(req.body)
        if not isinstance(raw, dict):
            raise invalid("body must be an object")
        if ("role" in raw) == ("team_id" in raw):
            raise invalid("name exactly one of role and team_id")
        names = ("role" if "role" in raw else "team_id", "token", "day")
        body = v.obj(raw, names)
        token = v.nonempty_string(body["token"], "token")
        v.day(body["day"])
        if "role" in body:
            if body["role"] not in ("feed", "scanner"):
                raise invalid("role must be feed or scanner")
            target, label = body["role"], {"role": body["role"]}
        else:
            team_id = v.ident(body["team_id"], "team_id")
            target, label = team_caller(team_id), {"team_id": team_id}

        def decide(day):
            state = self.state
            if "team_id" in label and label["team_id"] not in state.teams:
                raise not_found(f"no team {label['team_id']!r}")
            if token in state.token_history:
                raise ApiError(409, "token_taken", "this token is or was held")
            state.grant(target, token)
            return OK, {"token": dict(label, day=day)}
        return self._mutate(req, caller, key, body, decide)

    def post_plan(self, req):
        caller = self._caller(req, {"ops"})
        key = self._key(req)
        body = v.obj(v.parse_json(req.body), ("day", "slots"))
        v.day(body["day"])
        slots = v.int_in(body["slots"], 0, 1000, "slots")

        def decide(day):
            if day in self.state.plans:
                raise ApiError(409, "already_planned", f"day {day} already has a plan")
            plan = make_plan(self.state, day, slots, self.policy)
            self.state.add_plan(plan)
            return CREATED, {"plan": plan}
        return self._mutate(req, caller, key, body, decide)


def page_exposures(state: State, dep_ids, after, limit) -> dict:
    """Open exposures ordered by the pair (deployment_id, advisory_id), strictly after `after`."""
    import bisect
    start = 0 if after is None else bisect.bisect_left(dep_ids, after[0])
    out = []
    has_more = False
    for dep_id in dep_ids[start:]:
        exposures = state.exposures.get(dep_id)
        if not exposures:
            continue
        adv_ids = sorted(exposures)
        if after is not None and dep_id == after[0]:
            adv_ids = adv_ids[bisect.bisect_right(adv_ids, after[1]):]
        if not adv_ids:
            continue
        dep = state.deployments[dep_id]
        for adv_id in adv_ids:
            if len(out) == limit:
                has_more = True
                break
            out.append(state.exposure_json(dep, adv_id, exposures[adv_id]))
        if has_more:
            break
    return {"exposures": out, "has_more": has_more}


def validate_reset(body):
    v.obj(body, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    tokens = set()

    def token(value, name):
        v.nonempty_string(value, name)
        if value in tokens:
            raise invalid("tokens must be unique")
        tokens.add(value)

    if not isinstance(body["teams"], list):
        raise invalid("teams must be a list")
    team_ids = set()
    for team in body["teams"]:
        v.obj(team, ("team_id", "token"), where="team")
        v.ident(team["team_id"], "team_id")
        if team["team_id"] in team_ids:
            raise invalid("team ids must be unique")
        team_ids.add(team["team_id"])
        token(team["token"], "team token")
    for role in ("feed", "scanner", "ops"):
        token(body[role + "_token"], role + "_token")
    if not isinstance(body["deployments"], list):
        raise invalid("deployments must be a list")
    dep_ids = set()
    for dep in body["deployments"]:
        v.obj(dep, ("deployment_id", "team_id", "criticality", "windows"), where="deployment")
        v.ident(dep["deployment_id"], "deployment_id")
        if dep["deployment_id"] in dep_ids:
            raise invalid("deployment ids must be unique")
        dep_ids.add(dep["deployment_id"])
        v.ident(dep["team_id"], "team_id")
        if dep["team_id"] not in team_ids:
            raise invalid("a deployment names an unlisted team")
        v.criticality(dep["criticality"])
        v.windows(dep["windows"])
