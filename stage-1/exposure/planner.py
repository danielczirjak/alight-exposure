"""Plan policies (spec §10, §14).

`starting_policy` is §14 as written. It is computed per (deployment, package) group: §14 walks
the exposures in rank order and adds an upgrade for a group only at the group's first exposure
(every later one finds the group already planned), so the plan is the groups ranked by their
best exposure's key (-weight, deployment_id, advisory_id), each upgraded to the version that
closes that best exposure, cut at `slots`. That is one pass over the open exposures plus a
sort of at most deployments x packages groups.
"""
import bisect

from .model import State, fix_by_delta, version_text


def starting_policy(state: State, day: int, slots: int) -> list:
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


def risk_policy(state: State, day: int, slots: int) -> list:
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


def best_target(state: State, dep, package: str, items: list, day: int, horizon: int):
    """(version, weight it leaves) for the best upgrade of `package` on `dep`, or None when
    no released newer version closes any of `items` (advisory id, value)."""
    running = dep.parsed[package]
    versions = state.release_versions.get(package, ())
    newer = versions[bisect.bisect_right(versions, running):]
    if not newer:
        return None
    open_value = dict(items)
    best = None
    for candidate in reversed(newer):            # newest first: ties keep the newest
        inside = state.containing(package, candidate)
        if not inside:
            return candidate, 0                  # outside every advisory: nothing can beat it
        if all(adv_id in inside for adv_id in open_value):
            continue                             # closes nothing
        left = 0
        for adv_id in inside:
            if adv_id in open_value:
                left += open_value[adv_id]
            else:                                # would open a new exposure today
                adv = state.advisories[adv_id]
                left += held_value(dep.criticality, adv, day + fix_by_delta(adv.severity),
                                   day, horizon)
        if best is None or left < best[1]:
            best = (candidate, left)
    return best


POLICIES = {"starting": starting_policy, "risk": risk_policy}
DEFAULT_POLICY = "risk"


def make_plan(state: State, day: int, slots: int, policy: str = DEFAULT_POLICY) -> dict:
    return {"day": day, "slots": slots, "upgrades": POLICIES[policy](state, day, slots)}
