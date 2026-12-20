#!/bin/sh
# Install punt-vox — voice for your AI coding assistant.
# Usage: curl -fsSL https://raw.githubusercontent.com/punt-labs/vox/<SHA>/install.sh | sh
set -eu

# --- Colors (disabled when not a terminal) ---
if [ -t 1 ]; then
  BOLD='\033[1m' GREEN='\033[32m' YELLOW='\033[33m' NC='\033[0m'
else
  BOLD='' GREEN='' YELLOW='' NC=''
fi

info() { printf '%b▶%b %s\n' "$BOLD" "$NC" "$1"; }
ok()   { printf '  %b✓%b %s\n' "$GREEN" "$NC" "$1"; }
warn() { printf '  %b!%b %s\n' "$YELLOW" "$NC" "$1"; }
fail() { printf '  %b✗%b %s\n' "$YELLOW" "$NC" "$1"; exit 1; }

MARKETPLACE_REPO="punt-labs/claude-plugins"
MARKETPLACE_NAME="punt-labs"
PLUGIN_NAME="vox"
PACKAGE="punt-vox"
VERSION="5.3.2"
BINARY="vox"

# --- Arguments ---
#
# There is one install and it installs everything: the CLI with the `call`
# extra, the system packages vox needs (ffmpeg and mpv; PortAudio and
# espeak-ng on Linux), the daemon, and the Claude Code plugin when Claude Code
# is installed. It takes no options.
usage() {
  printf 'Usage: install.sh\n'
  printf 'Installs vox: the CLI, the system packages it needs (ffmpeg and mpv;\n'
  printf 'PortAudio and espeak-ng on Linux), the vox daemon, and the Claude Code\n'
  printf 'plugin (with git, which it needs) when the claude CLI is installed.\n'
  printf 'It takes no options.\n'
}

for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    *)         printf 'install.sh: unknown option: %s\n' "$arg" >&2; usage >&2; exit 2 ;;
  esac
done

# Set when Claude Code is not installed: the plugin has nothing to install
# into. That is the host's state, not a choice.
SKIP_PLUGIN=0

# --- Step 1: Prerequisites ---

info "Checking prerequisites..."

# Without Claude Code the CLI still installs for other harnesses. git, which
# the plugin install needs, is installed with the system packages below.
if command -v claude >/dev/null 2>&1; then
  ok "claude CLI found"
else
  SKIP_PLUGIN=1
  warn "'claude' CLI not found -- installing the vox CLI only (no Claude Code plugin)"
fi

# --- Step 2: uv ---

info "Checking uv..."

if command -v uv >/dev/null 2>&1; then
  ok "uv already installed"
else
  info "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  if [ -f "$HOME/.local/bin/env" ]; then
    # shellcheck source=/dev/null
    . "$HOME/.local/bin/env"
  elif [ -f "$HOME/.cargo/env" ]; then
    # shellcheck source=/dev/null
    . "$HOME/.cargo/env"
  fi
  export PATH="$HOME/.local/bin:$PATH"
  if ! command -v uv >/dev/null 2>&1; then
    fail "uv install succeeded but 'uv' not found on PATH. Restart your shell and re-run."
  fi
  ok "uv installed"
fi

# --- Step 3: Python 3.13+ ---

info "Checking Python..."

PYTHON_FLAG=""
HAVE_PYTHON=0
if command -v python3 >/dev/null 2>&1; then
  PY_MAJOR=$(python3 -c 'import sys; print(sys.version_info.major)')
  PY_MINOR=$(python3 -c 'import sys; print(sys.version_info.minor)')
  if [ "$PY_MAJOR" -gt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -ge 13 ]; }; then
    ok "Python ${PY_MAJOR}.${PY_MINOR}"
    HAVE_PYTHON=1
  fi
fi

if [ "$HAVE_PYTHON" = "0" ]; then
  info "Installing Python 3.13 via uv..."
  uv python install 3.13 || fail "Failed to install Python 3.13"
  ok "Python 3.13 (uv-managed)"
  PYTHON_FLAG="--python 3.13"
fi

# --- System packages ---
#
# Every system package vox needs is installed by this script; a package that
# cannot be installed stops the run, naming the package and the reason.

