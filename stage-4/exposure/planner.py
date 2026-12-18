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
import heapq
from itertools import accumulate

from . import joint
from .model import State, fix_by_delta
from .versions import order_key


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
                 "closable", "fix_bys", "w_sum", "wf_sum", "deadlines", "targets", "clean")


def _groups(state: State, dep_id: str):
    """{package: [advisory ids]} of the deployment's open exposures, rebuilt on change."""
    cached = state.plan_cache.get(dep_id)
    version = state.dep_version.get(dep_id, 0)
    if cached is None or cached[0] != version:
        members = {}
        advisories = state.advisories
        for adv_id in state.exposures.get(dep_id, ()):
            members.setdefault(advisories[adv_id].key, []).append(adv_id)
        cached = (version, {key: tuple(sorted(ids)) for key, ids in members.items()}, {})
        state.plan_cache[dep_id] = cached
    return cached


def _first_closer(index, members, running, shared):
    """The first newer release that closes anything, or the end of the release list.

    A bit marks a release position. For a fixed set of open advisories, skipping
    releases inside all of them cannot change any advisory's oldest closer.
    """
    key = ("closers", members)
    possible = shared.get(key)
    if possible is None:
        all_positions = (1 << len(index.releases)) - 1
        common = all_positions
        for advisory in members:
            covered = 0
            for start, end in index.spans[advisory]:
                covered |= (1 << end) - (1 << start)
            common &= covered
            if not common:
                break
        possible = shared[key] = all_positions ^ common
    start = bisect.bisect_right(index.releases, running)
    newer = possible >> start
    return start + (newer & -newer).bit_length() - 1 if newer else len(index.releases)


def _group(state: State, dep, package, members: tuple, entries: dict) -> _Group:
    """Share only within the current mutation generation. Unchanged deployments
    can seed the new table from their live entries; rescans drop those entries.
    """
    version = state.pkg_version.get(package, 0)
    shared = state.plan_work.setdefault(package, {})
    cached = entries.get(package)
    if cached is not None and cached[1].pkg_version == version:
        signature, group = cached
        return shared.setdefault(signature, group)
    exposures = state.exposures[dep.deployment_id]
    advisories = state.advisories
    running = dep.parsed[package]
    index = state.package_index(package)
    first = _first_closer(index, members, running, shared)
    deadlines = tuple(exposures[adv_id].fix_by for adv_id in members)
    same_key = ("group", first, members, deadlines)
    group = shared.get(same_key)
    if group is not None:
        entries[package] = (same_key, group)
        return group
    group = _Group()
    group.pkg_version = version
    group.members = members
    group.deadlines = deadlines
    group.clean = index.clean[-1] if index.clean and index.clean[-1] > running else None
    shared_key = ("closing", first, members)
    closing = shared.get(shared_key)
    if closing is None:
        closing = {adv_id: index.closing(adv_id, running) for adv_id in members}
        shared[shared_key] = closing
    rows = sorted(
        (exposures[a].fix_by, (-(advisories[a].severity
                                 * (10 if advisories[a].exploited_day is not None else 1)),
                               a, closing[a]))
        for a in members if closing[a] is not None)
    group.closable = {row[1][1] for row in rows}
    targets = {bisect.bisect_left(index.releases, closing[adv_id]) for adv_id in group.closable}
    if targets:
        targets.add(len(index.releases) - 1)
    group.targets = sorted(targets)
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
    entries[package] = (same_key, group)
    shared[same_key] = group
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
    eligible = tuple(dep_id for dep_id, exposures in state.exposures.items()
                     if exposures and _eligible(state, state.deployments[dep_id], day))
    previous = state.plan_work.get("starting")
    if previous is not None:
        signature, since, until, upgrades = previous
        if signature == (eligible, slots) and since <= day <= until:
            return upgrades
    until = float("inf")
    ranked = []
    for dep_id in eligible:
        dep = state.deployments[dep_id]
        _version, members, entries = _groups(state, dep_id)
        for package, ids in members.items():
            group = _group(state, dep, package, ids, entries)
            best = _best(group, dep.criticality, day)
            if best is not None:
                split = bisect.bisect_left(group.closable_fix_bys, day)
                if split < len(group.closable_fix_bys):
                    until = min(until, group.closable_fix_bys[split])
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
    upgrades = _listed(state, chosen)
    state.plan_work["starting"] = ((eligible, slots), day, until, upgrades)
    return upgrades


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


