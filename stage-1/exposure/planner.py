"""Plan policies (spec §10, §14).

`starting_policy` is §14 as written. It is computed per (deployment, package) group: §14 walks
the exposures in rank order and adds an upgrade for a group only at the group's first exposure
(every later one finds the group already planned), so the plan is the groups ranked by their
best exposure's key (-weight, deployment_id, advisory_id), each upgraded to the version that
closes that best exposure, cut at `slots`. That is one pass over the open exposures plus a
sort of at most deployments x packages groups.
"""
from .model import State, version_text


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


POLICIES = {"starting": starting_policy}


def make_plan(state: State, day: int, slots: int, policy: str = "starting") -> dict:
    return {"day": day, "slots": slots, "upgrades": POLICIES[policy](state, day, slots)}
