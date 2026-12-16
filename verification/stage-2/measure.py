#!/usr/bin/env python3
"""T37 / T36: play the same stage-2 sample quarters against the product and against the stage-2 starting policy and
report both losses, measured the same way.

    <venv python> measure.py --candidate http://127.0.0.1:8080 --baseline http://127.0.0.1:8081 --seeds 1,2,3,4,5

Quarters come from the supplied world_2.make_quarter. The world is simulated here with model2.py:
releases, yanks, freezes, advisories, flags, changes, new tokens and teams' own deploys are sent, the service's plan
is carried out and scanned back, and the loss (§11) is summed by model2.py, not read from the service.
Every plan from either side is checked against rules 3 and 4 (slots, freezes, yanks). Every baseline plan is also compared,
upgrade for upgrade, with model2.py's own reading of the stage-2 starting policy (T36).
"""
import argparse
import json
import pathlib
import sys
import time

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
sys.path.append(str(here.parents[3] / "starfield-buildathon-2026" / "challenges" / "exposure" / "test"))
import lib  # noqa: E402
from model2 import Model  # noqa: E402
from world_1 import largest  # noqa: E402
from world_2 import make_quarter  # noqa: E402


class Broken(Exception):
    pass


def play(base, quarter, compare_policy):
    lib.BASE_URL = base
    m = Model()
    m.load_reset(quarter["reset"])
    lib.reset(quarter["reset"])
    tokens = {"feed": quarter["reset"]["feed_token"], "scanner": quarter["reset"]["scanner_token"],
              "ops": quarter["reset"]["ops_token"], **{t["team_id"]: t["token"] for t in quarter["reset"]["teams"]}}
    stats = {"loss": 0, "upgrades": 0, "violations": [], "policy_mismatches": [], "plans": 0, "slowest": 0.0}

    def send(who, path, body, expected):
        key = lib.newkey()
        r = lib.request("POST", path, body, token=tokens[who], key=key)
        stats["slowest"] = max(stats["slowest"], r.seconds)
        if r.status != expected:
            raise Broken(f"{base} {path} {json.dumps(body)[:300]} -> {r!r}, expected {expected}")
        planner = (lambda d, s: r.json["plan"]["upgrades"]) if path == "/plans" else None
        st, _ = m.handle("POST", path, tokens[who], key, json.dumps(body).encode(), planner)
        if st != expected:
            raise Broken(f"model answered {st} to {path} {body}")
        return r

    def scan(did, running, day):
        send("scanner", f"/deployments/{did}/scans",
             {"day": day, "packages": [{"ecosystem": p.split("/")[0], "package": p.split("/")[1], "version": v} for p, v in sorted(running.items())]}, 200)

    running = {d["deployment_id"]: {} for d in quarter["reset"]["deployments"]}
    for events in quarter["days"]:
        day = events["day"]
        for row in events["releases"]:
            send("feed", "/releases", row, 201)
        for row in events["yanks"]:
            send("feed", "/yanks", {**row, "day": day}, 200)
        for given in events["freezes"]:
            send(given["by"], "/freezes", {**{k: v for k, v in given.items() if k != "by"}, "day": day}, 201)
        for row in events["advisories"]:
            send("feed", "/advisories", row, 201)
        for aid in events["exploited"]:
            send("feed", f"/advisories/{aid}/exploited", {"day": day}, 200)
        for c in events["changes"]:
            body = {k: v for k, v in c.items() if k != "deployment_id"}
            send("ops", f"/deployments/{c['deployment_id']}/changes", {**body, "day": day}, 200)
        for t in events["tokens"]:
            send("ops", "/tokens", {**t, "day": day}, 200)
            tokens[t.get("role") or t["team_id"]] = t["token"]
        touched = {}
        if day == 0:
            touched = {d: dict(p) for d, p in quarter["initial"].items()}
        for change in events["deploys"]:
            now = touched.setdefault(change["deployment_id"], dict(running[change["deployment_id"]]))
            for name, v in change["packages"].items():
                if v is None:
                    now.pop(name, None)
                else:
                    now[name] = v
        for did, now in touched.items():
            scan(did, now, day)
            running[did] = now

        slots = events["slots"]
        expected = m.starting_policy(day, slots) if compare_policy else None
        r = lib.request("POST", "/plans", {"day": day, "slots": slots}, token=tokens["ops"], key=lib.newkey())
        stats["slowest"] = max(stats["slowest"], r.seconds)
        if r.status != 201:
            raise Broken(f"{base} POST /plans day {day} -> {r!r}")
        ups = r.json["plan"]["upgrades"]
        stats["plans"] += 1
        stats["upgrades"] += len(ups)
        stats["violations"] += [f"day {day}: {p}" for p in m.plan_problems(day, slots, ups)]
        if expected is not None:
            key = lambda u: (u["deployment_id"], u["ecosystem"], u["package"], u["version"])  # noqa: E731
            if sorted(ups, key=key) != sorted(expected, key=key):
                extra = [u for u in ups if u not in expected][:2]
                missing = [u for u in expected if u not in ups][:2]
                stats["policy_mismatches"].append(f"day {day}: unexpected {extra}, missing {missing}")
        m.plans[day] = r.json["plan"]
        m.day = max(m.day, day)
        after = {}
        for u in ups:
            now = after.setdefault(u["deployment_id"], dict(running[u["deployment_id"]]))
            now[f"{u['ecosystem']}/{u['package']}"] = u["version"]
        for did, now in after.items():
            scan(did, now, day)
            running[did] = now
        stats["loss"] += sum(m.weight(d, x, day) for d, x in m.open)

    # the service's own account of the end state must agree with ours
    r = lib.request("GET", "/summary", token=tokens["ops"])
    if r.status != 200 or r.json != m.summary():
        raise Broken(f"{base} final summary {r!r}, simulation says {m.summary()}")
    return stats


