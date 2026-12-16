#!/usr/bin/env python3
"""Stage-2 checks that need a kill, a restart or a second service: T25, T39, T24, and lead's condition on export format 3.

    python3 -B restart_checks.py ../../stage-2              # builds the image, containers at --cpus 2 --memory 3g
    python3 -B restart_checks.py ../../stage-2 --local      # the same checks against `python3 -m exposure` as plain processes

A kill is SIGKILL with no warning; a restart starts the same container (or the same data file) again.
"""
import argparse
import atexit
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import lib  # noqa: E402
import test_10_stage1_fixtures as fx  # noqa: E402
from lib import OPS, T1, dep, eq, expect, fleet, rng, want  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("stage_dir")
ap.add_argument("--local", action="store_true")
args = ap.parse_args()
stage = pathlib.Path(args.stage_dir).resolve()
TAG = f"verifier-s2-{os.getpid()}"
services = []


def docker(*a, ok=True, timeout=900):
    p = subprocess.run(["docker", *a], capture_output=True, text=True, timeout=timeout)
    if ok and p.returncode != 0:
        raise lib.Failure(f"docker {' '.join(a)}\n{(p.stdout + p.stderr)[-2000:]}")
    return p


class Service:
    def __init__(self, env=None):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.env = env or {}
        self.name = f"{TAG}-{len(services)}"
        self.proc = None
        services.append(self)
        if args.local:
            fd, self.data = tempfile.mkstemp(prefix="verifier-s2-", suffix=".db")
            os.close(fd)
            os.unlink(self.data)
            self._spawn()
        else:
            extra = [x for k, v in self.env.items() for x in ("-e", f"{k}={v}")]
            docker("run", "-d", "--name", self.name, "--cpus", "2", "--memory", "3g", "-e", "PORT=8080", *extra, "-p", f"127.0.0.1:{self.port}:8080", TAG)
        self.wait()

    def _spawn(self):
        self.proc = subprocess.Popen([sys.executable, "-B", "-m", "exposure"], cwd=stage, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     env={**os.environ, **self.env, "PORT": str(self.port), "EXPOSURE_DATA": self.data})

    def wait(self):
        t0 = time.monotonic()
        lib.BASE_URL = self.url
        while True:
            try:
                r = lib.request("GET", "/health", timeout=2)
                if r.status == 200 and isinstance(r.json, dict) and r.json.get("status") == "ok":
                    return
            except Exception:  # noqa: BLE001
                pass
            if time.monotonic() - t0 > 60:
                raise lib.Failure(f"{self.name} not healthy within 60 s")
            time.sleep(0.1)

    def use(self):
        lib.BASE_URL = self.url

    def crash(self):
        if args.local:
            self.proc.send_signal(signal.SIGKILL)          # the exact process this script started
            self.proc.wait()
            self._spawn()
        else:
            docker("kill", "-s", "KILL", self.name)
            docker("start", self.name)
        self.wait()

    def close(self):
        if args.local:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            for suffix in ["", "-wal", "-shm", "-journal"]:
                pathlib.Path(self.data + suffix).unlink(missing_ok=True)
        else:
            docker("rm", "-f", "-v", self.name, ok=False)


@atexit.register
def cleanup():
    for s in services:
        s.close()
    if not args.local:
        docker("image", "rm", "-f", TAG, ok=False)


if not args.local:
    docker("build", "-t", TAG, str(stage))

results = []


def check(tags, name):
    def deco(fn):
        t0 = time.monotonic()
        try:
            note = fn() or ""
        except Exception as e:  # noqa: BLE001
            results.append(False)
            print(f"FAIL [{tags}] {name}\n      {type(e).__name__}: {e}", flush=True)
        else:
            results.append(True)
            print(f"ok   [{tags}] {name}  ({time.monotonic() - t0:.1f}s) {note}", flush=True)
        return fn
    return deco


main = Service()


