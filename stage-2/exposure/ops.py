"""The seven state-changing requests (spec §5–§10, §12), shared by live requests and by the
replay that rebuilds state at start-up and on import.

Each operation checks the ids in its path (404), then reads and validates its body (422), and
returns the body and a `decide(day)` that checks state and applies the change. `execute` runs
the remaining steps of the check order: the repeated key, stale_time, then `decide`, and
records the response in the state's log.
"""
from . import validate as v
from .errors import ApiError, invalid, not_found
from .model import Advisory, State, team_caller

OK = 200
CREATED = 201


def role_of(caller: str) -> str:
    return "team" if caller.startswith("team:") else caller


def path_deployment(state: State, caller: str, dep_id: str):
    dep = state.deployment_of(caller, dep_id)
    if dep is None:
        raise not_found(f"no deployment {dep_id!r}")
    return dep


def path_advisory(state: State, adv_id: str):
    adv = state.advisories.get(adv_id)
    if adv is None:
        raise not_found(f"no advisory {adv_id!r}")
    return adv


# ---------- operations: (state, caller, path segments, read_body, plan_source) ----------

def post_release(state, caller, segs, read_body, plan_source):
    body = v.obj(read_body(), ("package", "version", "day"))
    package = v.package(body["package"])
    v.version(body["version"])
    version = body["version"]
    v.day(body["day"])

    def decide(day):
        if state.is_released(package, version):
            raise ApiError(409, "already_released", f"{package} {version} is released")
        state.add_release(package, version, day)
        return CREATED, {"release": {"package": package, "version": version, "day": day}}
    return body, decide


def post_advisory(state, caller, segs, read_body, plan_source):
    body = v.obj(read_body(), ("advisory_id", "package", "ranges", "severity",
                               "likelihood", "day"))
    adv_id = v.ident(body["advisory_id"], "advisory_id")
    package = v.package(body["package"])
    v.ranges(body["ranges"])
    severity = v.int_in(body["severity"], 0, 100, "severity")
    likelihood = v.int_in(body["likelihood"], 0, 1000, "likelihood")
    v.day(body["day"])

    def decide(day):
        if adv_id in state.advisories:
            raise ApiError(409, "already_exists", f"advisory {adv_id} exists")
        adv = Advisory(adv_id, package, body["ranges"], severity, likelihood, day)
        state.publish(adv)
        return CREATED, {"advisory": adv.to_json()}
    return body, decide


def post_exploited(state, caller, segs, read_body, plan_source):
    adv = path_advisory(state, segs[1])
    body = v.obj(read_body(), ("day",))
    v.day(body["day"])

    def decide(day):
        if adv.exploited_day is not None:
            raise ApiError(409, "already_exploited", "advisory is already flagged")
        state.flag_exploited(adv, day)
        return OK, {"advisory": adv.to_json()}
    return body, decide


def post_scan(state, caller, segs, read_body, plan_source):
    dep = path_deployment(state, caller, segs[1])
    body = v.obj(read_body(), ("day", "packages"))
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
            if not state.is_released(name, version):
                raise ApiError(409, "unknown_release", f"{name} {version} is not released")
        state.scan(dep, packages, day)
        return OK, {"deployment": dep.to_json()}
    return body, decide


def post_change(state, caller, segs, read_body, plan_source):
    dep = path_deployment(state, caller, segs[1])
    body = v.obj(read_body(), ("day",), ("criticality", "windows"))
    v.day(body["day"])
    if "criticality" not in body and "windows" not in body:
        raise invalid("a change needs criticality or windows")
    crit = v.criticality(body["criticality"]) if "criticality" in body else None
    windows = v.windows(body["windows"]) if "windows" in body else None

    def decide(day):
        state.change(dep, crit, windows, day)
        return OK, {"deployment": dep.to_json()}
    return body, decide


def post_token(state, caller, segs, read_body, plan_source):
    raw = read_body()
    if not isinstance(raw, dict):
        raise invalid("body must be an object")
    if ("role" in raw) == ("team_id" in raw):
        raise invalid("name exactly one of role and team_id")
    body = v.obj(raw, ("role" if "role" in raw else "team_id", "token", "day"))
    token = v.nonempty_string(body["token"], "token")
    if token != token.strip(" \t") or any(ord(c) < 32 or ord(c) == 127 for c in token):
        # HTTP trims a header value and cannot carry control characters: such a token could
        # never authenticate, so the caller would be locked out.
        raise invalid("token must be sendable in an Authorization header")
    v.day(body["day"])
    if "role" in body:
        if body["role"] not in ("feed", "scanner"):
            raise invalid("role must be feed or scanner")
        target, label = body["role"], {"role": body["role"]}
    else:
        team_id = v.ident(body["team_id"], "team_id")
        target, label = team_caller(team_id), {"team_id": team_id}

    def decide(day):
        if "team_id" in label and label["team_id"] not in state.teams:
            raise not_found(f"no team {label['team_id']!r}")
        if token in state.token_history:
            raise ApiError(409, "token_taken", "this token is or was held")
        state.grant(target, token)
        return OK, {"token": dict(label, day=day)}
    return body, decide


def post_plan(state, caller, segs, read_body, plan_source):
    body = v.obj(read_body(), ("day", "slots"))
    v.day(body["day"])
    slots = v.int_in(body["slots"], 0, 1000, "slots")

    def decide(day):
        if day in state.plans:
            raise ApiError(409, "already_planned", f"day {day} already has a plan")
        plan = {"day": day, "slots": slots, "upgrades": plan_source(state, day, slots)}
        state.add_plan(plan)
        return CREATED, {"plan": plan}
    return body, decide


def find(segs):
    """(operation, roles allowed) for POST to these path segments, or None."""
    n = len(segs)
    if segs == ["releases"]:
        return post_release, {"feed"}
    if segs == ["advisories"]:
        return post_advisory, {"feed"}
    if n == 3 and segs[0] == "advisories" and segs[2] == "exploited":
        return post_exploited, {"feed"}
    if n == 3 and segs[0] == "deployments" and segs[2] == "scans":
        return post_scan, {"scanner"}
    if n == 3 and segs[0] == "deployments" and segs[2] == "changes":
        return post_change, {"ops"}
    if segs == ["tokens"]:
        return post_token, {"ops"}
    if segs == ["plans"]:
        return post_plan, {"ops"}
    return None


# ---------- the steps after the body ----------

def execute(state: State, caller: str, key: str, path: str, body: dict, decide, encode,  # pylint: disable=too-many-arguments
            text=None):
    """Repeated key, stale_time, then `decide`. Returns (status, body bytes, recorded): a
    response from this step on is remembered and appended to the state's log."""
    digest = v.digest_of(body)
    held = state.remembered.get((caller, key))
    if held is not None:
        if held[0] == path and held[1] == digest:
            return held[2], held[3], False
        raise ApiError(409, "idempotency_key_reuse",
                       "this key was used with another body or path")
    day = body["day"]
    try:
        if day < state.highest_day:
            raise ApiError(409, "stale_time", "day is before the highest accepted day")
        status, answer = decide(day)
        state.highest_day = max(state.highest_day, day)
    except ApiError as err:          # refusals decide before they change anything
        status, answer = err.status, err.body()
    data = encode(answer)
    state.record(caller, key, path, body, digest, status, data, text)
    return status, data, True


def validate_reset(body):
    """The reset body of spec §4; any fault is 422."""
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
