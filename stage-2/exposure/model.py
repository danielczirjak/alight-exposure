"""In-memory domain state and its operations (spec §1, §3, §5–§11).

Operations assume their input is already validated and that state checks have passed.
Every request that reaches the repeated-key step is appended to `State.log` (with its body and
response), after the reset body in `State.reset_body`; the log is what the store keeps and what
export carries, and replaying it rebuilds the state.
"""
import bisect

from .validate import canonical, parse_version


def fix_by_delta(severity: int) -> int:
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def version_text(parsed) -> str:
    return "%d.%d.%d" % parsed


class Deployment:
    __slots__ = ("deployment_id", "team_id", "criticality", "windows", "packages",
                 "parsed", "last_scan_day")

    def __init__(self, deployment_id, team_id, criticality, windows,
                 packages=None, last_scan_day=None):
        self.deployment_id = deployment_id
        self.team_id = team_id
        self.criticality = criticality
        self.windows = list(windows)
        self.packages = {}      # package -> version text
        self.parsed = {}        # package -> version tuple
        self.last_scan_day = last_scan_day
        if packages:
            self.set_packages(packages)

    def set_packages(self, packages: dict):
        self.packages = dict(packages)
        self.parsed = {name: parse_version(text) for name, text in packages.items()}

    def in_window(self, day: int) -> bool:
        return day % 7 in self.windows

    def to_json(self) -> dict:
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": self.criticality,
            "windows": list(self.windows),
            "packages": [{"package": name, "version": self.packages[name]}
                         for name in sorted(self.packages)],
            "last_scan_day": self.last_scan_day,
        }


class Advisory:
    __slots__ = ("advisory_id", "package", "ranges_json", "ranges", "severity", "likelihood",
                 "published_day", "exploited_day")

    def __init__(self, advisory_id, package, ranges_json, severity, likelihood,
                 published_day, exploited_day=None):
        self.advisory_id = advisory_id
        self.package = package
        self.ranges_json = [{"introduced": r["introduced"], "fixed": r["fixed"]}
                            for r in ranges_json]
        self.ranges = [(None if r["introduced"] is None else parse_version(r["introduced"]),
                        None if r["fixed"] is None else parse_version(r["fixed"]))
                       for r in ranges_json]
        self.severity = severity
        self.likelihood = likelihood
        self.published_day = published_day
        self.exploited_day = exploited_day

    def contains(self, parsed_version) -> bool:
        """Spec §3: inside one of the ranges."""
        for low, high in self.ranges:
            if (low is None or parsed_version >= low) and (high is None or parsed_version < high):
                return True
        return False

    def to_json(self) -> dict:
        return {
            "advisory_id": self.advisory_id,
            "package": self.package,
            "ranges": [dict(r) for r in self.ranges_json],
            "severity": self.severity,
            "likelihood": self.likelihood,
            "published_day": self.published_day,
            "exploited_day": self.exploited_day,
        }


class Exposure:
    __slots__ = ("opened_day", "fix_by")

    def __init__(self, opened_day, fix_by):
        self.opened_day = opened_day
        self.fix_by = fix_by


def team_caller(team_id: str) -> str:
    return "team:" + team_id


