"""Seeded random histories of every stage-2 operation, answer by answer against model2.py.

Valid and invalid bodies in all four ecosystems, versions written several ways, yanks, freezes by teams and ops, stale days,
reused and repeated keys, rotations, wrong callers. Every status, error code and success body must match; every plan must
satisfy rules 3 and 4; exposures, summary and deployments are compared along the way.
"""
import json
import os
import random

from lib import *
from model2 import Model

SEEDS = int(os.environ.get("DIFF_SEEDS", "6"))
STEPS = int(os.environ.get("DIFF_STEPS", "600"))
TEXTS = {"plain": ["0.0.9", "0.0.10", "1.0.0", "1.2.0", "1.10.0", "2.0.0"],
         "wren": ["1.0.0-rc.1", "1.0.0-1", "1.0.0", "1.0.0+b", "1.2.0-a.2", "1.2.0", "2.0.0", "2.0.0+x.1"],
         "heron": ["1.dev0", "1rc1", "1", "1.0", "1.0.0.post1", "1.2", "2.0", "2.0.0", "1!0.1"],
         "crane": ["1~rc1", "1.0", "1.00", "0:1.0-0", "1.0-2", "1.0.1", "1.2", "01.2", "1:0.5"]}


def play(seed):
    r = random.Random(seed)
    deps = [dep(f"d{i}", r.choice(["t1", "t2"]), r.randint(1, 5), r.sample(range(7), r.randint(2, 7))) for i in range(6)]
    m = Model()
    m.load_reset(fleet(deps))
    reset(fleet(deps))
    token = {"feed": FEED, "scanner": SCAN, "ops": OPS, "team:t1": T1, "team:t2": T2}
    old, sent, history = [], [], []
    pkgs = [(e, p) for e in TEXTS for p in ["pa", "pb"]]

    def day():
        roll = r.random()
        if roll < 0.12 and m.day > 0:
            return r.randrange(m.day)
        if roll < 0.6:
            return m.day
        return m.day + r.choice([1, 2, 3, 9, 31])

    def named(e, p):
        return {"package": p} if e == "plain" and r.random() < 0.5 else {"ecosystem": e, "package": p}

    def fail(msg):
        raise Failure(f"seed {seed}, step {len(history)}: {msg}\n      last requests:\n        " + "\n        ".join(history[-6:]))

    def step():
        roll = r.random()
        key_, path, body, who = newkey(), None, None, None
        e, p = r.choice(pkgs)
        if roll < 0.10 and sent:
            path, body, who, key_ = r.choice(sent)
            if r.random() < 0.3 and type(body.get("day")) is int:
                body = {**body, "day": body["day"] + 1}
        elif roll < 0.28:
            who, path, body = "feed", "/releases", {**named(e, p), "version": r.choice(TEXTS[e]), "day": day()}
        elif roll < 0.35:
            have = [x["text"] for x in m.releases.get((e, p), {}).values()]
            who, path, body = "feed", "/yanks", {**named(e, p), "version": r.choice(have if have and r.random() < 0.7 else TEXTS[e]), "day": day()}
        elif roll < 0.49:
            a, b = r.sample(TEXTS[e], 2)
            ranges = [rng(r.choice([a, None]), r.choice([b, b, None]))]
            who, path = "feed", "/advisories"
            body = {"advisory_id": f"A{r.randrange(25)}", **named(e, p), "ranges": ranges, "severity": r.choice([0, 39, 40, 69, 70, 89, 90, 100]), "likelihood": r.randint(0, 1000), "day": day()}
        elif roll < 0.54:
            who, path, body = "feed", f"/advisories/A{r.randrange(25)}/exploited", {"day": day()}
        elif roll < 0.73:
            items = []
            for e2, p2 in r.sample(pkgs, r.randint(0, 4)):
                have = list(m.releases.get((e2, p2), {}))
                texts = [t for t in TEXTS[e2] if have and r.random() < 0.93 and __import__("model2").key(e2, t) in have] or TEXTS[e2]
                items.append({**named(e2, p2), "version": r.choice(texts)})
            who, path, body = "scanner", f"/deployments/d{r.randrange(7)}/scans", {"day": day(), "packages": items}
        elif roll < 0.79:
            body = {"day": day()}
            k = r.random()
            if k < 0.7:
                body["criticality"] = r.randint(1, 5)
            if k > 0.4:
                body["windows"] = r.sample(range(7), r.randint(2, 7))
            who, path = "ops", f"/deployments/d{r.randrange(7)}/changes"
        elif roll < 0.86:
            d0 = day()
            first = d0 + r.choice([-1, 0, 0, 1, 2, 5])
            who = r.choice(["ops", "team:t1", "team:t2"])
            path, body = "/freezes", {"deployment_id": f"d{r.randrange(7)}", "from": first, "until": first + r.choice([-1, 0, 1, 3, 9]), "day": d0}
        elif roll < 0.90:
            target = r.choice([{"role": "feed"}, {"role": "scanner"}, {"team_id": "t1"}, {"team_id": "t2"}, {"team_id": "t9"}])
            pool = old + list(token.values())
            fresh = r.choice(pool) if r.random() < 0.25 else f"tok-{seed}-{len(history)}"
            who, path, body = "ops", "/tokens", {**target, "token": fresh, "day": day()}
        else:
            who, path, body = "ops", "/plans", {"day": day(), "slots": r.choice([0, 1, 2, 3, 50, 1000])}
        k = r.random()
        if k < 0.04:
            body = {**body, "surprise": 1}
        elif k < 0.07:
            body = {**body, "day": r.choice([-1, "4", None, 2.5])}
        tok = token[who]
        if r.random() < 0.04:
            tok = r.choice(list(token.values()) + old + ["nobody"])
        history.append(f"POST {path} token={tok} key={key_} {json.dumps(body)}")

        before_day = m.day
        got = request("POST", path, body, token=tok, key=key_)
        planner = (lambda d, s: got.json["plan"]["upgrades"]) if path == "/plans" and got.status == 201 else (lambda d, s: [])
        caller = m.tokens.get(tok)
        fresh_key = caller is not None and (caller, key_) not in m.memory
        problems = []
        if path == "/plans" and got.status == 201 and fresh_key and type(body.get("day")) is int and type(body.get("slots")) is int:
            problems = m.plan_problems(body["day"], body["slots"], got.json["plan"]["upgrades"])
        status, resp = m.handle("POST", path, tok, key_, json.dumps(body).encode(), planner)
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
            sent.append((path, body, who, key_))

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
    check("T1", "T2", "T9", "T19", "T20", "T21", "T23", "T24", "T39", "R35", "R81")(fn)


for s in range(SEEDS):
    make(s)
