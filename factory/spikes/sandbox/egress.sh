#!/usr/bin/env bash
# Spike: proxy-only egress. Agent containers on an --internal network; the only peer is an allowlisting proxy.
set -u
D=$(cd "$(dirname "$0")" && pwd)
docker rm -f fx-proxy >/dev/null 2>&1; docker network rm fx-int >/dev/null 2>&1
docker network create --internal fx-int >/dev/null
docker run -d --name fx-proxy --network fx-int -v "$D/proxy.py:/proxy.py:ro" python:3.12-alpine \
  python /proxy.py 3128 pypi.org files.pythonhosted.org registry.npmjs.org api.anthropic.com >/dev/null
docker network connect bridge fx-proxy
sleep 2
P=http://fx-proxy:3128
run() { docker run --rm --network fx-int -e HTTPS_PROXY=$P -e HTTP_PROXY=$P -e NO_PROXY= "$@"; }
echo "1 direct (no proxy) to pypi.org:"; docker run --rm --network fx-int curlimages/curl -sS -m 8 -o /dev/null -w '%{http_code}\n' https://pypi.org 2>&1 | tail -1
echo "2 via proxy, allowed pypi.org:"; run curlimages/curl -sS -m 15 -o /dev/null -w '%{http_code}\n' https://pypi.org 2>&1 | tail -1
echo "3 via proxy, denied example.com:"; run curlimages/curl -sS -m 15 -o /dev/null -w '%{http_code}\n' https://example.com 2>&1 | tail -1
echo "4 DNS resolution of an external name from the internal network:"; docker run --rm --network fx-int alpine:3.20 sh -c 'getent hosts example.com || echo "no resolution"'
echo "5 pip install through proxy (non-root):"; run --user 1000:1000 -e HOME=/tmp python:3.12-slim sh -c 'pip install -q --no-cache-dir --target /tmp/x requests 2>&1 | tail -2; ls /tmp/x | head -2'
echo "--- proxy log"; docker logs fx-proxy 2>&1 | sort | uniq -c
