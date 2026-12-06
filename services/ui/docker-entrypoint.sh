#!/bin/sh
# Write the runtime configuration, then start nginx. The same image runs in
# Compose and on the cluster: the API address is set here, not at build time.
set -eu
API_BASE_URL="${API_BASE_URL:-/api}"
BACKEND_ORIGIN="${BACKEND_ORIGIN:-http://gateway:8000}"
cat > /tmp/config.js <<CONFIG
window.__IDEAGATE_CONFIG__ = { apiBaseUrl: "${API_BASE_URL}" };
CONFIG
envsubst '${BACKEND_ORIGIN}' < /etc/nginx/templates/default.conf.template > /etc/nginx/conf.d/default.conf
echo "ideagate-ui: api='${API_BASE_URL}' backend='${BACKEND_ORIGIN}'"
exec "$@"
