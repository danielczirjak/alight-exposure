"""A stage-1 export may hold only what stage 1 accepts (T25/T26).

    python3 -m unittest discover -s stage-2/tests

Takes the mid-quarter stage-1 export made by tools/stage1_fixtures.py (STAGE1_FIXTURES, or
the default band-work/fixtures/stage-1-exports) and adds one request stage 1 would refuse:
a release naming an ecosystem, a heron release, a yank and a freeze. Each forgery is made as
consistent as a forger with this build could make it: its log row, its remembered entry, the
stage-1 snapshot and the seal are all recomputed by this build's own replay with the era-1
rule switched off. Import must still refuse every one with 422, and import the untouched
fixture.
"""
import copy
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.set_int_max_str_digits(0)
from exposure import transfer, validate as v  # noqa: E402
from exposure.errors import ApiError  # noqa: E402

FIXTURES = os.environ.get("STAGE1_FIXTURES", os.path.join(
    HERE, "../../../fixtures/stage-1-exports"))
MID = os.path.join(FIXTURES, "mid.json")


def seal(doc):
    data = doc["state"]
    sections = {k: x for k, x in data.items() if k not in ("_log", "_reset")}
    whole = "".join(('{"_log":[', ",".join(v.canonical(e) for e in data["_log"]),
                     '],"_reset":', v.canonical(data["_reset"]), ",",
                     v.canonical(sections)[1:]))
    doc["digest"] = hashlib.sha256(whole.encode("utf-8")).hexdigest()
    return doc


def forged(doc, caller, path, body):
    """The stage-1 document with one more request, made consistent by this build's replay
    with the era-1 rule off."""
    bad = copy.deepcopy(doc)
    data = bad["state"]
    state = transfer.replay(data["_reset"], [transfer._stage1_row(e) for e in data["_log"]],  # pylint: disable=protected-access
                            None, verify=False)
    day = state.highest_day
    body = dict(body, day=day)
    key = "forged-" + path.strip("/").replace("/", "-")
    rule, names = transfer.STAGE1_OPERATIONS, transfer._names_ecosystem  # pylint: disable=protected-access
    try:
        transfer._names_ecosystem = lambda _body: False  # pylint: disable=protected-access
        transfer.STAGE1_OPERATIONS = frozenset(
            __import__("exposure.ops", fromlist=["x"]).__dict__[n]
            for n in ("post_release", "post_advisory", "post_exploited", "post_scan",
                      "post_change", "post_token", "post_plan", "post_yank", "post_freeze"))
        # Find what this build answers, then record it as the stage-1 answer.
        probe = transfer.replay(data["_reset"], [transfer._stage1_row(e) for e in data["_log"]],  # pylint: disable=protected-access
                                None, verify=False)
        from exposure import ops  # pylint: disable=import-outside-toplevel
        operation = ops.find(path[1:].split("/"))[0]
        _body, decide = operation(probe, caller, path[1:].split("/"), lambda: body, None)
        status, data_bytes, _rec = ops.execute(probe, caller, key, path, body, decide,
                                               transfer.encode)
        answer = transfer.encode(transfer.without_ecosystem(json.loads(data_bytes)))
        data["_log"].append([caller, key, path, body, status, answer.decode("utf-8")])
        state = transfer.replay(data["_reset"], [transfer._stage1_row(e) for e in data["_log"]],  # pylint: disable=protected-access
                                None, verify=False)
        for name, value in transfer.stage1_sections(state).items():
            data[name] = value
    finally:
        transfer.STAGE1_OPERATIONS = rule
        transfer._names_ecosystem = names  # pylint: disable=protected-access
    return seal(bad)


@unittest.skipUnless(os.path.exists(MID), f"no stage-1 fixture at {MID}")
class Stage1Forgeries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(MID, "rb") as fh:
            cls.raw = fh.read()
        cls.doc = json.loads(cls.raw)

    def refused(self, doc):
        with self.assertRaises(ApiError) as caught:
            transfer.import_document(json.dumps(doc).encode())
        self.assertEqual(caught.exception.status, 422)

    def test_the_fixture_itself_imports(self):
        transfer.import_document(self.raw)

    def test_a_release_naming_an_ecosystem(self):
        self.refused(forged(self.doc, "feed", "/releases",
                            {"ecosystem": "wren", "package": "zz", "version": "1.0.0"}))

    def test_a_heron_release(self):
        self.refused(forged(self.doc, "feed", "/releases",
                            {"ecosystem": "heron", "package": "zz", "version": "2.0"}))

    def test_a_yank(self):
        first = self.doc["state"]["releases"][0]
        self.refused(forged(self.doc, "feed", "/yanks",
                            {"package": first[0], "version": first[1]}))

    def test_a_freeze(self):
        dep = self.doc["state"]["deployments"][0][0]
        self.refused(forged(self.doc, "ops", "/freezes",
                            {"deployment_id": dep, "from": 10 ** 6, "until": 10 ** 6}))


if __name__ == "__main__":
    unittest.main()