def same_bytes(label, first, again):
    eq((again.status, again.raw.decode("utf-8", "replace")), (first.status, first.raw.decode("utf-8", "replace")), f"{label}, byte for byte")


@check("T25,T39", "stage-1 export, stage-2 writes, kill, restart, re-export, import into a fresh service: both eras replay")
def _():
    main.use()
    rec = fx.load("mid")
    tok = rec["tokens"]
    team, team_token = next(iter(tok["teams"].items()))
    day = want(lib.get("/summary", tok["ops"]), 200).json["day"]
    did = None
    for x in want(lib.get("/exposures?limit=500", team_token), 200).json["exposures"]:
        did = x["deployment_id"]
        break
    expect(did, f"team {team} has no deployment with an exposure in mid.json")
    era2 = [("release", lambda: lib.release("zz-new", "2.0", day=day, token=tok["feed"], key="era2-release", eco="heron")),
            ("yank", lambda: lib.yank("zz-new", "2.0.0", day=day, token=tok["feed"], key="era2-yank", eco="heron")),
            ("freeze", lambda: lib.freeze(did, day + 5, day + 9, day=day, token=team_token, key="era2-freeze")),
            ("plan", lambda: lib.plan(day + 1, 4, token=tok["ops"], key="era2-plan"))]
    first = {}
    for label, call in era2:
        first[label] = call()
        expect(first[label].status in (200, 201), f"stage-2 write {label}: {first[label]!r}")
    main.crash()
    fx.replay(rec, "after a kill and restart")
    for label, call in era2:
        same_bytes(f"stage-2 {label} after the kill", first[label], call())
    raw = want(lib.request("GET", "/_test/export", timeout=30), 200).raw
    fresh = Service()
    want(lib.request("POST", "/_test/import", raw=raw, timeout=60), 204, note="import of the re-export into a fresh service")
    fx.replay(rec, "in a fresh service, from the re-export")
    for label, call in era2:
        same_bytes(f"stage-2 {label} in the fresh service", first[label], call())
    fresh.close()
    main.use()


@check("T39,T22,T24,T40", "yanks and freezes hold after a kill")
def _():
    main.use()
    lib.reset(fleet([dep("d1"), dep("d2")]))
    lib.releases("libz", "1.0.0", "1.2.0", "1.3.0")
    want(lib.advisory("A1"), 201)
    for d in ["d1", "d2"]:
        want(lib.scan(d, {"libz": "1.0.0"}), 200)
    want(lib.yank("libz", "1.2.0"), 200)
    want(lib.freeze("d1", 1, 2 ** 70), 201)
    main.crash()
    want(lib.yank("libz", "1.2.0"), 409, "already_yanked")
    eq(want(lib.plan(2, 10), 201).json["plan"]["upgrades"], [{"deployment_id": "d2", "ecosystem": "plain", "package": "libz", "version": "1.3.0"}], "d1 is still frozen and 1.2.0 is still yanked")


