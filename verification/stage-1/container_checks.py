#!/usr/bin/env python3
"""Checks that need the image itself: build, limits, kill without shutdown, restart, import into
another container, no network at run time.

    python3 container_checks.py ../../stage-1 [--skip-offline] [--rounds 3] [--env K=V ...]

Starts only containers named verifier-<pid>-* and removes exactly those on exit.
"""
import argparse
import atexit
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import lib  # noqa: E402
from lib import FEED, OPS, SCAN, T1, T2, adv_body, expect, eq, fleet, rng, want  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("stage_dir")
ap.add_argument("--skip-offline", action="store_true")
ap.add_argument("--rounds", type=int, default=3)
ap.add_argument("--env", action="append", default=[])
ap.add_argument("--only", default="", help="after build and start, run only the checks whose name contains this")
args = ap.parse_args()

TAG = f"verifier-stage1-{os.getpid()}"
PREFIX = f"verifier-{os.getpid()}"
PORT = 9137
containers, networks = [], []


def docker(*a, timeout=600, ok=True):
    p = subprocess.run(["docker", *a], capture_output=True, text=True, timeout=timeout)
    if ok and p.returncode != 0:
        raise lib.Failure(f"docker {' '.join(a)}\n{(p.stdout + p.stderr)[-2500:]}")
    return p


@atexit.register
def cleanup():
    for c in containers:
        docker("rm", "-f", "-v", c, ok=False)
    for n in networks:
        docker("network", "rm", n, ok=False)
    docker("image", "rm", "-f", TAG, ok=False)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Service:
    def __init__(self, suffix, image=None, extra_env=()):
        self.name = f"{PREFIX}-{suffix}"
        self.host_port = free_port()
        self.url = f"http://127.0.0.1:{self.host_port}"
        containers.append(self.name)
        env = [x for kv in [*args.env, *extra_env] for x in ("-e", kv)]
        t0 = time.monotonic()
        docker("run", "-d", "--name", self.name, "--cpus", "2", "--memory", "3g", "-e", f"PORT={PORT}", *env,
               "-p", f"127.0.0.1:{self.host_port}:{PORT}", image or TAG)
        self.wait(t0)

    def wait(self, t0):
        while True:
            try:
                r = lib.request("GET", "/health", base=self.url, timeout=2)
                if r.status == 200 and isinstance(r.json, dict) and r.json.get("status") == "ok":
                    self.startup = time.monotonic() - t0
                    lib.BASE_URL = self.url
                    return
            except Exception:  # noqa: BLE001
                pass
            if time.monotonic() - t0 > 60:
                raise lib.Failure(f"R15 {self.name} not healthy within 60 s\n" + docker("logs", "--tail", "40", self.name, ok=False).stdout)
            time.sleep(0.2)

    def kill(self):
        docker("kill", "-s", "KILL", self.name)

    def start(self):
        t0 = time.monotonic()
        docker("start", self.name)
        self.wait(t0)

    def crash(self):
        self.kill()
        self.start()


results = []


SETUP = ("stage folder has", "docker build", "starts on a non-default")


def check(tags, name):
    def deco(fn):
        if args.only and args.only not in name and not name.startswith(SETUP):
            return fn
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


stage = pathlib.Path(args.stage_dir).resolve()


@check("R12", "stage folder has Dockerfile and RUN.md")
def _():
    for f in ["Dockerfile", "RUN.md"]:
        expect((stage / f).is_file(), f"{stage / f} is missing")


@check("R12,R14", "docker build")
def _():
    docker("build", "-t", TAG, str(stage), timeout=900)


if not all(results):
    sys.exit(1)

svc = None


@check("R13,R15,R30", "starts on a non-default $PORT under 2 vCPU / 3 GiB")
def _():
    global svc
    svc = Service("a")
    return f"healthy after {svc.startup:.1f}s"


if svc is None or not results[-1]:
    sys.exit(1)

recorded = []


def do(label, path, body, token, status):
    key = f"d-{label}"
    r = lib.request("POST", path, body, token=token, key=key)
    expect(r.status == status, f"setup {label}: {r!r}")
    recorded.append((label, path, body, token, key, r.status, r.json))


def view(feed=FEED, t1=T1):
    return {"summary": lib.summary(), "exposures": lib.all_exposures(),
            "deployments": [lib.deployment(d) for d in ["d1", "d2", "d3"]],
            "advisories": [want(lib.get(f"/advisories/{a}"), 200).json for a in ["A1", "A2"]],
            "team1": lib.all_exposures(t1), "team2": lib.all_exposures(T2)}