def _options(state, group, day, days, index):
    """Gains per unit of criticality, indexed by position in the allowed releases."""
    if group.clean is not None:
        position = bisect.bisect_left(index.releases, group.clean)
        return [(position, _group_value(group, 1, day, days))]
    edge = day + days - 1
    lateness = {adv_id: min(days, max(0, edge - deadline))
                for adv_id, deadline in zip(group.members, group.deadlines)}
    return _base_options(state, group, days, index, lateness)


def _base_options(state, group, days, index, lateness):
    """Subtract the exposures remaining at each target from the cost of staying.

    Each merged advisory span contributes its weight once at the start and removes
    it at the end. An existing exposure keeps its deadline; a new one starts today.
    A newest release closing nothing cannot have a positive gain.
    """
    changes = [0] * (len(index.releases) + 1)
    staying = 0
    for adv_id, spans in index.spans.items():
        advisory = state.advisories[adv_id]
        weight = advisory.severity * (10 if advisory.exploited_day is not None else 1)
        if adv_id in lateness:
            cost = weight * (days + 4 * lateness[adv_id])
            staying += cost
        else:
            cost = _held(1, weight, fix_by_delta(advisory.severity), 0, days)
        for start, end in spans:
            changes[start] += cost
            changes[end] -= cost
    remaining = list(accumulate(changes))
    return [(position, staying - remaining[position]) for position in group.targets]


def _cohorts(state, day):
    """Group equal targets, deadlines and lookahead; only criticality scales the gains.

    A package or deployment mutation clears plan_work. Between mutations only the
    eligible deployments and their next allowed days can change this partition.
    """
    eligible = [(dep_id, _next_allowed(state, state.deployments[dep_id], day) + LOOKAHEAD)
                for dep_id, exposures in state.exposures.items()
                if exposures and _eligible(state, state.deployments[dep_id], day)]
    previous = state.plan_work.get("cohorts")
    if previous is not None and previous[0] == eligible:
        return previous[1]
    grouped = {}
    for dep_id, days in eligible:
        dep = state.deployments[dep_id]
        _version, members, entries = _groups(state, dep_id)
        for package, ids in members.items():
            group = _group(state, dep, package, ids, entries)
            if group.closable:
                grouped.setdefault((package, group, days), []).append(dep)
    cohorts = [(package, group, days, deps, sum(dep.criticality for dep in deps))
               for (package, group, days), deps in grouped.items()]
    state.plan_work["cohorts"] = (eligible, cohorts)
    state.plan_work.pop("selection", None)
    return cohorts


