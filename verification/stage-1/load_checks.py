#!/usr/bin/env python3
"""R112, R113, R114: latency and memory at the worst shape, against the image at --cpus 2 --memory 3g.

    python3 load_checks.py ../../stage-1              # run alone on the machine
    python3 load_checks.py ../../stage-1 --local      # self-test of the script against a plain process (no memory figure)

R112  a GET or a write sent while a full-size import or reset is running answers within its own 1 s   (§2, per-request timeout)
R113  50 scans in flight, each closing or opening 600 exposures, every one within 1 s                 (§2, 50 in flight)
R114  50 exports in flight with a write before each, so no two need share a document: peak memory     (§2, 3 GiB)
"""
import argparse
import atexit
import http.client
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import lib  # noqa: E402
from lib import FEED, OPS, SCAN, dep, newkey, request  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("stage_dir")
ap.add_argument("--local", action="store_true")
ap.add_argument("--small", action="store_true", help="tiny sizes, only to self-test the script")
ap.add_argument("--days", type=int, default=180)
args = ap.parse_args()
stage = pathlib.Path(args.stage_dir).resolve()
N_DEPS, N_ADV, N_PKG = (60, 60, 6) if args.small else (300, 600, 30)
DAYS = 5 if args.small else args.days

TAG = f"verifier-load-{os.getpid()}"
NAME = f"verifier-load-{os.getpid()}-svc"
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    PORT = sock.getsockname()[1]
lib.BASE_URL = f"http://127.0.0.1:{PORT}"


def docker(*a, ok=True, timeout=900):
    p = subprocess.run(["docker", *a], capture_output=True, text=True, timeout=timeout)
    if ok and p.returncode != 0:
        sys.exit(f"docker {' '.join(a)}\n{(p.stdout + p.stderr)[-2000:]}")
    return p


if args.local:
    data = tempfile.NamedTemporaryFile(prefix="verifier-load-", suffix=".db", delete=False).name
    os.unlink(data)
    proc = subprocess.Popen([sys.executable, "-B", "-m", "exposure"], cwd=stage, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PORT": str(PORT), "EXPOSURE_DATA": data})

    @atexit.register
    def _close():
        proc.kill()
        proc.wait()
        for suffix in ["", "-wal", "-shm", "-journal"]:
            pathlib.Path(data + suffix).unlink(missing_ok=True)
else:
    docker("build", "-t", TAG, str(stage))

    @atexit.register
    def _close():
        docker("rm", "-f", "-v", NAME, ok=False)
        docker("image", "rm", "-f", TAG, ok=False)

    docker("run", "-d", "--name", NAME, "--cpus", "2", "--memory", "3g", "-e", "PORT=8080", "-p", f"127.0.0.1:{PORT}:8080", TAG)

t0 = time.monotonic()
while True:
    try:
        if request("GET", "/health", timeout=2).status == 200:
            break
    except Exception:  # noqa: BLE001
        pass
    if time.monotonic() - t0 > 60:
        sys.exit("not healthy within 60 s")
    time.sleep(0.2)


def send(path, body, token):
    r = request("POST", path, body, token=token, key=newkey(), timeout=120)
    if r.status not in (200, 201):
        sys.exit(f"setup failed: {r.what} -> {r!r}")


teams = [f"t{i:02}" for i in range(20)]
deps = [dep(f"d{i:03}", teams[i % 20], 1 + i % 5) for i in range(N_DEPS)]
pkgs = [f"lib{i:03}" for i in range(N_PKG)]
reset_body = lib.fleet(deps, teams)


def scan_body(version, day):
    return {"day": day, "packages": [{"package": p, "version": version} for p in pkgs]}


lib.want(request("POST", "/_test/reset", reset_body, timeout=30), 204)
with ThreadPoolExecutor(20) as ex:
    list(ex.map(lambda b: send("/releases", b, FEED), [{"package": p, "version": f"1.0.{v}", "day": 0} for p in pkgs for v in range(30)]))
    list(ex.map(lambda i: send("/advisories", {"advisory_id": f"ADV-{i:04}", "package": pkgs[i % N_PKG],
                "ranges": [{"introduced": "1.0.0", "fixed": "1.0.29"}], "severity": i % 101, "likelihood": 100, "day": 0}, FEED), range(N_ADV)))
    list(ex.map(lambda d: send(f"/deployments/{d['deployment_id']}/scans", scan_body("1.0.0", 0), SCAN), deps))
for d in range(1, DAYS + 1):
    send("/plans", {"day": d, "slots": 1000}, OPS)
FULL = N_DEPS * N_ADV
opened = lib.summary()["open_exposures"]
if opened != FULL:
    sys.exit(f"setup: expected {FULL} open exposures, got {opened}")
print(f"loaded {FULL} open exposures and {DAYS} days of plans", flush=True)
results = []


def verdict(ok, tags, name, detail):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} [{tags}] {name}\n      {detail}", flush=True)


