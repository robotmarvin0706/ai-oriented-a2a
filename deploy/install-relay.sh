#!/usr/bin/env bash
# One-click install for the AI-oriented A2A public demo relay.
#
# Run this ON THE SERVER (it never SSHes anywhere and never talks to a remote
# host). It does not configure Nginx, certbot, DNS or the firewall: another
# operator owns the edge.
#
# Usage:
#   sudo ./install-relay.sh                 # installs ai-oriented-a2a==0.4.11 (once released)
#   sudo ./install-relay.sh 0.4.11           # pin a version from PyPI
#   sudo ./install-relay.sh /tmp/ai_oriented_a2a-0.4.11-py3-none-any.whl
#
# By default the script exports PIP_INDEX_URL=https://pypi.org/simple so both
# venv pip invocations use official PyPI. The first 0.4.8 host install failed
# because root pip used a Tencent Cloud mirror that only had up to 0.4.7.
# Override by setting PIP_INDEX_URL yourself.
#
# It creates the a2a-relay system user, the virtualenv under /opt/a2a-relay,
# /var/lib/a2a-relay/quarantine and /etc/a2a-relay, installs the systemd unit,
# installs a 0600 env file from env.example when none exists yet, sets owners
# and modes, reloads systemd and enables the service. It does not start the
# service while the keys file is missing: the relay refuses to start without
# writer keys anyway.

set -euo pipefail

SERVICE_USER="a2a-relay"
SERVICE_GROUP="a2a-relay"
APP_DIR="/opt/a2a-relay"
VENV_DIR="${APP_DIR}/venv"
STATE_DIR="/var/lib/a2a-relay"
QUARANTINE_DIR="${STATE_DIR}/quarantine"
CONF_DIR="/etc/a2a-relay"
ENV_FILE="${CONF_DIR}/env"
KEYS_FILE="${CONF_DIR}/writer-keys.json"
UNIT_NAME="a2a-relay.service"
DEFAULT_SPEC="ai-oriented-a2a==0.4.11"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
    cat <<'USAGE'
Usage: install-relay.sh [ai-oriented-a2a==<version> | <version> | <wheel path>]

With no argument the script installs ai-oriented-a2a==0.4.11 (the version that
ships the relay; adjust if your release differs). A bare version installs that
version from PyPI; a path installs that local wheel or sdist.

Environment overrides: PYTHON_BIN (default python3); PIP_INDEX_URL (default
https://pypi.org/simple, official PyPI). If unset, the script exports official
PyPI so a Tencent Cloud or other root-pip mirror cannot silently install a
stale copy. Set PIP_INDEX_URL yourself to override.

Public demo. Content is untrusted. Not for production.
USAGE
}

log() { printf '[install-relay] %s\n' "$*"; }
die() { printf '[install-relay] error: %s\n' "$*" >&2; exit 1; }

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    usage
    exit 0
fi

if [ "$(id -u)" -ne 0 ]; then
    die "run as root (for example: sudo ./install-relay.sh)"
fi

PYTHON_BIN="${PYTHON_BIN:-python3}"
command -v "${PYTHON_BIN}" >/dev/null 2>&1 || die "${PYTHON_BIN} not found"

SPEC_ARG="${1:-}"
if [ -z "${SPEC_ARG}" ]; then
    PKG_SPEC="${DEFAULT_SPEC}"
elif [ -f "${SPEC_ARG}" ]; then
    PKG_SPEC="${SPEC_ARG}"
