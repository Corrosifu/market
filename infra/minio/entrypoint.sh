#!/bin/sh
set -eu
mkdir -p /data/raw /data/staging /data/curated /data/consumption
exec minio server /data --console-address :9001 "$@"
