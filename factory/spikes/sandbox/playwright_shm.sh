#!/usr/bin/env bash
# Spike: Playwright/Chromium in a hardened non-root container; shm and sandbox variants. Each run is time-boxed.
for cfg in "default-64MB-shm|" "shm-1g|--shm-size=1g" "ipc-host|--ipc=host"; do
  name=${cfg%%|*}; flags=${cfg#*|}
  for sb in "chromium-sandbox|" "no-sandbox|--no-sandbox"; do
    sn=${sb%%|*}; sf=${sb#*|}
    printf '%-18s %-17s ' "$name" "$sn"
    docker rm -f fx-pw >/dev/null 2>&1
    out=$(timeout -s KILL 100 docker run --name fx-pw $flags --cap-drop ALL --security-opt no-new-privileges fx-runner:spike node /opt/pw/pw_test.js $sf 2>&1 | tail -1)
    rc=$?
    docker rm -f fx-pw >/dev/null 2>&1
    echo "${out:-TIMEOUT/HANG (no output in 100s)}"
  done
done
