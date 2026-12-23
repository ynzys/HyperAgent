#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker load -i image.tar
exec sh start.sh
