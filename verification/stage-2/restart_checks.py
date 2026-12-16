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


print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if results and all(results) else 1)
