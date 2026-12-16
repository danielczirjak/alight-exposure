"""Durable state in SQLite (spec §2, §12): every accepted change, the highest day and the
remembered response commit in one fsync'd transaction before the reply.

Days and other unbounded integers are stored as decimal TEXT so they stay exact.
"""
import json
import os
import sqlite3

from .model import Advisory, Deployment, Exposure, State

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS callers (caller TEXT PRIMARY KEY, token TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS token_history (token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS teams (team_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS deployments (deployment_id TEXT PRIMARY KEY, team_id TEXT NOT NULL,
    criticality INTEGER NOT NULL, windows TEXT NOT NULL, packages TEXT NOT NULL,
    last_scan_day TEXT);
CREATE TABLE IF NOT EXISTS releases (package TEXT NOT NULL, version TEXT NOT NULL,
    day TEXT NOT NULL, PRIMARY KEY (package, version));
CREATE TABLE IF NOT EXISTS advisories (advisory_id TEXT PRIMARY KEY, doc TEXT NOT NULL,
    seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS exposures (deployment_id TEXT NOT NULL, advisory_id TEXT NOT NULL,
    opened_day TEXT NOT NULL, fix_by TEXT NOT NULL, PRIMARY KEY (deployment_id, advisory_id));
CREATE TABLE IF NOT EXISTS plans (day TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS remembered (caller TEXT NOT NULL, key TEXT NOT NULL,
    path TEXT NOT NULL, body_digest TEXT NOT NULL, status INTEGER NOT NULL,
    response TEXT NOT NULL, PRIMARY KEY (caller, key));
"""
TABLES = ("meta", "callers", "token_history", "teams", "deployments", "releases",
          "advisories", "exposures", "plans", "remembered")


def _day_text(value):
    return None if value is None else str(value)


def _day(text):
    return None if text is None else int(text)


class Store:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)
        self._adv_seq = 0

    # ---------- loading ----------

    def load(self) -> State:
        state = State()
        db = self.db
        row = db.execute("SELECT v FROM meta WHERE k='highest_day'").fetchone()
        state.highest_day = int(row[0]) if row else 0
        state.teams = {r[0] for r in db.execute("SELECT team_id FROM teams")}
        for caller, token in db.execute("SELECT caller, token FROM callers"):
            state.token_of[caller] = token
            state.caller_of[token] = caller
        state.token_history = {r[0] for r in db.execute("SELECT token FROM token_history")}
        for dep_id, team_id, crit, windows, packages, last in db.execute(
                "SELECT deployment_id, team_id, criticality, windows, packages, last_scan_day "
                "FROM deployments"):
            state.add_deployment(Deployment(dep_id, team_id, crit, json.loads(windows),
                                            json.loads(packages), _day(last)))
        for package, version, day in db.execute("SELECT package, version, day FROM releases"):
            state.add_release(package, version, int(day))
        for doc, seq in db.execute("SELECT doc, seq FROM advisories ORDER BY seq"):
            state.add_advisory_record(advisory_from_json(json.loads(doc)))
            self._adv_seq = max(self._adv_seq, seq)
        for dep_id, adv_id, opened, fix_by in db.execute(
                "SELECT deployment_id, advisory_id, opened_day, fix_by FROM exposures"):
            state.exposures.setdefault(dep_id, {})[adv_id] = Exposure(int(opened), int(fix_by))
        for day, doc in db.execute("SELECT day, doc FROM plans"):
            state.plans[int(day)] = json.loads(doc)
        for caller, key, path, digest, status, response in db.execute(
                "SELECT caller, key, path, body_digest, status, response FROM remembered"):
            state.remembered[(caller, key)] = (path, digest, status, response.encode("utf-8"))
        state.dirty.clear()
        return state

    # ---------- writing ----------

    def commit(self, state: State, remembered=None):
        """Write the rows `state.dirty` names, the highest day and one remembered response."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            for item in state.dirty:
                self._write(state, item)
            if remembered is not None:
                (caller, key), (path, digest, status, body) = remembered
                db.execute("INSERT INTO remembered VALUES (?,?,?,?,?,?)",
                           (caller, key, path, digest, status, body.decode("utf-8")))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('highest_day', ?)",
                       (str(state.highest_day),))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            state.dirty.clear()

    def replace_all(self, state: State):
        """Replace every row with `state` in one transaction (reset and import)."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            for table in TABLES:
                db.execute(f"DELETE FROM {table}")
            db.execute("INSERT INTO meta VALUES ('highest_day', ?)", (str(state.highest_day),))
            db.executemany("INSERT INTO teams VALUES (?)", [(t,) for t in state.teams])
            db.executemany("INSERT INTO callers VALUES (?,?)", list(state.token_of.items()))
            db.executemany("INSERT INTO token_history VALUES (?)",
                           [(t,) for t in state.token_history])
            db.executemany("INSERT INTO deployments VALUES (?,?,?,?,?,?)",
                           [self._deployment_row(d) for d in state.deployments.values()])
            db.executemany("INSERT INTO releases VALUES (?,?,?)",
                           [(p, v, str(d)) for (p, v), d in state.release_day.items()])
            self._adv_seq = 0
            for adv in state.advisories.values():
                self._adv_seq += 1
                db.execute("INSERT INTO advisories VALUES (?,?,?)",
                           (adv.advisory_id, json.dumps(adv.to_json()), self._adv_seq))
            db.executemany("INSERT INTO exposures VALUES (?,?,?,?)",
                           [(dep_id, adv_id, str(e.opened_day), str(e.fix_by))
                            for dep_id, exps in state.exposures.items()
                            for adv_id, e in exps.items()])
            db.executemany("INSERT INTO plans VALUES (?,?)",
                           [(str(day), json.dumps(plan)) for day, plan in state.plans.items()])
            db.executemany("INSERT INTO remembered VALUES (?,?,?,?,?,?)",
                           [(caller, key, path, digest, status, body.decode("utf-8"))
                            for (caller, key), (path, digest, status, body)
                            in state.remembered.items()])
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            state.dirty.clear()

    @staticmethod
    def _deployment_row(dep: Deployment):
        return (dep.deployment_id, dep.team_id, dep.criticality, json.dumps(dep.windows),
                json.dumps(dep.packages), _day_text(dep.last_scan_day))

    def _write(self, state: State, item):
        db = self.db
        kind = item[0]
        if kind == "deployment":
            dep = state.deployments[item[1]]
            db.execute("INSERT OR REPLACE INTO deployments VALUES (?,?,?,?,?,?)",
                       self._deployment_row(dep))
        elif kind == "exposure":
            _, dep_id, adv_id = item
            exposure = state.exposures.get(dep_id, {}).get(adv_id)
            if exposure is None:
                db.execute("DELETE FROM exposures WHERE deployment_id=? AND advisory_id=?",
                           (dep_id, adv_id))
            else:
                db.execute("INSERT OR REPLACE INTO exposures VALUES (?,?,?,?)",
                           (dep_id, adv_id, str(exposure.opened_day), str(exposure.fix_by)))
        elif kind == "release":
            _, package, version = item
            db.execute("INSERT INTO releases VALUES (?,?,?)",
                       (package, version, str(state.release_day[(package, version)])))
        elif kind == "advisory":
            adv = state.advisories[item[1]]
            row = db.execute("SELECT seq FROM advisories WHERE advisory_id=?",
                             (adv.advisory_id,)).fetchone()
            if row is None:
                self._adv_seq += 1
                seq = self._adv_seq
            else:
                seq = row[0]
            db.execute("INSERT OR REPLACE INTO advisories VALUES (?,?,?)",
                       (adv.advisory_id, json.dumps(adv.to_json()), seq))
        elif kind == "plan":
            db.execute("INSERT INTO plans VALUES (?,?)",
                       (str(item[1]), json.dumps(state.plans[item[1]])))
        elif kind == "caller":
            db.execute("INSERT OR REPLACE INTO callers VALUES (?,?)",
                       (item[1], state.token_of[item[1]]))
        elif kind == "history":
            db.execute("INSERT OR IGNORE INTO token_history VALUES (?)", (item[1],))
        else:
            raise ValueError(f"unknown dirty item {item!r}")


def advisory_from_json(doc: dict) -> Advisory:
    return Advisory(doc["advisory_id"], doc["package"], doc["ranges"], doc["severity"],
                    doc["likelihood"], doc["published_day"], doc["exploited_day"])
