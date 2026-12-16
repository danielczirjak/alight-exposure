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
import operator
import heapq

from .model import State, fix_by_delta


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
                 "closable", "fix_bys", "w_sum", "wf_sum")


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
    exposures = state.exposures[dep.deployment_id]
    advisories = state.advisories
    running = dep.parsed[package]
    index = state.package_index(package)
    # Groups of one package with the same running version, open advisories and fix-by days
    # build the same (never modified) entry: share it until the package changes.
    same_key = ("group", running, tuple(members), tuple(exposures[a].fix_by for a in members))
    group = index.planning.get(same_key)
    if group is not None:
        entries[package] = group
        return group
    group = _Group()
    group.pkg_version = version
    group.members = members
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
    every = sorted((exposures[a].fix_by, advisories[a].severity
                    * (10 if advisories[a].exploited_day is not None else 1)) for a in members)
    group.fix_bys = [row[0] for row in every]
    w_sum, wf_sum = [0], [0]
    for fix_by, w in every:
        w_sum.append(w_sum[-1] + w)
        wf_sum.append(wf_sum[-1] + w * fix_by)
    group.w_sum, group.wf_sum = w_sum, wf_sum
    group.closable_fix_bys = [row[0] for row in rows]
    group.low_best = _prefix_min([row[1] for row in rows])
    group.high_best = _prefix_min([row[1] for row in reversed(rows)])[::-1]
    entries[package] = group
    index.planning[same_key] = group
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


# ---------- the default planner: shared slots valued by the weight they remove ----------

LOOKAHEAD = 5        # days a value looks beyond the deployment's next allowed day (stage 1)
_LONGEST_WAIT = 60   # how far ahead the next allowed day is looked for


def _next_allowed(state: State, dep, day: int) -> int:
    """Days from `day` to the deployment's next day in its windows and not frozen."""
    for gap in range(1, _LONGEST_WAIT + 1):
        if dep.in_window(day + gap) and not state.is_frozen(dep.deployment_id, day + gap):
            return gap
    return _LONGEST_WAIT


def _held(crit, w, fix_by, day, days):
    """Weight an exposure of static weight w adds over `days` days from `day` if it stays."""
    late = max(0, days - max(0, fix_by - day + 1))
    return crit * w * ((days - late) + 5 * late)


def _group_value(group, crit, day, days):
    """`_held` summed over the group's open exposures, from its prefix sums."""
    fix_bys, w_sum, wf_sum = group.fix_bys, group.w_sum, group.wf_sum
    edge = day + days - 1
    low = bisect.bisect_left(fix_bys, day)
    high = bisect.bisect_left(fix_bys, edge)
    late = days * w_sum[low] + edge * (w_sum[high] - w_sum[low]) - (wf_sum[high] - wf_sum[low])
    return crit * (days * w_sum[-1] + 4 * late)


def _options(state: State, dep, package, group, day, days, index, shared):
    """[(version key, gain)] for upgrading the group: the newest release outside every
    advisory when one is newer than what runs (it closes everything and opens nothing);
    otherwise each open advisory's closing version and the newest release, each valued by
    what it closes minus what it would open.

    Without a clean release the gains depend on the deployment only through its criticality
    (a factor of every value) and how many of the `days` each open exposure would be overdue,
    so within one plan groups that agree on those share one computation (`shared`)."""
    running = dep.parsed[package]
    crit = dep.criticality
    if index.clean and index.clean[-1] > running:
        return [(index.clean[-1], _group_value(group, crit, day, days))]
    exposures = state.exposures[dep.deployment_id]
    edge = day + days - 1
    lateness = tuple(min(days, max(0, edge - exposures[a].fix_by)) for a in group.members)
    key = (package, running, tuple(group.members), days, lateness)
    base = shared.get(key)
    if base is None:
        base = _base_options(state, group, running, day, days, index, exposures)
        shared[key] = base
    return [(version, crit * gain) for version, gain in base]


class _Candidates:
    """Per (running version, open advisories) of a package, cached in its index until the
    package, one of its releases or one of its advisories changes: what each candidate
    version (each open advisory's closing version and the newest release) closes and opens.

    An exposure of weight w that stays `days` days with `late` of them overdue holds
    w * (days + 4 * late) (`_held`), so a candidate's gain is days * (weight it closes)
    + 4 * (overdue weight it closes) - (what it opens, which depends only on `days`)."""
    __slots__ = ("weights", "versions", "closed", "closed_weight", "opened", "opened_cost")

    def __init__(self, state: State, group, running, index):
        advisories = state.advisories
        members = group.members
        self.weights = [_static_weight(advisories[a]) for a in members]
        versions = {index.closing(a, running) for a in group.closable}
        if index.releases and index.releases[-1] > running:
            versions.add(index.releases[-1])
        versions.discard(None)
        self.versions, self.closed, self.closed_weight, self.opened = [], [], [], []
        for version in sorted(versions):
            inside = index.inside(version)
            closed = [p for p, a in enumerate(members) if a not in inside]
            if not closed:
                continue                                  # closes nothing
            self.versions.append(version)
            self.closed.append(_picker(closed))
            self.closed_weight.append(sum(self.weights[p] for p in closed))
            self.opened.append(tuple((_static_weight(advisories[a]), fix_by_delta(advisories[a].severity))
                                     for a in inside if a not in members))
        self.opened_cost = {}

    def costs(self, days):
        """What each candidate would newly open, held over `days` days from today."""
        found = self.opened_cost.get(days)
        if found is None:
            found = [sum(_held(1, w, delta, 0, days) for w, delta in opened) for opened in self.opened]
            self.opened_cost[days] = found
        return found