# Fail, naming what could not be installed and its packages ($1, $2), when
# this host cannot install system packages: a non-root Linux user without
# sudo. Root without sudo (a container) installs directly via _as_root, and
# macOS installs through Homebrew, which needs no privilege.
_require_privilege() {
  if [ "$(uname -s)" != "Darwin" ] && [ "$(id -u)" != "0" ] \
    && ! command -v sudo >/dev/null 2>&1; then
    fail "Could not install $1 ($2): sudo not found, and this user is not root."
  fi
}

# Run a privileged command: directly as root, through sudo otherwise.
_as_root() {
  if [ "$(id -u)" = "0" ]; then
    "$@"
  else
    sudo "$@"
  fi
}

_APT_REFRESHED=0

# Install one system package: $1 for apt-get, $2 for dnf, $3 for pacman, $4
# for Homebrew. Runs inside an `if` condition, so `set -e` is suspended: a
# failure returns non-zero with the reason in _why instead of aborting.
# apt-get refreshes its package lists once, before its first install: a fresh
# container ships with none, and an install cannot resolve a package without
# them.
_install_system_package() {
  _why=""
  case "$(uname -s)" in
    Darwin)
      if ! command -v brew >/dev/null 2>&1; then
        _why="Homebrew (brew) not found"
        return 1
      fi
      brew install "$4" || { _why="'brew install $4' failed"; return 1; }
      ;;
    *)
      if command -v apt-get >/dev/null 2>&1; then
        if [ "$_APT_REFRESHED" = "0" ]; then
          _APT_REFRESHED=1
          _as_root apt-get update || warn "apt-get update failed; installing with the existing package lists"
        fi
        _as_root apt-get install -y "$1" || { _why="'apt-get install -y $1' failed"; return 1; }
      elif command -v dnf >/dev/null 2>&1; then
        _as_root dnf install -y "$2" || { _why="'dnf install -y $2' failed"; return 1; }
      elif command -v pacman >/dev/null 2>&1; then
        _as_root pacman -S --noconfirm "$3" || { _why="'pacman -S --noconfirm $3' failed"; return 1; }
      else
        _why="no supported package manager (apt-get, dnf, pacman) found"
        return 1
      fi
      ;;
  esac
}

# --- Step 3b: System TTS (Linux only) ---
if [ "$(uname -s)" = "Linux" ]; then
  info "Checking system TTS..."
  if command -v espeak-ng >/dev/null 2>&1; then
    ok "espeak-ng found (offline fallback)"
  elif command -v espeak >/dev/null 2>&1; then
    ok "espeak found (offline fallback)"
  else
    _require_privilege espeak-ng "apt, dnf or pacman: espeak-ng"
    info "Installing espeak-ng (offline speech)..."
    if ! _install_system_package espeak-ng espeak-ng espeak-ng espeak-ng; then
      fail "Could not install espeak-ng (apt, dnf or pacman: espeak-ng): $_why."
    elif ! command -v espeak-ng >/dev/null 2>&1; then
      fail "Could not install espeak-ng: the package manager succeeded, but espeak-ng is still not on PATH."
    fi
    ok "espeak-ng installed (offline fallback)"
  fi
fi

# --- Step 3c: Program audio player (mpv) ---
#
# mpv drives the daemon's PROGRAM audio tier (music, and later audiobooks and
# podcasts) over its JSON IPC socket. It is a HARD dependency with no fallback:
# the notification tier keeps afplay/say/espeak, but program audio needs mpv
# (docs/mpv-program-player.md). Install it the same tier as any other required
# tool -- Homebrew on macOS, the system package manager on Linux -- and fail
# the install if it cannot be made present, so a box always satisfies
# `vox doctor`.
#
# Presence alone is not enough: the IPC contract (the command set, the
# `end-file` reasons, the per-file `pause` load option) holds only at or above
# MPV_MIN_VERSION, and `vox doctor` (`MpvCheck` in doctor_mpv.py) fails an
# older mpv. An older distro (e.g. Ubuntu/Debian LTS) can ship mpv < 0.35, so
# checking `command -v mpv` alone would report install success on a box that
# then FAILS `vox doctor` with "too old" and cannot play program audio. Gate
# the version here at the same hard tier as presence.
#
# CANONICAL MINIMUM: the single source of truth is MPV_MIN_VERSION in
# src/punt_vox/core/types/programs/mpv_version.py. This gate runs BEFORE the
# punt-vox package is installed (Step 4), so it cannot import that tuple; the
# value is mirrored here by hand -- bump both together.
MPV_MIN_VERSION="0.35.0"

