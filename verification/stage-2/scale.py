#!/usr/bin/env python3
"""T38: the stated time and memory limits at full volume, with stage-2 shapes. Run it alone on the machine. It also times /dashboard and its assets (T60).

    python3 -B scale.py ../../stage-2                       # container at --cpus 2 --memory 3g
    python3 -B scale.py ../../stage-2 --no-clean            # the same, with no release outside every advisory (171,000 exposures)
    python3 -B scale.py ../../stage-2 --varied              # no clean release, five running versions, freezes ending on 60 different days
    python3 -B scale.py ../../stage-2 --local --small       # smoke test of the script only

20 teams, 300 deployments each running the same 30 wren, heron and crane packages, 100 packages in four ecosystems, 3,000 releases
(wren and crane texts padded to 64 characters), 600 advisories, freezes and yanks, and a plan with slots=30 on each of 180 days.
The 30 packages each have one release to move to, so every plan can carry 9,000 upgrades in its 30 slots. Then: 50 requests in
flight, export (1 s), import of that export (10 s), a kill and the time to the first healthy response (60 s), peak memory (3 GiB).
"""
import argparse
import atexit
import http.client
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import lib  # noqa: E402
from lib import FEED, OPS, SCAN, dep, newkey, request, rng  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("stage_dir")
ap.add_argument("--local", action="store_true")
ap.add_argument("--small", action="store_true")
ap.add_argument("--env", action="append", default=[], help="K=V for the service, e.g. EXPOSURE_PLANNER=starting")
ap.add_argument("--no-clean", action="store_true", help="19 advisories a package, each closed by a different release, and one holding every newer release")
ap.add_argument("--varied", action="store_true", help="--no-clean, with five running versions and freezes ending on 60 different days, so no two groups are alike")
a = ap.parse_args()
a.no_clean = a.no_clean or a.varied
stage = pathlib.Path(a.stage_dir).resolve()
N_DEPS, N_ADV, DAYS = (20, 60, 6) if a.small else (300, 600, 180)
TAG, NAME = f"verifier-s2scale-{os.getpid()}", f"verifier-s2scale-{os.getpid()}-svc"
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    PORT = sock.getsockname()[1]
lib.BASE_URL = f"http://127.0.0.1:{PORT}"
proc = None


def docker(*args, ok=True, timeout=900):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if ok and p.returncode != 0:
        sys.exit(f"docker {' '.join(args)}\n{(p.stdout + p.stderr)[-2000:]}")
    return p


