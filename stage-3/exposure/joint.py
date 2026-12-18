"""Rule 3 and rule 4 of stage-3 "Plans": requirements between the packages of a deployment.

A deployment's upgrades in a plan are carried out together. After them, every requirement of
an upgraded package must hold, and so must every requirement on an upgraded package
(`broken`). Rule 4 asks whether some set of upgrades of one deployment, which rule 3 allows to
be added to the plan together and which fits the remaining slots, would close an open
exposure (`joint_set`).

`joint_set` searches breadth first, so the set it returns has the fewest upgrades. It mends the
first broken requirement either by moving the required package into the range or by moving the
requiring package to any newer release, each package at most once, and never a package the
plan already moves on that deployment. A requirement that is still broken must be mended by
one of these two moves in any larger solution, so this search finds a solution whenever one
exists, and at its smallest size.
"""
import bisect


def broken(state, parsed: dict, moved: dict):
    """The first requirement on or of a package in `moved` ({package: version key}) that does
    not hold once the deployment running `parsed` takes those moves, as (requiring package,
    required package, low, high), or None."""
    if not moved:
        return None
    after = dict(parsed)
    after.update(moved)
    requires = state.requires
    for package, version in after.items():
        wanted = requires.get((package, version))
        if not wanted:
            continue
        own = package in moved
        ecosystem = package[0]
        for name, low, high in wanted:
            target = (ecosystem, name)
            if own or target in moved:
                there = after.get(target)
                if there is None or (low is not None and there < low) or \
                        (high is not None and not there < high):
                    return package, target, low, high
    return None


def newer_releases(state, package, running) -> list:
    """The releases a plan may move `package` to from `running`: newer, not yanked."""
    releases = state.package_index(package).releases
    return releases[bisect.bisect_right(releases, running):]


def slot_cost(chosen: dict, in_plan: dict) -> int:
    """The slots `chosen` ({package: version}) adds to a plan whose shared (non-plain)
    versions are `in_plan` ({package: set of versions})."""
    return sum(1 for package, version in chosen.items()
               if package[0] == "plain" or version not in in_plan.get(package, ()))


def joint_set(state, dep, moved: dict, package, targets, room: int, in_plan: dict,
              limit: int = 50000):
    """The smallest set ({package: version}) of upgrades of `dep` that rule 3 allows to join
    the plan, which already moves `moved` on it, that moves `package` to one of `targets`
    (oldest first) and takes at most `room` more slots; or None. `limit` bounds the sets
    examined (never reached by the quarters of the spec's sizes)."""
    parsed = dep.parsed
    if package in moved or package not in parsed:
        return None

    def newer(name):
        if name in moved or name not in parsed:
            return ()
        return newer_releases(state, name, parsed[name])

    level = [((package, version),) for version in targets]
    seen = set()
    while level:
        following = []
        for items in level:
            key = frozenset(items)
            if key in seen:
                continue
            seen.add(key)
            if len(seen) > limit:
                return None
            chosen = dict(items)
            if slot_cost(chosen, in_plan) > room:
                continue                        # adding more never costs less
            together = dict(moved)
            together.update(chosen)
            problem = broken(state, parsed, together)
            if problem is None:
                return chosen
            holder, required, low, high = problem
            if required not in chosen:
                for version in newer(required):
                    if (low is None or version >= low) and (high is None or version < high):
                        following.append(items + ((required, version),))
            if holder not in chosen:
                for version in newer(holder):
                    following.append(items + ((holder, version),))
        level = following
    return None