# Echo the "<major>.<minor>.<patch>" token from `mpv --version` (patch
# defaulting to 0), or nothing when no version token is present. Mirrors
# doctor.py `_parse_mpv_version`: mpv prints `mpv <major>.<minor>.<patch>
# Copyright ...` on line one, with some builds prefixing `v` or appending
# `-git-<hash>` (regex there: \bmpv\s+v?(\d+)\.(\d+)(?:\.(\d+))?).
_mpv_detected_version() {
  mpv --version 2>/dev/null | awk '
    match($0, /(^|[^A-Za-z0-9])mpv[ \t]+v?[0-9]+\.[0-9]+(\.[0-9]+)?/) {
      token = substr($0, RSTART, RLENGTH)
      sub(/^.*mpv[ \t]+v?/, "", token)
      n = split(token, part, ".")
      printf "%d.%d.%d\n", part[1], part[2], (n >= 3 ? part[3] : 0)
      exit
    }'
}

# Encode a dotted "major.minor.patch" (always three parts here) as a single
# comparable integer so a plain `-lt` orders versions correctly.
_mpv_version_key() {
  _vk="$1"
  _vk_major="${_vk%%.*}"
  _vk_rest="${_vk#*.}"
  _vk_minor="${_vk_rest%%.*}"
  _vk_patch="${_vk_rest#*.}"
  printf '%d\n' "$(( _vk_major * 1000000 + _vk_minor * 1000 + _vk_patch ))"
}

# Succeed when the installed mpv is older than MPV_MIN_VERSION.
_mpv_too_old() {
  [ "$(_mpv_version_key "$_mpv_detected")" -lt "$(_mpv_version_key "$MPV_MIN_VERSION")" ]
}

_MPV_PACKAGES="macOS: brew mpv; apt, dnf or pacman: mpv"
info "Checking mpv (program audio player)..."
if command -v mpv >/dev/null 2>&1; then
  ok "mpv found"
else
  _require_privilege mpv "$_MPV_PACKAGES"
  info "Installing mpv..."
  if ! _install_system_package mpv mpv mpv mpv; then
    fail "Could not install mpv ($_MPV_PACKAGES): $_why. mpv is required for program audio."
  elif ! command -v mpv >/dev/null 2>&1; then
    fail "Could not install mpv ($_MPV_PACKAGES): the package manager succeeded, but mpv is still not on PATH. mpv is required for program audio."
  fi
  ok "mpv installed"
fi

# Version gate -- runs for both an already-present and a just-installed mpv, so
# neither path can pass the installer while failing `vox doctor`. A too-old mpv
# is upgraded through the package manager (each one's install command takes
# the newest version it offers); the run fails only when that is still too old.
_mpv_detected="$(_mpv_detected_version)"
if [ -z "$_mpv_detected" ]; then
  fail "mpv is present but its version is unreadable ('mpv --version' names none), so the installer cannot confirm it is >= $MPV_MIN_VERSION. mpv is required for program audio."
fi
if _mpv_too_old; then
  _require_privilege mpv "$_MPV_PACKAGES"
  info "Upgrading mpv $_mpv_detected (program audio needs >= $MPV_MIN_VERSION)..."
  if ! _install_system_package mpv mpv mpv mpv; then
    fail "mpv $_mpv_detected is too old (program audio needs >= $MPV_MIN_VERSION), and the upgrade failed ($_MPV_PACKAGES): $_why. mpv is required for program audio."
  fi
  _mpv_detected="$(_mpv_detected_version)"
  if [ -z "$_mpv_detected" ] || _mpv_too_old; then
    fail "the mpv on PATH ($(command -v mpv)) is still ${_mpv_detected:-an unreadable version} after the package manager ran: too old, program audio needs >= $MPV_MIN_VERSION. mpv is required for program audio."
  fi
fi
ok "mpv $_mpv_detected (>= $MPV_MIN_VERSION)"

# --- Step 3c2: ffmpeg ---
#
# pydub hands every audio merge and conversion to the ffmpeg command, and
# `vox doctor` fails without it. Homebrew's mpv pulls ffmpeg in on macOS;
# Linux mpv packages depend on the libav libraries, not the ffmpeg command.
# Fedora's base repositories ship it as ffmpeg-free.
_FFMPEG_PACKAGES="macOS: brew ffmpeg; apt or pacman: ffmpeg; dnf: ffmpeg-free"
info "Checking ffmpeg..."
if command -v ffmpeg >/dev/null 2>&1; then
  ok "ffmpeg found"
