"""Request handling in the spec's check order (§4):

token -> permission -> path ids -> body (incl. Idempotency-Key) -> repeated key -> stale_time
-> state. A response from the repeated-key step on is remembered for the caller's key and its
log row is committed before the reply. One lock serialises every request.
"""
import gc
import hashlib
import json
import os
import tempfile
import threading
from concurrent.futures import Future
from urllib.parse import parse_qs, unquote

from . import dashboard, ops, transfer, validate as v
from .errors import ApiError, invalid, not_found
from .model import State, team_caller
from .planner import DEFAULT_POLICY, POLICIES
from .store import Store
from .versions import ECOSYSTEMS

OK = 200


def encode(body) -> bytes:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def header_text(value):
    """A header value as the client meant it: header bytes arrive decoded as latin-1, and a
    client may have sent UTF-8 (so a key or token counts in characters, not bytes)."""
    if value is None:
        return None
    try:
        return value.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return value


class Request:
    __slots__ = ("method", "segments", "query", "headers", "body")

    def __init__(self, method, path, query, headers, body):
        self.method = method
        self.segments = [unquote(s) for s in path.split("/")[1:]] if path.startswith("/") else []
        self.query = query
        self.headers = headers   # lower-case name -> value
        self.body = body


class Service:
    def __init__(self, data_path: str):
        self.store = Store(data_path)
        self.state = self._load()
        gc.freeze()     # the loaded state lives long: keep it out of the collector's scans
        self.lock = threading.Lock()
        self.import_build = threading.Lock()
        self.pending_imports = {}
        self.import_replies = {}
        self.export_lock = threading.Lock()   # one export build at a time, outside self.lock
        # Only the environment selects the spec's §14 policy (for measurement); the default
        # planner is used otherwise.
        self.policy = "starting" if os.environ.get("EXPOSURE_PLANNER") == "starting" \
            else DEFAULT_POLICY

    def _load(self) -> State:
        reset_text, entries, floor = self.store.load()
        if reset_text is None:
            return State()
        state = transfer.replay(json.loads(reset_text), [json.loads(e) for e in entries],
                                entries, verify=False)
        state.floor = floor
        state.scan_floor = max(state.scan_floor, floor)     # E21: the floors agree
        return state

    def _plan(self, state, day, slots):
        return POLICIES[self.policy](state, day, slots)

    # ---------- entry ----------

    def handle(self, method: str, path: str, query: str, headers: dict, body):
        """Returns (status, body bytes or None)."""
        req = Request(method, path, query, headers, body)
        seg = req.segments
        if method == "POST" and seg == ["_test", "import"]:
            return self.import_((body,) if isinstance(body, bytes) else body)
        if not isinstance(body, bytes):
            req.body = b"".join(body)
        if method == "GET" and seg == ["health"]:
            return OK, encode({"status": "ok"})
        if method == "GET" and seg and seg[0] == "dashboard":
            found = dashboard.asset(seg[1:])         # no token: the page reads with the typed one
            if found is not None:
                return (OK,) + found
        route = self._route(method, seg)
        if route is None:
            return 404, encode(not_found("no such endpoint").body())
        if route in (self.reset, self.export):
            # These build their new state outside the lock and take it only to swap, so other
            # requests are not held behind a large import (spec §2: each keeps its own 1 s).
            try:
                return route(req)
            except ApiError as err:
                return err.status, encode(err.body())
        with self.lock:
            try:
                return route(req)
            except ApiError as err:
                return err.status, encode(err.body())
            except Exception:
                # Never leave memory ahead of disk: rebuild from what was committed.
                self.state = self._load()
                raise

    def _swap(self, state: State, reset_text: str):
        """Make `state` the service's state: durable first, then visible, under the lock."""
        with self.lock:
            try:
                self.store.replace(reset_text, state.log, state.floor)
            except Exception:
                self.state = self._load()
                raise
            self.state = state
        gc.freeze()     # the new state lives long; the old one is freed by reference counts

    def _route(self, method, seg):
        if method == "POST":
            if seg == ["_test", "reset"]:
                return self.reset
            found = ops.find(seg)
            if found is not None:
                return lambda req: self.post(req, *found)
        elif method == "GET":
            n = len(seg)
            if seg == ["_test", "export"]:
                return self.export
            if n == 2 and seg[0] == "deployments":
                return self.get_deployment
            if n == 2 and seg[0] == "advisories":
                return self.get_advisory
            if seg == ["exposures"]:
                return self.get_exposures
            if seg == ["summary"]:
                return self.get_summary
        return None

    # ---------- check-order helpers ----------

    def _caller(self, req, allowed):
        header = req.headers.get("authorization")
        caller = None
        if header is not None and header.startswith("Bearer "):
            token = header[len("Bearer "):]
            caller = self.state.caller_of.get(token)
            if caller is None:
                caller = self.state.caller_of.get(header_text(token))
        if caller is None:
            raise ApiError(401, "unauthenticated", "missing or unknown token")
        if ops.role_of(caller) not in allowed:
            raise ApiError(403, "forbidden", "this caller may not make this call")
        return caller

    # ---------- the seven POSTs ----------

    def post(self, req, operation, allowed):
        state = self.state
        caller = self._caller(req, allowed)
        held = {}

        def read_body():
            key = header_text(req.headers.get("idempotency-key"))
            if key is None or not 1 <= len(key) <= 200:
                raise invalid("Idempotency-Key header of 1 to 200 characters is required")
            held["key"] = key
            return v.parse_json(req.body)

        body, decide = operation(state, caller, req.segments, read_body, self._plan)
        path = "/" + "/".join(req.segments)
        status, data, recorded = ops.execute(state, caller, held["key"], path, body, decide,
                                             encode)
        if recorded:
            self.store.append(state.log[-1])
        return status, data

    # ---------- /_test ----------

    def reset(self, req):
        body = v.parse_json(req.body)
        ops.validate_reset(body)
        state = State.from_reset(body)
        # The validated text parses back to the same body; storing it as received keeps a
        # large reset quick (export re-canonicalises it).
        self._swap(state, req.body.decode("utf-8"))
        return 204, None

    def export(self, req):
        """The document of a state the service held during this request. Under the lock only a
        cheap capture is taken; the document is assembled outside it. One build serves every
        export that arrived before its capture, so exports between writes share builds
        instead of queueing one full serialisation per write."""
        with self.lock:
            state = self.state
            arrived = len(state.log)
            held = state.read_cache.get("export")
            if held is not None and held[0] >= arrived:
                return OK, held[1]
        with self.export_lock:
            held = state.read_cache.get("export")
            if state is self.state and held is not None and held[0] >= arrived:
                return OK, held[1]       # built by another export after this one arrived
            with self.lock:
                state = self.state
                captured = len(state.log)
                parts = transfer.capture(state)
            data = transfer.assemble(parts)
            held = state.read_cache.get("export")
            if held is None or held[0] < captured:
                state.read_cache["export"] = (captured, data)
            return OK, data

    def _cached(self, name, build):
        """A document of the committed state, rebuilt only after a write. Every write appends
        to the state's log (reset and import make a new state), so the log length names the
        committed state."""
        state = self.state
        held = state.read_cache.get(name)
        if held is None or held[0] != len(state.log):
            held = (len(state.log), build(state))
            state.read_cache[name] = held
        return held[1]

    def import_(self, blocks):
        """Spool uploads in bounded blocks; only one private replay state at a time.
        Equal uploads can share a result only before the build closes for publication.
        The fingerprint covers the complete wire document, not its claimed digest.
        """
        with tempfile.TemporaryFile() as spool:
            digest = hashlib.sha256()
            for block in blocks:
                digest.update(block)
                spool.write(block)
            fingerprint = digest.digest()
            with self.lock:
                pending = self.pending_imports.get(fingerprint)
                if pending is None:
                    self.pending_imports[fingerprint] = result = Future()
            if pending is None:
                try:
                    result.set_result(self._restore(spool, fingerprint))
                except ApiError as err:
                    result.set_result((err.status, encode(err.body())))
                except BaseException as exc:
                    result.set_exception(exc)
                    raise
                return result.result()
        return pending.result()

    def _restore(self, spool, fingerprint):
        with self.import_build:
            replies = {}
            try:
                spool.seek(0)
                state = transfer.import_document(spool.read(), self.import_replies, replies)
            except BaseException:
                replies.clear()
                raise
            finally:
                with self.lock:
                    del self.pending_imports[fingerprint]
                    self.import_replies = replies if self.pending_imports else {}
            self._swap(state, v.canonical(state.reset_body))
        return 204, None

    # ---------- reads ----------

    def get_advisory(self, req):
        self._caller(req, {"ops"})
        adv = ops.path_advisory(self.state, req.segments[1])
        return OK, encode({"advisory": adv.to_json()})

    def _as_of(self, params):
        """The optional `as_of` (stage-3 "Reading the past"): a day from the read floor (0, or
        the highest day of an imported stage-2 document) to the highest accepted day."""
        if "as_of" not in params:
            return None
        values = params["as_of"]
        text = values[0]
        state = self.state
        if len(values) != 1 or not (text.isascii() and text.isdigit()) or \
                not state.floor <= int(text) <= state.highest_day:
            raise invalid(f"as_of must be a day from {state.floor} to {state.highest_day}")
        return int(text)

    def _known(self, params, day):
        """The optional `known` (stage-4 "Reading what was known"), checked after `as_of`: a
        day from `as_of` (and an imported stage-3 document's highest day) to the highest
        accepted day. Returns the acceptance order it cuts the log at, or None for now."""
        if "known" not in params:
            return None
        values = params["known"]
        text = values[0]
        state = self.state
        low = max(day if day is not None else 0, state.scan_floor)
        if day is None or len(values) != 1 or not (text.isascii() and text.isdigit()) or \
                not low <= int(text) <= state.highest_day:
            raise invalid(f"known needs as_of and must be a day from {low} to {state.highest_day}")
        return state.known_cut(int(text))

    def get_deployment(self, req):
        caller = self._caller(req, {"ops", "team"})
        dep = ops.path_deployment(self.state, caller, req.segments[1])
        day = self._as_of(parse_qs(req.query, keep_blank_values=True))
        return OK, encode({"deployment": dep.to_json(day)})

    def get_exposures(self, req):
        caller = self._caller(req, {"ops", "team"})
        params = parse_qs(req.query, keep_blank_values=True)
        for name, values in params.items():
            if name in ("deployment_id", "limit", "after", "ecosystem") and len(values) != 1:
                raise invalid(f"{name} may be given once")
        ecosystem = None
        if "ecosystem" in params:
            ecosystem = params["ecosystem"][0]
            if ecosystem not in ECOSYSTEMS:          # "" included
                raise invalid("ecosystem must be one of plain, wren, heron, crane")
        limit = 100
        if "limit" in params:
            text = params["limit"][0]
            if not (text.isascii() and text.isdigit()) or not 1 <= int(text) <= 500:
                raise invalid("limit must be an integer from 1 to 500")
            limit = int(text)
        after = None
        if "after" in params:
            parts = params["after"][0].split("/")
            if len(parts) != 2 or not all(v.ID_RE.fullmatch(p) for p in parts):
                raise invalid("after must be <deployment_id>/<advisory_id>")
            after = (parts[0], parts[1])
        day = self._as_of(params)
        cut = self._known(params, day)
        state = self.state
        if "deployment_id" in params:
            only = ops.path_deployment(state, caller, params["deployment_id"][0])
            dep_ids = [only.deployment_id]
        elif caller.startswith("team:"):
            dep_ids = [d for d in state.deployment_order
                       if team_caller(state.deployments[d].team_id) == caller]
        else:
            dep_ids = state.deployment_order
        return OK, encode(page_exposures(state, dep_ids, after, limit, ecosystem, day, cut))

    def get_summary(self, req):
        self._caller(req, {"ops"})
        params = parse_qs(req.query, keep_blank_values=True)
        day = self._as_of(params)
        cut = self._known(params, day)
        if cut is not None:
            return OK, self.state.known_summary(day, cut, encode)
        if day is None or day == self.state.highest_day:     # the end of today is now
            return OK, self._cached("summary", lambda state: encode(state.summary()))
        return OK, self.state.past_summary(day, encode)