# ---------------------------------------------------------------- R113
def wave(version, expect_open):
    n = min(50, N_DEPS)
    gate = threading.Barrier(n)

    def one(i):
        c_t0 = None
        try:
            gate.wait()
            c_t0 = time.monotonic()
            r = request("POST", f"/deployments/d{i:03}/scans", scan_body(version, DAYS), token=SCAN, key=newkey(), timeout=120)
            return r.seconds, r.status
        except Exception as e:  # noqa: BLE001
            return time.monotonic() - (c_t0 or time.monotonic()), repr(e)

    with ThreadPoolExecutor(n) as ex:
        out = list(ex.map(one, range(n)))
    got = lib.summary()["open_exposures"]
    bad = [x for x in out if x[1] != 200]
    return sorted(x[0] for x in out), bad, got == expect_open, got


lines, ok113 = [], True
moved = min(50, N_DEPS) * N_ADV
for rnd in range(1, 4):
    for label, version, after in [("closing", "1.0.29", FULL - moved), ("opening", "1.0.0", FULL)]:
        secs, bad, right, got = wave(version, after)
        over = sum(s > 1 for s in secs)
        lines.append(f"round {rnd} {label}: p50 {secs[len(secs) // 2]:.3f}s  max {secs[-1]:.3f}s  over 1s: {over}" + (f"  not 200: {bad[:2]}" if bad else "")
                     + ("" if right else f"  open_exposures {got}, expected {after}"))
        ok113 = ok113 and not over and not bad and right
verdict(ok113, "R113,R16", f"{min(50, N_DEPS)} scans in flight, each closing or opening {N_ADV} exposures", "\n      ".join(lines))


# ---------------------------------------------------------------- R112
raw = lib.want(request("GET", "/_test/export", timeout=60), 200).raw
day_counter = iter(range(100_000, 10_000_000))


def probe_during(kind, big_call, expected):
    """Run big_call; while it runs, send GETs and writes continuously from separate threads and time each one."""
    done, seen = threading.Event(), []
    probes = [("GET /summary", lambda: request("GET", "/summary", token=OPS, timeout=60)),
              ("GET /exposures", lambda: request("GET", "/exposures?limit=100", token=OPS, timeout=60)),
              ("GET /deployments/d000", lambda: request("GET", "/deployments/d000", token=OPS, timeout=60)),
              ("GET /health", lambda: request("GET", "/health", timeout=60)),
              ("POST /releases", lambda: request("POST", "/releases", {"package": "during", "version": f"1.0.{next(day_counter)}", "day": 1000}, token=FEED, key=newkey(), timeout=60))]

    def loop(name, f):
        while not done.is_set():
            start = time.monotonic()
            try:
                r = f()
                seen.append((start, r.seconds, name, r.status))
            except Exception as e:  # noqa: BLE001
                seen.append((start, time.monotonic() - start, name, repr(e)))
            time.sleep(0.02)

    ts = [threading.Thread(target=loop, args=p) for p in probes]
    for t in ts:
        t.start()
    time.sleep(0.3)
    b0 = time.monotonic()
    r = big_call()
    b1 = time.monotonic()
    time.sleep(0.1)
    done.set()
    for t in ts:
        t.join()
    during = [x for x in seen if x[0] < b1 and x[0] + x[1] > b0]
    worst = max(during, key=lambda x: x[1], default=None)
    over = [x for x in during if x[1] > 1]
    bad = [x for x in during if not (type(x[3]) is int and x[3] < 500)]
    # a call that finished in under half a second cannot have held anyone past 1 s, even if no probe happened to overlap it
    ok = r.status == expected and r.seconds < 10 and (during or r.seconds < 0.5) and not over and not bad
    line = f"{kind}: {r.status} in {r.seconds:.2f}s; {len(during)} requests overlapped it"
    if worst:
        line += f", slowest {worst[2]} {worst[1]:.3f}s, over 1s: {len(over)}"
    if bad:
        line += f", failed: {bad[:2]}"
    return ok, line


