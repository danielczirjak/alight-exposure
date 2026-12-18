"""The state-changing requests (stage-1 §5–§10, §12; stage-2 ecosystems, yanks, freezes),
shared by live requests and by the replay that rebuilds state at start-up and on import.

Each operation checks the ids in its path (404), then reads and validates its body (422), and
returns the body and a `decide(day)` that checks state and applies the change. `execute` runs
the remaining steps of the check order: the repeated key, stale_time, then `decide`, and
records the response in the state's log.

Messages of refusals stage 1 could give are kept word for word, so a replayed stage-1 answer
compares equal.
"""
import hashlib

from . import planner, validate as v
from .errors import ApiError, invalid, not_found
from .model import Advisory, State, team_caller
from .versions import ECOSYSTEMS, order_key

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


def ecosystem_of(item: dict) -> str:
    """The optional `ecosystem` of a release, advisory, scan entry or yank; plain without it."""
    if "ecosystem" not in item:
        return "plain"
    value = item["ecosystem"]
    if not isinstance(value, str) or value not in ECOSYSTEMS:
        raise invalid("ecosystem must be one of plain, wren, heron, crane")
    return value


def version_in(ecosystem: str, text, name="version"):
    """The order key of a version of `ecosystem`; 422 for anything else (or over 64 chars)."""
    key = order_key(ecosystem, text)
    if key is None:
        raise invalid(f"{name} must be a {ecosystem} version of at most 64 characters")
    return key


def ranges_in(ecosystem: str, value):
    """1 to 10 ranges with exactly `introduced` and `fixed`, bounds in the ecosystem."""
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        raise invalid("ranges must hold 1 to 10 ranges")
    for item in value:
        v.obj(item, ("introduced", "fixed"), where="range")
        low = None if item["introduced"] is None else version_in(ecosystem, item["introduced"],
                                                                  "introduced")
        high = None if item["fixed"] is None else version_in(ecosystem, item["fixed"], "fixed")
        if low is not None and high is not None and not low < high:
            raise invalid("introduced must be older than fixed")


def requires_in(ecosystem: str, own: str, value):
    """Stage-3 "Requirements": up to 10 entries of exactly `package` and `range`, each naming
    another package of the release's ecosystem at most once, with a range as in §3. Returns
    ([(name, low key, high key)], the entries as given)."""
    if not isinstance(value, list) or len(value) > 10:
        raise invalid("requires must be a list of at most 10 requirements")
    parsed, given, names = [], [], set()
    for item in value:
        v.obj(item, ("package", "range"), where="requirement")
        name = v.package(item["package"])
        if name == own:
            raise invalid("a release cannot require its own package")
        if name in names:
            raise invalid(f"requires names {name} twice")
        names.add(name)
        bounds = v.obj(item["range"], ("introduced", "fixed"), where="range")
        low = None if bounds["introduced"] is None else version_in(
            ecosystem, bounds["introduced"], "introduced")
        high = None if bounds["fixed"] is None else version_in(ecosystem, bounds["fixed"], "fixed")
        if low is not None and high is not None and not low < high:
            raise invalid("introduced must be older than fixed")
        parsed.append((name, low, high))
        given.append({"package": name, "range": {"introduced": bounds["introduced"],
                                                 "fixed": bounds["fixed"]}})
    return parsed, given


def _named(ecosystem, name):
    """How a refusal names a package: as stage 1 did for plain."""
    return name if ecosystem == "plain" else f"{ecosystem} {name}"


# ---------- operations: (state, caller, path segments, read_body, plan_source) ----------

