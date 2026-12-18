"""In-memory domain state and its operations (stage-1 spec §1, §3, §5–§11; stage-2 spec).

A package is (ecosystem, name). Versions are kept as their text and compared by their order
key (`versions.order_key`): two texts with equal keys are the same version. Operations assume
their input is already validated and that state checks have passed.

Every request that reaches the repeated-key step is appended to `State.log` after the reset
body; the log is what the store keeps and what export carries, and replaying it rebuilds the
state. A log row is [caller, key, path, body, status, era, payload]: era 1 rows come from a
stage-1 export and keep stage 1's answer verbatim as payload; era 2 rows are recomputed on
replay and carry only what replay cannot recompute (a plan's upgrades).
"""
import bisect
import contextlib
import json
import hashlib

from .validate import canonical
from .versions import order_key


def fix_by_delta(severity: int) -> int:
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


class Deployment:
    __slots__ = ("deployment_id", "team_id", "criticality", "windows", "packages",
                 "parsed", "last_scan_day", "history_days", "history", "_via", "scans",
                 "changes", "initial")

    def __init__(self, deployment_id, team_id, criticality, windows):
        self.deployment_id = deployment_id
        self.team_id = team_id
        self.criticality = criticality
        self.windows = list(windows)
        self.packages = {}      # (ecosystem, name) -> version text, as the latest scan wrote it
        self.parsed = {}        # (ecosystem, name) -> order key
        self.last_scan_day = None
        # As it stood at the end of each day it changed (stage-3 "Reading the past"):
        # history[i] = (criticality, windows, packages, parsed, last_scan_day) at the end of
        # day history_days[i]. Entry 0 is the reset (day 0, before any request).
        self.history_days = [0]
        self.history = [(criticality, self.windows, self.packages, self.parsed, None)]
        self._via = None        # (packages dict, {package: [top-level names]})
        # Stage 4: every scan and change at its moment (day, acceptance order), in moment
        # order: a late scan is inserted, and the history is rebuilt from these.
        self.scans = []         # (day, seq, packages, parsed)
        self.changes = []       # (day, seq, criticality or None, windows or None)
        self.initial = (criticality, self.windows)

    def rebuild_history(self):
        """The history again from the scans and changes in moment order (after a late scan)."""
        events = sorted([(s[0], s[1], 0, s) for s in self.scans]
                        + [(c[0], c[1], 1, c) for c in self.changes], key=lambda e: e[:2])
        criticality, windows = self.initial
        packages, parsed, last_scan = {}, {}, None
        days, history = [0], [(criticality, windows, packages, parsed, None)]
        for day, _seq, kind, event in events:
            if kind == 0:
                packages, parsed, last_scan = event[2], event[3], day
            else:
                if event[2] is not None:
                    criticality = event[2]
                if event[3] is not None:
                    windows = event[3]
            entry = (criticality, windows, packages, parsed, last_scan)
            if days[-1] == day:
                history[-1] = entry
            else:
                days.append(day)
                history.append(entry)
        self.history_days, self.history = days, history

    def remember(self, day: int):
        """Record the deployment as it now stands, for reads of `day` and later days."""
        entry = (self.criticality, self.windows, self.packages, self.parsed, self.last_scan_day)
        if self.history_days[-1] == day:
            self.history[-1] = entry
        else:
            self.history_days.append(day)
            self.history.append(entry)

    def as_of(self, day: int):
        """(criticality, windows, packages, parsed, last_scan_day) at the end of `day`."""
        return self.history[bisect.bisect_right(self.history_days, day) - 1]

    def set_packages(self, packages: dict):
        self.packages = dict(packages)
        self.parsed = {key: order_key(key[0], text) for key, text in packages.items()}

    def in_window(self, day: int) -> bool:
        return day % 7 in self.windows

    def to_json(self, day=None) -> dict:
        """The deployment now, or (with `day`) as it stood at the end of that day."""
        if day is None:
            criticality, windows, packages, last_scan = (self.criticality, self.windows,
                                                         self.packages, self.last_scan_day)
        else:
            criticality, windows, packages, _parsed, last_scan = self.as_of(day)
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": criticality,
            "windows": list(windows),
            "packages": [{"ecosystem": key[0], "package": key[1], "version": packages[key]}
                         for key in sorted(packages)],
            "last_scan_day": last_scan,
        }