class State:
    """Everything the service knows. Callers are 'feed', 'scanner', 'ops' or 'team:<id>'."""

    def __init__(self):
        self.highest_day = 0
        self.teams = set()
        self.token_of = {}          # caller -> current token
        self.caller_of = {}         # current token -> caller
        self.token_history = set()  # every token any caller holds or has held
        self.deployments = {}       # id -> Deployment
        self.deployment_order = []  # sorted deployment ids
        self.deps_by_package = {}   # package -> set of deployment ids running it
        self.release_versions = {}  # package -> sorted list of version tuples
        self.release_day = {}       # (package, version text) -> day
        self.advisories = {}        # id -> Advisory
        self.advs_by_package = {}   # package -> list of advisory ids
        self.exposures = {}         # deployment id -> {advisory id -> Exposure}
        self.plans = {}             # day -> plan json
        # Canonical JSON texts kept as they are made, for the export (append-only, in order):
        self.change_texts = []      # [deployment id, day, criticality or None, windows or None]
        self.plan_texts = []        # each plan, in day order (plan days only grow)
        self.remembered_texts = []  # [caller, key, path, body digest, status], in log order
        self.fragments = {}         # (kind, id) -> (version, canonical text), see transfer.capture
        self.remembered = {}        # (caller, key) -> (path, body digest, status, body bytes)
        self._packages = {}         # package -> PackageIndex
        # Change counters for the planner's caches: a deployment's counter moves when what it
        # runs or its open exposures change, a package's when its releases, advisories or
        # exploit flags do.
        self.dep_version = {}
        self.pkg_version = {}
        self.plan_cache = {}
        self.read_cache = {}        # name -> (log length, bytes): export and summary
        self.reset_body = None      # the accepted reset body
        self.reset_text = None      # its canonical JSON, made once for the export
        self.log = []               # canonical JSON text of [caller, key, path, body, status, response]

    # ---------- setup ----------

    @classmethod
    def from_reset(cls, body: dict) -> "State":
        state = cls()
        state.reset_body = body
        for team in body["teams"]:
            state.teams.add(team["team_id"])
            state.grant(team_caller(team["team_id"]), team["token"])
        for role in ("feed", "scanner", "ops"):
            state.grant(role, body[role + "_token"])
        for dep in body["deployments"]:
            state.add_deployment(Deployment(dep["deployment_id"], dep["team_id"],
                                            dep["criticality"], dep["windows"]))
        return state

    def grant(self, caller: str, token: str):
        old = self.token_of.get(caller)
        if old is not None:
            del self.caller_of[old]
        self.token_of[caller] = token
        self.caller_of[token] = caller
        self.token_history.add(token)

    def add_deployment(self, dep: Deployment):
        self.deployments[dep.deployment_id] = dep
        bisect.insort(self.deployment_order, dep.deployment_id)
        for name in dep.packages:
            self.deps_by_package.setdefault(name, set()).add(dep.deployment_id)

    def add_release(self, package: str, version: str, day: int):
        bisect.insort(self.release_versions.setdefault(package, []), parse_version(version))
        self.release_day[(package, version)] = day
        self._bump_package(package)

    def add_advisory_record(self, adv: Advisory):
        self.advisories[adv.advisory_id] = adv
        self.advs_by_package.setdefault(adv.package, []).append(adv.advisory_id)
        self._bump_package(adv.package)

    def _bump_package(self, package: str):
        self.pkg_version[package] = self.pkg_version.get(package, 0) + 1

    def _bump_deployment(self, dep_id: str):
        self.dep_version[dep_id] = self.dep_version.get(dep_id, 0) + 1

    def set_exposure(self, dep_id: str, adv_id: str, exposure: Exposure):
        self.exposures.setdefault(dep_id, {})[adv_id] = exposure
        self._bump_deployment(dep_id)

    def drop_exposure(self, dep_id: str, adv_id: str):
        del self.exposures[dep_id][adv_id]
        self._bump_deployment(dep_id)

    def record(self, caller, key, path, body, digest, status, data: bytes, text=None):
        """Remember a response for (caller, key) and append the request to the log."""
        self.remembered[(caller, key)] = (path, digest, status, data)
        if text is None:
            text = canonical([caller, key, path, body, status, data.decode("utf-8")])
        self.log.append(text)
        self.remembered_texts.append(canonical([caller, key, path, digest, status]))

    # ---------- reads ----------

    def is_released(self, package: str, version: str) -> bool:
        return (package, version) in self.release_day

    def deployment_of(self, caller: str, dep_id: str):
        """The deployment as the caller may see it: another team's is unknown."""
        dep = self.deployments.get(dep_id)
        if dep is None:
            return None
        if caller.startswith("team:") and team_caller(dep.team_id) != caller:
            return None
        return dep

    def exposure_json(self, dep: Deployment, adv_id: str, exposure: Exposure) -> dict:
        adv = self.advisories[adv_id]
        return {
            "deployment_id": dep.deployment_id,
            "advisory_id": adv_id,
            "package": adv.package,
            "version": dep.packages[adv.package],
            "opened_day": exposure.opened_day,
            "fix_by": exposure.fix_by,
            "exploited": adv.exploited_day is not None,
            "overdue": self.highest_day > exposure.fix_by,
        }

    def package_index(self, package: str) -> "PackageIndex":
        """Release/advisory index of a package, rebuilt when the package changes."""
        version = self.pkg_version.get(package, 0)
        index = self._packages.get(package)
        if index is None or index.version != version:
            index = PackageIndex(self, package, version)
            self._packages[package] = index
        return index

    def closing_version(self, adv: Advisory, running):
        """The oldest released version newer than `running` outside every range of `adv`."""
        return self.package_index(adv.package).closing(adv.advisory_id, running)

    def containing(self, package: str, parsed_version) -> frozenset:
        """The advisories of `package` whose ranges hold the released `parsed_version`."""
        return self.package_index(package).inside(parsed_version)

    def summary(self) -> dict:
        day = self.highest_day
        count = overdue = exploited = risk = 0
        advisories = self.advisories
        for dep_id, exposures in self.exposures.items():
            if not exposures:
                continue
            crit = self.deployments[dep_id].criticality
            for adv_id, exposure in exposures.items():
                adv = advisories[adv_id]
                weight = crit * adv.severity
                if adv.exploited_day is not None:
                    exploited += 1
                    if adv.exploited_day <= day:
                        weight *= 10
                if day > exposure.fix_by:
                    overdue += 1
                    weight *= 5
                count += 1
                risk += weight
        return {"day": day, "open_exposures": count, "overdue": overdue,
                "exploited_open": exploited, "risk": risk}

    # ---------- mutations (spec §6–§10) ----------

    def _open(self, dep_id: str, adv: Advisory, day: int):
        self.set_exposure(dep_id, adv.advisory_id,
                          Exposure(day, day + fix_by_delta(adv.severity)))

    def publish(self, adv: Advisory):
        """A new advisory opens exposures on every deployment already running an affected version."""
        self.add_advisory_record(adv)
        for dep_id in self.deps_by_package.get(adv.package, ()):
            if adv.contains(self.deployments[dep_id].parsed[adv.package]):
                self._open(dep_id, adv, adv.published_day)

    def flag_exploited(self, adv: Advisory, day: int):
        adv.exploited_day = day
        self._bump_package(adv.package)

    def scan(self, dep: Deployment, packages: dict, day: int):
        """The scan replaces what the deployment runs; exposures follow rule 2 from it."""
        for name in dep.packages:
            if name not in packages:
                self.deps_by_package[name].discard(dep.deployment_id)
        for name in packages:
            self.deps_by_package.setdefault(name, set()).add(dep.deployment_id)
        dep.set_packages(packages)
        dep.last_scan_day = day
        self._bump_deployment(dep.deployment_id)

        current = self.exposures.setdefault(dep.deployment_id, {})
        for adv_id in list(current):
            adv = self.advisories[adv_id]
            running = dep.parsed.get(adv.package)
            if running is None or not adv.contains(running):
                self.drop_exposure(dep.deployment_id, adv_id)
        for name, running in dep.parsed.items():
            for adv_id in self.advs_by_package.get(name, ()):
                if adv_id not in current:
                    adv = self.advisories[adv_id]
                    if adv.contains(running):
                        self._open(dep.deployment_id, adv, day)

    def change(self, dep: Deployment, criticality, windows, day: int):
        self.change_texts.append(canonical([dep.deployment_id, day, criticality,
                                            None if windows is None else list(windows)]))
        if criticality is not None:
            dep.criticality = criticality
        if windows is not None:
            dep.windows = list(windows)
        self._bump_deployment(dep.deployment_id)

    def add_plan(self, plan: dict):
        self.plans[plan["day"]] = plan
        self.plan_texts.append(canonical(plan))


