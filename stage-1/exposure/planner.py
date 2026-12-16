"""Plan policies (spec §10, §14).

Both policies work per (deployment, package) group. §14 walks the exposures in rank order and
adds an upgrade for a group only at the group's first exposure (every later one finds the
group already planned), so its plan is the groups ranked by their best exposure's key
(-weight, deployment_id, advisory_id), each upgraded to the version that closes that best
exposure, cut at `slots`.

`starting_reference` and `risk_reference` compute that directly from every open exposure.
`starting_policy` and `risk_policy` give the same plans from a per-group cache (`_Group`),
rebuilt only when a scan, release, advisory or exploit flag touches the group's deployment or
package, so a plan costs one lookup per group rather than one per exposure (spec §2: plans
with 1,000 slots, 180,000 open exposures and 50 requests in flight).
`tools/plan_equivalence.py` checks cached against reference plans on sample quarters.
"""
import bisect
from itertools import accumulate

from .model import State, fix_by_delta, version_text


def starting_reference(state: State, day: int, slots: int) -> list:
    if slots == 0:
        return []
    advisories = state.advisories
    best = {}   # (deployment_id, package) -> (rank key, closing version tuple)
    for dep_id, exposures in state.exposures.items():
        if not exposures:
            continue
        dep = state.deployments[dep_id]
        if not dep.in_window(day):
            continue
        crit = dep.criticality
        for adv_id, exposure in exposures.items():
            adv = advisories[adv_id]
            closing = state.closing_version(adv, dep.parsed[adv.package])
            if closing is None:
                continue
            weight = crit * adv.severity
            if adv.exploited_day is not None and adv.exploited_day <= day:
                weight *= 10
            if day > exposure.fix_by:
                weight *= 5
            key = (-weight, dep_id, adv_id)
            group = (dep_id, adv.package)
            held = best.get(group)
            if held is None or key < held[0]:
                best[group] = (key, closing)
    ranked = sorted(best.items(), key=lambda item: item[1][0])[:slots]
    return [{"deployment_id": dep_id, "package": package, "version": version_text(closing)}
            for (dep_id, package), (_key, closing) in ranked]


# Days a group's value looks ahead beyond its next window. Tuned on world_1 sample quarters
# (seeds 1-10): +0 scored 46.0, +3 53.4, +5 53.8, +7 53.7, +14 53.0, +30 51.5 against §14.
LOOKAHEAD = 5


def window_gap(windows, day: int) -> int:
    """Days from `day` to the deployment's next window day after it (1 to 7)."""
    for gap in range(1, 8):
        if (day + gap) % 7 in windows:
            return gap
    return 7


def held_value(crit: int, adv, fix_by: int, day: int, days: int) -> int:
    """Weight an exposure adds over `days` days from `day` if it stays open (spec §11)."""
    base = crit * adv.severity
    if adv.exploited_day is not None and adv.exploited_day <= day:
        base *= 10
    late = max(0, days - max(0, fix_by - day + 1))   # days among them past fix_by
    return base * ((days - late) + 5 * late)


def risk_reference(state: State, day: int, slots: int) -> list:
    """Upgrade the (deployment, package) groups whose upgrade removes the most weight.

    Each group moves to the newest released version that leaves the least weight on that
    package (a version outside every known advisory's ranges when one exists), so one slot
    closes every advisory it can. A group's value is the weight it would keep until the
    deployment's next window plus LOOKAHEAD days if skipped today, so fix-by days close
    ahead count at five times the weight. Every group that some upgrade would close is a
    candidate, ranked last when its value is not positive, so the plan only runs short of
    `slots` when no closing upgrade is left (rule 4).
    """
    if slots == 0:
        return []
    advisories = state.advisories
    ranked = []
    for dep_id, exposures in state.exposures.items():
        if not exposures:
            continue
        dep = state.deployments[dep_id]
        if not dep.in_window(day):
            continue
        crit = dep.criticality
        horizon = window_gap(dep.windows, day) + LOOKAHEAD
        by_package = {}
        for adv_id, exposure in exposures.items():
            adv = advisories[adv_id]
            by_package.setdefault(adv.package, []).append(
                (adv_id, held_value(crit, adv, exposure.fix_by, day, horizon)))
        for package, items in by_package.items():
            choice = best_target(state, dep, package, items, day, horizon)
            if choice is None:
                continue
            target, left = choice
            gain = sum(value for _, value in items) - left
            ranked.append(((-gain, dep_id, package), target))
    ranked.sort(key=lambda item: item[0])
    return [{"deployment_id": key[1], "package": key[2], "version": version_text(target)}
            for key, target in ranked[:slots]]


