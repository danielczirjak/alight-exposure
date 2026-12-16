#!/bin/sh
# T59: the carried-over stage-1 checks against the stage-2 image on an --internal Docker network (no outbound access).
#   ./offline_stage1.sh ../../stage-2
set -e
stage=$(cd "$1" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
id="verifier-s2-offline-$$"
cleanup() {
  docker rm -f -v "$id-svc" >/dev/null 2>&1 || true
  docker network rm "$id-net" >/dev/null 2>&1 || true
  docker image rm -f "$id-img" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker build -q -t "$id-img" "$stage" >/dev/null
docker network create --internal "$id-net" >/dev/null
docker run -d --name "$id-svc" --network "$id-net" --network-alias svc --cpus 2 --memory 3g -e PORT=8080 "$id-img" >/dev/null 2>&1
docker run --rm --network "$id-net" -v "$here/..:/verification:ro" -e BASE_URL=http://svc:8080 -e PYTHONDONTWRITEBYTECODE=1 python:3.12-alpine python -c '
import runpy, sys, time, urllib.request
t0 = time.time()
while True:
    try:
        urllib.request.urlopen("http://svc:8080/health", timeout=2); break
    except Exception as e:
        if time.time() - t0 > 60: sys.exit("not healthy within 60 s on the internal network: %r" % e)
        time.sleep(0.3)
sys.argv = ["/verification/stage-2/run_stage1.py"]
runpy.run_path(sys.argv[0], run_name="__main__")
'