else
  _require_privilege ffmpeg "$_FFMPEG_PACKAGES"
  info "Installing ffmpeg..."
  if ! _install_system_package ffmpeg ffmpeg-free ffmpeg ffmpeg; then
    fail "Could not install ffmpeg ($_FFMPEG_PACKAGES): $_why. vox needs it to convert audio."
  elif ! command -v ffmpeg >/dev/null 2>&1; then
    fail "Could not install ffmpeg ($_FFMPEG_PACKAGES): the package manager succeeded, but ffmpeg is still not on PATH."
  fi
  ok "ffmpeg installed"
fi

# --- Step 3d: PortAudio (Linux only) ---
#
# `vox call` captures the microphone and streams agent audio through
# sounddevice, which the `call` extra installs (Step 4) and which binds the
# PortAudio C library. sounddevice's macOS wheel carries its own copy of
# PortAudio (`_sounddevice_data/portaudio-binaries/libportaudio.dylib`), so
# macOS needs nothing here. On Linux sounddevice loads the system's
# `libportaudio.so.2` through `ctypes.util.find_library('portaudio')`.
# Without it `import sounddevice` raises "PortAudio library not found" and
# `vox doctor` reports microphone capture as unavailable. Installed at the same
# tier as mpv: the install fails when it cannot be made present.

# Succeed when PortAudio can be found and loaded the way sounddevice does it:
# python3 asks ctypes.util.find_library, the exact call sounddevice makes, and
# loads the result, so a library the loader lists but cannot load (a broken or
# wrong-architecture file) counts as missing. Without
# python3 (uv installs its own Python in Step 3), fall back to the dynamic
# loader's cache; ldconfig lives in /sbin on distros that keep it off a normal
# user's PATH. python3 runs isolated (-I): the installer runs in whatever
# directory the user is in, and without -I a ctypes.py there would be imported
# and run.
_portaudio_present() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -I -c "import ctypes, ctypes.util, sys; p = ctypes.util.find_library('portaudio'); sys.exit(p is None or not ctypes.CDLL(p))"
    return
  fi
  for _ldc in ldconfig /sbin/ldconfig /usr/sbin/ldconfig; do
    if command -v "$_ldc" >/dev/null 2>&1; then
      "$_ldc" -p 2>/dev/null | grep -q 'libportaudio\.so'
      return
    fi
  done
  return 1
}

_PORTAUDIO_PACKAGES="apt: libportaudio2; dnf or pacman: portaudio"
if [ "$(uname -s)" = "Linux" ]; then
  info "Checking PortAudio (microphone and streaming audio for vox call)..."
  if _portaudio_present; then
    ok "PortAudio found"
  else
    _require_privilege PortAudio "$_PORTAUDIO_PACKAGES"
    info "Installing PortAudio..."
    if ! _install_system_package libportaudio2 portaudio portaudio ""; then
      fail "Could not install PortAudio ($_PORTAUDIO_PACKAGES): $_why. vox call needs it."
    elif ! _portaudio_present; then
      fail "Could not install PortAudio ($_PORTAUDIO_PACKAGES): the package manager succeeded, but PortAudio still cannot be loaded. vox call needs it."
    fi
    ok "PortAudio installed"
  fi
fi

# --- Step 3e: git (for the Claude Code plugin) ---
#
# `claude plugin install` clones the marketplace with git.
if [ "$SKIP_PLUGIN" = "0" ]; then
  info "Checking git (for the Claude Code plugin)..."
  if command -v git >/dev/null 2>&1; then
    ok "git found"
  else
    _require_privilege git "macOS: brew git; apt, dnf or pacman: git"
    info "Installing git..."
    if ! _install_system_package git git git git; then
      fail "Could not install git (macOS: brew git; apt, dnf or pacman: git): $_why. The Claude Code plugin install needs it."
    elif ! command -v git >/dev/null 2>&1; then
      fail "Could not install git: the package manager succeeded, but git is still not on PATH."
    fi
    ok "git installed"
  fi
fi

# --- Step 4: Install vox CLI ---

info "Installing $PACKAGE..."

