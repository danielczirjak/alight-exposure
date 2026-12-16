# Exposure, stage 1

## Build and start

From this folder (`stage-1/`), one command builds the image and starts the service on port 8080:

```sh
docker build -t exposure-stage-1 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-1
```

`GET http://127.0.0.1:8080/health` answers `200 {"status":"ok"}` once the service is ready.
Nothing is downloaded at run time: the image uses the Python standard library only.

Configuration (environment):

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | Port the HTTP server listens on |
| `EXPOSURE_DATA` | `/var/lib/exposure/state.db` | SQLite file holding all state (kept across a container restart) |

To run without Docker (Python 3.12 or newer): `PORT=8080 EXPOSURE_DATA=/tmp/exposure/state.db python3 -m exposure`.

## Structure

| Module | Role |
|---|---|
| `exposure/server.py` | HTTP/1.1 front end (stdlib `ThreadingHTTPServer`), JSON in and out |
| `exposure/api.py` | Routing and the spec's check order: token, permission, path ids, body, repeated key, `stale_time`, state |
| `exposure/validate.py` | Strict JSON parsing and field, id, package, version and range formats |
| `exposure/model.py` | In-memory domain state: deployments, releases, advisories, exposures, plans, tokens |
| `exposure/planner.py` | Plan policies; `starting` is the spec's §14 policy |
| `exposure/store.py` | SQLite persistence: one fsync'd transaction per accepted request |
| `exposure/transfer.py` | `/_test/export` and `/_test/import`: digest plus invariant validation |

How it holds the rules:

- **One lock** serialises every request, so concurrent requests and same-key retries see a single order.
- **Durability**: a request that reaches the repeated-key step commits its state rows, the highest
  accepted day and its remembered response in one SQLite transaction (WAL, `synchronous=FULL`)
  before the reply is written. On start the service loads the database into memory, then listens.
- **Exact numbers**: Python integers throughout; days are stored as decimal text.
- **Retries**: responses are remembered per caller and key with the path and a SHA-256 of the
  canonical request body; a repeat replays status and body, a mismatch is `409 idempotency_key_reuse`.
- **Export/import**: the document is a snapshot of all state with a SHA-256 digest over its
  canonical JSON. Import checks the digest and every invariant (formats, token history,
  exposures exactly as rule 2 gives them, fix-by days, plan rules) before replacing state.