@check("T26,T36", "a plan replays byte for byte after import into a service with another EXPOSURE_PLANNER, and after its kill")
def _():
    main.use()
    lib.reset(fleet([dep(f"d{i}") for i in range(1, 7)]))
    for eco in ["plain", "heron"]:
        lib.releases("libz", "1.0.0", "1.2.0", "2.0.0", eco=eco)
        want(lib.advisory(f"A-{eco}", ranges=[rng(None, "1.2.0")], eco=eco), 201)
    for i in range(1, 7):
        want(lib.scan(f"d{i}", {"libz": "1.0.0", "heron/libz": "1.0.0"}), 200)
    first = want(lib.plan(1, 4, key="kept"), 201)
    ups = first.json["plan"]["upgrades"]
    expect(ups, "the plan under test must hold upgrades")
    # make every re-planning give something else: yank what it chose, and freeze a deployment it upgrades
    for eco, package, version in sorted({(u["ecosystem"], u["package"], u["version"]) for u in ups}):
        want(lib.yank(package, version, day=1, eco=eco), 200)
    want(lib.freeze(ups[0]["deployment_id"], 1, 9, day=1), 201)
    same_bytes("in the exporting service, after the yanks and the freeze", first, lib.plan(1, 4, key="kept"))
    raw = want(lib.request("GET", "/_test/export", timeout=30), 200).raw
    for env in [{"EXPOSURE_PLANNER": "starting"}, {}]:
        other = Service(env)
        label = env.get("EXPOSURE_PLANNER", "default")
        want(lib.request("POST", "/_test/import", raw=raw, timeout=60), 204, note=f"import into a service with planner {label}")
        same_bytes(f"planner {label}, after the import", first, lib.plan(1, 4, key="kept"))
        other.crash()
        same_bytes(f"planner {label}, after the import and a kill", first, lib.plan(1, 4, key="kept"))
        other.close()
    main.use()


@check("T49,T36", "the starting policy picks the oldest closing version that still fits the slots")
def _():
    other = Service({"EXPOSURE_PLANNER": "starting"})
    lib.reset(fleet([dep("d1", crit=3), dep("d2", crit=3)]))
    lib.releases("libz", "0.9.0", "1.0.0", "2.0.0", "3.0.0", eco="wren")
    want(lib.advisory("A1", ranges=[rng("1.0.0", "1.0.1"), rng("2.0.0", "3.0.0")], severity=95, eco="wren"), 201)
    want(lib.advisory("A2", ranges=[rng("0.9.0", "1.0.0")], severity=50, eco="wren"), 201)
    want(lib.scan("d1", {"wren/libz": "1.0.0"}), 200)
    want(lib.scan("d2", {"wren/libz": "0.9.0"}), 200)
    for day, slots, expected in [(1, 1, {"d1": "3.0.0", "d2": "3.0.0"}), (2, 2, {"d1": "3.0.0", "d2": "1.0.0"})]:
        u = want(lib.plan(day, slots), 201).json["plan"]["upgrades"]
        eq({x["deployment_id"]: x["version"] for x in u}, expected, f"slots={slots}")
    other.close()
    main.use()