def post_release(state, caller, segs, read_body, plan_source):
    # Before stage 3 (replayed rows of an older export) a release had no `requires`: such a
    # field was refused, and the answer did not show it.
    current = state.rules >= 3
    body = v.obj(read_body(), ("package", "version", "day"),
                 ("ecosystem", "requires") if current else ("ecosystem",))
    ecosystem = ecosystem_of(body)
    name = v.package(body["package"])
    key = version_in(ecosystem, body["version"])
    text = body["version"]
    v.day(body["day"])
    requires, given = requires_in(ecosystem, name, body["requires"]) if "requires" in body \
        else ([], [])
    package = (ecosystem, name)

    def decide(day):
        if state.released(package, key) is not None:
            raise ApiError(409, "already_released", f"{_named(ecosystem, name)} {text} is released")
        state.add_release(package, key, text, day, requires, given)
        release = {"ecosystem": ecosystem, "package": name, "version": text, "day": day}
        if current:
            release["requires"] = given
        return CREATED, {"release": release}
    return body, decide


def post_advisory(state, caller, segs, read_body, plan_source):
    body = v.obj(read_body(), ("advisory_id", "package", "ranges", "severity",
                               "likelihood", "day"), ("ecosystem",))
    adv_id = v.ident(body["advisory_id"], "advisory_id")
    ecosystem = ecosystem_of(body)
    name = v.package(body["package"])
    ranges_in(ecosystem, body["ranges"])
    severity = v.int_in(body["severity"], 0, 100, "severity")
    likelihood = v.int_in(body["likelihood"], 0, 1000, "likelihood")
    v.day(body["day"])

    def decide(day):
        if adv_id in state.advisories:
            raise ApiError(409, "already_exists", f"advisory {adv_id} exists")
        adv = Advisory(adv_id, ecosystem, name, body["ranges"], severity, likelihood, day)
        state.publish(adv)
        return CREATED, {"advisory": adv.to_json(state.rules >= 4)}
    return body, decide


def _not_withdrawn(adv):
    if adv.withdrawn_day is not None:
        raise ApiError(409, "withdrawn", f"advisory {adv.advisory_id} is withdrawn")


def post_exploited(state, caller, segs, read_body, plan_source):
    adv = path_advisory(state, segs[1])
    stage4 = state.rules >= 4
    body = v.obj(read_body(), ("day",), ("since",) if stage4 else ())
    v.day(body["day"])
    since = None
    if "since" in body:          # stage-4 "Exploits found late"
        since = body["since"]
        if not v.is_int(since) or not 0 <= since <= body["day"]:
            raise invalid("since must be a day from 0 to the flag's day")

    def decide(day):
        if stage4:
            _not_withdrawn(adv)
        if adv.exploited_day is not None:
            raise ApiError(409, "already_exploited", "advisory is already flagged")
        if since is not None and since < adv.published_day:
            raise ApiError(409, "before_publication", "since is before the advisory's publication")
        state.flag_exploited(adv, day if since is None else since)
        return OK, {"advisory": adv.to_json(stage4)}
    return body, decide


def post_amendment(state, caller, segs, read_body, plan_source):
    """Stage-4 "Amendments and withdrawals": new ranges and/or severity from `day` on."""
    adv = path_advisory(state, segs[1])
    body = v.obj(read_body(), ("day",), ("ranges", "severity"))
    v.day(body["day"])
    if "ranges" not in body and "severity" not in body:
        raise invalid("an amendment needs ranges or severity")
    if "ranges" in body:
        ranges_in(adv.ecosystem, body["ranges"])
    severity = v.int_in(body["severity"], 0, 100, "severity") if "severity" in body else None

    def decide(day):
        _not_withdrawn(adv)
        state.amend(adv, day, body.get("ranges"), severity)
        return OK, {"advisory": adv.to_json()}
    return body, decide


def post_withdrawal(state, caller, segs, read_body, plan_source):
    adv = path_advisory(state, segs[1])
    body = v.obj(read_body(), ("day",))
    v.day(body["day"])

    def decide(day):
        _not_withdrawn(adv)
        state.withdraw(adv, day)
        return OK, {"advisory": adv.to_json()}
    return body, decide


