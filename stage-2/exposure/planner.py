"""Plan policies (stage-1 §10, §14; stage-2 "Plans" and "A starting policy").

Slots: the upgrades of one wren, heron or crane package to the same version share one slot;
each plain upgrade takes its own. A plan never upgrades a deployment outside its windows or
frozen on the plan's day, and never moves to a yanked release.

`starting_reference` is the stage-2 starting policy as worded: rank every open exposure that
some allowed release would close by (-weight, deployment_id, advisory_id); walk the whole list;
for an exposure whose (deployment, package) has no upgrade yet, move it to the oldest release
that closes it and keeps the plan within `slots` slots, or pass over it.

`starting_policy` gives the same plans from per-group caches. While slots remain, every group
is decided at its best closable exposure (the oldest closing release always fits), so groups
are taken in order of that exposure's key. Once the slots are full, only upgrades to a version
already in the plan fit (they cost nothing), and the plan's versions no longer change, so each
remaining non-plain group takes its best exposure that one of those versions closes.

Upgrades are listed by (deployment_id, ecosystem, package); the spec sets no order, and a
fixed one lets a plan be stored compactly (`compact`/`expand`).
"""
import bisect

from .model import State


def _weight(crit, adv, fix_by, day):
    value = crit * adv.severity
    if adv.exploited_day is not None and adv.exploited_day <= day:
        value *= 10
    if day > fix_by:
        value *= 5
    return value


def _closers(index, adv_id, running):
    """The allowed releases newer than `running` outside the advisory, oldest first."""
    for position in range(bisect.bisect_right(index.releases, running), len(index.releases)):
        if not index.holds(adv_id, position):
            yield index.releases[position]


def _listed(state: State, chosen: dict) -> list:
    """{(deployment_id, package): version key} -> upgrades in the fixed order."""
    return [{"deployment_id": dep_id, "ecosystem": package[0], "package": package[1],
             "version": state.release_text[(package, version)]}
            for (dep_id, package), version in sorted(chosen.items())]


def _eligible(state: State, dep, day: int) -> bool:
    return dep.in_window(day) and not state.is_frozen(dep.deployment_id, day)


def starting_reference(state: State, day: int, slots: int) -> list:
    advisories = state.advisories
    ranked = []
    for dep_id, exposures in state.exposures.items():
        dep = state.deployments[dep_id]
        if not exposures or not _eligible(state, dep, day):
            continue
        for adv_id, exposure in exposures.items():
            adv = advisories[adv_id]
            if state.closing_version(adv, dep.parsed[adv.key]) is None:
                continue
            weight = _weight(dep.criticality, adv, exposure.fix_by, day)
            ranked.append(((-weight, dep_id, adv_id), dep, adv))
    ranked.sort(key=lambda item: item[0])
    chosen, used, in_plan = {}, 0, {}
    for _key, dep, adv in ranked:
        group = (dep.deployment_id, adv.key)
        if group in chosen:
            continue
        index = state.package_index(adv.key)
        shared = in_plan.setdefault(adv.key, set())
        for version in _closers(index, adv.advisory_id, dep.parsed[adv.key]):
            cost = 0 if adv.ecosystem != "plain" and version in shared else 1
            if used + cost <= slots:
                chosen[group] = version
                used += cost
                if adv.ecosystem != "plain":
                    shared.add(version)
                break
    return _listed(state, chosen)


# ---------- the per-group cache ----------

class _Group:
    """A (deployment, package) group's open exposures, for any plan day: the closable ones
    (some allowed release closes them) sorted by fix-by day, with the best (-w, advisory id,
    closing version) before and from each position, w = severity x (10 if exploited)."""
    __slots__ = ("pkg_version", "members", "closable_fix_bys", "low_best", "high_best",
                 "closable")


def _groups(state: State, dep_id: str):
    """{package: [advisory ids]} of the deployment's open exposures, rebuilt on change."""
    cached = state.plan_cache.get(dep_id)
    version = state.dep_version.get(dep_id, 0)
    if cached is None or cached[0] != version:
        members = {}
        advisories = state.advisories
        for adv_id in state.exposures.get(dep_id, ()):
            members.setdefault(advisories[adv_id].key, []).append(adv_id)
        cached = (version, members, {})
        state.plan_cache[dep_id] = cached
    return cached