@check("T48,T39", "SIGKILL with yanks, freezes and plans in flight, and an export taken during them")
def _():
    main.use()
    n = 240
    ids = [f"d{i:03}" for i in range(n)]
    lib.reset(fleet([dep(d) for d in ids]))
    lib.releases("libz", "1.0.0", "1.2.0", day=1)
    lib.releases("many", *[f"1.0.{i}" for i in range(400)], day=1)
    want(lib.advisory("A1", day=1), 201)
    for d in ids:
        want(lib.scan(d, {"libz": "1.0.0"}, day=1), 200)
    sent, lock, stop = [], threading.Lock(), threading.Event()
    day = [1]
    exported = []

    def fire(kind, what, path, body, token):
        x = {"kind": kind, "what": what, "path": path, "body": body, "token": token, "key": lib.newkey(), "answer": None}
        with lock:
            sent.append(x)
        x["answer"] = lib.request("POST", path, body, token=token, key=x["key"])

    def guarded(f):
        def run():
            try:
                f()
            except (OSError, ConnectionError, lib.http.client.HTTPException):
                pass                                   # cut off by the kill
        return run

    def yanks():
        for i in range(400):
            if stop.is_set():
                return
            fire("yank", f"1.0.{i}", "/yanks", {"package": "many", "version": f"1.0.{i}", "day": day[0]}, lib.FEED)
            time.sleep(0.008)

    def freezes():
        for i, d in enumerate(ids):
            if stop.is_set():
                return
            fire("freeze", d, "/freezes", {"deployment_id": d, "from": 10_000_000 + i, "until": 10_000_000 + i, "day": day[0]}, OPS)
            time.sleep(0.012)

    def plans():
        for p in range(2, 500):
            if stop.is_set():
                return
            day[0] = p
            fire("plan", p, "/plans", {"day": p, "slots": 3}, OPS)
            time.sleep(0.06)

    def exports():
        while not stop.is_set():
            with lock:
                before = [x for x in sent if x["answer"] is not None]
            r = lib.request("GET", "/_test/export", timeout=30)
            if r.status == 200:
                exported.append((r.raw, before))
            time.sleep(0.25)

    ts = [threading.Thread(target=guarded(f)) for f in (yanks, freezes, plans, exports)]
    for t in ts:
        t.start()
    time.sleep(2.2)
    if args.local:
        main.proc.send_signal(signal.SIGKILL)
        main.proc.wait()
    else:
        docker("kill", "-s", "KILL", main.name)
    stop.set()
    for t in ts:
        t.join(30)
    if args.local:
        main._spawn()
    else:
        docker("start", main.name)
    main.wait()
    expect(exported, "no export completed before the kill")

    def judge(where, after_kill):
        wrong, kept = [], []
        for x in sent:
            probe = lib.request("POST", x["path"], {**x["body"], "day": 0}, token=x["token"], key=x["key"])
            if probe.code not in ("idempotency_key_reuse", "stale_time"):
                wrong.append(f"{x['kind']} {x['what']}: probe answered {probe!r}")
                continue
            x["remembered"] = probe.code == "idempotency_key_reuse"
            x["success"] = False
            if x["remembered"]:
                again = lib.request("POST", x["path"], x["body"], token=x["token"], key=x["key"])
                x["success"] = again.status in (200, 201)
                if after_kill and x["answer"] is not None and (again.status, again.raw) != (x["answer"].status, x["answer"].raw):
                    wrong.append(f"{x['kind']} {x['what']}: answered {x['answer']!r} before the kill, replays {again!r}")
            elif after_kill and x["answer"] is not None:
                wrong.append(f"{x['kind']} {x['what']}: answered {x['answer']!r} before the kill, and no response is remembered")
            kept.append(x)
        highest = max([1] + [x["body"]["day"] for x in kept if x["success"]])
        got = lib.summary()["day"]
        if got != highest:
            wrong.append(f"highest accepted day is {got}; the remembered successful responses say {highest}")
        for x in kept:
            if x["kind"] == "yank":
                r = lib.yank("many", x["what"], day=9_000_000)
                there = r.code == "already_yanked"
                if there != x["success"]:
                    wrong.append(f"yank of {x['what']}: {'yanked' if there else 'not yanked'}, but {'a success is' if x['success'] else 'no success is'} remembered")
        for x in kept:
            if x["kind"] == "freeze":
                r = lib.plan(x["body"]["from"], 1000)
                if r.status != 201:
                    wrong.append(f"probe plan for {x['what']}: {r!r}")
                    continue
                there = x["what"] not in {u["deployment_id"] for u in r.json["plan"]["upgrades"]}
                if there != x["success"]:
                    wrong.append(f"freeze of {x['what']}: {'frozen' if there else 'not frozen'}, but {'a success is' if x['success'] else 'no success is'} remembered")
        expect(not wrong, f"{where}: {len(wrong)} problems:\n      " + "\n      ".join(wrong[:8]))
        return sum(x["success"] for x in kept)

    total = judge("after the kill", after_kill=True)
    raw, _ = exported[-1]
    fresh = Service()
    want(lib.request("POST", "/_test/import", raw=raw, timeout=60), 204, note="import of the export taken while the writes ran")
    inside = judge("in the export taken during the writes", after_kill=False)
    fresh.close()
    main.use()
    kinds = {k: sum(x["kind"] == k for x in sent) for k in ("yank", "freeze", "plan")}
    expect(total and all(kinds.values()), f"too little was in flight: {kinds}")
    return f"{kinds} sent, {total} effects kept after the kill, {inside} in the mid-run export"