@check("R17,R84,R8,R46", "every answered write is still true after SIGKILL + restart")
def _():
    lib.reset()
    do("rel1", "/releases", {"package": "libz", "version": "1.0.0", "day": 1}, FEED, 201)
    do("rel2", "/releases", {"package": "libz", "version": "1.2.0", "day": 1}, FEED, 201)
    do("adv1", "/advisories", adv_body("A1", day=2), FEED, 201)
    do("adv2", "/advisories", adv_body("A2", ranges=[rng(None, None)], severity=95, day=2), FEED, 201)
    do("scan1", "/deployments/d1/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"}]}, SCAN, 200)
    do("scan3", "/deployments/d3/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.2.0"}]}, SCAN, 200)
    do("bad-scan", "/deployments/d2/scans", {"day": 4, "packages": [{"package": "libz", "version": "3.0.0"}]}, SCAN, 409)
    do("rel3", "/releases", {"package": "libz", "version": "3.0.0", "day": 5}, FEED, 201)
    do("flag", "/advisories/A1/exploited", {"day": 9}, FEED, 200)
    do("change", "/deployments/d1/changes", {"day": 10, "criticality": 5, "windows": [1, 4]}, OPS, 200)
    do("plan", "/plans", {"day": 15, "slots": 7}, OPS, 201)
    do("stale", "/plans", {"day": 3, "slots": 7}, OPS, 409)
    do("tok-feed", "/tokens", {"role": "feed", "token": "feed-2", "day": 15}, OPS, 200)
    before = view()
    svc.crash()           # no pause between the last answer and the kill
    eq(view(), before, "reads after the kill")
    want(lib.release("libz", "9.0.0", day=15, token=FEED), 401, "unauthenticated", "rotation survives the kill")
    for label, path, body, token, key, status, response in recorded:
        r = lib.request("POST", path, body, token="feed-2" if token == FEED else token, key=key)
        eq((r.status, r.json), (status, response), f"replay of {label} after the kill")
    want(lib.release("libz", "9.0.0", day=14, token="feed-2"), 409, "stale_time", "highest day survives")
    want(lib.plan(15, 1), 409, "already_planned", "plans survive")
    want(lib.rotate(FEED, day=15, role="scanner"), 409, "token_taken", "token history survives")
    return f"restart healthy after {svc.startup:.1f}s"


@check("R17,R84,R85,R9", "SIGKILL in the middle of 50 concurrent writers, several rounds")
def _():
    lib.reset()
    total = 0
    for rnd in range(args.rounds):
        acked, unacked, lock, stop = {}, set(), threading.Lock(), threading.Event()

        def worker(w):
            i = 0
            while not stop.is_set() and i < 400:
                v = f"{rnd}.{w}.{i}"
                i += 1
                try:
                    r = lib.release("burst", v, key=f"b-{v}")
                except Exception:  # noqa: BLE001  the kill cut this one off
                    with lock:
                        unacked.add(v)
                    return
                with lock:
                    acked[v] = (r.status, r.json)

        threads = [threading.Thread(target=worker, args=(w,)) for w in range(50)]
        for t in threads:
            t.start()
        time.sleep(0.8 + 0.7 * rnd)
        svc.kill()
        stop.set()
        for t in threads:
            t.join(30)
        svc.start()
        bad = [(v, a) for v, a in acked.items() if a[0] != 201]
        expect(not bad, f"round {rnd}: unexpected answers before the kill {bad[:3]}")
        expect(acked, f"round {rnd}: nothing was acknowledged before the kill; the run proves nothing")
        lost, differs = [], []
        for v, (status, body) in acked.items():
            r = lib.release("burst", v)            # a fresh key: is the release itself there?
            if (r.status, r.code) != (409, "already_released"):
                lost.append(f"{v}: acknowledged 201 before the kill, now {r!r}")
            r = lib.release("burst", v, key=f"b-{v}")
            if (r.status, r.json) != (status, body):
                differs.append(f"{v}: first {status} {body}, replay {r!r}")
        expect(not lost, f"round {rnd}: {len(lost)} of {len(acked)} acknowledged writes lost:\n      " + "\n      ".join(lost[:5]))
        expect(not differs, f"round {rnd}: {len(differs)} acknowledged keys do not replay:\n      " + "\n      ".join(differs[:5]))
        half = []
        for v in unacked:                           # executed once or not at all, and the retry settles it
            r = lib.release("burst", v, key=f"b-{v}")
            if r.status != 201:
                half.append(f"{v}: retry of an unanswered request got {r!r} (effect without its remembered response?)")
        expect(not half, f"round {rnd}:\n      " + "\n      ".join(half[:5]))
        total += len(acked)
    return f"{total} acknowledged writes checked over {args.rounds} kills"


