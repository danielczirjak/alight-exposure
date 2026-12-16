"""In-memory domain state and its operations (spec §1, §3, §5–§11).

Operations assume their input is already validated and that state checks have passed.
Each mutation records what it touched in `State.dirty`, so the store can write exactly those
rows in the request's transaction.
"""
import bisect

from .validate import parse_version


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
        self.remembered = {}        # (caller, key) -> (path, body digest, status, body bytes)
        self._closing = {}          # (advisory id, version tuple) -> version tuple or None
        self._containing = {}       # (package, version tuple) -> advisory ids whose ranges hold it
        self.dirty = set()

    # ---------- setup ----------

    @classmethod
    def from_reset(cls, body: dict) -> "State":
        state = cls()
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
        self.dirty.add(("caller", caller))
        self.dirty.add(("history", token))

    def add_deployment(self, dep: Deployment):
        self.deployments[dep.deployment_id] = dep
        bisect.insort(self.deployment_order, dep.deployment_id)
        for name in dep.packages:
            self.deps_by_package.setdefault(name, set()).add(dep.deployment_id)

    def add_release(self, package: str, version: str, day: int):
        bisect.insort(self.release_versions.setdefault(package, []), parse_version(version))
        self.release_day[(package, version)] = day
        self._closing = {}
        self.dirty.add(("release", package, version))

    def add_advisory_record(self, adv: Advisory):
        self.advisories[adv.advisory_id] = adv
        self.advs_by_package.setdefault(adv.package, []).append(adv.advisory_id)
        self._containing = {}

    def set_exposure(self, dep_id: str, adv_id: str, exposure: Exposure):
        self.exposures.setdefault(dep_id, {})[adv_id] = exposure
        self.dirty.add(("exposure", dep_id, adv_id))

    def drop_exposure(self, dep_id: str, adv_id: str):
        del self.exposures[dep_id][adv_id]
        self.dirty.add(("exposure", dep_id, adv_id))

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

    def weight(self, dep: Deployment, adv: Advisory, exposure: Exposure, day: int) -> int:
        """Spec §11, with the deployment's current criticality (changes never lie after `day`)."""
        value = dep.criticality * adv.severity
        if adv.exploited_day is not None and adv.exploited_day <= day:
            value *= 10
        if day > exposure.fix_by:
            value *= 5
        return value

    def closing_version(self, adv: Advisory, running):
        """The oldest released version newer than `running` outside every range of `adv`."""
        key = (adv.advisory_id, running)
        if key in self._closing:
            return self._closing[key]
        found = None
        versions = self.release_versions.get(adv.package, ())
        for candidate in versions[bisect.bisect_right(versions, running):]:
            if not adv.contains(candidate):
                found = candidate
                break
        self._closing[key] = found
        return found

    def containing(self, package: str, parsed_version) -> frozenset:
        """The advisories of `package` whose ranges hold `parsed_version`."""
        key = (package, parsed_version)
        found = self._containing.get(key)
        if found is None:
            found = frozenset(a for a in self.advs_by_package.get(package, ())
                              if self.advisories[a].contains(parsed_version))
            self._containing[key] = found
        return found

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
        self.dirty.add(("advisory", adv.advisory_id))
        for dep_id in self.deps_by_package.get(adv.package, ()):
            if adv.contains(self.deployments[dep_id].parsed[adv.package]):
                self._open(dep_id, adv, adv.published_day)

    def flag_exploited(self, adv: Advisory, day: int):
        adv.exploited_day = day
        self.dirty.add(("advisory", adv.advisory_id))

    def scan(self, dep: Deployment, packages: dict, day: int):
        """The scan replaces what the deployment runs; exposures follow rule 2 from it."""
        for name in dep.packages:
            if name not in packages:
                self.deps_by_package[name].discard(dep.deployment_id)
        for name in packages:
            self.deps_by_package.setdefault(name, set()).add(dep.deployment_id)
        dep.set_packages(packages)
        dep.last_scan_day = day
        self.dirty.add(("deployment", dep.deployment_id))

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

    def change(self, dep: Deployment, criticality, windows):
        if criticality is not None:
            dep.criticality = criticality
        if windows is not None:
            dep.windows = list(windows)
        self.dirty.add(("deployment", dep.deployment_id))

    def add_plan(self, plan: dict):
        self.plans[plan["day"]] = plan
        self.dirty.add(("plan", plan["day"]))