ap = argparse.ArgumentParser()
ap.add_argument("--candidate", help="omit to check only the baseline: T36 and rules 3 and 4 on every plan")
ap.add_argument("--baseline", required=True)
ap.add_argument("--seeds", default="1,2,3,4,5")
ap.add_argument("--largest", action="store_true", help="play quarters at the full data volume: 300 deployments, 600 advisories, 180 days")
a = ap.parse_args()

bad = False
tot_c = tot_b = 0
print(f"{'seed':>6} {'baseline loss':>15} {'candidate loss':>15} {'change':>8}  plans  slowest request (b / c)")
for seed in [int(x) for x in a.seeds.split(",")]:
    quarter = make_quarter(seed, **(largest() if a.largest else {}))
    t0 = time.monotonic()
    b = play(a.baseline, quarter, compare_policy=True)
    c = play(a.candidate, quarter, compare_policy=False) if a.candidate else None
    if c is None:
        ok = not b["violations"] and not b["policy_mismatches"]
        bad = bad or not ok
        print(f"{seed:6} {b['loss']:15,}  {b['plans']} plans, {b['upgrades']} upgrades, "
              f"{len(b['policy_mismatches'])} differ from the starting policy, {len(b['violations'])} break rules 3/4, slowest {b['slowest']:.2f}s  ({time.monotonic() - t0:.0f}s)", flush=True)
        for line in (b["policy_mismatches"] + b["violations"])[:3]:
            print("   ", line)
        continue
    tot_b += b["loss"]
    tot_c += c["loss"]
    print(f"{seed:6} {b['loss']:15,} {c['loss']:15,} {100 * (c['loss'] / b['loss'] - 1):+7.2f}%  {c['plans']:5}  "
          f"{b['slowest']:.2f}s / {c['slowest']:.2f}s   ({time.monotonic() - t0:.0f}s)", flush=True)
    for side, s in [("baseline", b), ("candidate", c)]:
        if s["violations"]:
            bad = True
            print(f"  FAIL [T19-T24] {side}: {len(s['violations'])} violations; first: {s['violations'][:3]}")
    if b["policy_mismatches"]:
        bad = True
        print(f"  FAIL [T36] baseline differs from the starting policy on {len(b['policy_mismatches'])} of {b['plans']} plans; first: {b['policy_mismatches'][:3]}")
    if c["loss"] >= b["loss"]:
        bad = True
        print(f"  FAIL [T37] candidate loss is not lower than the baseline's on seed {seed}")
if a.candidate:
    print(f"{'total':>6} {tot_b:15,} {tot_c:15,} {100 * (tot_c / tot_b - 1):+7.2f}%")
print("FAIL" if bad else "PASS")
sys.exit(1 if bad else 0)