def post_acceptance(state, caller, segs, read_body, plan_source):
    """Stage-4 "Accepted risk": the exposure weighs nothing and is not overdue from `day`
    through `until`."""
    body = v.obj(read_body(), ("deployment_id", "advisory_id", "until", "day"))
    dep_id = v.ident(body["deployment_id"], "deployment_id")
    adv_id = v.ident(body["advisory_id"], "advisory_id")
    day = v.day(body["day"])
    until = v.day(body["until"], "until")
    if until < day:
        raise invalid("until must be at least day")

    def decide(day):
        if state.deployment_of(caller, dep_id) is None:      # a body id: decided here (J1)
            raise not_found(f"no deployment {dep_id!r}")
        if adv_id not in state.exposures.get(dep_id, {}):
            raise ApiError(409, "not_exposed", f"{dep_id} has no open exposure to {adv_id}")
        state.accept(dep_id, adv_id, day, until)
        return CREATED, {"acceptance": {"deployment_id": dep_id, "advisory_id": adv_id,
                                        "from": day, "until": until}}
    return body, decide


def post_scan(state, caller, segs, read_body, plan_source):
    dep = path_deployment(state, caller, segs[1])
    body = v.obj(read_body(), ("day", "packages"))
    v.day(body["day"])
    listed = body["packages"]
    if not isinstance(listed, list):
        raise invalid("packages must be a list")
    packages = {}
    keys = {}
    for item in listed:
        v.obj(item, ("package", "version"), ("ecosystem",), where="package entry")
        ecosystem = ecosystem_of(item)
        name = v.package(item["package"])
        key = version_in(ecosystem, item["version"])
        if (ecosystem, name) in packages:
            raise invalid(f"package {_named(ecosystem, name)} is listed twice")
        packages[(ecosystem, name)] = item["version"]
        keys[(ecosystem, name)] = key

    def decide(day):
        for package, text in packages.items():
            if state.released(package, keys[package]) is None:
                raise ApiError(409, "unknown_release",
                               f"{_named(*package)} {text} is not released")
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
        with state.hiding_accepted(day):        # stage 4: rule 4 skips accepted exposures
            upgrades = plan_source(state, day, slots)
        state.add_plan(day)
        return CREATED, {"plan": {"day": day, "slots": slots, "upgrades": upgrades}}
    return body, decide


def post_yank(state, caller, segs, read_body, plan_source):
    body = v.obj(read_body(), ("package", "version", "day"), ("ecosystem",))
    ecosystem = ecosystem_of(body)
    name = v.package(body["package"])
    key = version_in(ecosystem, body["version"])
    text = body["version"]
    v.day(body["day"])
    package = (ecosystem, name)

    def decide(day):
        release = state.released(package, key)
        if release is None:
            raise ApiError(409, "unknown_release", f"{_named(ecosystem, name)} {text} is not released")
        if (package, key) in state.yanked:
            raise ApiError(409, "already_yanked",
                           f"{_named(ecosystem, name)} {release[1]} is already yanked")
        state.yank(package, key, day)
        return OK, {"yank": {"ecosystem": ecosystem, "package": name, "version": release[1],
                             "day": day}}
    return body, decide


def post_freeze(state, caller, segs, read_body, plan_source):
    body = v.obj(read_body(), ("deployment_id", "from", "until", "day"))
    dep_id = v.ident(body["deployment_id"], "deployment_id")
    day = v.day(body["day"])
    start = v.day(body["from"], "from")
    until = v.day(body["until"], "until")
    if start < day:
        raise invalid("from must be at least day")
    if until < start:
        raise invalid("until must be at least from")

    def decide(day):
        if state.deployment_of(caller, dep_id) is None:      # a body id: decided here (J1)
            raise not_found(f"no deployment {dep_id!r}")
        state.freeze(dep_id, start, until, day)
        return CREATED, {"freeze": {"deployment_id": dep_id, "from": start, "until": until,
                                    "day": day}}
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
    if n == 3 and segs[0] == "advisories" and segs[2] == "amendments":
        return post_amendment, {"feed"}
    if n == 3 and segs[0] == "advisories" and segs[2] == "withdrawal":
        return post_withdrawal, {"feed"}
    if segs == ["acceptances"]:
        return post_acceptance, {"team", "ops"}
    if n == 3 and segs[0] == "deployments" and segs[2] == "scans":
        return post_scan, {"scanner"}
    if n == 3 and segs[0] == "deployments" and segs[2] == "changes":
        return post_change, {"ops"}
    if segs == ["tokens"]:
        return post_token, {"ops"}
    if segs == ["plans"]:
        return post_plan, {"ops"}
    if segs == ["yanks"]:
        return post_yank, {"feed"}
    if segs == ["freezes"]:
        return post_freeze, {"team", "ops"}
    return None