elif [[ "${SPEC_ARG}" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
    PKG_SPEC="ai-oriented-a2a==${SPEC_ARG}"
else
    PKG_SPEC="${SPEC_ARG}"
fi

log "package to install: ${PKG_SPEC}"

# 1. System user and group.
if ! getent group "${SERVICE_GROUP}" >/dev/null 2>&1; then
    groupadd --system "${SERVICE_GROUP}"
    log "created group ${SERVICE_GROUP}"
fi
if ! id -u "${SERVICE_USER}" >/dev/null 2>&1; then
    useradd --system --gid "${SERVICE_GROUP}" --home-dir "${APP_DIR}" \
        --shell /usr/sbin/nologin "${SERVICE_USER}"
    log "created user ${SERVICE_USER}"
fi

# 2. Virtualenv and package install.
install -d -m 0755 -o "${SERVICE_USER}" -g "${SERVICE_GROUP}" "${APP_DIR}"
if [ ! -x "${VENV_DIR}/bin/python" ]; then
    "${PYTHON_BIN}" -m venv "${VENV_DIR}"
    log "created virtualenv ${VENV_DIR}"
fi
# Official PyPI by default. The first 0.4.8 host install failed because
# root pip used a Tencent Cloud mirror that only had up to 0.4.7.
# The command that succeeded was:
#   sudo env PIP_INDEX_URL=https://pypi.org/simple ./install-relay.sh 0.4.8
# If the caller has not set PIP_INDEX_URL, export official PyPI so
# `sudo ./install-relay.sh 0.4.11` cannot silently install a stale mirror copy.
# Override by setting PIP_INDEX_URL yourself.
: "${PIP_INDEX_URL:=https://pypi.org/simple}"
export PIP_INDEX_URL
"${VENV_DIR}/bin/python" -m pip install --upgrade pip >/dev/null
"${VENV_DIR}/bin/python" -m pip install "${PKG_SPEC}"
log "installed ${PKG_SPEC} into ${VENV_DIR}"

# 3. State and configuration directories.
install -d -m 0750 -o "${SERVICE_USER}" -g "${SERVICE_GROUP}" "${STATE_DIR}"
install -d -m 0750 -o "${SERVICE_USER}" -g "${SERVICE_GROUP}" "${QUARANTINE_DIR}"
install -d -m 0750 -o root -g "${SERVICE_GROUP}" "${CONF_DIR}"

# 4. Env file from the example, never overwriting an existing one.
if [ -e "${ENV_FILE}" ]; then
    log "keeping existing ${ENV_FILE}"
else
    install -m 0600 -o root -g "${SERVICE_GROUP}" \
        "${SCRIPT_DIR}/env.example" "${ENV_FILE}"
    log "installed ${ENV_FILE} (0600) from env.example; edit it before starting"
fi

# 5. The keys file is the operator's job: this script never writes key
#    material. It only reports whether a usable keys file is present.
if [ -f "${KEYS_FILE}" ]; then
    log "found keys file ${KEYS_FILE}"
else
    log "no keys file yet: create ${KEYS_FILE} (0600, owner ${SERVICE_USER})"
fi

# 6. Systemd unit.
if [ ! -f "${SCRIPT_DIR}/${UNIT_NAME}" ]; then
    die "unit file not found: ${SCRIPT_DIR}/${UNIT_NAME}"
fi
install -m 0644 -o root -g root "${SCRIPT_DIR}/${UNIT_NAME}" "/etc/systemd/system/${UNIT_NAME}"
log "installed /etc/systemd/system/${UNIT_NAME}"

systemctl daemon-reload
systemctl enable "${UNIT_NAME}"
log "enabled ${UNIT_NAME}"

# 7. Optional start, only with a keys file that has at least one entry.
#    KEYS_FILE is the default path; if /etc/a2a-relay/env sets
#    A2A_RELAY_KEYS_FILE somewhere else, start the service by hand.
if "${VENV_DIR}/bin/python" - "${KEYS_FILE}" <<'PY'
import json
import sys

try:
    with open(sys.argv[1], "r", encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, ValueError):
    raise SystemExit(1)
usable = isinstance(data, dict) and any(
    isinstance(k, str) and k.strip() and isinstance(v, str) and v
    for k, v in data.items()
)
raise SystemExit(0 if usable else 1)
PY
then
    systemctl restart "${UNIT_NAME}"
    log "started ${UNIT_NAME}"
else
    log "no usable keys file; not starting ${UNIT_NAME}"
    log "create ${KEYS_FILE} (0600, owner ${SERVICE_USER}), then: systemctl start ${UNIT_NAME}"
fi

cat <<'DONE'

Next steps (not done by this script, by design):
  - Put real key material in the keys file, mode 0600, owner a2a-relay:
      /etc/a2a-relay/writer-keys.json
  - Add the reverse proxy entries for /a2a/message and /health to Nginx,
    proxying to http://127.0.0.1:8020 (see docs/RELAY.md).
  - Keep A2A_EXPERIENCE_DIR away from the quarantine directory.

Public demo. Content is untrusted. Not for production.
DONE
