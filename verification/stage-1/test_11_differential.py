"""Seeded random histories of every operation, answer by answer against model.py.

Valid and invalid bodies, stale days, reused and repeated keys, rotations, wrong callers. Every
status, error code and success body must match; every plan must satisfy rules 3 and 4; the full
exposure list, the summary and every deployment are compared along the way.
"""
import json
import os
import random

from lib import *
from model import Model

SEEDS = int(os.environ.get("DIFF_SEEDS", "6"))
STEPS = int(os.environ.get("DIFF_STEPS", "500"))


def play(seed):
    r = random.Random(seed)
    deps = [dep(f"d{i}", r.choice(["t1", "t2"]), r.randint(1, 5), r.sample(range(7), r.randint(1, 7))) for i in range(6)]
    m = Model()
    m.load_reset(fleet(deps))
    reset(fleet(deps))
    token = {"feed": FEED, "scanner": SCAN, "ops": OPS, "team:t1": T1, "team:t2": T2}
    old, sent, pkgs = [], [], ["pa", "pb", "pc"]
    versions = ["0.0.9", "0.0.10", "1.0.0", "1.2.0", "1.9.0", "1.10.0", "2.0.0", "10.0.0"]
    history = []

    def day():
        roll = r.random()
        if roll < 0.12 and m.day > 0:
            return r.randrange(m.day)
        if roll < 0.55:
            return m.day
        return m.day + r.choice([1, 2, 5, 9, 31, 95])

    def fail(msg):
        raise Failure(f"seed {seed}, step {len(history)}: {msg}\n      last requests:\n        " + "\n        ".join(history[-6:]))

    def step():
        roll = r.random()
        key, path, body, who = newkey(), None, None, None
        if roll < 0.12 and sent:
            path, body, who, key = r.choice(sent)
            if r.random() < 0.3 and type(body.get("day")) is int:
                body = {**body, "day": body["day"] + 1}
        elif roll < 0.25:
            who, path, body = "feed", "/releases", {"package": r.choice(pkgs), "version": r.choice(versions), "day": day()}
        elif roll < 0.42:
            a, b = sorted(r.sample(range(len(versions)), 2))
            ranges = [rng(r.choice([versions[a], None]), r.choice([versions[b], versions[b], None]))]
            if r.random() < 0.3:
                ranges.append(rng(versions[-2], r.choice([versions[-1], None])))
            who, path = "feed", "/advisories"
            body = adv_body(f"A{r.randrange(25)}", r.choice(pkgs), ranges, r.choice([0, 39, 40, 69, 70, 89, 90, 100, r.randint(0, 100)]), r.randint(0, 1000), day())
        elif roll < 0.50:
            who, path, body = "feed", f"/advisories/A{r.randrange(25)}/exploited", {"day": day()}
        elif roll < 0.73:
            chosen = r.sample(pkgs, r.randint(0, 3))
            have = {p: sorted(m.releases.get(p, ())) for p in pkgs}
            items = [{"package": p, "version": r.choice(have[p]) if have[p] and r.random() < 0.93 else r.choice(versions)} for p in chosen]
            who, path, body = "scanner", f"/deployments/d{r.randrange(7)}/scans", {"day": day(), "packages": items}
        elif roll < 0.81:
            body = {"day": day()}
            k = r.random()
            if k < 0.7:
                body["criticality"] = r.randint(1, 5)
            if k > 0.4:
                body["windows"] = r.sample(range(7), r.randint(1, 7))
            who, path = "ops", f"/deployments/d{r.randrange(7)}/changes"
        elif roll < 0.87:
            target = r.choice([{"role": "feed"}, {"role": "scanner"}, {"team_id": "t1"}, {"team_id": "t2"}, {"team_id": "t9"}])
            pool = old + list(token.values())
            fresh = r.choice(pool) if r.random() < 0.25 else f"tok-{seed}-{len(history)}"
            who, path, body = "ops", "/tokens", {**target, "token": fresh, "day": day()}
        else:
            who, path, body = "ops", "/plans", {"day": day(), "slots": r.choice([0, 1, 2, 4, 50, 1000])}
        k = r.random()
        if k < 0.04:
            body = {**body, "surprise": 1}
        elif k < 0.07:
            body = {**body, "day": r.choice([-1, "4", None, 2.5])}
        tok = token[who]
        if r.random() < 0.04:
            tok = r.choice(list(token.values()) + old + ["nobody"])
        history.append(f"POST {path} token={tok} key={key} {json.dumps(body)}")

        before_day = m.day
        got = request("POST", path, body, token=tok, key=key)
        planner = (lambda d, s: got.json["plan"]["upgrades"]) if path == "/plans" and got.status == 201 else (lambda d, s: [])
        caller = m.tokens.get(tok)
        fresh_key = caller is not None and (caller, key) not in m.memory
        problems = []
        if path == "/plans" and got.status == 201 and fresh_key:
            problems = m.plan_problems(body["day"], body["slots"], got.json["plan"]["upgrades"]) \
                if type(body.get("day")) is int and type(body.get("slots")) is int else []
        status, resp = m.handle("POST", path, tok, key, json.dumps(body).encode(), planner)
        if got.status != status:
            fail(f"expected {status} {json.dumps(resp)}\n      got {got!r}   (highest accepted day was {before_day})")
        if status >= 400:
            if got.code != resp["error"]["code"]:
                fail(f"expected {status} {resp['error']['code']}, got {got!r}")
        elif got.json != resp:
            fail(f"expected body {json.dumps(resp)}\n      got           {got!r}")
        if problems:
            fail("plan breaks: " + "; ".join(problems[:4]))
        if path == "/tokens" and status == 200 and fresh_key:
            name = "team:" + body["team_id"] if "team_id" in body else body["role"]
            old.append(token[name])
            token[name] = body["token"]
        if path != "/tokens":
            sent.append((path, body, who, key))

    def compare():
        got = (summary() if token["ops"] == OPS else None, all_exposures())
        if got != (m.summary(), m.exposures()):
            wanted = m.exposures()
            diff = [x for x in got[1] if x not in wanted][:3], [x for x in wanted if x not in got[1]][:3]
            fail(f"reads diverge. summary expected {m.summary()} got {got[0]}; unexpected exposures {diff[0]}; missing {diff[1]}")
        for d in m.deps:
            if deployment(d) != m.deployment(d):
                fail(f"deployment {d}: expected {m.deployment(d)} got {deployment(d)}")

    for i in range(STEPS):
        step()
        if i % 25 == 24:
            compare()
    compare()


def make(seed):
    def fn():
        play(seed)
    fn.__name__ = f"history_seed_{seed}"
    fn.__module__ = __name__
    check("R1", "R2", "R8", "R9", "R20", "R21", "R35", "R53", "R59", "R67", "R77", "R78", "R81", "R82")(fn)


for s in range(SEEDS):
    make(s)
