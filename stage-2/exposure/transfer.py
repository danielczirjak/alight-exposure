"""State transfer (stage-1 §13; stage-2 "Upgrades") and the replay that rebuilds state from
the log.

The export document is {"format", "version": 3, "digest", "state"}, and `state` holds:

- `_reset`: the accepted reset body;
- `_log`: every request that reached the repeated-key step, in order, as
  [caller, key, path, body, status, era, payload]. Era 2 rows are this service's: replay
  recomputes their answers; payload is [SHA-256 of the answer] and, for a plan, its upgrades
  in compact form ([ecosystem, package, version, [deployment ids]] rows). Era 1 rows
  came from a stage-1 export: payload is stage 1's answer, kept and repeated as it was;
- the snapshot sections, the state that history leads to: `advisories`, `callers`, `changes`,
  `deployments`, `exposures`, `freezes`, `highest_day`, `plans` (day and the SHA-256 of each
  plan), `releases`, `remembered` (keys, paths, body digests and statuses), `teams`,
  `token_history` and `yanks`.

`digest` is the SHA-256 of the canonical JSON of `state`. Import checks it and then, on its
own, replays the log through the same operations as live requests: every row must pass its
checks again and give its recorded status (era 1: stage 1's exact answer, ecosystems aside),
every plan must keep rules 3 and 4 in the state of its day, and the replayed state must equal
the snapshot sections, so editing any one field breaks one of these checks.

Import also takes a stage-1 export (version 2, stage-1/ at 46d5a61): its rows replay as era 1,
every package in plain, and the stage-1 snapshot sections are checked in stage 1's layout. An
era-1 row must be a request stage 1 accepts: one of its seven POSTs, with no "ecosystem"
field anywhere, so its versions are plain versions.
"""
import hashlib
import json

from . import ops, planner, validate as v
from .errors import ApiError, invalid
from .model import State, team_caller
from .versions import ECOSYSTEMS, order_key

FORMAT = "exposure-state"
VERSION = 3
STAGE1_VERSION = 2
SECTIONS = ("advisories", "callers", "changes", "deployments", "exposures", "freezes",
            "highest_day", "plans", "releases", "remembered", "teams", "token_history", "yanks")
STAGE1_SECTIONS = ("highest_day", "teams", "callers", "token_history", "deployments", "changes",
                   "releases", "advisories", "exposures", "plans", "remembered")