class Advisory:
    __slots__ = ("advisory_id", "ecosystem", "name", "key", "ranges_json", "ranges", "severity",
                 "likelihood", "published_day", "exploited_day", "exploited_seq", "amended_day",
                 "withdrawn_day", "versions", "version_days")

    def __init__(self, advisory_id, ecosystem, name, ranges_json, severity, likelihood,
                 published_day, exploited_day=None):
        self.advisory_id = advisory_id
        self.ecosystem = ecosystem
        self.name = name
        self.key = (ecosystem, name)
        self.ranges_json = []
        self.ranges = []
        self._set_ranges(ranges_json)
        self.severity = severity
        self.likelihood = likelihood
        self.published_day = published_day
        self.exploited_day = exploited_day
        self.exploited_seq = -1     # acceptance order of the flag (stage-4 `known` reads)
        self.amended_day = None
        self.withdrawn_day = None
        # Stage 4: the advisory at each of its moments: (day, seq, ranges or None when
        # withdrawn, severity), in moment order (they are always accepted in day order).
        self.versions = []
        self.version_days = []

    def _set_ranges(self, ranges_json):
        ecosystem = self.ecosystem
        self.ranges_json = [{"introduced": r["introduced"], "fixed": r["fixed"]}
                            for r in ranges_json]
        self.ranges = [(None if r["introduced"] is None else order_key(ecosystem, r["introduced"]),
                        None if r["fixed"] is None else order_key(ecosystem, r["fixed"]))
                       for r in ranges_json]

    def mark(self, day: int, seq: int):
        """Record the advisory as it now stands, from moment (day, seq) on."""
        self.versions.append((day, seq, None if self.withdrawn_day is not None else self.ranges,
                              self.severity))
        self.version_days.append(day)

    def amend(self, day, seq, ranges_json, severity):
        if ranges_json is not None:
            self._set_ranges(ranges_json)
        if severity is not None:
            self.severity = severity
        self.amended_day = day
        self.mark(day, seq)

    def withdraw(self, day, seq):
        self.withdrawn_day = day
        self.mark(day, seq)
        self.ranges = []            # exposes nothing from now on; the record keeps its ranges

    def severity_at(self, day: int) -> int:
        """The severity at the end of `day` (as published before any version)."""
        at = bisect.bisect_right(self.version_days, day) - 1
        return self.versions[at][3] if at >= 0 else self.versions[0][3]

    def contains(self, version_key) -> bool:
        """Inside one of the ranges, in the ecosystem's order."""
        return in_ranges(self.ranges, version_key)

    def to_json(self, stage4=True) -> dict:
        """The record; before stage 4 (replayed answers) without amended_day and withdrawn_day."""
        if stage4:
            return {
                "advisory_id": self.advisory_id,
                "ecosystem": self.ecosystem,
                "package": self.name,
                "ranges": [dict(r) for r in self.ranges_json],
                "severity": self.severity,
                "likelihood": self.likelihood,
                "published_day": self.published_day,
                "exploited_day": self.exploited_day,
                "amended_day": self.amended_day,
                "withdrawn_day": self.withdrawn_day,
            }
        return {
            "advisory_id": self.advisory_id,
            "ecosystem": self.ecosystem,
            "package": self.name,
            "ranges": [dict(r) for r in self.ranges_json],
            "severity": self.severity,
            "likelihood": self.likelihood,
            "published_day": self.published_day,
            "exploited_day": self.exploited_day,
        }


def in_ranges(ranges, version_key) -> bool:
    for low, high in ranges:
        if (low is None or version_key >= low) and (high is None or version_key < high):
            return True
    return False


class Exposure:
    """One open interval of an exposure: open from the end of `opened_day` until the end of
    `closed_day` (None while open). Closing and reopening makes a new interval. Its fix_by
    follows the advisory's severity on the day read (stage-4 rule 5)."""
    __slots__ = ("advisory_id", "opened_day", "closed_day", "adv")

    def __init__(self, opened_day, adv):
        self.advisory_id = adv.advisory_id
        self.adv = adv
        self.opened_day = opened_day
        self.closed_day = None

    @property
    def fix_by(self) -> int:
        """fix_by as read now (the current severity is the severity on the highest day)."""
        return self.opened_day + fix_by_delta(self.adv.severity)

    def fix_by_at(self, day: int) -> int:
        return self.opened_day + fix_by_delta(self.adv.severity_at(day))

    def open_at(self, day: int) -> bool:
        return self.opened_day <= day and (self.closed_day is None or self.closed_day > day)


class Freezes:
    """A deployment's freezes: frozen on day d when some freeze has from <= d <= until.
    Compared through sorted starts and a running maximum of ends, never enumerated."""
    __slots__ = ("starts", "reach")

    def __init__(self):
        self.starts = []        # (from, until) sorted by from
        self.reach = []         # reach[i] = the greatest until among starts[:i + 1]

    def add(self, start: int, until: int):
        bisect.insort(self.starts, (start, until))
        reach, best = [], None
        for _start, end in self.starts:
            best = end if best is None or end > best else best
            reach.append(best)
        self.reach = reach

    def frozen(self, day: int) -> bool:
        at = bisect.bisect_right(self.starts, (day, float("inf"))) - 1
        return at >= 0 and self.reach[at] >= day


