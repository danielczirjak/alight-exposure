"""State transfer (spec §13).

The export document is {"format", "version", "digest", "state"}. `digest` is the SHA-256 of the
canonical JSON of `state` (sorted keys, no spaces), so a document that was parsed and
re-serialised still imports. Import checks the digest and then, independently, every invariant
the service keeps: exact shapes, formats, token rules, exposures equal to what rule 2 gives,
fix_by from opened_day and severity, days not after the highest day, one plan per day.
Anything else is 422 and changes nothing.
"""
import hashlib
import json

from . import validate as v
from .errors import invalid
from .model import Advisory, Deployment, Exposure, State, fix_by_delta, team_caller

FORMAT = "exposure-state"
VERSION = 1
REMEMBERED_STATUSES = {200, 201, 404, 409}


# ---------- export ----------

def snapshot(state: State) -> dict:
    return {
        "highest_day": state.highest_day,
        "teams": sorted(state.teams),
        "callers": sorted([caller, token] for caller, token in state.token_of.items()),
        "token_history": sorted(state.token_history),
        "deployments": [
            [d.deployment_id, d.team_id, d.criticality, list(d.windows),
             [[name, d.packages[name]] for name in sorted(d.packages)], d.last_scan_day]
            for d in (state.deployments[i] for i in state.deployment_order)],
        "releases": sorted([p, ver, day] for (p, ver), day in state.release_day.items()),
        "advisories": [state.advisories[a].to_json() for a in sorted(state.advisories)],
        "exposures": [[dep_id, adv_id, e.opened_day, e.fix_by]
                      for dep_id in state.deployment_order
                      for adv_id, e in sorted(state.exposures.get(dep_id, {}).items())],
        "plans": [state.plans[d] for d in sorted(state.plans)],
        "remembered": sorted([caller, key, path, digest, status, body.decode("utf-8")]
                             for (caller, key), (path, digest, status, body)
                             in state.remembered.items()),
    }


def export_document(state: State) -> bytes:
    text = v.canonical(snapshot(state))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    head = json.dumps({"format": FORMAT, "version": VERSION, "digest": digest},
                      separators=(",", ":"))
    return (head[:-1] + ',"state":' + text + "}").encode("utf-8")


# ---------- import ----------

def import_document(raw: bytes) -> State:
    doc = v.parse_json(raw)
    v.obj(doc, ("format", "version", "digest", "state"), where="document")
    if doc["format"] != FORMAT or doc["version"] != VERSION or not v.is_int(doc["version"]):
        raise invalid("not an export of this service")
    if not isinstance(doc["digest"], str) or v.digest_of(doc["state"]) != doc["digest"]:
        raise invalid("document digest does not match its content")
    try:
        return _build(doc["state"])
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise invalid(f"document is not a valid export: {exc}") from None


def _require(condition, message):
    if not condition:
        raise invalid(f"document: {message}")


def _list(value, name, length=None):
    _require(isinstance(value, list), f"{name} must be a list")
    if length is not None:
        _require(len(value) == length, f"{name} entries must have {length} items")
    return value


def _optional_day(value, name):
    return None if value is None else v.day(value, name)