def static_weight(adv) -> int:
    """An advisory's weight per unit of criticality, ignoring overdue (for choosing targets)."""
    return adv.severity * (10 if adv.exploited_day is not None else 1)


def slow_target(state: State, package: str, running, open_ids):
    """The target when no released newer version is outside every advisory: the release newer
    than `running` that leaves the least static weight (advisories holding it, open or newly
    opened), newest on a tie, among those that close at least one of `open_ids`. None when no
    newer release closes any of them."""
    index = state.package_index(package)
    start = bisect.bisect_right(index.releases, running)
    if start >= len(index.releases):
        return None

    def closes(position):
        return any(not index.holds(a, position) for a in open_ids)

    best = index.best_from[start]
    if closes(best):
        return index.releases[best]
    # The cheapest newer release closes nothing: take the cheapest of the open advisories'
    # closing versions (each closes at least its own advisory).
    found = None
    for adv_id in open_ids:
        closing = index.closing(adv_id, running)
        if closing is None:
            continue
        position = bisect.bisect_left(index.releases, closing)
        key = (index.static_left[position], -position)
        if found is None or key < found[0]:
            found = (key, closing)
    return None if found is None else found[1]


def best_target(state: State, dep, package: str, items: list, day: int, horizon: int):
    """(version, value it leaves) for the upgrade of `package` on `dep`, or None when no
    released newer version closes any of `items` (advisory id, value)."""
    running = dep.parsed[package]
    index = state.package_index(package)
    if index.clean and index.clean[-1] > running:
        return index.clean[-1], 0                # outside every advisory: closes them all
    open_value = dict(items)
    target = slow_target(state, package, running, open_value)
    if target is None:
        return None
    return target, left_value(state, dep, package, target, open_value, day, horizon)


def left_value(state: State, dep, package: str, target, open_value: dict, day: int,
               horizon: int) -> int:
    """Value of the advisories that still hold `target`: open ones keep theirs, the others
    would open today."""
    left = 0
    for adv_id in state.package_index(package).inside(target):
        if adv_id in open_value:
            left += open_value[adv_id]
        else:
            adv = state.advisories[adv_id]
            left += held_value(dep.criticality, adv, day + fix_by_delta(adv.severity),
                               day, horizon)
    return left


# ---------- the per-group cache ----------

class _Group:
    """What a (deployment, package) group's plan needs, for any plan day.

    `fix_bys`, `w_sum`, `wf_sum`: the group's open exposures sorted by fix-by day, with prefix
    sums of w = severity x (10 if exploited) and of w x fix_by. `target`: the newest released
    version newer than the running one outside every advisory of the package, or None.
    `closable_fix_bys`, `low_best`, `high_best`: the exposures some newer release would close,
    sorted by fix-by day, with the best (-w, advisory id, closing version) before and from
    each position (§14).
    """
    __slots__ = ("pkg_version", "members", "fix_bys", "w_sum", "wf_sum", "target", "clean",
                 "closable_fix_bys", "low_best", "high_best")


def _groups(state: State, dep_id: str):
    """{package: [advisory ids]} of the deployment's open exposures, rebuilt on change."""
    cached = state.plan_cache.get(dep_id)
    version = state.dep_version.get(dep_id, 0)
    if cached is None or cached[0] != version:
        members = {}
        advisories = state.advisories
        for adv_id in state.exposures.get(dep_id, ()):
            members.setdefault(advisories[adv_id].package, []).append(adv_id)
        cached = (version, members, {})
        state.plan_cache[dep_id] = cached
    return cached


