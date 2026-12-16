"""State transfer (spec §13) and the replay that rebuilds state from the log.

The export document is {"format", "version", "digest", "state"}, and `state` holds:

- `_reset`: the accepted reset body (teams, deployments and tokens of the reset);
- `_log`: every request that reached the repeated-key step, in order, as
  [caller, key, path, body, status, response text]: every release, advisory, flag, scan,
  change, new token and plan, refusals included, with the completed responses of §12;
- the snapshot sections: the state that history leads to: `highest_day`, `teams`, `callers`
  (current tokens), `token_history`, `deployments`, `changes`, `releases`, `advisories`,
  `exposures` (open), `plans` and `remembered` (keys, paths, body digests and statuses).

`digest` is the SHA-256 of the canonical JSON of `state`, so a document that was parsed and
re-serialised still imports. Import checks the digest and then, on its own, replays the log
from the reset through the same operations as live requests: every entry must pass its checks
again and give exactly its recorded status and response, a recorded plan must keep rules 3 and
4 in the state of its day (plans are checked, not recomputed, so the planner in use does not
matter), and the replayed state must equal the snapshot sections. The log and the snapshot each repeat
what the other holds, so editing any one field breaks one of these checks. Any difference is
422 and nothing changes.
"""
import hashlib
import json

from . import ops, planner, validate as v
from .errors import ApiError, invalid
from .model import State, team_caller, version_text

FORMAT = "exposure-state"
VERSION = 2
SECTIONS = ("highest_day", "teams", "callers", "token_history", "deployments", "changes",
            "releases", "advisories", "exposures", "plans", "remembered")


def encode(body) -> bytes:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# ---------- export ----------

def _fragment(state: State, kind: str, key, version, build) -> str:
    """A canonical text cached until `version` (a change counter) moves."""
    held = state.fragments.get((kind, key))
    if held is None or held[0] != version:
        held = (version, build())
        state.fragments[(kind, key)] = held
    return held[1]


def capture(state: State) -> tuple:
    """Everything the export needs, taken quickly under the lock: references to texts that are
    never changed once made (log rows, plans, changes, remembered rows) and per-deployment,
    per-advisory and per-package fragments rebuilt only when their counter moved."""
    canonical = v.canonical
    deployments, exposures = [], []
    for dep_id in state.deployment_order:
        dep = state.deployments[dep_id]
        version = state.dep_version.get(dep_id, 0)
        deployments.append(_fragment(state, "dep", dep_id, version, lambda: canonical(
            [dep.deployment_id, dep.team_id, dep.criticality, list(dep.windows),
             [[name, dep.packages[name]] for name in sorted(dep.packages)],
             dep.last_scan_day])))
        held = state.exposures.get(dep_id, {})
        text = _fragment(state, "exp", dep_id, version, lambda: ",".join(
            canonical([dep_id, adv_id, held[adv_id].opened_day, held[adv_id].fix_by])
            for adv_id in sorted(held)))
        if text:
            exposures.append(text)
    advisories = [_fragment(state, "adv", adv_id,
                            state.pkg_version.get(state.advisories[adv_id].package, 0),
                            lambda: canonical(state.advisories[adv_id].to_json()))
                  for adv_id in sorted(state.advisories)]
    releases = []
    for package in sorted(state.release_versions):
        releases.append(_fragment(state, "rel", package, state.pkg_version.get(package, 0),
                                  lambda: ",".join(
                                      canonical([package, text, state.release_day[(package, text)]])
                                      for text in sorted(version_text(r) for r in
                                                         state.release_versions[package]))))
    if state.reset_text is None:
        state.reset_text = canonical(state.reset_body)
    return (state.log[:], state.reset_text, advisories,
            canonical(sorted([c, t] for c, t in state.token_of.items())),
            state.change_texts[:], deployments, exposures, state.highest_day,
            state.plan_texts[:], releases, state.remembered_texts[:],
            canonical(sorted(state.teams)), canonical(sorted(state.token_history)))


def sections_text(parts: tuple) -> str:
    """The snapshot sections of canonical(state), without the surrounding braces."""
    (_log, _reset, advisories, callers, changes, deployments, exposures, highest, plans,
     releases, remembered, teams, history) = parts
    return "".join(('"advisories":[', ",".join(advisories), '],"callers":', callers,
                    ',"changes":[', ",".join(changes), '],"deployments":[',
                    ",".join(deployments), '],"exposures":[', ",".join(exposures),
                    '],"highest_day":', str(highest), ',"plans":[', ",".join(plans),
                    '],"releases":[', ",".join(r for r in releases if r),
                    '],"remembered":[', ",".join(remembered), '],"teams":', teams,
                    ',"token_history":', history))


def assemble(parts: tuple) -> bytes:
    """The export document from captured parts: canonical(state) and its SHA-256. Runs outside
    the lock."""
    whole = "".join(('{"_log":[', ",".join(parts[0]), '],"_reset":', parts[1], ",",
                     sections_text(parts), "}")).encode("utf-8")
    head = json.dumps({"format": FORMAT, "version": VERSION,
                       "digest": hashlib.sha256(whole).hexdigest()}, separators=(",", ":"))
    return b"".join((head[:-1].encode("utf-8"), b',"state":', whole, b"}"))