def encode(body) -> bytes:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def without_ecosystem(value):
    """A stage-2 answer in stage-1 shape: every "ecosystem" field dropped."""
    if isinstance(value, dict):
        return {k: without_ecosystem(x) for k, x in value.items() if k != "ecosystem"}
    if isinstance(value, list):
        return [without_ecosystem(x) for x in value]
    return value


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
    never changed once made, and per-deployment, per-advisory and per-package fragments rebuilt
    only when their counter moved."""
    canonical = v.canonical
    deployments, exposures = [], []
    for dep_id in state.deployment_order:
        dep = state.deployments[dep_id]
        version = state.dep_version.get(dep_id, 0)
        deployments.append(_fragment(state, "dep", dep_id, version, lambda: canonical(
            [dep.deployment_id, dep.team_id, dep.criticality, list(dep.windows),
             [[key[0], key[1], dep.packages[key]] for key in sorted(dep.packages)],
             dep.last_scan_day])))
        held = state.exposures.get(dep_id, {})
        # Ids are ASCII without anything to escape and days are integers, so each row is
        # formatted directly (it equals canonical([...]); 180,000 rows at full volume).
        text = _fragment(state, "exp", dep_id, version, lambda: ",".join(
            '["%s","%s",%d,%d]' % (dep_id, adv_id, held[adv_id].opened_day, held[adv_id].fix_by)
            for adv_id in sorted(held)))
        if text:
            exposures.append(text)
    advisories = [_fragment(state, "adv", adv_id,
                            state.pkg_version.get(state.advisories[adv_id].key, 0),
                            lambda: canonical(state.advisories[adv_id].to_json()))
                  for adv_id in sorted(state.advisories)]
    releases = []
    for package in sorted(state.release_versions):
        releases.append(_fragment(state, "rel", package, state.pkg_version.get(package, 0),
                                  lambda: ",".join(
                                      canonical([package[0], package[1],
                                                 state.release_text[(package, key)],
                                                 state.release_day[(package, key)]])
                                      for key in state.release_versions[package])))
    if state.reset_text is None:
        state.reset_text = canonical(state.reset_body)
    return (state.log[:], state.reset_text, advisories,
            canonical(sorted([c, t] for c, t in state.token_of.items())),
            state.change_texts[:], deployments, exposures, state.freeze_texts[:],
            state.highest_day, state.plan_texts[:], releases, state.remembered_texts[:],
            canonical(sorted(state.teams)), canonical(sorted(state.token_history)),
            state.yank_texts[:])


def sections_text(parts: tuple) -> str:
    """The snapshot sections of canonical(state), without the surrounding braces."""
    (_log, _reset, advisories, callers, changes, deployments, exposures, freezes, highest,
     plans, releases, remembered, teams, history, yanks) = parts
    return "".join(('"advisories":[', ",".join(advisories), '],"callers":', callers,
                    ',"changes":[', ",".join(changes), '],"deployments":[',
                    ",".join(deployments), '],"exposures":[', ",".join(exposures),
                    '],"freezes":[', ",".join(freezes), '],"highest_day":', str(highest),
                    ',"plans":[', ",".join(plans), '],"releases":[',
                    ",".join(r for r in releases if r), '],"remembered":[',
                    ",".join(remembered), '],"teams":', teams, ',"token_history":', history,
                    ',"yanks":[', ",".join(yanks), "]"))


def assemble(parts: tuple) -> bytes:
    """The export document from captured parts: canonical(state) and its SHA-256. Runs outside
    the lock."""
    whole = "".join(('{"_log":[', ",".join(parts[0]), '],"_reset":', parts[1], ",",
                     sections_text(parts), "}")).encode("utf-8")
    head = json.dumps({"format": FORMAT, "version": VERSION,
                       "digest": hashlib.sha256(whole).hexdigest()}, separators=(",", ":"))
    return b"".join((head[:-1].encode("utf-8"), b',"state":', whole, b"}"))


# ---------- import ----------

def import_document(raw: bytes) -> State:
    doc = v.parse_json(raw)
    v.obj(doc, ("format", "version", "digest", "state"), where="document")
    if doc["format"] != FORMAT or not v.is_int(doc["version"]) or \
            doc["version"] not in (VERSION, STAGE1_VERSION):
        raise invalid("not an export of this service")
    data = doc["state"]
    if not isinstance(data, dict):
        raise invalid("document: state must be an object")
    stage1 = doc["version"] == STAGE1_VERSION
    v.obj(data, ("_log", "_reset") + (STAGE1_SECTIONS if stage1 else SECTIONS), where="state")
    if not isinstance(data["_log"], list):
        raise invalid("document: _log must be a list")
    sections = {k: val for k, val in data.items() if k not in ("_log", "_reset")}
    claimed = v.canonical(sections)
    if stage1:
        texts = None
        log_text = ",".join(v.canonical(entry) for entry in data["_log"])
    else:
        texts = [v.canonical(entry) for entry in data["_log"]]
        log_text = ",".join(texts)
    whole = "".join(('{"_log":[', log_text, '],"_reset":', v.canonical(data["_reset"]), ",",
                     claimed[1:]))
    if not isinstance(doc["digest"], str) or \
            hashlib.sha256(whole.encode("utf-8")).hexdigest() != doc["digest"]:
        raise invalid("document digest does not match its content")
    try:
        if stage1:
            state = replay(data["_reset"], [_stage1_row(entry) for entry in data["_log"]],
                           None, verify=True)
            if v.canonical(stage1_sections(state)) != claimed:
                _fail("the snapshot is not what the log leads to")
        else:
            state = replay(data["_reset"], data["_log"], texts, verify=True)
            if sections_text(capture(state)) != claimed[1:-1]:
                _fail("the snapshot is not what the log leads to")
        return state
    except ApiError as err:
        raise invalid(f"document is not a history this service produced: {err.message}") \
            from None
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise invalid(f"document is not a valid export: {exc}") from None


def _stage1_row(entry):
    """A stage-1 log row [caller, key, path, body, status, answer] as an era-1 row."""
    if not isinstance(entry, list) or len(entry) != 6:
        _fail("a stage-1 log entry is not [caller, key, path, body, status, response]")
    return entry[:5] + [1, entry[5]]


def stage1_sections(state: State) -> dict:
    """The snapshot sections a stage-1 service writes, from the replayed state."""
    plain = lambda key: key[1]   # noqa: E731  (every package of a stage-1 history is plain)
    return {
        "highest_day": state.highest_day,
        "teams": sorted(state.teams),
        "callers": sorted([caller, token] for caller, token in state.token_of.items()),
        "token_history": sorted(state.token_history),
        "deployments": [
            [d.deployment_id, d.team_id, d.criticality, list(d.windows),
             [[plain(key), d.packages[key]] for key in sorted(d.packages)], d.last_scan_day]
            for d in (state.deployments[i] for i in state.deployment_order)],
        "changes": [json.loads(text) for text in state.change_texts],
        "releases": sorted([plain(package), text, state.release_day[(package, key)]]
                           for (package, key), text in state.release_text.items()),
        "advisories": [without_ecosystem(state.advisories[a].to_json())
                       for a in sorted(state.advisories)],
        "exposures": [[dep_id, adv_id, e.opened_day, e.fix_by]
                      for dep_id in state.deployment_order
                      for adv_id, e in sorted(state.exposures.get(dep_id, {}).items())],
        "plans": [json.loads(state.remembered[state.plans[d]][3])["plan"]
                  for d in sorted(state.plans)],
        "remembered": [json.loads(text) for text in state.remembered_texts],
    }


# ---------- replay ----------

def replay(reset, entries, texts=None, verify=True) -> State:
    """Rebuild the state from a reset body and log rows. With `verify`, every row must give
    its recorded status (era 1: stage 1's answer) and every plan must keep rules 3 and 4."""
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
    if not isinstance(entry, list) or len(entry) != 7:
        _fail("a log entry is not [caller, key, path, body, status, era, payload]")
    caller, key, path, body, status, era, payload = entry
    if verify:
        callers = {"feed", "scanner", "ops"} | {team_caller(t) for t in state.teams}
        if caller not in callers:
            _fail(f"unknown caller {caller!r}")
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            _fail("bad idempotency key")
        if not isinstance(path, str) or not path.startswith("/") or not v.is_int(status) \
                or era not in (1, 2) or isinstance(era, bool):
            _fail("bad log entry")
        if era == 1 and not isinstance(payload, str):
            _fail("an era-1 row keeps its answer")
        if (caller, key) in state.remembered:
            _fail("a key is logged twice")
    segs = path[1:].split("/")
    route = ops.find(segs)
    if route is None or ops.role_of(caller) not in route[1]:
        _fail(f"{caller} cannot POST {path}")
    operation, _roles = route
    if era == 1 and (operation not in STAGE1_OPERATIONS or _names_ecosystem(entry[3])):
        _fail(f"{path} with key {key!r} is not a request stage 1 accepts")

    def recorded_plan(plan_state, day, slots):
        if era == 1:
            upgrades = [{"deployment_id": u["deployment_id"], "ecosystem": "plain",
                         "package": u["package"], "version": u["version"]}
                        for u in json.loads(payload)["plan"]["upgrades"]]
            if verify:
                check_plan(plan_state, day, slots, planner.compact(upgrades))
            return upgrades
        if not isinstance(payload, list) or len(payload) != 2 or \
                not isinstance(payload[1], list):
            _fail("a plan row keeps its upgrades")
        if verify:
            check_plan(plan_state, day, slots, payload[1])
        return planner.expand(payload[1])

    body, decide = operation(state, caller, segs, lambda: entry[3], recorded_plan)
    kept = payload.encode("utf-8") if era == 1 else None
    compacted = payload[1] if era == 2 and isinstance(payload, list) and len(payload) == 2 \
        else None
    got_status, data, recorded = ops.execute(state, caller, key, path, body, decide, encode,
                                             era, kept, text, compacted)
    if not verify:
        return
    if not recorded or got_status != status:
        _fail(f"{path} with key {key!r} does not give its recorded status")
    if era == 1:
        if encode(without_ecosystem(json.loads(data))) != kept:
            _fail(f"{path} with key {key!r} does not give its recorded stage-1 answer")
        return
    plan_row = path == "/plans" and status == ops.CREATED
    if not isinstance(payload, list) or len(payload) != (2 if plan_row else 1) \
            or payload[0] != hashlib.sha256(data).hexdigest():
        _fail(f"{path} with key {key!r} does not give its recorded answer")


# What a stage-1 service accepts: its seven POSTs, every package in plain (no "ecosystem"
# anywhere, so versions are read as plain versions), under the same body rules.
STAGE1_OPERATIONS = frozenset((ops.post_release, ops.post_advisory, ops.post_exploited,
                               ops.post_scan, ops.post_change, ops.post_token, ops.post_plan))


def _names_ecosystem(body) -> bool:
    """Whether a body (or a scan's package entries) carries an "ecosystem" field."""
    if not isinstance(body, dict):
        return False
    if "ecosystem" in body:
        return True
    packages = body.get("packages")
    return isinstance(packages, list) and any(
        isinstance(item, dict) and "ecosystem" in item for item in packages)


def check_plan(state: State, day: int, slots: int, rows) -> None:
    """Rules 3 and 4 (stage-2 "Plans") for a recorded plan in compact form, in the state of
    its day. The rows must be this service's own form (sorted, no repeats), each release is
    checked once and each deployment's windows and freezes once."""
    if not isinstance(rows, list):
        _fail("a plan's upgrades are not a list")
    groups, used, previous = set(), 0, None
    eligible = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 4 or not isinstance(row[3], list) \
                or not row[3]:
            _fail("a plan row is not [ecosystem, package, version, [deployment ids]]")
        ecosystem, name, text, deps = row
        if previous is not None and not previous < (ecosystem, name, text):
            _fail("a plan's rows are not in order")
        previous = (ecosystem, name, text)
        if ecosystem not in ECOSYSTEMS or not isinstance(name, str):
            _fail("a plan upgrade names an unknown package")
        package = (ecosystem, name)
        target = order_key(ecosystem, text)
        if target is None or state.release_text.get((package, target)) != text \
                or (package, target) in state.yanked:
            _fail("a plan upgrade is not to a released, not yanked version, named as released")
        if deps != sorted(set(deps)):
            _fail("a plan row's deployments are not in order")
        for dep_id in deps:
            ok = eligible.get(dep_id)
            if ok is None:
                dep = state.deployments.get(dep_id) if isinstance(dep_id, str) else None
                ok = dep is not None and dep.in_window(day) and not state.is_frozen(dep_id, day)
                eligible[dep_id] = ok
            if not ok:
                _fail("a plan upgrades a deployment outside its windows or frozen")
            running = state.deployments[dep_id].parsed.get(package)
            if running is None or not running < target:
                _fail("a plan upgrade is not to a newer version of a running package")
            group = (dep_id, package)
            if group in groups:
                _fail("a plan upgrades one deployment and package twice")
            groups.add(group)
        used += len(deps) if ecosystem == "plain" else 1
    if used > slots:
        _fail("a plan's upgrades take more than its slots")
    if used < slots:
        # Rule 4, from the planner's per-group cache: one lookup per (deployment, package).
        for dep_id, exposures in state.exposures.items():
            dep = state.deployments[dep_id]
            if not exposures or not dep.in_window(day) or state.is_frozen(dep_id, day):
                continue
            _version, members, entries = planner._groups(state, dep_id)  # pylint: disable=protected-access
            for package, ids in members.items():
                if (dep_id, package) not in groups and \
                        planner._group(state, dep, package, ids, entries).closable:  # pylint: disable=protected-access
                    _fail("a plan leaves a slot empty while an upgrade would close an exposure")

