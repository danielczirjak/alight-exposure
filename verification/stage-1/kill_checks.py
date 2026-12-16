#!/usr/bin/env python3
"""Ledger lines that need a kill: R92 (after a kill), R93, R94, R100, R105 (after a restart), R115.

    python3 kill_checks.py ../../stage-1                 # builds the image, containers at --cpus 2 --memory 3g
    python3 kill_checks.py ../../stage-1 --local         # self-test against `python3 -m exposure` as a plain process

A kill is `docker restart --signal KILL` semantics: SIGKILL, then the same container is started again.
R100 runs scale.py --worst first, so run this alone on the machine (--skip-scale leaves it out).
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
import restored  # noqa: E402
from lib import FEED, OPS, SCAN, dep, eq, expect, fleet, rng, want  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("stage_dir")
ap.add_argument("--local", action="store_true")
ap.add_argument("--only", default="")
ap.add_argument("--skip-scale", action="store_true")
args = ap.parse_args()
stage = pathlib.Path(args.stage_dir).resolve()

TAG = f"verifier-kill-{os.getpid()}"
NAME = f"verifier-kill-{os.getpid()}-svc"


def docker(*a, ok=True, timeout=600):
    p = subprocess.run(["docker", *a], capture_output=True, text=True, timeout=timeout)
    if ok and p.returncode != 0:
        raise lib.Failure(f"docker {' '.join(a)}\n{(p.stdout + p.stderr)[-2000:]}")
    return p


class Service:
    def __init__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        lib.BASE_URL = f"http://127.0.0.1:{self.port}"
        self.proc = None
        t0 = time.monotonic()
        if args.local:
            self.data = tempfile.NamedTemporaryFile(prefix="verifier-kill-", suffix=".db", delete=False).name
            os.unlink(self.data)
            self._spawn()
        else:
            docker("build", "-t", TAG, str(stage), timeout=900)
            t0 = time.monotonic()
            docker("run", "-d", "--name", NAME, "--cpus", "2", "--memory", "3g", "-e", "PORT=8080", "-p", f"127.0.0.1:{self.port}:8080", TAG)
        self.wait(t0)

    def _spawn(self):
        self.proc = subprocess.Popen([sys.executable, "-B", "-m", "exposure"], cwd=stage, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     env={**os.environ, "PORT": str(self.port), "EXPOSURE_DATA": self.data})

    def wait(self, t0):
        while True:
            try:
                r = lib.request("GET", "/health", timeout=2)
                if r.status == 200 and isinstance(r.json, dict) and r.json.get("status") == "ok":
                    self.startup = time.monotonic() - t0
                    return
            except Exception:  # noqa: BLE001
                pass
            if time.monotonic() - t0 > 60:
                raise lib.Failure("not healthy within 60 s of start")
            time.sleep(0.05)

    def kill(self):
        if args.local:
            self.proc.send_signal(signal.SIGKILL)   # the exact process this script started
            self.proc.wait()
        else:
            docker("kill", "-s", "KILL", NAME)

    def start(self):
        t0 = time.monotonic()
        if args.local:
            self._spawn()
        else:
            docker("start", NAME)
        self.wait(t0)

    def crash(self):
        self.kill()
        self.start()

    def close(self):
        if args.local:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            for suffix in ["", "-wal", "-shm", "-journal"]:
                pathlib.Path(self.data + suffix).unlink(missing_ok=True)
        else:
            docker("rm", "-f", "-v", NAME, ok=False)
            docker("image", "rm", "-f", TAG, ok=False)


svc = Service()
atexit.register(svc.close)
results = []


def check(tags, name):
    def deco(fn):
        if args.only and args.only not in name:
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


def kill_under(workers, after):
    """Start the worker callables (each gets a stop Event), SIGKILL the service after `after` seconds, restart it."""
    stop = threading.Event()

    def guarded(w):
        try:
            w(stop)
        except (OSError, ConnectionError, lib.http.client.HTTPException):
            pass                                   # cut off by the kill

    ts = [threading.Thread(target=guarded, args=(w,)) for w in workers]
    for t in ts:
        t.start()
    time.sleep(after)
    svc.kill()
    stop.set()
    for t in ts:
        t.join(30)
    svc.start()


def remembered(path, body, token, key):
    """Is there a remembered response under `key`? Same key, same path, day 0: reuse if there is, stale_time if not.
    Needs the highest accepted day to be at least 1 and `body` to have been sent with a day of at least 1."""
    r = lib.post(path, {**body, "day": 0}, token, key)
    expect(r.code in ("idempotency_key_reuse", "stale_time"), f"probe of {key}: {r!r}")
    return r.code == "idempotency_key_reuse"


@check("R92,R84", "new work on imported state after a kill")
def _():
    raw, theirs, m = restored.exporter()
    lib.reset()
    want(lib.request("POST", "/_test/import", raw=raw), 204)
    svc.crash()
    restored.use(raw, theirs, m, "after an import and a kill")


@check("R93,R53", "kill during publications that each open 300 exposures")
def _():
    deps = [dep(f"d{i:03}") for i in range(300)]
    total = acked_total = lost_replies = 0
    for rnd, after in enumerate([0.15, 0.4, 0.9]):
        lib.reset(fleet(deps))
        lib.releases("libz", "1.0.0", day=1)
        for d in deps:
            want(lib.scan(d["deployment_id"], {"libz": "1.0.0"}, day=1), 200)
        sent, acked = {}, {}

        def writer(w, stop):
            for i in range(120):
                if stop.is_set():
                    return
                aid = f"R{rnd}-W{w}-{i}"
                body = lib.adv_body(aid, day=1)
                sent[aid] = body
                r = lib.post("/advisories", body, FEED, f"k-{aid}")
                acked[aid] = (r.status, r.json)
                time.sleep(0.03)

        kill_under([lambda s, w=w: writer(w, s) for w in range(5)], after)
        present = {a for a in sent if lib.get(f"/advisories/{a}").status == 200}
        for aid, body in sent.items():
            mem = remembered("/advisories", body, FEED, f"k-{aid}")
            expect(mem == (aid in present), f"{aid}: advisory {'present' if aid in present else 'absent'}, its remembered response {'present' if mem else 'absent'}")
        for aid, (status, response) in acked.items():
            expect(status == 201 and aid in present, f"{aid}: answered {status} before the kill, present after: {aid in present}")
            r = lib.post("/advisories", sent[aid], FEED, f"k-{aid}")
            eq((r.status, r.json), (status, response), f"{aid}: replay after the kill")
        eq(lib.summary()["open_exposures"], 300 * len(present), f"round {rnd}: every advisory that is there opened all 300 exposures, and no other")
        for d in ["d000", "d299"]:
            got = set()
            after_key = None
            while True:
                r = want(lib.get(f"/exposures?deployment_id={d}&limit=500" + (f"&after={after_key}" if after_key else "")), 200)
                got |= {e["advisory_id"] for e in r.json["exposures"]}
                if not r.json["has_more"]:
                    break
                after_key = f"{d}/{r.json['exposures'][-1]['advisory_id']}"
            eq(got, present, f"round {rnd}: {d} is exposed to exactly the advisories that are there")
        total += len(sent)
        acked_total += len(acked)
        lost_replies += len(present - set(acked))
    expect(acked_total, "nothing was acknowledged before any kill")
    return f"{total} sent, {acked_total} acknowledged, {lost_replies} committed without their reply arriving"


@check("R93,R59", "kill during scans that open and close exposures")
def _():
    deps = [dep(f"d{i:02}") for i in range(12)]
    checked = 0
    for after in [0.2, 0.55, 1.1]:
        lib.reset(fleet(deps))
        lib.releases("libz", "1.0.0", "1.2.0", day=1)
        for i in range(5):
            want(lib.advisory(f"A{i}", day=1), 201)
        acked = {d["deployment_id"]: [] for d in deps}
        inflight = {}

        def writer(did, stop):
            for i in range(400):
                if stop.is_set():
                    return
                v = "1.0.0" if i % 2 == 0 else "1.2.0"
                body = {"day": 1, "packages": [{"package": "libz", "version": v}]}
                key = f"k-{after}-{did}-{i}"
                inflight[did] = (key, body, v)
                r = lib.post(f"/deployments/{did}/scans", body, SCAN, key)
                expect(r.status == 200, repr(r))
                acked[did].append((key, body, v, r.json))
                del inflight[did]
                time.sleep(0.01)

        kill_under([lambda s, d=d["deployment_id"]: writer(d, s) for d in deps], after)
        opened = 0
        for did, done in acked.items():
            now = lib.deployment(did)
            running = now["packages"][0]["version"] if now["packages"] else None
            last = done[-1][2] if done else None
            if did in inflight:
                key, body, v = inflight[did]
                mem = remembered(f"/deployments/{did}/scans", body, SCAN, key)
                eq(running, v if mem else last, f"{did}: the unanswered scan to {v} is {'remembered' if mem else 'not remembered'}")
            else:
                eq(running, last, f"{did}: what it runs, against its last acknowledged scan")
            count = len(want(lib.get(f"/exposures?deployment_id={did}"), 200).json["exposures"])
            eq(count, 5 if running == "1.0.0" else 0, f"{did}: runs {running}; its exposures must match")
            opened += count
            for key, body, v, response in done[-3:]:
                r = lib.post(f"/deployments/{did}/scans", body, SCAN, key)
                eq((r.status, r.json), (200, response), f"{did}: replay of an acknowledged scan")
            checked += len(done)
        eq(lib.summary()["open_exposures"], opened, "summary against the per-deployment lists")
    expect(checked, "nothing was acknowledged before any kill")
    return f"{checked} acknowledged scans"


@check("R93,R46", "kill during token rotations")
def _():
    teams = [f"t{i:02}" for i in range(10)]
    checked = 0
    for after in [0.2, 0.6, 1.2]:
        body = fleet([dep(f"d-{t}", t) for t in teams], teams)
        lib.reset(body)
        lib.releases("libz", "1.0.0", day=1)
        acked = {t: [f"tok-{t}"] for t in teams}
        inflight = {}

        def writer(t, stop):
            for i in range(300):
                if stop.is_set():
                    return
                new = f"{t}-gen-{i}"
                req = {"team_id": t, "token": new, "day": 1}
                inflight[t] = (f"k-{after}-{new}", req)
                r = lib.post("/tokens", req, OPS, f"k-{after}-{new}")
                expect(r.status == 200, repr(r))
                acked[t].append(new)
                del inflight[t]
                time.sleep(0.01)

        kill_under([lambda s, t=t: writer(t, s) for t in teams], after)
        for t in teams:
            current = acked[t][-1]
            previous = acked[t][:-1]
            if t in inflight:
                key, req = inflight[t]
                if remembered("/tokens", req, OPS, key):
                    previous.append(current)
                    current = req["token"]
                else:
                    want(lib.get("/exposures", req["token"]), 401, "unauthenticated", f"{t}: a rotation that is not remembered must not have happened")
            want(lib.get("/exposures", current), 200, note=f"{t}: the token of the last committed rotation")
            for old in previous[-3:]:
                want(lib.get("/exposures", old), 401, "unauthenticated", f"{t}: a rotated-out token")
            if previous:
                want(lib.rotate(previous[-1], day=1, team_id=t), 409, "token_taken", f"{t}: history after the kill")
            checked += len(acked[t]) - 1
    expect(checked, "no rotation was acknowledged before any kill")
    return f"{checked} acknowledged rotations"


@check("R93,R74", "kill during plans")
def _():
    deps = [dep(f"d{i:03}") for i in range(120)]
    checked = 0
    for after in [0.25, 0.7, 1.3]:
        lib.reset(fleet(deps))
        lib.releases("libz", "1.0.0", "1.2.0", day=1)
        want(lib.advisory("A1", day=1), 201)
        for d in deps:
            want(lib.scan(d["deployment_id"], {"libz": "1.0.0"}, day=1), 200)
        acked, inflight = [], {}

        def writer(stop):
            for day in range(1, 2000):
                if stop.is_set():
                    return
                body = {"day": day, "slots": 1000}
                inflight["p"] = (f"k-{after}-{day}", body)
                r = lib.post("/plans", body, OPS, f"k-{after}-{day}")
                expect(r.status == 201, repr(r))
                acked.append((f"k-{after}-{day}", body, r.json))
                inflight.clear()
                time.sleep(0.01)

        kill_under([writer], after)
        for key, body, response in acked:
            r = lib.post("/plans", body, OPS, key)
            eq((r.status, r.json), (201, response), f"replay of the acknowledged plan for day {body['day']}")
        if acked:
            last = acked[-1][1]["day"]
            expect(lib.summary()["day"] >= last, "highest day is below an acknowledged plan's day")
        if "p" in inflight:
            key, body = inflight["p"]
            if body["day"] > 1:
                mem = remembered("/plans", body, OPS, key)
                highest = lib.summary()["day"]
                eq(highest, body["day"] if mem else body["day"] - 1, f"the unanswered plan for day {body['day']} is {'remembered' if mem else 'not remembered'}; highest accepted day")
                r = lib.plan(body["day"], 1000)
                if mem:
                    want(r, 409, "already_planned", "a plan whose response is remembered must exist")
                else:
                    want(r, 201, note="a plan whose response is not remembered must not exist")
        checked += len(acked)
    expect(checked, "no plan was acknowledged before any kill")
    return f"{checked} acknowledged plans"


@check("R94", "what any caller was told before the kill still holds after it")
def _():
    shown = refused = 0
    for rnd, after in enumerate([0.5, 1.0, 1.6]):
        lib.reset()
        lib.releases("seed", "1.0.0", day=1)
        seen_advisories, seen_releases = set(), set()
        current = {"i": 0}

        def publisher(stop):
            for i in range(100000):
                if stop.is_set():
                    return
                current["i"] = i
                lib.advisory(f"R{rnd}-{i}", day=1)

        def reader(stop):
            while not stop.is_set():
                aid = f"R{rnd}-{current['i']}"
                if lib.get(f"/advisories/{aid}").status == 200:
                    seen_advisories.add(aid)

        def second_key(stop):
            n = 0
            while not stop.is_set():
                v = f"{rnd}.0.{n}"
                n += 1
                gate = threading.Barrier(2)
                codes = []

                def one():
                    gate.wait()
                    try:
                        codes.append(lib.release("dup", v, day=1).code)
                    except (OSError, lib.http.client.HTTPException):
                        codes.append("cut")

                pair = [threading.Thread(target=one) for _ in range(2)]
                for t in pair:
                    t.start()
                for t in pair:
                    t.join()
                if "already_released" in codes:
                    seen_releases.add(v)
                if "cut" in codes:
                    return
                time.sleep(0.005)

        kill_under([publisher, reader, reader, second_key], after)
        for aid in seen_advisories:
            want(lib.get(f"/advisories/{aid}"), 200, note=f"a GET showed advisory {aid} before the kill")
        for v in seen_releases:
            want(lib.release("dup", v, day=1), 409, "already_released", f"a caller was told {v} was already released before the kill")
        shown += len(seen_advisories)
        refused += len(seen_releases)
    expect(shown and refused, f"too little was observed before the kills: {shown} GETs, {refused} already_released")
    return f"{shown} advisories shown by a GET and {refused} already_released answers, all still true"


@check("R105,R10,R17", "a huge day survives a kill exactly")
def _():
    day = 2 ** 70 + 1
    lib.reset()
    lib.releases("libz", "1.0.0", "1.2.0")
    want(lib.scan("d1", {"libz": "1.0.0"}), 200)
    want(lib.advisory("A1", severity=95, day=day), 201)
    first = want(lib.plan(day, 5, key="huge"), 201).json
    before = (lib.summary(), lib.all_exposures())
    svc.crash()
    eq((lib.summary(), lib.all_exposures()), before, "summary and exposures after the kill")
    eq((lib.summary()["day"], lib.all_exposures()[0]["fix_by"]), (day, day + 7), "exact values")
    eq(want(lib.plan(day, 5, key="huge"), 201).json, first, "the remembered plan")
    want(lib.release("tick", "0.0.1", day=day - 1), 409, "stale_time", "one below the restored day")


@check("R115,R17,R84", "a second kill while the service is still recovering from the first")
def _():
    deps = [dep(f"d{i:03}") for i in range(300)]
    lib.reset(fleet(deps))
    lib.releases("libz", "1.0.0", "1.2.0", day=1)
    for i in range(120):
        want(lib.advisory(f"BASE-{i:03}", day=1), 201)
    for d in deps:                                      # 36,000 open exposures: recovery has real work to do
        want(lib.scan(d["deployment_id"], {"libz": "1.0.0"}, day=1), 200)
    for day in range(2, 42):
        want(lib.plan(day, 1000), 201)
    svc.crash()
    plain = svc.startup
    acked, lock = {}, threading.Lock()

    def writer(w, stop):
        for i in range(4000):
            if stop.is_set():
                return
            v = f"2.{w}.{i}"
            r = lib.release("burst", v, day=41, key=f"k-{v}")
            expect(r.status == 201, repr(r))
            with lock:
                acked[v] = r.json
            time.sleep(0.01)

    stop = threading.Event()

    def guarded(w):
        try:
            writer(w, stop)
        except (OSError, ConnectionError, lib.http.client.HTTPException):
            pass

    ts = [threading.Thread(target=guarded, args=(w,)) for w in range(8)]
    for t in ts:
        t.start()
    time.sleep(1.5)
    svc.kill()
    stop.set()
    for t in ts:
        t.join(30)
    expect(acked, "nothing was acknowledged before the first kill")
    before_health = 0
    for fraction in [0.15, 0.35, 0.55, 0.75, 0.9]:
        if args.local:
            svc._spawn()
        else:
            docker("start", NAME)
        time.sleep(plain * fraction)
        try:
            healthy = lib.request("GET", "/health", timeout=0.2).status == 200
        except Exception:  # noqa: BLE001
            healthy = False
        svc.kill()
        before_health += not healthy
    svc.start()
    expect(before_health, f"every one of the second kills came after the service was healthy again (a plain restart takes {plain:.2f}s)")
    lost = []
    for v, response in acked.items():
        r = lib.release("burst", v, day=41, key=f"k-{v}")
        if (r.status, r.json) != (201, response):
            lost.append(f"{v}: replay gave {r!r}")
        r = lib.release("burst", v, day=41)
        if (r.status, r.code) != (409, "already_released"):
            lost.append(f"{v}: acknowledged before the kills, now {r!r}")
    expect(not lost, f"{len(lost)} problems over {len(acked)} acknowledged writes:\n      " + "\n      ".join(lost[:6]))
    eq(lib.summary()["open_exposures"], 36000, "exposures after the kills")
    return f"{len(acked)} acknowledged writes intact; {before_health} of 5 further kills landed before the first healthy response (plain restart {plain:.2f}s)"


if not args.skip_scale:
    @check("R100,R16,R15", "scale.py --worst at 2 vCPU / 3 GiB, then a kill: time to the first healthy response")
    def _():
        p = subprocess.run([sys.executable, "-B", str(here / "scale.py"), "--worst"], capture_output=True, text=True, timeout=420,
                           env={**os.environ, "BASE_URL": lib.BASE_URL})
        before = lib.summary()
        svc.kill()
        svc.start()
        restart = svc.startup
        t0 = time.monotonic()
        eq(lib.summary(), before, "summary after the restart")
        first = time.monotonic() - t0
        tail = [x for x in p.stdout.splitlines() if x.startswith(("export", "import", "PASS", "FAIL", "PROBLEM"))]
        expect(p.returncode == 0, "scale.py --worst failed:\n      " + "\n      ".join(tail[-12:]))
        expect(restart < 60, f"first healthy response {restart:.1f}s after the start")
        return f"healthy {restart:.1f}s after the start (docker start included); first /summary after it {first:.3f}s"


print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if results and all(results) else 1)
