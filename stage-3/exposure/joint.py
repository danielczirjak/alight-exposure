"""Rule 3 and rule 4 of stage-3 "Plans": requirements between the packages of a deployment.

A deployment's upgrades in a plan are carried out together. After them, every requirement of
an upgraded package must hold, and so must every requirement on an upgraded package
(`broken`). Rule 4 asks whether some set of upgrades of one deployment, which rule 3 allows to
be added to the plan together and which fits the remaining slots, would close an open
exposure (`joint_set`).

`joint_set` mends the first broken requirement either by moving the required package into the
range or by moving the requiring package to any newer release, each package at most once, and
never a package the plan already moves on that deployment. A requirement that is still broken
must be mended by one of these two moves in any larger solution, so the search finds a solution
whenever one exists: depth first for rule 4 (existence), breadth first for the starting policy
(the fewest upgrades). Neither gives up early.

Versions of a package that no rule can tell apart are tried once: two releases are alike when
they require the same, fall on the same side of every range bound any release states for the
package, and are both in the plan already or both not (`_alike`). So a deployment with many
clients whose newer releases all require the same is searched in one step per client.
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


def all_broken(state, parsed: dict, moved: dict) -> list:
    """Every requirement on or of a package in `moved` that does not hold once the deployment
    running `parsed` takes those moves, as (requiring package, required package, low, high)."""
    after = dict(parsed)
    after.update(moved)
    requires = state.requires
    found = []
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
                    found.append((package, target, low, high))
    return found


def newer_releases(state, package, running) -> list:
    """The releases a plan may move `package` to from `running`: newer, not yanked."""
    releases = state.package_index(package).releases
    return releases[bisect.bisect_right(releases, running):]


def slot_cost(chosen: dict, in_plan: dict) -> int:
    """The slots `chosen` ({package: version}) adds to a plan whose shared (non-plain)
    versions are `in_plan` ({package: set of versions})."""
    return sum(1 for package, version in chosen.items()
               if package[0] == "plain" or version not in in_plan.get(package, ()))


def _alike(state, package, versions, in_plan) -> list:
    """The oldest of each class of `versions` that every rule treats the same (see above)."""
    bounds = state.bounds_on.get(package, ())
    planned = in_plan.get(package, ())
    requires = state.requires
    seen, kept = set(), []
    for version in versions:
        key = (tuple(requires.get((package, version), ())),
               bisect.bisect_right(bounds, version), version in planned)
        if key not in seen:
            seen.add(key)
            kept.append(version)
    return kept


def joint_set(state, dep, moved: dict, package, targets, room: int, in_plan: dict,
              fewest: bool = False):
    """A set ({package: version}) of upgrades of `dep` that rule 3 allows to join the plan,
    which already moves `moved` on it, that moves `package` to one of `targets` (oldest
    first) and takes at most `room` more slots; or None when there is none. With `fewest`
    (the starting policy) the set has the fewest upgrades (breadth first); otherwise (rule 4:
    only whether one exists matters) the search is depth first, oldest versions first, and
    remembers the sets it has found dead. Neither search gives up early."""
    parsed = dep.parsed
    if package in moved or package not in parsed:
        return None

    def newer(name):
        if name in moved or name not in parsed:
            return ()
        return _alike(state, name, newer_releases(state, name, parsed[name]), in_plan)

    def step(items):
        """(the set if it is a solution, else None; the sets one repair further)."""
        chosen = dict(items)
        if slot_cost(chosen, in_plan) > room:
            return None, ()                     # adding more never costs less
        together = dict(moved)
        together.update(chosen)
        problems = all_broken(state, parsed, together)
        if not problems:
            return chosen, ()
        # Every solution containing this set mends every broken requirement, each by one of
        # its own moves: one left without a move ends the set, and branching on the one with
        # the fewest moves keeps the search complete and small (fail first).
        best = None
        for holder, required, low, high in problems:
            following = []
            if required not in chosen:
                for version in newer(required):
                    if (low is None or version >= low) and (high is None or version < high):
                        following.append(items + ((required, version),))
            if holder not in chosen:
                for version in newer(holder):
                    following.append(items + ((holder, version),))
            if not following:
                return None, ()
            if best is None or len(following) < len(best):
                best = following
        return None, best

    starts = [((package, version),) for version in _alike(state, package, targets, in_plan)]
    seen = set()
    if fewest:
        level = starts
        while level:
            following = []
            for items in level:
                key = frozenset(items)
                if key in seen:
                    continue
                seen.add(key)
                found, more = step(items)
                if found is not None:
                    return found
                following.extend(more)
            level = following
        return None
    stack = list(reversed(starts))              # depth first; `seen` holds the dead sets
    while stack:
        items = stack.pop()
        key = frozenset(items)
        if key in seen:
            continue
        seen.add(key)
        found, more = step(items)
        if found is not None:
            return found
        stack.extend(reversed(more))
    return None