def team_caller(team_id: str) -> str:
    return "team:" + team_id


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
        self.release_versions = {}  # package -> sorted order keys of its releases
        self.release_text = {}      # (package, order key) -> text as released
        self.release_day = {}       # (package, order key) -> day
        self.yanked = {}            # (package, order key) -> day of the yank
        self.requires = {}          # (package, order key) -> [(name, low key, high key)]
        self.requires_json = {}     # (package, order key) -> requires as released
        self.bounds_on = {}         # package -> sorted range bounds any requirement on it states
        self.intervals = {}         # deployment id -> [Exposure], every interval, in order
        self.intervals_eco = {}     # (deployment id, ecosystem) -> [Exposure], in order
        # Summaries of days before the highest accepted day never change again (no request
        # may have an earlier day): kept, as answer bytes, once a sweep has made them.
        self.past_summaries = {}    # day -> summary answer bytes
        self.past_through = 0       # every day before this one is in past_summaries
        self.floor = 0              # the earliest day `as_of` may read (stage-2 import)
        self.legacy_high = 0        # the highest day after the last row of an older export
        self.has_era2 = False       # whether the log holds rows of a stage-2 export
        self.rules = 4              # the stage whose rules decide requests (replay of old rows)
        self.advisories = {}        # id -> Advisory
        self.advs_by_package = {}   # package -> list of advisory ids
        self.exposures = {}         # deployment id -> {advisory id -> Exposure}
        self.freezes = {}           # deployment id -> Freezes
        self.plans = {}             # day -> (caller, key) of the request that made the plan
        # Canonical JSON texts kept as they are made, for the export (append-only, in order):
        self.change_texts = []      # [deployment id, day, criticality or None, windows or None]
        self.plan_texts = []        # [day, sha256 of the plan's answer], in day order
        self.yank_texts = []        # [ecosystem, package, version as released, day]
        self.freeze_texts = []      # [deployment id, from, until, day]
        self.remembered_texts = []  # [caller, key, path, body digest, status], in log order
        self.fragments = {}         # (kind, id) -> (version, canonical text), see transfer.capture
        self.remembered = {}        # (caller, key) -> (path, body digest, status, body bytes)
        self._packages = {}         # package -> PackageIndex
        # Change counters for the caches: a deployment's counter moves when what it runs, its
        # open exposures, its settings or its freezes change; a package's when its releases,
        # yanks, advisories or exploit flags do.
        self.dep_version = {}
        self.pkg_version = {}
        self.plan_cache = {}
        self.plan_work = {}
        self.read_cache = {}        # name -> (log length, bytes): export and summary
        self.reset_body = None      # the accepted reset body
        self.reset_text = None      # its canonical JSON, made once for the export
        self.log = []               # canonical JSON text of each log row
        # Stage 4
        self.pairs = {}             # deployment id -> {advisory id -> [Exposure] in order}
        self.deps_ever = {}         # package -> ids of deployments any scan listed it for
        self.acceptances = {}       # (deployment id, advisory id) -> [(from, until)]
        self.acceptance_texts = []  # [deployment id, advisory id, from, until]
        self.raise_days = []        # each day that raised the highest accepted day ...
        self.raise_seqs = []        # ... and the acceptance order of the request that did
        self.scan_floor = 0         # no scan before this day (the highest of a stage-3 import)
        self.known_cache = {}       # (as_of, cut) -> summary bytes (a known view never changes)
        self.late_scans = []        # (seq, day, deployment id) of scans dated before the highest day
        self.flag_seqs = []         # (seq, advisory id) of every exploit flag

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

    def _bump_package(self, package):
        self.plan_work.clear()
        self.pkg_version[package] = self.pkg_version.get(package, 0) + 1

    def _bump_deployment(self, dep_id: str):
        self.plan_work.clear()
        self.plan_cache.pop(dep_id, None)
        self.dep_version[dep_id] = self.dep_version.get(dep_id, 0) + 1

    def record(self, caller, key, path, body, digest, status, data: bytes, era: int, payload,
               text=None):
        """Remember a response for (caller, key) and append the request to the log."""
        self.remembered[(caller, key)] = (path, digest, status, data)
        if path == "/plans" and status == 201:
            self.plans[body["day"]] = (caller, key)
            answer_hash = payload[0] if era >= 2 else hashlib.sha256(data).hexdigest()
            self.plan_texts.append(canonical([body["day"], answer_hash]))
        if text is None:
            text = canonical([caller, key, path, body, status, era, payload])
        self.log.append(text)
        self.remembered_texts.append(canonical([caller, key, path, digest, status]))

    # ---------- reads ----------

    def released(self, package, version_key):
        """The release that is this version, as (order key, text), or None."""
        text = self.release_text.get((package, version_key))
        return None if text is None else (version_key, text)

    def is_frozen(self, dep_id: str, day: int) -> bool:
        freezes = self.freezes.get(dep_id)
        return freezes is not None and freezes.frozen(day)

    def deployment_of(self, caller: str, dep_id: str):
        """The deployment as the caller may see it: another team's is unknown."""
        dep = self.deployments.get(dep_id)
        if dep is None:
            return None
        if caller.startswith("team:") and team_caller(dep.team_id) != caller:
            return None
        return dep

    def seq(self) -> int:
        """The acceptance order of the request being decided (its log row)."""
        return len(self.log)

    def accepted_until(self, dep_id: str, adv_id: str, day: int):
        """The highest until among the acceptances covering `day`, or None."""
        best = None
        for start, until in self.acceptances.get((dep_id, adv_id), ()):
            if start <= day <= until and (best is None or until > best):
                best = until
        return best

    def exposure_json(self, dep: Deployment, adv_id: str, exposure: Exposure,
                      day=None, view=None) -> dict:
        """An open exposure now, or (with `day`) as it stood at the end of that day; `view`
        is a known view (packages, parsed, cut) for reads with `known`."""
        adv = self.advisories[adv_id]
        read = self.highest_day if day is None else day
        if view is not None:
            packages, parsed, cut = view
            exploited = adv.exploited_day is not None and adv.exploited_seq < cut and \
                adv.exploited_day <= day
        elif day is None:
            packages, parsed = dep.packages, dep.parsed
            exploited = adv.exploited_day is not None
        else:
            _crit, _windows, packages, parsed, _scan = dep.as_of(day)
            exploited = adv.exploited_day is not None and adv.exploited_day <= day
        fix_by = exposure.fix_by_at(read)
        accepted = self.accepted_until(dep.deployment_id, adv_id, read)
        return {
            "deployment_id": dep.deployment_id,
            "advisory_id": adv_id,
            "ecosystem": adv.ecosystem,
            "package": adv.name,
            "version": packages[adv.key],
            "via": self.via(dep, packages, parsed)[adv.key],
            "opened_day": exposure.opened_day,
            "fix_by": fix_by,
            "exploited": exploited,
            "overdue": accepted is None and read > fix_by,
            "accepted_until": accepted,
        }

    def via(self, dep: Deployment, packages: dict, parsed: dict) -> dict:
        """{package: names of the top-level packages that reach it} for what the deployment
        runs in `packages` (stage-3 "Top-level packages"). Requirements are edges only between
        packages it runs, whatever the required range; cycles end the walk. Cached for the
        deployment's current scan (releases, and so requirements, never change)."""
        held = dep._via  # pylint: disable=protected-access
        if held is not None and held[0] is packages:
            return held[1]
        edges = {}
        required = set()
        for package, key in parsed.items():
            ecosystem = package[0]
            targets = [(ecosystem, name) for name, _low, _high in self.requires.get((package, key), ())
                       if (ecosystem, name) in parsed]
            edges[package] = targets
            required.update(targets)
        reached = {package: [] for package in parsed}
        for root in sorted(p for p in parsed if p not in required):
            seen, stack = {root}, [root]
            while stack:
                package = stack.pop()
                reached[package].append(root[1])
                for target in edges[package]:
                    if target not in seen:
                        seen.add(target)
                        stack.append(target)
        found = {package: sorted(names) for package, names in reached.items()}
        if packages is dep.packages:
            dep._via = (packages, found)  # pylint: disable=protected-access
        return found

    def package_index(self, package) -> "PackageIndex":
        """Release/advisory index of a package, rebuilt when the package changes."""
        version = self.pkg_version.get(package, 0)
        index = self._packages.get(package)
        if index is None or index.version != version:
            index = PackageIndex(self, package, version)
            self._packages[package] = index
        return index

    def closing_version(self, adv: Advisory, running):
        """The oldest release newer than `running`, not yanked, outside every range of `adv`."""
        return self.package_index(adv.key).closing(adv.advisory_id, running)

    def past_summary(self, day: int, encode) -> bytes:
        """The summary answer as it stood at the end of `day` < highest_day. Kept until a late
        scan or a late exploit flag rewrites the days from its own on."""
        found = self.past_summaries.get(day)
        if found is None:
            for past, summary in self._sweep().items():
                self.past_summaries[past] = encode(summary)
            self.past_through = self.highest_day
            found = self.past_summaries[day]
        return found

    def rewrite_from(self, day: int):
        """Days from `day` on read differently now: drop their kept summaries."""
        if day < self.past_through:
            for past in range(day, self.past_through):
                self.past_summaries.pop(past, None)
            self.past_through = day

    def _sweep(self) -> dict:
        """The summaries of every day from past_through to highest_day - 1, in one pass over
        the exposure intervals: each interval adds its weight to the days it was open, in
        pieces between the days its weight changes (exploited from exploited_day, the
        deployment's criticality, the advisory's severity, acceptances, and overdue from
        fix_by + 1 for the severity of the piece), through difference arrays."""
        low, high = self.past_through, self.highest_day - 1
        if low > high:
            return {}
        size = high - low + 2
        count, overdue, exploited, risk = [0] * size, [0] * size, [0] * size, [0] * size
        acceptances = self.acceptances
        for dep_id, intervals in self.intervals.items():
            dep = self.deployments[dep_id]
            history, history_days = dep.history, dep.history_days
            change_days, crits = [], []
            for at, entry in zip(history_days, history):
                if not crits or entry[0] != crits[-1]:
                    change_days.append(at)
                    crits.append(entry[0])
            steady = len(crits) == 1
            for exposure in intervals:
                start = exposure.opened_day if exposure.opened_day > low else low
                closed = exposure.closed_day
                end = high if closed is None or closed - 1 > high else closed - 1
                if start > end:
                    continue
                adv = exposure.adv
                flagged = adv.exploited_day
                accepted = acceptances.get((dep_id, adv.advisory_id), ())
                cuts = {start, end + 1}
                if flagged is not None and start < flagged <= end:
                    cuts.add(flagged)
                if not steady:
                    cuts.update(d for d in change_days if start < d <= end)
                if len(adv.versions) > 1:
                    cuts.update(d for d in adv.version_days if start < d <= end)
                for begin, until in accepted:
                    if start < begin <= end:
                        cuts.add(begin)
                    if start < until + 1 <= end:
                        cuts.add(until + 1)
                cuts = sorted(cuts)
                pieces = []
                for first, after in zip(cuts, cuts[1:]):
                    late = exposure.opened_day + fix_by_delta(adv.severity_at(first)) + 1
                    if first < late < after:
                        pieces += [(first, late), (late, after)]
                    else:
                        pieces.append((first, after))
                for first, after in pieces:
                    severity = adv.severity_at(first)
                    crit = crits[0] if steady else crits[bisect.bisect_right(change_days, first) - 1]
                    weight = crit * severity
                    i, j = first - low, after - low
                    if flagged is not None and flagged <= first:
                        weight *= 10
                        exploited[i] += 1
                        exploited[j] -= 1
                    if any(b <= first <= u for b, u in accepted):
                        weight = 0
                    elif first > exposure.opened_day + fix_by_delta(severity):
                        weight *= 5
                        overdue[i] += 1
                        overdue[j] -= 1
                    count[i] += 1
                    count[j] -= 1
                    risk[i] += weight
                    risk[j] -= weight
        out = {}
        totals = [0, 0, 0, 0]
        for offset in range(size - 1):
            totals[0] += count[offset]
            totals[1] += overdue[offset]
            totals[2] += exploited[offset]
            totals[3] += risk[offset]
            out[low + offset] = {"day": low + offset, "open_exposures": totals[0],
                                 "overdue": totals[1], "exploited_open": totals[2],
                                 "risk": totals[3]}
        return out

    def open_as_of(self, dep_id: str, day: int, ecosystem=None) -> dict:
        """{advisory id: Exposure} of the deployment open at the end of `day` (only those of
        `ecosystem` when given)."""
        intervals = self.intervals.get(dep_id) if ecosystem is None else \
            self.intervals_eco.get((dep_id, ecosystem))
        if not intervals or intervals[0].opened_day > day:     # opened in day order
            return {}
        return {e.advisory_id: e for e in intervals if e.open_at(day)}

    def weigh(self, dep_id, crit, adv, exposure, day, exploited) -> tuple:
        """(weight, overdue) of an exposure open at the end of `day`."""
        severity = adv.severity_at(day)
        weight = crit * severity
        if exploited:
            weight *= 10
        if self.accepted_until(dep_id, adv.advisory_id, day) is not None:
            return 0, False
        if day > exposure.opened_day + fix_by_delta(severity):
            return weight * 5, True
        return weight, False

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
                flagged = adv.exploited_day is not None
                exploited += flagged
                weight, late = self.weigh(dep_id, crit, adv, exposure, day,
                                          flagged and adv.exploited_day <= day)
                overdue += late
                count += 1
                risk += weight
        return {"day": day, "open_exposures": count, "overdue": overdue,
                "exploited_open": exploited, "risk": risk}

    # ---------- reading what was known (stage 4) ----------

    def known_cut(self, known: int):
        """The acceptance order of the first request with a day above `known`, or None."""
        at = bisect.bisect_right(self.raise_days, known)
        return self.raise_seqs[at] if at < len(self.raise_days) else None

    def known_affected(self, day: int, cut: int) -> set:
        """The deployments that read differently at the end of `day` as known before request
        `cut`: those with a scan dated `day` or earlier accepted from `cut` on (such a scan
        was dated before the highest day when it came, so it is in late_scans)."""
        at = bisect.bisect_left(self.late_scans, (cut,))
        return {dep_id for _seq, dated, dep_id in self.late_scans[at:] if dated <= day}

    def known_open(self, dep: Deployment, day: int, cut: int, ecosystem=None, affected=None):
        """({advisory id: Exposure} open at the end of `day`, view) as known before request
        `cut`: only an affected deployment (see known_affected) is re-derived."""
        if affected is None:
            affected = self.known_affected(day, cut)
        if dep.deployment_id not in affected:
            _c, _w, packages, parsed, _s = dep.as_of(day)
            return self.open_as_of(dep.deployment_id, day, ecosystem), (packages, parsed, cut)
        scans = [s for s in dep.scans if s[1] < cut]
        packages, parsed = {}, {}
        for scan in scans:
            if scan[0] > day:
                break
            packages, parsed = scan[2], scan[3]
        found = {}
        for key in parsed:
            if ecosystem is not None and key[0] != ecosystem:
                continue
            for adv_id in self.advs_by_package.get(key, ()):
                for exposure in self.walk(scans, self.advisories[adv_id], cut):
                    if exposure.open_at(day):
                        found[adv_id] = exposure
        return found, (packages, parsed, cut)

    def _known_moved(self, dep: Deployment, day: int, cut: int) -> list:
        """The advisories whose pair with `dep` can read differently at `day` as known before
        request `cut`: those on a package whose version a left-out scan (accepted from `cut`
        on, dated `day` or earlier) changed from the scan just before it. Leaving out scans
        that change nothing of a package leaves its versions the same in both views."""
        keys = set()
        for at, scan in enumerate(dep.scans):
            if scan[1] >= cut and scan[0] <= day:
                before = dep.scans[at - 1][3] if at else {}
                keys.update(k for k in set(scan[3]) | set(before)
                            if scan[3].get(k) != before.get(k))
        return sorted({a for key in keys for a in self.advs_by_package.get(key, ())})

    def _tally(self, totals, sign, dep_id, crit, found, day, cut):
        """Add (sign 1) or take away (-1) these open exposures' part of a summary."""
        for exposure in found:
            adv = exposure.adv
            flagged = adv.exploited_day is not None and adv.exploited_day <= day and \
                (cut is None or adv.exploited_seq < cut)
            weight, late = self.weigh(dep_id, crit, adv, exposure, day, flagged)
            totals[0] += sign
            totals[1] += sign * late
            totals[2] += sign * flagged
            totals[3] += sign * weight

    def known_summary(self, day: int, cut: int, encode) -> bytes:
        """The summary of `day` < highest_day as known before request `cut`: the summary of
        the day as known now, with what differs taken back: the pairs a left-out scan can
        move, and exposures of advisories flagged from `cut` on."""
        held = self.known_cache.get((day, cut))
        if held is None:
            now = json.loads(self.past_summary(day, encode))
            totals = [now["open_exposures"], now["overdue"], now["exploited_open"], now["risk"]]
            affected = self.known_affected(day, cut)
            moved = {}      # deployment id -> advisories re-walked for it
            for dep_id in sorted(affected):
                dep = self.deployments[dep_id]
                crit = dep.as_of(day)[0]
                pairs = self.pairs.get(dep_id, {})
                kept = [scan for scan in dep.scans if scan[1] < cut]
                moved[dep_id] = set(self._known_moved(dep, day, cut))
                for adv_id in sorted(moved[dep_id]):
                    adv = self.advisories[adv_id]
                    now = [e for e in pairs.get(adv_id, ()) if e.open_at(day)]
                    then = [e for e in self.walk(kept, adv, cut) if e.open_at(day)]
                    self._tally(totals, -1, dep_id, crit, now, day, None)
                    self._tally(totals, 1, dep_id, crit, then, day, cut)
            at = bisect.bisect_left(self.flag_seqs, (cut,))
            for _seq, adv_id in self.flag_seqs[at:]:
                adv = self.advisories[adv_id]
                if adv.exploited_day > day:
                    continue
                for dep_id in sorted(self.deps_ever.get(adv.key, ())):
                    if adv_id in moved.get(dep_id, ()):
                        continue        # re-walked above, with the flag as known
                    exposure = next((e for e in self.pairs.get(dep_id, {}).get(adv_id, ())
                                     if e.open_at(day)), None)
                    if exposure is not None:
                        crit = self.deployments[dep_id].as_of(day)[0]
                        self._tally(totals, -1, dep_id, crit, [exposure], day, None)
                        self._tally(totals, 1, dep_id, crit, [exposure], day, cut)
            held = encode({"day": day, "open_exposures": totals[0], "overdue": totals[1],
                           "exploited_open": totals[2], "risk": totals[3]})
            self.known_cache[(day, cut)] = held
        return held

    # ---------- mutations ----------

    def add_release(self, package, version_key, text: str, day: int, requires=(),
                    requires_json=()):
        bisect.insort(self.release_versions.setdefault(package, []), version_key)
        if requires:
            self.requires[(package, version_key)] = list(requires)
            for name, low, high in requires:
                bounds = self.bounds_on.setdefault((package[0], name), [])
                for bound in (low, high):
                    if bound is not None:
                        at = bisect.bisect_left(bounds, bound)
                        if at == len(bounds) or bounds[at] != bound:
                            bounds.insert(at, bound)
        self.requires_json[(package, version_key)] = list(requires_json)
        self.release_text[(package, version_key)] = text
        self.release_day[(package, version_key)] = day
        self._bump_package(package)

    def yank(self, package, version_key, day: int):
        self.yanked[(package, version_key)] = day
        self.yank_texts.append(canonical([package[0], package[1],
                                          self.release_text[(package, version_key)], day]))
        self._bump_package(package)

    def freeze(self, dep_id: str, start: int, until: int, day: int):
        self.freezes.setdefault(dep_id, Freezes()).add(start, until)
        self.freeze_texts.append(canonical([dep_id, start, until, day]))
        self._bump_deployment(dep_id)

    # Stage 4 "Exposures over time": an exposure of a deployment to an advisory is derived
    # from their moments alone, so each change re-derives only the pairs it can touch.

    @staticmethod
    def walk(scans, adv: Advisory, cut=None) -> list:
        """The intervals of one (deployment, advisory) pair from the deployment's scans and the
        advisory's versions in moment order (only those accepted before `cut` when given).
        An interval opened and closed within one day is never seen at a day's end: left out."""
        key = adv.key
        events = [(s[0], s[1], 0, s[3].get(key)) for s in scans if cut is None or s[1] < cut]
        events += [(v[0], v[1], 1, v[2]) for v in adv.versions if cut is None or v[1] < cut]
        events.sort(key=lambda e: (e[0], e[1]))
        running, ranges, current, out = None, None, None, []
        for day, _seq, kind, value in events:
            if kind == 0:
                running = value
            else:
                ranges = value
            holds = running is not None and ranges is not None and in_ranges(ranges, running)
            if holds and current is None:
                current = Exposure(day, adv)
            elif not holds and current is not None:
                current.closed_day = day
                if current.opened_day < day:
                    out.append(current)
                current = None
        if current is not None:
            out.append(current)
        return out

    def _rederive(self, dep: Deployment, adv_ids):
        """Re-derive the pairs of `dep` with these advisories."""
        changed = False
        for adv_id in adv_ids:
            adv = self.advisories[adv_id]
            changed |= self._replace_pair(dep.deployment_id, adv, self.walk(dep.scans, adv))
        if changed:
            self._bump_deployment(dep.deployment_id)

    def _replace_pair(self, dep_id: str, adv: Advisory, found: list) -> bool:
        """Put the newly derived intervals of one pair in place of the old ones: the common
        prefix is kept, only the differing tail leaves and enters the deployment's sorted
        interval lists (no re-sort). Returns whether anything changed."""
        adv_id = adv.advisory_id
        pairs = self.pairs.setdefault(dep_id, {})
        old = pairs.get(adv_id, ())
        same = 0
        while same < len(old) and same < len(found) and \
                old[same].opened_day == found[same].opened_day and \
                old[same].closed_day == found[same].closed_day:
            same += 1
        if same == len(old) == len(found):
            return False
        gone, new = old[same:], found[same:]
        merged = list(old[:same]) + new
        if merged:
            pairs[adv_id] = merged
        else:
            pairs.pop(adv_id, None)
        order = lambda e: (e.opened_day, e.advisory_id)  # noqa: E731
        for lists, key in ((self.intervals, dep_id), (self.intervals_eco, (dep_id, adv.ecosystem))):
            held = lists.setdefault(key, [])
            for exposure in gone:
                held.remove(exposure)
            for exposure in new:
                bisect.insort(held, exposure, key=order)
        current = self.exposures.setdefault(dep_id, {})
        if merged and merged[-1].closed_day is None:
            current[adv_id] = merged[-1]
        else:
            current.pop(adv_id, None)
        return True

    def _advisory_moved(self, adv: Advisory, ranges_moved=True):
        """The advisory has a new version. New ranges (or a withdrawal, or publication)
        re-derive its pair on every deployment that ran its package; a new severity alone
        changes no interval, only the fix_by of its open exposures."""
        self._bump_package(adv.key)
        adv_id = adv.advisory_id
        for dep_id in self.deps_ever.get(adv.key, ()):
            changed = ranges_moved and self._replace_pair(
                dep_id, adv, self.walk(self.deployments[dep_id].scans, adv))
            if changed or adv_id in self.exposures.get(dep_id, ()):
                self._bump_deployment(dep_id)

    def publish(self, adv: Advisory):
        """A new advisory opens exposures on every deployment already running an affected version."""
        self.advisories[adv.advisory_id] = adv
        self.advs_by_package.setdefault(adv.key, []).append(adv.advisory_id)
        adv.mark(adv.published_day, self.seq())
        self._advisory_moved(adv)

    def amend(self, adv: Advisory, day: int, ranges_json, severity):
        adv.amend(day, self.seq(), ranges_json, severity)
        self._advisory_moved(adv, ranges_json is not None)

    def withdraw(self, adv: Advisory, day: int):
        adv.withdraw(day, self.seq())
        self._advisory_moved(adv)

    def flag_exploited(self, adv: Advisory, day: int):
        """`day` is the day it has been exploited from (stage 4: `since`, maybe in the past)."""
        adv.exploited_day = day
        adv.exploited_seq = self.seq()
        self.flag_seqs.append((adv.exploited_seq, adv.advisory_id))
        self._bump_package(adv.key)
        for dep_id in self.deps_ever.get(adv.key, ()):
            self._bump_deployment(dep_id)
        self.rewrite_from(day)

    def accept(self, dep_id: str, adv_id: str, start: int, until: int):
        self.acceptances.setdefault((dep_id, adv_id), []).append((start, until))
        self.acceptance_texts.append(canonical([dep_id, adv_id, start, until]))
        self._bump_deployment(dep_id)

    @contextlib.contextmanager
    def hiding_accepted(self, day: int):
        """Within: every open exposure accepted on `day` is left off `exposures` (stage-4 rule
        4 and the starting policy do not count it); put back after."""
        hidden = []
        for (dep_id, adv_id), _spans in self.acceptances.items():
            held = self.exposures.get(dep_id)
            if held and adv_id in held and self.accepted_until(dep_id, adv_id, day) is not None:
                hidden.append((dep_id, adv_id, held.pop(adv_id)))
                self._bump_deployment(dep_id)
        try:
            yield
        finally:
            for dep_id, adv_id, exposure in hidden:
                self.exposures[dep_id][adv_id] = exposure
                self._bump_deployment(dep_id)

    def scan(self, dep: Deployment, packages: dict, day: int):
        """The scan is what the deployment runs from its moment until its next later scan
        (stage-4 "Late scans"); exposures follow rule 2 by moment. An exposure that keeps
        holding stays open, with `version` showing the new text."""
        seq = self.seq()
        if day < self.highest_day:
            self.late_scans.append((seq, day, dep.deployment_id))
        parsed = {key: order_key(key[0], text) for key, text in packages.items()}
        entry = (day, seq, dict(packages), parsed)
        at = bisect.bisect_right(dep.scans, (day, seq + 1))
        before = dep.scans[at - 1][3] if at else {}
        dep.scans.insert(at, entry)
        dep_id = dep.deployment_id
        for key in parsed:
            self.deps_ever.setdefault(key, set()).add(dep_id)
        if at == len(dep.scans) - 1:            # the newest: what the deployment runs now
            for key in dep.packages:
                if key not in packages:
                    self.deps_by_package[key].discard(dep_id)
            for key in packages:
                self.deps_by_package.setdefault(key, set()).add(dep_id)
            dep.packages, dep.parsed = entry[2], entry[3]
        dep.last_scan_day = dep.scans[-1][0]
        moved = [key for key in set(before) | set(parsed) if before.get(key) != parsed.get(key)]
        self._rederive(dep, [a for key in moved for a in self.advs_by_package.get(key, ())])
        self._bump_deployment(dep_id)
        if day >= dep.history_days[-1]:
            dep.remember(day)
        else:
            dep.rebuild_history()
        self.rewrite_from(day)

    def change(self, dep: Deployment, criticality, windows, day: int):
        self.change_texts.append(canonical([dep.deployment_id, day, criticality,
                                            None if windows is None else list(windows)]))
        if criticality is not None:
            dep.criticality = criticality
        if windows is not None:
            dep.windows = list(windows)
        dep.changes.append((day, self.seq(), criticality,
                            None if windows is None else list(windows)))
        dep.remember(day)
        self._bump_deployment(dep.deployment_id)

    def add_plan(self, day: int):
        self.plans[day] = None     # the request is filled in when its answer is recorded