class PackageIndex:
    """For one package, from its releases and advisories (ranges never change, so only a new
    release, advisory or exploit flag rebuilds it). Each advisory's ranges become merged spans
    of release positions, found by bisect, so the index costs O(advisories x ranges + releases)
    however the releases and ranges fall:

    - `clean`: releases outside every advisory, sorted;
    - `static_left[i]`: the summed static weight (severity, x10 if exploited) of the
      advisories holding release i; `best_from[i]`: the position j >= i with the least
      `static_left`, the newest on a tie;
    - `closing(adv, running)`, `holds(adv, i)` and `inside(version)` answer from the spans.
    """
    __slots__ = ("version", "releases", "spans", "clean", "static_left", "best_from",
                 "planning", "_inside")

    def __init__(self, state: "State", package: str, version: int):
        self.version = version
        releases = list(state.release_versions.get(package, ()))
        self.releases = releases
        count = len(releases)
        cover = [0] * (count + 1)
        weight = [0] * (count + 1)
        self.spans = {}
        for adv_id in state.advs_by_package.get(package, ()):
            adv = state.advisories[adv_id]
            pieces = sorted(
                (0 if low is None else bisect.bisect_left(releases, low),
                 count if high is None else bisect.bisect_left(releases, high))
                for low, high in adv.ranges)
            merged = []
            for start, end in pieces:
                if start >= end:
                    continue
                if merged and start <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                else:
                    merged.append((start, end))
            self.spans[adv_id] = merged
            w = adv.severity * (10 if adv.exploited_day is not None else 1)
            for start, end in merged:
                cover[start] += 1
                cover[end] -= 1
                weight[start] += w
                weight[end] -= w
        holding, left_sum, left = 0, 0, []
        clean = []
        for position in range(count):
            holding += cover[position]
            left_sum += weight[position]
            left.append(left_sum)
            if holding == 0:
                clean.append(releases[position])
        self.clean = clean
        self.static_left = left
        best = [0] * count
        for position in range(count - 1, -1, -1):
            if position == count - 1 or left[position] < left[best[position + 1]]:
                best[position] = position
            else:
                best[position] = best[position + 1]
        self.best_from = best
        self.planning = {}      # the planner's per-(running version, open advisories) results
        self._inside = {}

    def holds(self, adv_id: str, position: int) -> bool:
        spans = self.spans[adv_id]
        at = bisect.bisect_right(spans, (position, len(self.releases) + 1)) - 1
        return at >= 0 and spans[at][0] <= position < spans[at][1]

    def closing(self, adv_id: str, running):
        """The oldest release newer than `running` outside the advisory, or None."""
        position = bisect.bisect_right(self.releases, running)
        if position < len(self.releases) and self.holds(adv_id, position):
            spans = self.spans[adv_id]
            position = spans[bisect.bisect_right(spans, (position, len(self.releases) + 1)) - 1][1]
        return self.releases[position] if position < len(self.releases) else None

    def inside(self, version) -> frozenset:
        """The advisories holding the released `version`."""
        found = self._inside.get(version)
        if found is None:
            position = bisect.bisect_left(self.releases, version)
            found = frozenset(a for a in self.spans if self.holds(a, position))
            self._inside[version] = found
        return found