def export_document(state: State) -> bytes:
    return assemble(capture(state))


# ---------- import ----------

def import_document(raw: bytes) -> State:
    doc = v.parse_json(raw)
    v.obj(doc, ("format", "version", "digest", "state"), where="document")
    if doc["format"] != FORMAT or not v.is_int(doc["version"]) or doc["version"] != VERSION:
        raise invalid("not an export of this service")
    data = doc["state"]
    if not isinstance(data, dict):
        raise invalid("document: state must be an object")
    sections = {k: val for k, val in data.items() if k not in ("_log", "_reset")}
    v.obj(data, ("_log", "_reset") + SECTIONS, where="state")
    if not isinstance(data["_log"], list):
        raise invalid("document: _log must be a list")
    texts = [v.canonical(entry) for entry in data["_log"]]
    claimed = v.canonical(sections)
    whole = "".join(('{"_log":[', ",".join(texts), '],"_reset":', v.canonical(data["_reset"]),
                     ",", claimed[1:]))
    if not isinstance(doc["digest"], str) or \
            hashlib.sha256(whole.encode("utf-8")).hexdigest() != doc["digest"]:
        raise invalid("document digest does not match its content")
    try:
        state = replay(data["_reset"], data["_log"], texts, verify=True)
        if sections_text(capture(state)) != claimed[1:-1]:
            _fail("the snapshot is not what the log leads to")
        return state
    except ApiError as err:
        raise invalid(f"document is not a history this service produced: {err.message}") \
            from None
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise invalid(f"document is not a valid export: {exc}") from None


# ---------- replay ----------

def replay(reset, entries, texts=None, verify=True) -> State:
    """Rebuild the state from a reset body and log entries. With `verify`, every entry must
    reproduce its recorded response and every plan must keep rules 3 and 4."""
    if reset is None:
        if entries:
            raise invalid("document: a log without a reset")
        return State()
    ops.validate_reset(reset)
    state = State.from_reset(reset)
    for index, entry in enumerate(entries):
        _replay_one(state, entry, None if texts is None else texts[index], verify)
    return state


def _fail(message):
    raise invalid(f"document: {message}")


def _replay_one(state: State, entry, text, verify: bool):
    if not isinstance(entry, list) or len(entry) != 6:
        _fail("a log entry is not [caller, key, path, body, status, response]")
    caller, key, path, body, status, response = entry
    if verify:
        callers = {"feed", "scanner", "ops"} | {team_caller(t) for t in state.teams}
        if caller not in callers:
            _fail(f"unknown caller {caller!r}")
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            _fail("bad idempotency key")
        if not isinstance(path, str) or not path.startswith("/") or \
                not isinstance(status, int) or not isinstance(response, str):
            _fail("bad log entry")
        if (caller, key) in state.remembered:
            _fail("a key is logged twice")
    segs = path[1:].split("/")
    route = ops.find(segs)
    if route is None or ops.role_of(caller) not in route[1]:
        _fail(f"{caller} cannot POST {path}")
    operation, _roles = route

    def recorded_plan(plan_state, day, slots):
        upgrades = json.loads(response)["plan"]["upgrades"]
        if verify:
            check_plan(plan_state, day, slots, upgrades)
        return [{"deployment_id": u["deployment_id"], "package": u["package"],
                 "version": u["version"]} for u in upgrades]

    body, decide = operation(state, caller, segs, lambda: body_of(entry), recorded_plan)
    got_status, data, recorded = ops.execute(state, caller, key, path, body, decide, encode,
                                             text)
    if verify and (not recorded or got_status != status or data != response.encode("utf-8")):
        _fail(f"{path} with key {key!r} does not give its recorded response")


def body_of(entry):
    return entry[3]


def check_plan(state: State, day: int, slots: int, upgrades) -> None:
    """Rules 3 and 4 of spec §1 for a recorded plan, in the state of its day."""
    if not isinstance(upgrades, list) or len(upgrades) > slots:
        _fail("a plan exceeds its slots")
    groups = set()
    for up in upgrades:
        v.obj(up, ("deployment_id", "package", "version"), where="upgrade")
        dep = state.deployments.get(up["deployment_id"])
        if dep is None or not dep.in_window(day):
            _fail("a plan upgrades a deployment outside its windows")
        running = dep.parsed.get(up["package"])
        target = v.parse_version(up["version"])
        if running is None or target is None or not running < target or \
                not state.is_released(up["package"], up["version"]):
            _fail("a plan upgrade is not to a released newer version of a running package")
        group = (dep.deployment_id, up["package"])
        if group in groups:
            _fail("a plan upgrades one deployment and package twice")
        groups.add(group)
    if len(upgrades) < slots:
        # Rule 4, from the planner's per-group cache: one lookup per (deployment, package)
        # instead of one per open exposure, so short plans stay cheap to check on import.
        for dep_id, exposures in state.exposures.items():
            dep = state.deployments[dep_id]
            if not exposures or not dep.in_window(day):
                continue
            _version, members, entries = planner.cached_groups(state, dep_id)
            for package, ids in members.items():
                if (dep_id, package) not in groups and \
                        planner.cached_group(state, dep, package, ids, entries).closable_fix_bys:
                    _fail("a plan leaves a slot empty while an upgrade would close an exposure")
