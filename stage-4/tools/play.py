"""Play world_4 sample quarters against the service in-process (no HTTP), for planner work.

    <harness venv python> tools/play.py --seeds 1,2,3,4,5 --policies starting,default

Uses the simulator `challenges/exposure/test/world_2.py` from the working folder (path in
WORLD_DIR or the default below). Prints each quarter's loss per policy, the score of each
policy against `starting` (held.quarter_score) and the slowest plan. world_2.audit runs on
every quarter. Not part of the image.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from urllib.parse import urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
WORLD_DIR = os.environ.get("WORLD_DIR", os.path.join(
    HERE, "../../../../starfield-buildathon-2026/challenges/exposure/test"))
sys.path.insert(0, os.path.abspath(WORLD_DIR))

import held  # noqa: E402
import world_4 as world  # noqa: E402  (stage 4: revisions, late scans, accepted risk)
from exposure.api import Service  # noqa: E402
from exposure.planner import DEFAULT_POLICY  # noqa: E402


class Local:
    """world_1.Http's interface over Service.handle."""

    def __init__(self, policy: str, folder: str):
        sys.set_int_max_str_digits(0)
        self.service = Service(os.path.join(folder, "state.db"))
        self.service.policy = DEFAULT_POLICY if policy == "default" else policy
        self.calls, self.slowest, self.slowest_plan = 0, 0.0, 0.0

    def _call(self, method, path, query, headers, body):
        started = time.monotonic()
        status, data = self.service.handle(method, path, query, headers, body)
        spent = time.monotonic() - started
        self.calls += 1
        self.slowest = max(self.slowest, spent)
        if path == "/plans":
            self.slowest_plan = max(self.slowest_plan, spent)
        return status, (json.loads(data) if data else None)

    def reset(self, body):
        status, _ = self._call("POST", "/_test/reset", "", {}, json.dumps(body).encode())
        assert status == 204, status

    def post(self, path, token, body, key):
        return self._call("POST", path, "", {"authorization": "Bearer " + token,
                                             "idempotency-key": key}, json.dumps(body).encode())

    def get(self, path, token, **params):
        status, answer = self._call("GET", path, urlencode(params),
                                    {"authorization": "Bearer " + token}, b"")
        if status != 200:
            raise world.WorldError(f"GET {path} answered {status}: {answer}")
        return answer

    def close(self):
        pass


def play(seed: int, policy: str, sizes: dict, roundtrip=False) -> dict:
    with tempfile.TemporaryDirectory() as d:
        service = Local(policy, d)
        played = world.World(world.make_quarter(seed, **sizes), service, 4)
        started = time.monotonic()
        result = played.play()
        world.audit(played)
        out = {"loss": result.loss, "seconds": round(time.monotonic() - started, 1),
               "slowest_plan": round(service.slowest_plan, 3),
               "slowest": round(service.slowest, 3)}
        if roundtrip:       # the export must import again (every plan re-checked)
            status, data = service.service.handle("GET", "/_test/export", "", {}, b"")
            other = Service(os.path.join(d, "again.db"))
            begun = time.monotonic()
            status, answer = other.handle("POST", "/_test/import", "", {}, data)
            assert status == 204, answer
            out["import"] = round(time.monotonic() - begun, 2)
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1,2,3,4,5")
    ap.add_argument("--policies", default="starting,default")
    ap.add_argument("--largest", action="store_true", help="largest quarter of spec §2")
    ap.add_argument("--profile", default="standard", choices=world.PROFILES)
    ap.add_argument("--roundtrip", action="store_true", help="export and import each quarter")
    a = ap.parse_args()
    sizes = {"profile": a.profile}
    if a.largest:
        big = world.largest(a.profile)
        sizes = {"deployments": big["deployments"], "teams": big["teams"],
                 "packages": big["packages"], "advisories": big["advisories"],
                 "days": big["days"], "profile": a.profile}
    policies = a.policies.split(",")
    totals = {p: [] for p in policies}
    for seed in map(int, a.seeds.split(",")):
        row = {p: play(seed, p, sizes, a.roundtrip) for p in policies}
        base = row[policies[0]]["loss"]
        for p in policies:
            totals[p].append(held.quarter_score(row[p]["loss"], base))
        print(f"seed {seed}: " + "  ".join(
            f"{p} loss={row[p]['loss']} score={held.quarter_score(row[p]['loss'], base)} "
            f"plan_max={row[p]['slowest_plan']}s any_max={row[p]['slowest']}s "
            f"import={row[p].get('import')}s "
            f"({row[p]['seconds']}s)" for p in policies), flush=True)
    for p in policies:
        print(f"{p}: mean score {sum(totals[p]) / len(totals[p]):.1f} vs {policies[0]}")


if __name__ == "__main__":
    main()