def spawn():
    global proc
    proc = subprocess.Popen([sys.executable, "-B", "-m", "exposure"], cwd=stage, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PORT": str(PORT), "EXPOSURE_DATA": DATA})


def healthy_after(t0):
    while True:
        try:
            if request("GET", "/health", timeout=2).status == 200:
                return time.monotonic() - t0
        except Exception:  # noqa: BLE001
            pass
        if time.monotonic() - t0 > 90:
            sys.exit("not healthy within 90 s")
        time.sleep(0.1)


if a.local:
    fd, DATA = tempfile.mkstemp(prefix="verifier-s2scale-", suffix=".db")
    os.close(fd)
    os.unlink(DATA)
    spawn()

    @atexit.register
    def _close():
        proc.kill()
        proc.wait()
        for suffix in ["", "-wal", "-shm", "-journal"]:
            pathlib.Path(DATA + suffix).unlink(missing_ok=True)
else:
    docker("build", "-t", TAG, str(stage))

    @atexit.register
    def _close():
        docker("rm", "-f", "-v", NAME, ok=False)
        docker("image", "rm", "-f", TAG, ok=False)

    docker("run", "-d", "--name", NAME, "--cpus", "2", "--memory", "3g", "-e", "PORT=8080", *[x for kv in a.env for x in ("-e", kv)], "-p", f"127.0.0.1:{PORT}:8080", TAG)
healthy_after(time.monotonic())

times, problems = defaultdict(list), []


def call(kind, method, path, body=None, token=OPS, ok=(200, 201), limit=1.0):
    key = newkey() if method == "POST" and not path.startswith("/_test/") else None
    t0 = time.monotonic()
    try:
        r = request(method, path, body, token=token, key=key, timeout=120)
    except Exception as e:  # noqa: BLE001
        problems.append(f"{kind}: {type(e).__name__}: {e} after {time.monotonic() - t0:.2f}s")
        return None
    times[kind].append((r.seconds, limit))
    if r.status not in ok:
        problems.append(f"{kind}: {r!r} for {r.what}")
    return r


def text(eco, major):
    if eco == "heron":
        return f"1!{major}.100000000.100000000.100000000.100000000"
    head = f"{major}.0.0+" if eco == "wren" else f"{major}.0+"
    return head + "a" * (64 - len(head))


teams = [f"t{i:02}" for i in range(20)]
deps = [dep(f"d{i:03}", teams[i % 20], 1 + i % 5) for i in range(N_DEPS)]
ecos = ["wren", "heron", "crane"]
shared = [(ecos[i % 3], f"lib{i:03}") for i in range(30)]
rest = [(["plain", *ecos][i % 4], f"lib{i:03}") for i in range(30, 100)]
call("reset", "POST", "/_test/reset", lib.fleet(deps, teams), ok=(204,), limit=10)


def release_rows():
    for e, p in shared + rest:
        for v in range(1, 31):
            yield {"ecosystem": e, "package": p, "version": f"{v}.0.0" if e == "plain" else text(e, v), "day": 0}


def ranges_for(i):
    eco = shared[i % 30][0]
    if not a.no_clean:
        return [rng(None, text(eco, 30))]
    nth = i // 30
    return [rng(text(eco, 6 if a.varied else 2), None)] if nth == 19 else [rng(None, text(eco, 10 + nth))]


OPEN = N_DEPS * (30 * 19 if a.no_clean else N_ADV)
with ThreadPoolExecutor(20) as ex:
    list(ex.map(lambda b: call("release", "POST", "/releases", b, FEED), list(release_rows())))
    # versions 1..29 are inside every advisory's range; 30 closes them all
    list(ex.map(lambda i: call("advisory", "POST", "/advisories", {"advisory_id": f"ADV-{i:04}", "ecosystem": shared[i % 30][0], "package": shared[i % 30][1],
                "ranges": ranges_for(i), "severity": i % 101, "likelihood": 100, "day": 0}, FEED), range(N_ADV)))
    list(ex.map(lambda d: call("scan", "POST", f"/deployments/{d['deployment_id']}/scans",
                {"day": 0, "packages": [{"ecosystem": e, "package": p, "version": text(e, 1 + (int(d["deployment_id"][1:]) % 5 if a.varied else 0))} for e, p in shared]}, SCAN), deps))
    list(ex.map(lambda x: call("yank", "POST", "/yanks", {"ecosystem": x[0][0], "package": x[0][1], "version": text(x[0][0], x[1]), "day": 0}, FEED),
                [(pk, v) for pk in shared for v in range(2, 9)]))
    list(ex.map(lambda i: call("freeze", "POST", "/freezes", {"deployment_id": deps[i % N_DEPS]["deployment_id"], "from": 100000 + i, "until": 2 ** 70, "day": 0}),
                range(40 if a.small else 1500)))

if a.varied:
    with ThreadPoolExecutor(20) as ex:
        list(ex.map(lambda i: call("freeze", "POST", "/freezes", {"deployment_id": deps[i]["deployment_id"], "from": 2, "until": 2 + (i // 5) % 60, "day": 0}), range(N_DEPS)))

s = call("summary, alone", "GET", "/summary")
if s is not None and s.status == 200 and not a.small and s.json["open_exposures"] != OPEN:
    problems.append(f"expected {OPEN} open exposures, summary says {s!r}")

sizes = []
t0 = time.monotonic()
for day in range(1, DAYS + 1):
    r = call("plan, 30 shared slots", "POST", "/plans", {"day": day, "slots": 30})
    if r is not None and r.status == 201:
        sizes.append(len(r.json["plan"]["upgrades"]))
print(f"{DAYS} plans in {time.monotonic() - t0:.0f}s, {min(sizes, default=0)}-{max(sizes, default=0)} upgrades each", flush=True)
if not a.no_clean and not a.small:
    for _ in range(3):
        r = call("filter matching nothing, 180k open", "GET", "/exposures?ecosystem=plain")
        if r is not None and r.json != {"exposures": [], "has_more": False}:
            problems.append(f"?ecosystem=plain with no plain exposure answered {r!r}")
if sizes and not a.no_clean and min(sizes) != N_DEPS * 30:
    problems.append(f"every plan should carry {N_DEPS * 30} upgrades in its 30 slots; the smallest has {min(sizes)}")

for _ in range(10):
    call("summary, alone", "GET", "/summary")
    call("exposures page 500, alone", "GET", "/exposures?limit=500")
    call("exposures by ecosystem, alone", "GET", "/exposures?ecosystem=heron&limit=500")
    call("deployment, alone", "GET", "/deployments/d000")

jobs = []
for i in range(200 if a.small else 1000):
    jobs.append([("summary, 50 in flight", "GET", "/summary", None, OPS),
                 ("exposures, 50 in flight", "GET", "/exposures?ecosystem=crane&limit=100", None, OPS),
                 ("team exposures, 50 in flight", "GET", "/exposures?limit=100", None, "tok-t05" if not a.small else "tok-t01"),
                 ("deployment, 50 in flight", "GET", "/deployments/d007", None, OPS),
                 ("freeze, 50 in flight", "POST", "/freezes", {"deployment_id": "d003", "from": 200000 + i, "until": 200001 + i, "day": DAYS}, OPS),
                 ("release, 50 in flight", "POST", "/releases", {"package": "extra", "version": f"2.0.{i}", "day": DAYS}, FEED)][i % 6])
with ThreadPoolExecutor(50) as ex:
    list(ex.map(lambda j: call(j[0], j[1], j[2], j[3], j[4]), jobs))

ex_ = call("export", "GET", "/_test/export")
if ex_ is not None and ex_.status == 200:
    print(f"export size {len(ex_.raw) / 1e6:.1f} MB", flush=True)
    t0 = time.monotonic()
    try:
        r = request("POST", "/_test/import", raw=ex_.raw, timeout=180)
        times["import"].append((r.seconds, 10))
        if r.status != 204:
            problems.append(f"import of the full export: {r!r}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"import of the full export: {type(e).__name__}: {e} after {time.monotonic() - t0:.1f}s")

def export_once(gate):
    # streamed and discarded, never parsed: 50 threads parsing 20 MB of JSON would time the client, not the service
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
    t0_ = time.monotonic()
    try:
        c.connect()
        gate.wait()
        t0_ = time.monotonic()
        c.request("GET", "/_test/export")
        r_ = c.getresponse()
        while r_.read(1 << 20):
            pass
        times["export, 50 in flight"].append((time.monotonic() - t0_, 1.0))
        if r_.status != 200:
            problems.append(f"export, 50 in flight: status {r_.status}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"export, 50 in flight: {type(e).__name__}: {e} after {time.monotonic() - t0_:.2f}s")
    finally:
        c.close()


width = 10 if a.small else 50
gate = threading.Barrier(width)
threads = [threading.Thread(target=export_once, args=(gate,)) for _ in range(width)]
for t in threads:
    t.start()
for t in threads:
    t.join()


call("yank", "POST", "/yanks", {"ecosystem": shared[0][0], "package": shared[0][1], "version": text(shared[0][0], 29), "day": DAYS}, FEED)
call("plan, first after a yank", "POST", "/plans", {"day": DAYS + 1, "slots": 30})

# 50 plans of 30 shared slots in flight at once, for 50 new days, 2 ms apart so that they arrive in day order. A plan overtaken by
# a later day answers 409 stale_time, which is correct; most must be real 201s. Bodies are streamed and not parsed.
made = [0]


def plan_once(i, gate):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
    t0_ = time.monotonic()
    try:
        c.connect()
        gate.wait()
        time.sleep(0.002 * i)
        t0_ = time.monotonic()
        c.request("POST", "/plans", body='{"day": %d, "slots": 30}' % (DAYS + 10 + i),
                  headers={"Authorization": "Bearer " + OPS, "Idempotency-Key": newkey(), "Content-Type": "application/json"})
        r_ = c.getresponse()
        head = r_.read(200)
        while r_.read(1 << 20):
            pass
        times["plan, 50 in flight"].append((time.monotonic() - t0_, 1.0))
        if r_.status == 201:
            made[0] += 1
        elif r_.status != 409 or b"stale_time" not in head:
            problems.append(f"plan, 50 in flight: {r_.status} {head[:200]!r}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"plan, 50 in flight: {type(e).__name__}: {e} after {time.monotonic() - t0_:.2f}s")
    finally:
        c.close()


gate = threading.Barrier(width)
threads = [threading.Thread(target=plan_once, args=(i, gate)) for i in range(width)]
for t in threads:
    t.start()
for t in threads:
    t.join()
print(f"plans in flight: {made[0]} of {width} computed, the rest stale_time", flush=True)
if made[0] * 2 < width:
    problems.append(f"only {made[0]} of {width} plans in flight were computed; inconclusive")

# T60: the page and every same-origin file it names, at full volume: alone, then 50 in flight
page = call("dashboard page, alone", "GET", "/dashboard", token=None)
assets = []
if page is not None and page.status == 200:
    html = page.raw.decode("utf-8", "replace")
    assets = sorted({u for u in re.findall(r"""(?:src|href)\s*=\s*["']([^"'#]+)["']""", html) if not re.match(r"[a-z]+:|//", u)})
    assets = [u if u.startswith("/") else "/" + u for u in assets]
    for u in assets:
        call("dashboard asset, alone", "GET", u, token=None)
    paths = ["/dashboard", *assets]


    def page_once(path, gate):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
        t0_ = time.monotonic()
        try:
            c.connect()
            gate.wait()
            t0_ = time.monotonic()
            c.request("GET", path)
            r_ = c.getresponse()
            r_.read()
            times["dashboard + assets, 50 in flight"].append((time.monotonic() - t0_, 1.0))
            if r_.status != 200:
                problems.append(f"dashboard, 50 in flight: GET {path} -> {r_.status}")
        except Exception as e:  # noqa: BLE001
            problems.append(f"dashboard, 50 in flight: {type(e).__name__}: {e}")
        finally:
            c.close()


    gate = threading.Barrier(width)
    threads = [threading.Thread(target=page_once, args=(paths[i % len(paths)], gate)) for i in range(width)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"dashboard: timed /dashboard and {assets}", flush=True)

before = call("summary, alone", "GET", "/summary")
peak = None
if not a.local:
    p = docker("exec", NAME, "cat", "/sys/fs/cgroup/memory.peak", ok=False, timeout=30)
    peak = int(p.stdout) if p.returncode == 0 and p.stdout.strip().isdigit() else None
    state = docker("inspect", "-f", "{{.State.OOMKilled}}", NAME).stdout.strip()
    if state != "false":
        problems.append(f"container OOMKilled = {state}")
    docker("kill", "-s", "KILL", NAME)
    t0 = time.monotonic()
    docker("start", NAME)
else:
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    t0 = time.monotonic()
    spawn()
restart = healthy_after(t0)
times["restart to first healthy"].append((restart, 60))
after = call("summary, first after the restart", "GET", "/summary")
if before and after and before.json != after.json:
    problems.append(f"summary differs after the kill: {before!r} vs {after!r}")

print(f"\n{'request':34} {'n':>5} {'p50':>7} {'max':>7}  limit  over")
over_total = 0
for kind, rows in times.items():
    v = sorted(x for x, _ in rows)
    limit = rows[0][1]
    over = sum(x > limit for x in v)
    over_total += over
    print(f"{kind:34} {len(v):5} {v[len(v) // 2]:7.3f} {v[-1]:7.3f}  {limit:>4.0f}s {over:5}")
if peak:
    print(f"peak memory {peak / 2 ** 20:.0f} MiB of 3072")
for x in problems[:15]:
    print("PROBLEM", x)
ok = not problems and not over_total
print(f"\n{'PASS' if ok else 'FAIL'} [T38] {over_total} requests over their limit, {len(problems)} other problems")
sys.exit(0 if ok else 1)