lines, ok112 = [], True
for rnd in range(1, 4):
    for kind, call, expected in [(f"round {rnd} import of {len(raw) / 1e6:.1f} MB", lambda: request("POST", "/_test/import", raw=raw, timeout=120), 204),
                                 (f"round {rnd} reset over that state", lambda: request("POST", "/_test/reset", reset_body, timeout=120), 204)]:
        ok, line = probe_during(kind, call, expected)
        ok112 = ok112 and ok
        lines.append(line)
verdict(bool(ok112), "R112,R16", "GETs and writes sent while a full-size import or reset is running", "\n      ".join(lines))


# ---------------------------------------------------------------- R114
lib.want(request("POST", "/_test/import", raw=raw, timeout=120), 204)
out, lock = [], threading.Lock()
peak_sampled = [0]


def cgroup(name):
    p = docker("exec", NAME, "cat", f"/sys/fs/cgroup/{name}", ok=False, timeout=30)
    return int(p.stdout) if p.returncode == 0 and p.stdout.strip().isdigit() else None


sampling = threading.Event()


def sampler():
    while not sampling.is_set():
        v = cgroup("memory.current")
        if v:
            peak_sampled[0] = max(peak_sampled[0], v)
        time.sleep(0.2)


def export_once():
    t0_ = time.monotonic()
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
    size = 0
    try:
        c.request("GET", "/_test/export")
        r = c.getresponse()
        while chunk := r.read(1 << 20):
            size += len(chunk)
        res = (time.monotonic() - t0_, r.status, size)
    except Exception as e:  # noqa: BLE001
        res = (time.monotonic() - t0_, repr(e), size)
    finally:
        c.close()
    with lock:
        out.append(res)


if not args.local:
    st = threading.Thread(target=sampler)
    st.start()
threads = []
for i in range(50):
    try:
        request("POST", "/releases", {"package": "between", "version": f"1.0.{i}", "day": 100_000}, token=FEED, key=newkey(), timeout=60)
    except Exception:  # noqa: BLE001
        pass
    t = threading.Thread(target=export_once)
    t.start()
    threads.append(t)
for t in threads:
    t.join()
sampling.set()
secs = sorted(x[0] for x in out)
bad = [x for x in out if x[1] != 200]
detail = f"{len(out) - len(bad)} x 200, p50 {secs[len(secs) // 2]:.2f}s, max {secs[-1]:.2f}s, over 1s: {sum(s > 1 for s in secs)}"
ok114 = not bad
if bad:
    detail += f"; failed: {bad[:2]}"
if not args.local:
    st.join()
    state = docker("inspect", "-f", "{{.State.Running}} {{.State.OOMKilled}} {{.RestartCount}}", NAME).stdout.split()
    peak = cgroup("memory.peak") or peak_sampled[0]
    detail += f"; peak memory {peak / 2 ** 20:.0f} MiB of 3072, running={state[0]}, oom_killed={state[1]}"
    ok114 = ok114 and state[:2] == ["true", "false"] and 0 < peak < 3 * 2 ** 30
verdict(ok114, "R114", "50 exports in flight with a write before each", detail)

print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if all(results) else 1)
