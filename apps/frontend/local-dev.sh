#!/bin/sh
# Only the pre-socket supervisor uses these arguments without --strictPort.
set -eu
builds=../../.runtime/frontend-builds
if [ "$*" = "--host 127.0.0.1 --port 8066" ] && [ -f "$builds/legacy.pid" ] && [ -L "$builds/current" ]; then
    dir=$(cd "$builds/current" && pwd -P)
    test -f "$dir.ready"
    exec env -i PATH="$PATH" HOME="$HOME" VITE_PROXY_TARGET="http://127.0.0.1:8080" node stable.mjs "$dir" 8066
fi
exec vite "$@"