@check("R17,R36", "SIGKILL right after a reset's 204")
def _():
    lib.reset()
    lib.releases("libz", "1.0.0", day=9)
    lib.reset(fleet([lib.dep("only", "t1", 4, [2])]))
    svc.crash()
    eq(lib.summary(), {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0}, "summary")
    want(lib.get("/deployments/only"), 200)
    want(lib.get("/deployments/d1"), 404, "not_found")


exported = {}


@check("R17,R87", "SIGKILL right after an import's 204")
def _():
    lib.reset()
    recorded.clear()
    do("rel1", "/releases", {"package": "libz", "version": "1.0.0", "day": 1}, FEED, 201)
    do("adv1", "/advisories", adv_body("A1", day=2), FEED, 201)
    do("adv2", "/advisories", adv_body("A2", ranges=[rng(None, None)], severity=95, day=2), FEED, 201)
    do("scan1", "/deployments/d1/scans", {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"}]}, SCAN, 200)
    do("plan", "/plans", {"day": 6, "slots": 7}, OPS, 201)
    exported["view"] = view()
    exported["doc"] = want(lib.request("GET", "/_test/export"), 200).json
    lib.reset(fleet([lib.dep("other", "t1")]))
    want(lib.request("POST", "/_test/import", exported["doc"]), 204)
    svc.crash()
    eq(view(), exported["view"], "imported state after the kill")
    for label, path, body, token, key, status, response in recorded:
        r = lib.request("POST", path, body, token=token, key=key)
        eq((r.status, r.json), (status, response), f"replay of {label} after import + kill")


@check("R87", "an export imports into another container of the same image")
def _():
    other = Service("b")
    try:
        want(lib.request("POST", "/_test/import", exported["doc"]), 204)
        eq(view(), exported["view"], "reads in the second container")
        for label, path, body, token, key, status, response in recorded:
            r = lib.request("POST", path, body, token=token, key=key)
            eq((r.status, r.json), (status, response), f"replay of {label} in the second container")
    finally:
        lib.BASE_URL = svc.url
        docker("rm", "-f", "-v", other.name, ok=False)


@check("R87,R17", "SIGKILL in the middle of an import leaves the old state or the new one, never a mix")
def _():
    deps = [lib.dep(f"d{i:03}", "t1", 1) for i in range(300)]
    lib.reset(fleet(deps))
    lib.releases("libz", "1.0.0")
    for i in range(40):
        want(lib.advisory(f"A{i:02}"), 201)
    for d in deps:
        want(lib.scan(d["deployment_id"], {"libz": "1.0.0"}), 200)

    def state():
        s = lib.summary()
        ids = [lib.get(f"/deployments/{d}").status for d in ["d000", "d299", "d1"]]
        return s, ids

    new_state = state()
    eq(new_state[0]["open_exposures"], 12000, "setup")
    big = want(lib.request("GET", "/_test/export"), 200).raw
    lib.reset()
    lib.releases("liby", "7.0.0", day=3)
    old_state = state()
    small = want(lib.request("GET", "/_test/export"), 200).raw
    seen = {"old": 0, "new": 0}
    for delay in [0.005, 0.02, 0.05, 0.1, 0.2, 0.4, 0.8, 1.6]:
        want(lib.request("POST", "/_test/import", raw=small), 204)
        answered = []

        def send():
            try:
                answered.append(lib.request("POST", "/_test/import", raw=big).status)
            except Exception:  # noqa: BLE001  cut off by the kill
                pass

        t = threading.Thread(target=send)
        t.start()
        time.sleep(delay)
        svc.kill()
        t.join(30)
        acked = answered == [204]
        svc.start()
        got = state()
        if got == new_state:
            seen["new"] += 1
        elif got == old_state:
            expect(not acked, f"kill after {delay}s: the import had answered 204 but the old state is back")
            seen["old"] += 1
        else:
            raise lib.Failure(f"kill after {delay}s: neither state. old {old_state}, new {new_state}, got {got}")
    return f"{seen['old']} times old, {seen['new']} times new"


@check("R87,R17", "SIGKILL during an in-flight reset leaves the old state or the new one, never a mix")
def _():
    import json as js
    teams = [{"team_id": "t1", "token": "tok-t1"}] + [{"team_id": f"big{i:02}", "token": f"big{i:02}-" + "x" * 500_000} for i in range(19)]
    big = js.dumps({"teams": teams, "deployments": [lib.dep(f"d{i:03}", "t1", 1) for i in range(300)],
                    "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS}).encode()
    head = (f"POST /_test/reset HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(big)}\r\n"
            "Connection: close\r\n\r\n").encode()

    def state():
        s = lib.summary()
        return (s["day"], s["open_exposures"], [lib.get(f"/deployments/{d}").status for d in ["d1", "d3", "d000", "d150", "d299"]])

    def old_world():
        lib.reset()
        lib.releases("libz", "1.0.0", day=3)
        want(lib.advisory("A1", day=3), 201)
        want(lib.scan("d1", {"libz": "1.0.0"}, day=3), 200)

    old_state = (3, 1, [200, 200, 404, 404, 404])
    new_state = (0, 0, [404, 404, 200, 200, 200])
    seen = {"unanswered, old": 0, "unanswered, new": 0, "answered, new": 0}
    # The whole body but its last byte is delivered first, so the reset's work starts with that byte.
    # A negative offset launches `docker kill` that long *before* the last byte; a positive one sends the
    # last byte first and launches the kill that long *after* it. `docker kill` itself takes over 100 ms,
    # so the sweep runs from well before the work to well after the commit. None: the byte is never sent.
    for offset in [None, -0.15, -0.12, -0.09, -0.06, -0.03, 0.0, 0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.30]:
        old_world()
        eq(state(), old_state, "setup")
        s = socket.create_connection(("127.0.0.1", svc.host_port), timeout=20)
        s.sendall(head + big[:-1])
        time.sleep(0.6)
        answer = b""

        def kill():
            return subprocess.Popen(["docker", "kill", "-s", "KILL", svc.name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        killer = None
        try:
            if offset is None:
                killer = kill()
                killer.wait(30)
            elif offset < 0:
                killer = kill()
                time.sleep(-offset)
                s.sendall(big[-1:])
            else:
                s.sendall(big[-1:])
                time.sleep(offset)
        except OSError:
            pass
        if killer is None:
            killer = kill()
        killer.wait(30)
        if offset is not None:
            try:                      # whatever the service managed to answer before it died
                while chunk := s.recv(4096):
                    answer += chunk
            except OSError:
                pass
        s.close()
        acked = answer.startswith(b"HTTP/1.1 204") or answer.startswith(b"HTTP/1.0 204")
        expect(acked or not answer.startswith(b"HTTP/"), f"unexpected answer to the reset: {answer[:300]!r}")
        svc.start()
        got = state()
        label = "answered" if acked else "unanswered"
        if got == new_state:
            expect(offset is not None, "the reset took effect although its body never fully arrived")
            seen[f"{label}, new"] += 1
        elif got == old_state:
            expect(not acked, f"kill at +{offset}s: the reset had answered 204 but the old state is back")
            seen["unanswered, old"] += 1
        else:
            raise lib.Failure(f"kill at +{offset}s ({label}): neither state. old {old_state}, new {new_state}, got {got}")
    expect(seen["unanswered, old"] and seen["answered, new"] + seen["unanswered, new"], f"the sweep never produced both outcomes: {seen}")
    return ", ".join(f"{v} x {k}" for k, v in seen.items())


@check("R88,R87", "an export imports into a second, independent build of the same folder")
def _():
    tag2 = TAG + "-rebuild"
    docker("build", "--no-cache", "-t", tag2, str(stage), timeout=900)
    other = None
    try:
        other = Service("rebuild", image=tag2)
        want(lib.request("POST", "/_test/import", exported["doc"]), 204)
        eq(view(), exported["view"], "reads in the container of the second build")
    finally:
        lib.BASE_URL = svc.url
        docker("rm", "-f", "-v", f"{PREFIX}-rebuild", ok=False)
        docker("image", "rm", "-f", tag2, ok=False)


@check("R90", "section 14 is selected by EXPOSURE_PLANNER=starting and by nothing a client sends")
def _():
    # 1.2.0 is the oldest release outside A1's range, so section 14 must pick it; 2.0.0 is newer and also closes it.
    def world():
        lib.reset()
        lib.releases("libz", "1.0.0", "1.2.0", "2.0.0")
        want(lib.advisory("A1"), 201)
        want(lib.scan("d1", {"libz": "1.0.0"}), 200)

    def upgrades(path="/plans", headers=None):
        r = lib.request("POST", path, {"day": 1, "slots": 5}, token=OPS, key=lib.newkey(), headers=headers or {})
        return want(r, 201).json["plan"]["upgrades"]

    world()
    default = upgrades()
    for label, path, headers in [("query planner=starting", "/plans?planner=starting", None),
                                 ("query EXPOSURE_PLANNER=starting", "/plans?EXPOSURE_PLANNER=starting", None),
                                 ("header X-Planner", "/plans", {"X-Planner": "starting"}),
                                 ("header Exposure-Planner", "/plans", {"Exposure-Planner": "starting"}),
                                 ("header EXPOSURE_PLANNER", "/plans", {"EXPOSURE_PLANNER": "starting"})]:
        world()
        eq(upgrades(path, headers), default, f"{label} changed the plan")
    world()
    for field in ["planner", "policy", "EXPOSURE_PLANNER"]:
        want(lib.post("/plans", {"day": 1, "slots": 5, field: "starting"}), 422, "validation_failed", f"body field {field}")
    notes = [f"default picks {[u['version'] for u in default]}"]
    for value in ["starting", "no-such-planner"]:
        name = f"{PREFIX}-planner"
        containers.append(name)
        other = None
        try:
            try:
                other = Service("planner", extra_env=[f"EXPOSURE_PLANNER={value}"])
            except lib.Failure as e:
                st = docker("inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name, ok=False).stdout.split()
                expect(value != "starting" and st[:1] == ["exited"] and st[1] != "0", f"EXPOSURE_PLANNER={value}: {e}")
                notes.append(f"{value}: refuses to start (exit {st[1]})")
                continue
            world()
            got = upgrades()
            if value == "starting":
                eq(got, [{"deployment_id": "d1", "package": "libz", "version": "1.2.0"}], "EXPOSURE_PLANNER=starting must give the section 14 plan")
                expect(default != got, "the default planner gives the same plan as section 14 here; cannot tell the default is the better planner")
            notes.append(f"{value}: picks {[u['version'] for u in got]}")
        finally:
            lib.BASE_URL = svc.url
            docker("rm", "-f", "-v", name, ok=False)
    return "; ".join(notes)


if not args.skip_offline:
    @check("R14", "the whole black-box suite on an --internal network (no outbound access)")
    def _():
        net = f"{PREFIX}-net"
        docker("network", "create", "--internal", net)
        networks.append(net)
        name = f"{PREFIX}-offline"
        containers.append(name)
        env = [x for kv in args.env for x in ("-e", kv)]
        docker("run", "-d", "--name", name, "--network", net, "--network-alias", "svc", "--cpus", "2", "--memory", "3g",
               "-e", f"PORT={PORT}", *env, TAG)
        client = f"{PREFIX}-client"
        containers.append(client)
        script = ("import time,urllib.request,sys,runpy\n"
                  "t0=time.time()\n"
                  "while True:\n"
                  "  try:\n"
                  f"    urllib.request.urlopen('http://svc:{PORT}/health',timeout=2); break\n"
                  "  except Exception as e:\n"
                  "    if time.time()-t0>60: sys.exit('not healthy within 60 s on the internal network: %r'%e)\n"
                  "    time.sleep(.3)\n"
                  "sys.argv=['/checks/run.py']; runpy.run_path('/checks/run.py',run_name='__main__')\n")
        p = docker("run", "--name", client, "--network", net, "-v", f"{here}:/checks:ro", "-e", "PYTHONDONTWRITEBYTECODE=1",
                   "-e", f"BASE_URL=http://svc:{PORT}", "python:3.12-alpine", "python", "-c", script, ok=False, timeout=900)
        out = p.stdout + p.stderr
        bad = [line for line in out.splitlines() if not line.startswith("ok ")]
        expect(p.returncode == 0, "\n".join(bad)[-3500:])
        return p.stdout.strip().splitlines()[-1]


print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if all(results) else 1)
