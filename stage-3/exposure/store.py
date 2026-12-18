"""Durable state in SQLite (spec §2, §12).

The store keeps the accepted reset body and the log of every request that reached the
repeated-key step: [caller, key, path, body, status, response] as canonical JSON text. A
request's log row commits (fsync'd, WAL + synchronous=FULL) before its reply is written, and
that one row carries the state change, the highest day and the remembered response together.
On start the service replays the log to rebuild its state.
"""
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY, entry TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: str):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    def load(self):
        """(reset body text or None, [log entry text, ...] in order, read floor)."""
        row = self.db.execute("SELECT v FROM meta WHERE k='reset'").fetchone()
        floor = self.db.execute("SELECT v FROM meta WHERE k='floor'").fetchone()
        entries = [r[0] for r in self.db.execute("SELECT entry FROM log ORDER BY seq")]
        return (row[0] if row else None), entries, (int(floor[0]) if floor else 0)

    def append(self, entry: str):
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("INSERT INTO log (entry) VALUES (?)", (entry,))
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:          # SQLite may already have rolled back (disk full)
                db.execute("ROLLBACK")
            raise

    def replace(self, reset_text: str, entries, floor: int = 0):
        """Replace everything in one transaction (reset and import). `floor` is the earliest
        day a read of the past may ask for (stage 3: after importing a stage-2 export)."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("DELETE FROM log")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('reset', ?)", (reset_text,))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('floor', ?)", (str(floor),))
            db.executemany("INSERT INTO log (seq, entry) VALUES (?, ?)",
                           ((i, e) for i, e in enumerate(entries, 1)))
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:          # SQLite may already have rolled back (disk full)
                db.execute("ROLLBACK")
            raise