def shared_policy(state: State, day: int, slots: int) -> list:
    """Greedy by total positive gain. A shared slot takes whole cohorts, but
    plain slots and the rule-4 fallback still choose individual deployments.
    """
    if not slots:
        return []
    cohorts = _cohorts(state, day)
    shared = {}
    heap = []
    for number, (package, group, days, deps, scale) in enumerate(cohorts):
        index = state.package_index(package)
        options = _options(state, group, day, days, index)
        if package[0] == "plain":
            position, gain = max(options, key=lambda option: (option[1], option[0]))
            if gain > 0:
                heap.extend((-gain * dep.criticality, 1, dep.deployment_id, package, position)
                            for dep in deps)
        else:
            for position, gain in options:
                if gain > 0:
                    shared.setdefault((package, position), []).append((number, gain * scale))

    heap.extend((-sum(gain for _, gain in gains), 0, "", package, position)
                for (package, position), gains in shared.items())
    heapq.heapify(heap)
    selected, plain, used = {}, {}, 0
    while heap and used < slots:
        negative, kind, dep_id, package, position = heapq.heappop(heap)
        if kind == 1:
            plain[(dep_id, package)] = position
        else:
            gains = shared[(package, position)]
            total = sum(gain for number, gain in gains if number not in selected)
            if total != -negative:
                if total > 0:
                    heapq.heappush(heap, (-total, 0, "", package, position))
                continue
            for number, _gain in gains:
                selected.setdefault(number, position)
        used += 1

    complete = used == slots or len(selected) == len(cohorts)
    previous = state.plan_work.get("selection")
    if complete and previous is not None and previous[:2] == (selected, plain):
        return previous[2]
    chosen = {(dep_id, package): state.package_index(package).releases[position]
              for (dep_id, package), position in plain.items()}
    for number, position in selected.items():
        package, _group_entry, _days, deps, _scale = cohorts[number]
        version = state.package_index(package).releases[position]
        for dep in deps:
            chosen[(dep.deployment_id, package)] = version
    if complete:
        upgrades = _listed(state, chosen)
        state.plan_work["selection"] = (selected, plain, upgrades)
        return upgrades

    if used < slots:                                    # rule 4: close what can be closed
        in_plan = {}
        for (d, package), version in chosen.items():
            if package[0] != "plain":
                in_plan.setdefault(package, set()).add(version)
        rest = sorted(((-_best(g, dep.criticality, day)[0], dep.deployment_id, package, dep, g)
                       for package, g, _days, deps, _scale in cohorts for dep in deps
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


# ---------- stage 3: requirements (stage-3 "Plans" and "A starting policy") ----------

class _Plan:
    """A plan being built: its upgrades, each deployment's moves, the shared versions and the
    slots taken."""
    __slots__ = ("chosen", "moves", "in_plan", "used", "dep_rev", "pkg_rev", "shared_rev")

    def __init__(self):
        self.chosen = {}        # (deployment id, package) -> version key
        self.moves = {}         # deployment id -> {package: version key}
        self.in_plan = {}       # non-plain package -> versions some upgrade moves to
        self.used = 0
        # Change counters: a refusal stays a refusal while they stand still (slots only
        # shrink): a deployment's moves, a package's planned versions, any planned version.
        self.dep_rev = {}
        self.pkg_rev = {}
        self.shared_rev = 0

    def cost(self, package, version) -> int:
        return 0 if package[0] != "plain" and version in self.in_plan.get(package, ()) else 1

    def add(self, dep_id, package, version):
        self.used += self.cost(package, version)
        self.chosen[(dep_id, package)] = version
        self.moves.setdefault(dep_id, {})[package] = version
        self.dep_rev[dep_id] = self.dep_rev.get(dep_id, 0) + 1
        if package[0] != "plain":
            planned = self.in_plan.setdefault(package, set())
            if version not in planned:
                planned.add(version)
                self.pkg_rev[package] = self.pkg_rev.get(package, 0) + 1
                self.shared_rev += 1

    def add_set(self, dep_id, found: dict):
        for package in sorted(found):
            self.add(dep_id, package, found[package])


def _ranked(state: State, day: int) -> list:
    """Every open exposure of an eligible deployment that some allowed release closes, as
    ((-weight, deployment id, advisory id), deployment, advisory), in that order (§14)."""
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
    return ranked


def _closing_set(state: State, plan: _Plan, slots: int, dep, adv, fewest=False):
    """A set of upgrades of `dep` that rule 3 lets join `plan` within `slots` and that closes
    `adv`'s exposure (with `fewest`, one with the fewest upgrades), or None."""
    package = adv.key
    targets = list(_closers(state.package_index(package), adv.advisory_id, dep.parsed[package]))
    return joint.joint_set(state, dep, plan.moves.get(dep.deployment_id, {}), package, targets,
                           slots - plan.used, plan.in_plan, fewest)


def starting_policy3(state: State, day: int, slots: int) -> list:
    """The stage-3 starting policy as worded: walk the ranked list adding, for each exposure
    whose (deployment, package) has no upgrade yet, the oldest closing release that fits the
    slots and that rule 3 allows; walk again while a walk adds something. When a walk adds
    nothing, add the smallest rule-3 set that closes the first exposure that one closes, and
    walk again; stop when there is none."""
    ranked = _ranked(state, day)
    plan = _Plan()
    refused = {}        # advisory/deployment -> counters when the walk last found nothing
    unset = {}          # the same for the smallest-set search
    while True:
        added = False
        for _key, dep, adv in ranked:
            dep_id, package = dep.deployment_id, adv.key
            if (dep_id, package) in plan.chosen:
                continue
            mark = (plan.dep_rev.get(dep_id, 0), plan.pkg_rev.get(package, 0))
            if refused.get((dep_id, adv.advisory_id)) == mark:
                continue                        # nothing it depends on has changed
            refused[(dep_id, adv.advisory_id)] = mark
            moved = plan.moves.get(dep_id, {})
            index = state.package_index(package)
            for version in _closers(index, adv.advisory_id, dep.parsed[package]):
                if plan.used + plan.cost(package, version) > slots:
                    continue
                trial = dict(moved)
                trial[package] = version
                if joint.broken(state, dep.parsed, trial) is None:
                    plan.add(dep_id, package, version)
                    added = True
                    break
        if added:
            continue
        for _key, dep, adv in ranked:
            dep_id = dep.deployment_id
            if (dep_id, adv.key) in plan.chosen:
                continue
            mark = (plan.dep_rev.get(dep_id, 0), plan.shared_rev)
            if unset.get((dep_id, adv.advisory_id)) == mark:
                continue
            found = _closing_set(state, plan, slots, dep, adv, fewest=True)
            if found:
                plan.add_set(dep_id, found)
                break
            unset[(dep_id, adv.advisory_id)] = mark
        else:
            break
    return _listed(state, plan.chosen)


def _fill(state: State, day: int, slots: int, plan: _Plan):
    """Rule 4: while slots remain, add the smallest rule-3 set closing the best exposure one
    closes, until no set closes any (each pass in rank order)."""
    ranked = None
    while plan.used < slots:
        if ranked is None:
            ranked = _ranked(state, day)
        progress = False
        for _key, dep, adv in ranked:
            if plan.used >= slots:
                break
            if (dep.deployment_id, adv.key) in plan.chosen:
                continue
            found = _closing_set(state, plan, slots, dep, adv)
            if found:
                plan.add_set(dep.deployment_id, found)
                progress = True
        if not progress:
            break


def shared_policy3(state: State, day: int, slots: int) -> list:
    """The default planner: the stage-2 choice of shared slots by the weight they remove,
    keeping on each deployment only the moves that rule 3 allows together (in package order),
    then rule 4 by the smallest closing sets."""
    plan = _Plan()
    by_dep = {}
    for upgrade in shared_policy(state, day, slots):
        package = (upgrade["ecosystem"], upgrade["package"])
        version = order_key(package[0], upgrade["version"])
        by_dep.setdefault(upgrade["deployment_id"], []).append((package, version))
    for dep_id, moves in by_dep.items():
        dep = state.deployments[dep_id]
        accepted = {}
        for package, version in moves:
            trial = dict(accepted)
            trial[package] = version
            if joint.broken(state, dep.parsed, trial) is None:
                accepted = trial
        for package, version in accepted.items():
            plan.add(dep_id, package, version)
    _fill(state, day, slots, plan)
    return _listed(state, plan.chosen)


POLICIES = {"starting": starting_policy3, "shared": shared_policy3}
REFERENCES = {}
DEFAULT_POLICY = "shared"
