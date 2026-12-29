#!/bin/sh
set -eu

echo "Starting backend entrypoint" >&2
# Railway mounts persistent volumes as root after the image has been built.
# Fix only the mount-point ownership, then drop privileges before Python starts.
if [ "$(id -u)" = "0" ]; then
    mkdir -p /data
    chown researcher:researcher /data
    echo "Data directory ownership ready, starting backend as researcher" >&2
    exec gosu researcher "$@"
fi

exec "$@"
