"""Check that the cached planners give exactly the reference planners' plans.

    <harness venv python> -B tools/plan_equivalence.py --seeds 1,2,3 [--largest]

Plays world_1 sample quarters in-process (see tools/play.py). On every plan day it computes
each policy both ways (cached and reference, both with slots and with 1000 slots) and stops at
the first difference. Not part of the image.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import play  # noqa: E402
from exposure import planner  # noqa: E402

checked = {"plans": 0}


def checking(name):
    cached, reference = planner.POLICIES[name], planner.REFERENCES[name]

    def policy(state, day, slots):
        for want in {slots, 1000}:
            other = "risk" if name == "starting" else "starting"
            for which in (name, other):
                got = planner.POLICIES_CACHED[which](state, day, want)
                ref = planner.REFERENCES[which](state, day, want)
                if got != ref:
                    sys.exit(f"{which} differs on day {day} slots {want}:\n"
                             f"cached    {got[:5]}...\nreference {ref[:5]}...")
            checked["plans"] += 1
        return cached(state, day, slots)
    del reference
    return policy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--largest", action="store_true")
    a = ap.parse_args()
    planner.POLICIES_CACHED = dict(planner.POLICIES)
    planner.POLICIES["risk"] = checking("risk")
    sizes = {}
    if a.largest:
        big = play.world.largest()
        sizes = {k: big[k] for k in ("deployments", "teams", "packages", "advisories")}
        sizes["days"] = big["days"]
    for seed in map(int, a.seeds.split(",")):
        result = play.play(seed, "risk", sizes)
        print(f"seed {seed}: loss {result['loss']}, plans identical so far: {checked['plans']}",
              flush=True)


if __name__ == "__main__":
    main()