def page_exposures(state: State, dep_ids, after, limit, ecosystem=None, day=None,  # pylint: disable=too-many-arguments
                   cut=None) -> dict:
    """Open exposures ordered by the pair (deployment_id, advisory_id), strictly after `after`,
    only of packages in `ecosystem` when one is given; with `day`, those open at its end (as
    known before request `cut` when given)."""
    import bisect
    start = 0 if after is None else bisect.bisect_left(dep_ids, after[0])
    out = []
    has_more = False
    affected = None if cut is None else state.known_affected(day, cut)
    for dep_id in dep_ids[start:]:
        view = None
        if cut is not None:
            exposures, view = state.known_open(state.deployments[dep_id], day, cut, ecosystem,
                                               affected)
        else:
            exposures = state.exposures.get(dep_id) if day is None else \
                state.open_as_of(dep_id, day, ecosystem)
        if not exposures:
            continue
        adv_ids = sorted(exposures)
        if ecosystem is not None:
            adv_ids = [a for a in adv_ids if state.advisories[a].ecosystem == ecosystem]
        if after is not None and dep_id == after[0]:
            adv_ids = adv_ids[bisect.bisect_right(adv_ids, after[1]):]
        if not adv_ids:
            continue
        dep = state.deployments[dep_id]
        for adv_id in adv_ids:
            if len(out) == limit:
                has_more = True
                break
            out.append(state.exposure_json(dep, adv_id, exposures[adv_id], day, view))
        if has_more:
            break
    return {"exposures": out, "has_more": has_more}