@check("T53,T25", "a stage-1 export with day 2^70, a rotated token in non-ASCII and a non-ASCII key replays exactly")
def _():
    big = 2 ** 70
    token = "t\u00f6k\u00e9n"
    with tempfile.TemporaryDirectory(prefix="verifier-s1-") as tmp:
        one = f"{TAG}-stage1"
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0))
            port = sk.getsockname()[1]
        proc = None
        repo = stage.parent
        try:
            if args.local:
                proc = subprocess.Popen([sys.executable, "-B", "-m", "exposure"], cwd=repo / "stage-1", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        env={**os.environ, "PORT": str(port), "EXPOSURE_DATA": f"{tmp}/state.db"})
            else:
                tar = subprocess.run(["git", "-C", str(repo), "archive", "46d5a61", "stage-1"], capture_output=True, check=True)
                subprocess.run(["tar", "-x", "-C", tmp], input=tar.stdout, check=True)
                docker("build", "-t", one, f"{tmp}/stage-1")
                docker("run", "-d", "--name", one, "--cpus", "2", "--memory", "3g", "-e", "PORT=8080", "-p", f"127.0.0.1:{port}:8080", one)
            lib.BASE_URL = f"http://127.0.0.1:{port}"
            t0 = time.monotonic()
            while True:
                try:
                    if lib.request("GET", "/health", timeout=2).status == 200:
                        break
                except Exception:  # noqa: BLE001
                    pass
                expect(time.monotonic() - t0 < 60, "the stage-1 service did not become healthy")
                time.sleep(0.2)
            lib.reset(fleet([dep("d1")]))
            calls = []

            def send(path, body, tok, key, status):
                headers = {"Authorization": b"Bearer " + tok.encode("utf-8"), "Idempotency-Key": key.encode("utf-8")}
                r = lib.request("POST", path, body, headers=headers)
                expect(r.status == status, f"stage 1, {path} {body}: {r!r}")
                calls.append((path, body, headers, r.status, r.raw))

            send("/tokens", {"role": "feed", "token": token, "day": 1}, OPS, "rotate", 200)
            send("/releases", {"package": "libz", "version": "1.0.0", "day": 1}, token, "cl\u00e9-\u9375", 201)
            send("/releases", {"package": "libz", "version": "1.2.0", "day": 1}, token, "second", 201)
            send("/deployments/d1/scans", {"day": 2, "packages": [{"package": "libz", "version": "1.0.0"}]}, lib.SCAN, "scan", 200)
            send("/advisories", {"advisory_id": "A1", "package": "libz", "ranges": [rng("1.0.0", "1.2.0")], "severity": 95, "likelihood": 10, "day": big}, token, "advisory", 201)
            send("/plans", {"day": big, "slots": 3}, OPS, "plan", 201)
            raw = want(lib.request("GET", "/_test/export", timeout=30), 200).raw
        finally:
            if proc:
                proc.kill()
                proc.wait()
            elif not args.local:
                docker("rm", "-f", "-v", one, ok=False)
                docker("image", "rm", "-f", one, ok=False)
    main.use()
    want(lib.request("POST", "/_test/import", raw=raw, timeout=60), 204, note="import of the stage-1 export")
    wrong = []
    for path, body, headers, status, answer in calls:
        r = lib.request("POST", path, body, headers=headers)
        if (r.status, r.raw) != (status, answer):
            wrong.append(f"{path}: stage 1 sent {status} {answer[:200]!r}; stage 2 replays {r.status} {r.raw[:200]!r}")
    expect(not wrong, "\n      ".join(wrong))
    s_ = lib.summary()
    eq(s_["day"], big, "the highest day, exact")
    eq([(e["opened_day"], e["fix_by"]) for e in lib.all_exposures()], [(big, big + 7)], "the exposure opened on 2^70, exact")


print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if results and all(results) else 1)