class PackageIndex:
    """For one package, the releases a plan may move to (released and not yanked) and its
    advisories. Each advisory's ranges become merged spans of those releases' positions, found
    by bisect, so building costs O(advisories x ranges + releases):

    - `closing(adv, running)`: the oldest such release newer than `running` outside the
      advisory; `holds(adv, i)` and `inside(version)` answer from the spans;
    - `clean`: the allowed releases outside every advisory, oldest first.
    """
    __slots__ = ("version", "releases", "spans", "clean", "_inside")

    def __init__(self, state: "State", package, version: int):
        self.version = version
        releases = [r for r in state.release_versions.get(package, ())
                    if (package, r) not in state.yanked]
        self.releases = releases
        count = len(releases)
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
        cover = [0] * (count + 1)
        for merged in self.spans.values():
            for start, end in merged:
                cover[start] += 1
                cover[end] -= 1
        holding, clean = 0, []
        for position in range(count):
            holding += cover[position]
            if holding == 0:
                clean.append(releases[position])
        self.clean = clean      # allowed releases outside every advisory, oldest first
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
        """The advisories holding the (released, not yanked) `version`."""
        found = self._inside.get(version)
        if found is None:
            position = bisect.bisect_left(self.releases, version)
            found = frozenset(a for a in self.spans if self.holds(a, position))
            self._inside[version] = found
        return found