# Clean up root-owned __pycache__ left by older ``sudo vox daemon install``
# flows (pre-sudo-scoping refactor). Without this, uv tool install fails
# with Permission denied on Linux upgrades from those older versions.
_uv_tools="${XDG_DATA_HOME:-$HOME/.local/share}/uv/tools/$PACKAGE"
# Needs privileges: a non-root user without sudo cannot remove root-owned
# files, and the install below would fail on them, so the run stops here.
if [ -d "$_uv_tools" ] && [ -n "$(find "$_uv_tools" -name __pycache__ -user root -print -quit 2>/dev/null)" ]; then
  if [ "$(id -u)" != "0" ] && ! command -v sudo >/dev/null 2>&1; then
    fail "Could not remove the root-owned __pycache__ under $_uv_tools: sudo not found, and this user is not root."
  fi
  _as_root find "$_uv_tools" -name __pycache__ -user root -exec rm -rf {} + \
    || fail "Could not remove the root-owned __pycache__ under $_uv_tools; uv cannot reinstall over it."
fi

# The `call` extra (sounddevice) is part of every standard install: without it
# `vox call` cannot capture the microphone and `vox doctor` reports it.
# shellcheck disable=SC2086
uv tool install --force $PYTHON_FLAG "${PACKAGE}[call]==$VERSION" || fail "Failed to install ${PACKAGE}[call]==$VERSION"
ok "$PACKAGE installed"

if ! command -v "$BINARY" >/dev/null 2>&1; then
  export PATH="$HOME/.local/bin:$PATH"
  if ! command -v "$BINARY" >/dev/null 2>&1; then
    fail "$PACKAGE installed but '$BINARY' not found on PATH"
  fi
fi

ok "$BINARY $(command -v "$BINARY")"

# --- Step 5: Install daemon ---

if [ -f /Library/LaunchDaemons/com.punt-labs.voxd.plist ]; then
  info "Migrating vox daemon (one sudo prompt to remove old system service)..."
else
  info "Installing vox daemon..."
fi
_vox_path="$(command -v "$BINARY")"
# The command ran, so its own error and `vox daemon status` -- not the
# package-install policy -- say what happened. Output is kept to quote it.
_daemon_failed=0
_daemon_err=""
_daemon_state=""
if _daemon_out="$("$_vox_path" daemon install 2>&1)"; then
  [ -z "$_daemon_out" ] || printf '%s\n' "$_daemon_out"
  ok "vox daemon installed"
else
  [ -z "$_daemon_out" ] || printf '%s\n' "$_daemon_out"
  _daemon_failed=1
  _daemon_err="$(printf '%s\n' "$_daemon_out" | awk 'NF { last = $0 } END { print last }')"
  [ -n "$_daemon_err" ] || _daemon_err="no error output"
  # The install targets this machine, so ask about this machine's daemon: a
  # caller's VOXD_HOST/PORT/TOKEN/BIND would show a healthy remote one instead.
  # Only stdout carries the reading; stderr (logging advisories) stays visible.
  _daemon_state="$( (unset VOXD_HOST VOXD_PORT VOXD_TOKEN VOXD_BIND; "$_vox_path" daemon status) | awk 'NF { print; exit }')" || true
  [ -n "$_daemon_state" ] || _daemon_state="unknown"
  warn "vox daemon install failed: $_daemon_err"
  warn "daemon state ('vox daemon status'): $_daemon_state"
  # Say how to retry now, before plugin setup can exit the script.
  if [ "$(id -u)" = "0" ]; then
    warn "you are root, and the daemon installer refuses root; as your normal user (not root, not sudo) run: vox daemon install"
  else
    warn "fix the error above, then run: $_vox_path daemon install"
  fi
fi

# --- Steps 6-8: Claude Code plugin ---
#
# Skipped as a unit when SKIP_PLUGIN=1 (Claude Code is not installed, Step
# 1). The scope is exactly the marketplace-register + plugin-install steps.

