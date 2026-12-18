"""Check that the cached planners give exactly the reference planners' plans.

    <harness venv python> -B tools/plan_equivalence.py --seeds 1,2,3 [--largest]

Plays world_2 sample quarters in-process (see tools/play.py). On every plan day it computes
each policy that has a reference version both ways (cached and reference, at 0, 1, the day's
and 1000 slots) and stops at the first difference; the quarter itself is played with the
default planner. Not part of the image.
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
    cached = planner.POLICIES[name]

    def policy(state, day, slots):
        for want in {0, 1, slots, 1000}:
            for which in planner.REFERENCES:
                got = planner.POLICIES_CACHED[which](state, day, want)
                ref = planner.REFERENCES[which](state, day, want)
                if got != ref:
                    sys.exit(f"{which} differs on day {day} slots {want}:\n"
                             f"cached    {got[:5]}...\nreference {ref[:5]}...")
            checked["plans"] += 1
        return cached(state, day, slots)
    return policy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--largest", action="store_true")
    a = ap.parse_args()
    planner.POLICIES_CACHED = dict(planner.POLICIES)
    planner.POLICIES[planner.DEFAULT_POLICY] = checking(planner.DEFAULT_POLICY)
    sizes = {}
    if a.largest:
        big = play.world.largest()
        sizes = {k: big[k] for k in ("deployments", "teams", "packages", "advisories")}
        sizes["days"] = big["days"]
    for seed in map(int, a.seeds.split(",")):
        result = play.play(seed, "default", sizes)
        print(f"seed {seed}: loss {result['loss']}, plans identical so far: {checked['plans']}",
              flush=True)


if __name__ == "__main__":
    main()
