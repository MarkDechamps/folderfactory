#!/usr/bin/env bash
# Spike: filtering Docker socket proxy; client containers only ever see the proxy, never the real socket.
set -u
D=$(cd "$(dirname "$0")" && pwd)
docker rm -f fx-sockproxy >/dev/null 2>&1; docker network rm fx-sock >/dev/null 2>&1
docker network create fx-sock >/dev/null
docker run -d --name fx-sockproxy --network fx-sock -v /var/run/docker.sock:/var/run/docker.sock -v "$D/sockproxy.py:/p.py:ro" \
  python:3.12-alpine python /p.py run42 alpine redis postgres >/dev/null
sleep 2
cli() { docker run --rm --network fx-sock -e DOCKER_HOST=tcp://fx-sockproxy:2375 docker:cli "$@" 2>&1 | tail -${TAIL:-4}; }
echo "a version:";            TAIL=1 cli docker version --format '{{.Server.Version}}'
echo "b run alpine (allowed):"; cli docker run --rm alpine echo hello-from-allowed
echo "c privileged:";         cli docker run --rm --privileged alpine true
echo "d host bind /:";        cli docker run --rm -v /:/host alpine ls /host
echo "e --pid=host:";         cli docker run --rm --pid=host alpine true
echo "f --network=host:";     cli docker run --rm --network=host alpine true
echo "g --cap-add:";          cli docker run --rm --cap-add SYS_ADMIN alpine true
echo "h image not on allowlist:"; cli docker run --rm busybox true
echo "i docker build:";       cli sh -c 'echo "FROM alpine" | docker build -q -'
echo "j stop a container we do not own:"; cli docker stop fx-proxy
echo "k list (info leak check):"; TAIL=3 cli docker ps --format '{{.Names}}'
echo "l labelled container is stoppable/removable by its owner:"; cli sh -c 'id=$(docker run -d alpine sleep 60); docker inspect -f "{{index .Config.Labels \"factory.run\"}}" $id; docker rm -f $id >/dev/null && echo removed'
echo "--- proxy decisions"; docker logs fx-sockproxy 2>&1 | grep -c ALLOW | sed 's/^/allowed requests: /'; docker logs fx-sockproxy 2>&1 | grep DENY