def _build(data) -> State:
    v.obj(data, ("highest_day", "teams", "callers", "token_history", "deployments",
                 "releases", "advisories", "exposures", "plans", "remembered"), where="state")
    state = State()
    highest = v.day(data["highest_day"], "highest_day")
    state.highest_day = highest

    for team_id in _list(data["teams"], "teams"):
        v.ident(team_id, "team_id")
        _require(team_id not in state.teams, "duplicate team")
        state.teams.add(team_id)

    history = _list(data["token_history"], "token_history")
    for token in history:
        v.nonempty_string(token, "token")
    state.token_history = set(history)
    _require(len(state.token_history) == len(history), "duplicate token in history")
    expected_callers = {"feed", "scanner", "ops"} | {team_caller(t) for t in state.teams}
    for entry in _list(data["callers"], "callers"):
        caller, token = _list(entry, "caller", 2)
        _require(caller in expected_callers, f"unknown caller {caller!r}")
        _require(caller not in state.token_of, "caller listed twice")
        v.nonempty_string(token, "token")
        _require(token not in state.caller_of, "token held by two callers")
        _require(token in state.token_history, "current token missing from history")
        state.token_of[caller] = token
        state.caller_of[token] = caller
    _require(set(state.token_of) == expected_callers, "every caller needs a token")

    for entry in _list(data["releases"], "releases"):
        package, version, day = _list(entry, "release", 3)
        v.package(package)
        v.version(version)
        v.day(day)
        _require(day <= highest, "release after the highest day")
        _require((package, version) not in state.release_day, "duplicate release")
        state.add_release(package, version, day)

    for doc in _list(data["advisories"], "advisories"):
        v.obj(doc, ("advisory_id", "package", "ranges", "severity", "likelihood",
                    "published_day", "exploited_day"), where="advisory")
        v.ident(doc["advisory_id"], "advisory_id")
        _require(doc["advisory_id"] not in state.advisories, "duplicate advisory")
        v.package(doc["package"])
        v.ranges(doc["ranges"])
        v.int_in(doc["severity"], 0, 100, "severity")
        v.int_in(doc["likelihood"], 0, 1000, "likelihood")
        published = v.day(doc["published_day"], "published_day")
        exploited = _optional_day(doc["exploited_day"], "exploited_day")
        _require(published <= highest, "advisory after the highest day")
        _require(exploited is None or published <= exploited <= highest,
                 "exploited_day out of order")
        state.add_advisory_record(Advisory(doc["advisory_id"], doc["package"], doc["ranges"],
                                           doc["severity"], doc["likelihood"], published,
                                           exploited))

    for entry in _list(data["deployments"], "deployments"):
        dep_id, team_id, crit, windows, packages, last_scan = _list(entry, "deployment", 6)
        v.ident(dep_id, "deployment_id")
        _require(dep_id not in state.deployments, "duplicate deployment")
        _require(team_id in state.teams, "deployment of an unknown team")
        v.criticality(crit)
        v.windows(windows)
        last_scan = _optional_day(last_scan, "last_scan_day")
        _require(last_scan is None or last_scan <= highest, "scan after the highest day")
        running = {}
        for item in _list(packages, "packages"):
            name, version = _list(item, "package", 2)
            v.package(name)
            v.version(version)
            _require(name not in running, "package listed twice")
            _require((name, version) in state.release_day, "deployment runs an unreleased version")
            _require(state.release_day[(name, version)] <= last_scan, "runs a later release")
            running[name] = version
        _require(last_scan is not None or not running, "packages without a scan")
        state.add_deployment(Deployment(dep_id, team_id, crit, windows, running, last_scan))

    for entry in _list(data["exposures"], "exposures"):
        dep_id, adv_id, opened, fix_by = _list(entry, "exposure", 4)
        _require(dep_id in state.deployments and adv_id in state.advisories,
                 "exposure of an unknown deployment or advisory")
        _require(adv_id not in state.exposures.get(dep_id, {}), "duplicate exposure")
        v.day(opened, "opened_day")
        adv = state.advisories[adv_id]
        dep = state.deployments[dep_id]
        _require(fix_by == opened + fix_by_delta(adv.severity) and v.is_int(fix_by),
                 "fix_by does not follow opened_day and severity")
        latest_open = max(adv.published_day, dep.last_scan_day or 0)
        _require(adv.published_day <= opened <= latest_open, "opened_day out of range")
        state.exposures.setdefault(dep_id, {})[adv_id] = Exposure(opened, fix_by)

    # Rule 2: the open exposures are exactly the (deployment, advisory) pairs that hold.
    for dep_id, dep in state.deployments.items():
        held = state.exposures.get(dep_id, {})
        should = {adv_id for name, parsed in dep.parsed.items()
                  for adv_id in state.advs_by_package.get(name, ())
                  if state.advisories[adv_id].contains(parsed)}
        _require(set(held) == should, f"exposures of {dep_id} do not follow its scan")

    for plan in _list(data["plans"], "plans"):
        v.obj(plan, ("day", "slots", "upgrades"), where="plan")
        day = v.day(plan["day"])
        _require(day <= highest and day not in state.plans, "plan day invalid or repeated")
        slots = v.int_in(plan["slots"], 0, 1000, "slots")
        upgrades = _list(plan["upgrades"], "upgrades")
        _require(len(upgrades) <= slots, "plan exceeds its slots")
        seen = set()
        for up in upgrades:
            v.obj(up, ("deployment_id", "package", "version"), where="upgrade")
            _require(up["deployment_id"] in state.deployments, "upgrade of unknown deployment")
            v.package(up["package"])
            _require((up["package"], up["version"]) in state.release_day,
                     "upgrade to an unreleased version")
            group = (up["deployment_id"], up["package"])
            _require(group not in seen, "two upgrades for one deployment and package")
            seen.add(group)
        state.plans[day] = plan

    for entry in _list(data["remembered"], "remembered"):
        caller, key, path, digest, status, body = _list(entry, "remembered", 6)
        _require(caller in expected_callers, "remembered for an unknown caller")
        _require(isinstance(key, str) and 1 <= len(key) <= 200, "bad idempotency key")
        _require(isinstance(path, str) and path.startswith("/"), "bad path")
        _require(isinstance(digest, str) and len(digest) == 64
                 and all(c in "0123456789abcdef" for c in digest), "bad body digest")
        _require(v.is_int(status) and status in REMEMBERED_STATUSES, "bad status")
        _require(isinstance(body, str), "bad response")
        answer = v.parse_json(body.encode("utf-8"))
        _require(isinstance(answer, dict), "bad response")
        _require((caller, key) not in state.remembered, "key remembered twice")
        state.remembered[(caller, key)] = (path, digest, status, body.encode("utf-8"))

    state.dirty.clear()
    return state