def _static_weight(adv):
    return adv.severity * (10 if adv.exploited_day is not None else 1)


def _picker(positions):
    """A function returning the values at `positions` of a list, as a tuple."""
    if len(positions) == 1:
        only = positions[0]
        return lambda values: (values[only],)
    return operator.itemgetter(*positions)


def _base_options(state: State, group, running, day, days, index, exposures):
    """`_options` for criticality 1 (every value is linear in it)."""
    key = ("candidates", running, tuple(group.members))
    found = index.planning.get(key)
    if found is None:
        found = index.planning[key] = _Candidates(state, group, running, index)
    edge = day + days - 1
    overdue = None
    for p, a in enumerate(group.members):
        fix_by = exposures[a].fix_by
        if fix_by < edge:
            if overdue is None:
                overdue = [0] * len(group.members)
            overdue[p] = found.weights[p] * (days if fix_by < day else edge - fix_by)
    costs = found.costs(days)
    if overdue is None:
        return [(version, days * weight - cost)
                for version, weight, cost in zip(found.versions, found.closed_weight, costs)]
    return [(version, days * weight + 4 * sum(pick(overdue)) - cost)
            for version, weight, pick, cost in zip(found.versions, found.closed_weight, found.closed, costs)]


def shared_policy(state: State, day: int, slots: int) -> list:
    """Pick slots by the weight they remove: a non-plain (package, release) slot moves every
    eligible deployment that gains from it; a plain upgrade is a slot of its own. Greedy by
    gain; then, if slots remain, closing upgrades until rule 4 is met."""
    groups = []          # (dep, package, group, days) of every eligible group with a closer
    for dep_id, exposures in state.exposures.items():
        if not exposures:
            continue
        dep = state.deployments[dep_id]
        if not _eligible(state, dep, day):
            continue
        days = _next_allowed(state, dep, day) + LOOKAHEAD
        _version, members, entries = _groups(state, dep_id)
        for package, ids in members.items():
            group = _group(state, dep, package, ids, entries)
            if group.closable:
                groups.append((dep, package, group, days))

    shared = {}          # (package, version) -> {deployment id: gain}
    single = []          # (gain, deployment id, package, version) for plain groups
    computed = {}        # options shared by groups that value them alike (see _options)
    for dep, package, group, days in groups:
        index = state.package_index(package)
        options = _options(state, dep, package, group, day, days, index, computed)
        if package[0] == "plain":
            if options:
                version, gain = max(options, key=lambda o: (o[1], o[0]))
                single.append((gain, dep.deployment_id, package, version))
        else:
            for version, gain in options:
                if gain > 0:
                    shared.setdefault((package, version), {})[dep.deployment_id] = gain

    chosen, used = {}, 0
    heap = [(-gain, 1, dep_id, package, version) for gain, dep_id, package, version in single
            if gain > 0]
    heap += [(-sum(gains.values()), 0, "", package, version)
             for (package, version), gains in shared.items()]
    heapq.heapify(heap)
    while heap and used < slots:
        negative, kind, dep_id, package, version = heapq.heappop(heap)
        if kind == 1:
            if (dep_id, package) not in chosen:
                chosen[(dep_id, package)] = version
                used += 1
            continue
        gains = {d: g for d, g in shared[(package, version)].items()
                 if (d, package) not in chosen}
        total = sum(gains.values())
        if total != -negative:                         # some of its deployments were taken
            if total > 0:
                heapq.heappush(heap, (-total, 0, "", package, version))
            continue
        for d in gains:
            chosen[(d, package)] = version
        used += 1

    if used < slots:                                    # rule 4: close what can be closed
        in_plan = {}
        for (d, package), version in chosen.items():
            if package[0] != "plain":
                in_plan.setdefault(package, set()).add(version)
        rest = sorted(((-_best(g, dep.criticality, day)[0], dep.deployment_id, package, dep, g)
                       for dep, package, g, _days in groups
                       if (dep.deployment_id, package) not in chosen), key=lambda r: r[:3])
        for _w, dep_id, package, dep, group in rest:
            index = state.package_index(package)
            running = dep.parsed[package]
            free = [v for v in sorted(in_plan.get(package, ())) if v > running
                    and any(a not in index.inside(v) for a in group.closable)]
            if free:
                chosen[(dep_id, package)] = free[-1]
                continue
            if used >= slots:
                continue
            target = _best(group, dep.criticality, day)[2]
            chosen[(dep_id, package)] = target
            used += 1
            if package[0] != "plain":
                in_plan.setdefault(package, set()).add(target)
    return _listed(state, chosen)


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


POLICIES = {"starting": starting_policy, "shared": shared_policy}
REFERENCES = {"starting": starting_reference}
DEFAULT_POLICY = "shared"