# ---------- the steps after the body ----------

def _plan_rows(upgrades):
    """Upgrade fields are validated ASCII identifiers, names, ecosystems and versions."""
    rows = ",".join('{"deployment_id":"%s","ecosystem":"%s","package":"%s","version":"%s"}'
                    % (u["deployment_id"], u["ecosystem"], u["package"], u["version"])
                    for u in upgrades)
    return rows.encode("ascii")


def _plan_answer(state, plan, compacted):
    """Reuse only the immutable upgrade list, never a request's day, slots or hash.
    Recorded plans supply their own compact form and bypass the live cache.
    """
    upgrades = plan["upgrades"]
    previous = state.plan_work.get("output")
    if compacted is not None:
        rows = _plan_rows(upgrades)
    elif previous is not None and previous[0] is upgrades:
        _, rows, compacted = previous
    else:
        rows = _plan_rows(upgrades)
        compacted = planner.compact(upgrades)
        state.plan_work["output"] = (upgrades, rows, compacted)
    data = b'{"plan":{"day":%d,"slots":%d,"upgrades":[%s]}}' % (plan["day"], plan["slots"], rows)
    return data, compacted


def execute(state: State, caller: str, key: str, path: str, body: dict, decide, encode,  # pylint: disable=too-many-arguments
            era=4, kept=None, text=None, compacted=None, known_plan=None):
    """Repeated key, stale_time, then `decide`. Returns (status, answer bytes, recorded). A
    response from this step on is remembered and appended to the log. For an era-1 row
    (replayed from a stage-1 export) `kept` is stage 1's answer: it is what is remembered and
    repeated, while the returned bytes are this service's own answer, for comparison."""
    digest = v.digest_of(body)
    held = state.remembered.get((caller, key))
    if held is not None:
        if held[0] == path and held[1] == digest:
            return held[2], held[3], False
        raise ApiError(409, "idempotency_key_reuse",
                       "this key was used with another body or path")
    day = body["day"]
    try:
        lowest = state.highest_day
        if state.rules >= 4 and path.startswith("/deployments/") and path.endswith("/scans") \
                and path.count("/") == 3:
            # Stage-4 "Late scans": up to 14 days back, never before an imported stage-3 day.
            lowest = max(state.highest_day - 14, state.scan_floor)
        if day < lowest:
            raise ApiError(409, "stale_time", "day is before the highest accepted day")
        status, answer = decide(day)
        if day > state.highest_day:
            state.raise_days.append(day)
            state.raise_seqs.append(len(state.log))
            state.highest_day = day
    except ApiError as err:          # refusals decide before they change anything
        status, answer = err.status, err.body()
    plan_made = path == "/plans" and status == CREATED
    if plan_made and known_plan is not None:
        data, answer_hash = known_plan
        state.record(caller, key, path, body, digest, status, data, era, [answer_hash], text)
        return status, data, True
    if plan_made and era >= 2:
        data, compacted = _plan_answer(state, answer["plan"], compacted)
    else:
        data = encode(answer)
    if era == 1:
        state.record(caller, key, path, body, digest, status, kept, 1, kept.decode("utf-8"),
                     text)
    else:
        # An era-2 row keeps the SHA-256 of its answer (replay must give the same answer), and
        # a plan's upgrades, which replay cannot recompute.
        payload = [hashlib.sha256(data).hexdigest()]
        if plan_made:
            payload.append(compacted)
        state.record(caller, key, path, body, digest, status, data, era, payload, text)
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