def _group(state: State, dep, package: str, members: list, entries: dict) -> _Group:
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
    # Target and closing versions depend only on what runs and which advisories are open,
    # which many deployments share: computed once per (running version, open set).
    shared_key = (running, frozenset(members))
    shared = index.planning.get(shared_key)
    if shared is None:
        closing = {adv_id: index.closing(adv_id, running) for adv_id in members}
        clean = bool(index.clean) and index.clean[-1] > running
        if clean:
            target = index.clean[-1]
        elif any(c is not None for c in closing.values()):
            target = slow_target(state, package, running, members)
        else:
            target = None                  # no newer release closes any of them
        shared = (clean, target, closing)
        index.planning[shared_key] = shared
    group.clean, group.target, closing_of = shared
    weight_of = index.planning.get("weights")
    if weight_of is None:
        weight_of = {a: static_weight(advisories[a]) for a in state.advs_by_package[package]}
        index.planning["weights"] = weight_of
    rows = sorted([(exposures[a].fix_by, a, weight_of[a]) for a in members],
                  key=lambda r: r[0])
    group.fix_bys = [r[0] for r in rows]
    group.w_sum = list(accumulate((r[2] for r in rows), initial=0))
    group.wf_sum = list(accumulate((r[2] * r[0] for r in rows), initial=0))
    closable = [(fix_by, (-w, a, closing_of[a])) for fix_by, a, w in rows
                if closing_of[a] is not None]
    group.closable_fix_bys = [c[0] for c in closable]
    low = [None]
    for _fix_by, best in closable:
        low.append(best if low[-1] is None or best < low[-1] else low[-1])
    high = [None]
    for _fix_by, best in reversed(closable):
        high.append(best if high[-1] is None or best < high[-1] else high[-1])
    high.reverse()
    group.low_best, group.high_best = low, high
    entries[package] = group
    return group


def starting_policy(state: State, day: int, slots: int) -> list:
    """§14, from the per-group cache (same plans as `starting_reference`)."""
    if slots == 0:
        return []
    ranked = []
    for dep_id, exposures in state.exposures.items():
        if not exposures:
            continue
        dep = state.deployments[dep_id]
        if not dep.in_window(day):
            continue
        crit = dep.criticality
        _version, members, entries = _groups(state, dep_id)
        for package, ids in members.items():
            group = _group(state, dep, package, ids, entries)
            split = bisect.bisect_left(group.closable_fix_bys, day)   # before it: overdue
            best = None
            late = group.low_best[split]
            if late is not None:
                best = (late[0] * 5 * crit, dep_id, late[1], late[2])
            on_time = group.high_best[split]
            if on_time is not None:
                key = (on_time[0] * crit, dep_id, on_time[1], on_time[2])
                if best is None or key < best:
                    best = key
            if best is not None:
                ranked.append((best[0], dep_id, best[2], package, best[3]))
    ranked.sort()
    return [{"deployment_id": dep_id, "package": package, "version": version_text(closing)}
            for _w, dep_id, _adv, package, closing in ranked[:slots]]


def risk_policy(state: State, day: int, slots: int) -> list:
    """`risk_reference`, from the per-group cache (same plans)."""
    if slots == 0:
        return []
    ranked = []
    for dep_id, exposures in state.exposures.items():
        if not exposures:
            continue
        dep = state.deployments[dep_id]
        if not dep.in_window(day):
            continue
        crit = dep.criticality
        horizon = window_gap(dep.windows, day) + LOOKAHEAD
        edge = day + horizon - 1          # fix-by days from `day` to before `edge` turn late
        _version, members, entries = _groups(state, dep_id)
        for package, ids in members.items():
            group = _group(state, dep, package, ids, entries)
            target = group.target
            if target is None:
                continue                  # no released newer version closes any of them
            if not group.clean:
                # Some advisories stay or open: weigh what the cached target leaves.
                values = {adv_id: held_value(crit, state.advisories[adv_id],
                                             exposures[adv_id].fix_by, day, horizon)
                          for adv_id in ids}
                gain = sum(values.values()) - \
                    left_value(state, dep, package, target, values, day, horizon)
            else:
                fix_bys, w_sum, wf_sum = group.fix_bys, group.w_sum, group.wf_sum
                low = bisect.bisect_left(fix_bys, day)
                high = bisect.bisect_left(fix_bys, edge)
                late = horizon * w_sum[low] + edge * (w_sum[high] - w_sum[low]) \
                    - (wf_sum[high] - wf_sum[low])
                gain = crit * (horizon * w_sum[-1] + 4 * late)
            ranked.append((-gain, dep_id, package, target))
    ranked.sort()
    return [{"deployment_id": dep_id, "package": package, "version": version_text(target)}
            for _gain, dep_id, package, target in ranked[:slots]]


cached_groups = _groups      # for the import's rule-4 check of recorded plans
cached_group = _group

POLICIES = {"starting": starting_policy, "risk": risk_policy}
REFERENCES = {"starting": starting_reference, "risk": risk_reference}
DEFAULT_POLICY = "risk"

