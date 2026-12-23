#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker compose config -q
docker image inspect hyperagent-web:@VERSION@-@ARCH@ >/dev/null 2>&1 || docker load -i image.tar
docker compose up -d --no-build --pull never --wait --wait-timeout 150
echo "HyperAgent is ready. Default URL http://localhost:8866"