if [ "$SKIP_PLUGIN" = "0" ]; then
  # --- Step 6: Register marketplace ---

  info "Registering Punt Labs marketplace..."

  if claude plugin marketplace list < /dev/null 2>/dev/null | grep -q "$MARKETPLACE_NAME"; then
    ok "marketplace already registered"
    claude plugin marketplace update "$MARKETPLACE_NAME" < /dev/null 2>/dev/null || true
  else
    claude plugin marketplace add "$MARKETPLACE_REPO" < /dev/null || fail "Failed to register marketplace"
    ok "marketplace registered"
  fi

  # --- Step 7: SSH fallback for plugin install ---

  # claude plugin install clones via SSH (git@github.com:...).
  # Users without SSH keys need an HTTPS fallback.
  NEED_HTTPS_REWRITE=0
  cleanup_https_rewrite() {
    if [ "$NEED_HTTPS_REWRITE" = "1" ]; then
      git config --global --unset url."https://github.com/".insteadOf 2>/dev/null || true
      NEED_HTTPS_REWRITE=0
    fi
  }
  trap cleanup_https_rewrite EXIT INT TERM

  if ! ssh -n -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=5 -T git@github.com 2>&1 | grep -q "successfully authenticated"; then
    warn "SSH auth to GitHub unavailable, using HTTPS fallback"
    git config --global url."https://github.com/".insteadOf "git@github.com:"
    NEED_HTTPS_REWRITE=1
  fi

  # --- Step 8: Install or upgrade plugin ---

  info "Installing $PLUGIN_NAME plugin..."

  claude plugin uninstall "${PLUGIN_NAME}@${MARKETPLACE_NAME}" < /dev/null 2>/dev/null || true
  if ! claude plugin install "${PLUGIN_NAME}@${MARKETPLACE_NAME}" < /dev/null; then
    cleanup_https_rewrite
    fail "Failed to install $PLUGIN_NAME"
  fi
  if ! claude plugin list < /dev/null 2>/dev/null | grep -q "$PLUGIN_NAME@$MARKETPLACE_NAME"; then
    cleanup_https_rewrite
    fail "$PLUGIN_NAME install reported success but plugin not found"
  fi
  ok "$PLUGIN_NAME plugin installed"

  cleanup_https_rewrite
else
  info "Skipping Claude Code plugin (CLI-only install)"
fi

# --- Step 9: Verify ---

info "Verifying installation..."
printf '\n'
# doctor judges what this run installed: the local daemon, never one that a
# caller's VOXD_* settings name. It runs from $HOME (or /, when $HOME cannot be
# entered), not the directory the user ran the installer in, whose repo guide
# checks this installer cannot fix.
_doctor_failed=0
(
  cd "$HOME" 2>/dev/null || cd /
  unset VOXD_HOST VOXD_PORT VOXD_TOKEN VOXD_BIND
  "$BINARY" doctor
) || _doctor_failed=1
printf '\n'

# --- Done ---
#
# Without a plugin the final message never says "Restart Claude Code".

if [ "$_daemon_failed" -eq 1 ]; then
  printf '%b%b%s is installed but NOT ready: '"'"'vox daemon install'"'"' failed.%b\n\n' "$YELLOW" "$BOLD" "$BINARY" "$NC"
  printf 'Its error: %s\n' "$_daemon_err"
  printf 'Daemon state: %s\n\n' "$_daemon_state"
  printf 'Nothing can speak until the daemon runs.\n'
  if [ "$(id -u)" = "0" ]; then
    # The daemon installer refuses UID 0 (the service lives in a home directory).
    printf 'You are root, and the daemon installer refuses root. As your normal user\n'
    printf '(not root, not sudo), re-run this installer or run:\n'
    printf '  vox daemon install\n\n'
  else
    printf 'Fix the error above, then run:\n'
    printf '  %s daemon install\n\n' "$_vox_path"
  fi
  exit 1
elif [ "$_doctor_failed" -eq 1 ]; then
  printf '%b%b%s is installed but NOT ready: '"'"'vox doctor'"'"' reported a failure.%b\n\n' "$YELLOW" "$BOLD" "$BINARY" "$NC"
  printf 'The failed check is marked above. Run this installer again; if the same\n'
  printf 'check fails, its line names what is wrong.\n\n'
  exit 1
elif [ "$SKIP_PLUGIN" = "0" ]; then
  printf '%b%b%s is ready!%b\n\n' "$GREEN" "$BOLD" "$PLUGIN_NAME" "$NC"
  printf 'Restart Claude Code, then:\n'
  printf '  /vox enable   # turn vox on for this repo\n'
  printf '  /vox:recap    # spoken summary of what just happened\n\n'
else
  printf '%b%bvox CLI is ready!%b\n\n' "$GREEN" "$BOLD" "$NC"
  printf 'The vox CLI is installed (no Claude Code plugin). Try:\n'
  printf '  vox say "Build finished"   # speak text through the daemon\n'
  printf '  vox enable                 # turn vox on for a repo\n'
  printf '  vox doctor                 # check providers and daemon\n\n'
  printf 'To add the Claude Code plugin later, install Claude Code and re-run this installer.\n\n'
fi
