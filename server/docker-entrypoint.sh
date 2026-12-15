#!/bin/sh
set -eu

# The Azure SDK listens on container loopback. Docker delivers the host browser
# callback on the published container port, so forward it to the SDK listener.
socat TCP4-LISTEN:18001,reuseaddr,fork TCP4:127.0.0.1:"${HAN_GRAPH_CALLBACK_PORT:-8101}" &
exec uvicorn main:app --host 0.0.0.0 --port 8001