def _group(state: State, dep, package, members: list, entries: dict) -> _Group:
    version = state.pkg_version.get(package, 0)
    group = entries.get(package)
    if group is not None and group.pkg_version == version:
        return group
    group = _Group()
    group.pkg_version = version
    group.members = members
    exposures = state.exposures[dep.deployment_id]
    advisories = state.advisories
    running = dep.parsed[package]
    index = state.package_index(package)
    shared_key = (running, frozenset(members))
    closing = index.planning.get(shared_key)
    if closing is None:
        closing = {adv_id: index.closing(adv_id, running) for adv_id in members}
        index.planning[shared_key] = closing
    rows = sorted(
        (exposures[a].fix_by, (-(advisories[a].severity
                                 * (10 if advisories[a].exploited_day is not None else 1)),
                               a, closing[a]))
        for a in members if closing[a] is not None)
    group.closable = {row[1][1] for row in rows}
    group.closable_fix_bys = [row[0] for row in rows]
    group.low_best = _prefix_min([row[1] for row in rows])
    group.high_best = _prefix_min([row[1] for row in reversed(rows)])[::-1]
    entries[package] = group
    return group


def _prefix_min(items):
    out, best = [None], None
    for item in items:
        best = item if best is None or item < best else best
        out.append(best)
    return out


def _best(group, crit, day):
    """The group's best closable exposure on `day`: (rank weight, advisory id, closing)."""
    split = bisect.bisect_left(group.closable_fix_bys, day)     # before it: overdue
    best = None
    late = group.low_best[split]
    if late is not None:
        best = (late[0] * 5 * crit, late[1], late[2])
    on_time = group.high_best[split]
    if on_time is not None:
        key = (on_time[0] * crit, on_time[1], on_time[2])
        if best is None or key < best:
            best = key
    return best


def starting_policy(state: State, day: int, slots: int) -> list:
    """The stage-2 starting policy from the per-group caches (same plans as the reference)."""
    advisories = state.advisories
    ranked = []
    for dep_id, exposures in state.exposures.items():
        if not exposures:
            continue
        dep = state.deployments[dep_id]
        if not _eligible(state, dep, day):
            continue
        _version, members, entries = _groups(state, dep_id)
        for package, ids in members.items():
            group = _group(state, dep, package, ids, entries)
            best = _best(group, dep.criticality, day)
            if best is not None:
                ranked.append(((best[0], dep_id, best[1]), dep, package, group, best[2]))
    ranked.sort(key=lambda item: item[0])
    chosen, used, in_plan = {}, 0, {}
    position = 0
    while position < len(ranked) and used < slots:         # phase 1: slots remain
        _key, dep, package, _group_, target = ranked[position]
        position += 1
        shared = in_plan.setdefault(package, set())
        cost = 0 if package[0] != "plain" and target in shared else 1
        chosen[(dep.deployment_id, package)] = target
        used += cost
        if package[0] != "plain":
            shared.add(target)
    for _key, dep, package, group, _target in ranked[position:]:   # phase 2: slots are full
        if package[0] == "plain":
            continue
        planned = sorted(in_plan.get(package, ()))
        running = dep.parsed[package]
        newer = planned[bisect.bisect_right(planned, running):]
        if not newer:
            continue
        index = state.package_index(package)
        common = frozenset.intersection(*(index.inside(v) for v in newer))
        if common & group.closable:
            pick = _best_outside(state, dep, group, common, day)
        else:
            pick = _best(group, dep.criticality, day)[1]
        if pick is None:
            continue
        for version in newer:                                # the oldest that closes it
            if pick not in index.inside(version):
                chosen[(dep.deployment_id, package)] = version
                break
    return _listed(state, chosen)


def _best_outside(state, dep, group, excluded, day):
    """The best closable exposure of the group that is not in `excluded`, or None."""
    best = None
    exposures = state.exposures[dep.deployment_id]
    for adv_id in group.closable:
        if adv_id in excluded:
            continue
        adv = state.advisories[adv_id]
        key = (-_weight(dep.criticality, adv, exposures[adv_id].fix_by, day), adv_id)
        if best is None or key < best:
            best = key
    return None if best is None else best[1]


# ---------- compact form of a plan's upgrades ----------

def compact(upgrades: list) -> list:
    """[[ecosystem, package, version, [deployment ids]], ...], sorted, whatever the upgrades'
    order (a stage-1 plan lists them by gain)."""
    groups = {}
    for up in upgrades:
        groups.setdefault((up["ecosystem"], up["package"], up["version"]), []).append(
            up["deployment_id"])
    return [[eco, name, text, sorted(deps)] for (eco, name, text), deps in sorted(groups.items())]


def expand(rows: list) -> list:
    """The upgrades of a compact plan, in the fixed order."""
    upgrades = [{"deployment_id": dep_id, "ecosystem": eco, "package": name, "version": text}
                for eco, name, text, deps in rows for dep_id in deps]
    upgrades.sort(key=lambda u: (u["deployment_id"], u["ecosystem"], u["package"]))
    return upgrades


POLICIES = {"starting": starting_policy}
REFERENCES = {"starting": starting_reference}
DEFAULT_POLICY = "starting"   # WI-5 brings a better default
