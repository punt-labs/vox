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
VERSION="5.2.1"
BINARY="vox"

# --- Argument parsing: --no-plugin / VOX_NO_PLUGIN (install-cli-only.md) ---
#
# `--no-plugin` (or VOX_NO_PLUGIN=1) installs the harness-neutral CLI and skips
# ONLY the Claude Code marketplace-register + plugin-install steps. Every other
# step -- binary, PATH, daemon, tool dirs, and seed -- runs unchanged. Both
# forms work over `curl ... | sh`:
#   curl ... | sh -s -- --no-plugin      (flag)
#   curl ... | VOX_NO_PLUGIN=1 sh        (env)
usage() {
  printf 'Usage: install.sh [--no-plugin]\n'
  printf '  --no-plugin   Install the vox CLI without the Claude Code plugin\n'
  printf '                (equivalent to VOX_NO_PLUGIN=1).\n'
  printf 'Environment:\n'
  printf '  VOX_NO_SYSTEM_DEPS=1   Skip system package installs (mpv via apt, dnf,\n'
  printf '                         pacman or brew; PortAudio via apt, dnf or pacman)\n'
  printf '                         and the sudo cleanup of root-owned __pycache__; a\n'
  printf '                         missing mpv or PortAudio is reported, not\n'
  printf '                         installed. Linux without sudo does the same.\n'
  printf '                         It covers packages only: '"'"'vox daemon install'"'"' still runs\n'
  printf '                         and may prompt for sudo.\n'
}

# Skip resolution is a single boolean, OR-combined from the flag, the env var,
# and capability-absence (Step 1). VOX_NO_PLUGIN skips only when set to exactly
# "1"; any other value -- empty, "0", "true", "yes" -- is ignored, matching the
# installer's internal 0/1 convention.
SKIP_PLUGIN=0
if [ "${VOX_NO_PLUGIN:-}" = "1" ]; then
  SKIP_PLUGIN=1
fi

for arg in "$@"; do
  case "$arg" in
    --no-plugin) SKIP_PLUGIN=1 ;;
    -h|--help)   usage; exit 0 ;;
    *)           printf 'install.sh: unknown option: %s\n' "$arg" >&2; usage >&2; exit 2 ;;
  esac
done

# --- Step 1: Prerequisites ---

info "Checking prerequisites..."

# Capability auto-skip: `claude` and `git` are needed only for the plugin.
# Without either the CLI still installs for other harnesses.
# This OR-combines with the explicit --no-plugin / VOX_NO_PLUGIN request.
if command -v claude >/dev/null 2>&1; then
  ok "claude CLI found"
else
  SKIP_PLUGIN=1
  warn "'claude' CLI not found -- installing the vox CLI only (no Claude Code plugin)"
fi

if command -v git >/dev/null 2>&1; then
  ok "git found"
else
  SKIP_PLUGIN=1
  warn "'git' not found -- installing the vox CLI only (no Claude Code plugin)"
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

# --- Step 3b: System TTS (Linux only) ---
if [ "$(uname -s)" = "Linux" ]; then
  info "Checking system TTS..."
  if command -v espeak-ng >/dev/null 2>&1; then
    ok "espeak-ng found (offline fallback)"
  elif command -v espeak >/dev/null 2>&1; then
    ok "espeak found (offline fallback)"
  else
    warn "espeak-ng not found — install for offline TTS: sudo apt-get install espeak-ng"
    warn "Without it, you'll need a cloud TTS provider (e.g. API key for ElevenLabs/OpenAI or AWS credentials for Polly)"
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
# src/punt_vox/types_programs/mpv_version.py. This gate runs BEFORE the
# punt-vox package is installed (Step 4), so it cannot import that tuple; the
# value is mirrored here by hand -- bump both together.
MPV_MIN_VERSION="0.35.0"

# Print why system package installs (apt/dnf/pacman via sudo, brew) must not
# run here, or nothing when they may. VOX_NO_SYSTEM_DEPS=1 is the explicit
# opt-out for locked-down hosts; a non-root Linux user without sudo cannot
# install packages at all, and a failing `sudo` there would abort a CLI-only
# install. Root without sudo (a container) installs directly via _as_root.
_system_deps_skip_reason() {
  if [ "${VOX_NO_SYSTEM_DEPS:-}" = "1" ]; then
    printf 'VOX_NO_SYSTEM_DEPS=1'
  elif [ "$(uname -s)" != "Darwin" ] && [ "$(id -u)" != "0" ] \
    && ! command -v sudo >/dev/null 2>&1; then
    printf 'sudo not found'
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

# Runs inside an `if` condition, so `set -e` is suspended: a failed package
# manager returns non-zero to the caller instead of aborting the script.
_install_mpv() {
  case "$(uname -s)" in
    Darwin)
      command -v brew >/dev/null 2>&1 || return 1
      brew install mpv
      ;;
    *)
      if command -v apt-get >/dev/null 2>&1; then
        _as_root apt-get install -y mpv
      elif command -v dnf >/dev/null 2>&1; then
        _as_root dnf install -y mpv
      elif command -v pacman >/dev/null 2>&1; then
        _as_root pacman -S --noconfirm mpv
      else
        return 1
      fi
      ;;
  esac
}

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

# Per-platform upgrade hint for a too-old mpv, naming the same channels
# doctor.py `_MPV_HINTS` uses, phrased as an upgrade.
_mpv_upgrade_hint() {
  case "$(uname -s)" in
    Darwin) printf 'brew upgrade mpv' ;;
    Linux)  printf 'upgrade via your package manager (apt/dnf/pacman); an older LTS may need a backports/PPA build' ;;
    *)      printf 'see https://mpv.io/installation/' ;;
  esac
}

info "Checking mpv (program audio player)..."
_mpv_skipped=0
if command -v mpv >/dev/null 2>&1; then
  ok "mpv found"
elif [ -n "$(_system_deps_skip_reason)" ]; then
  warn "skipped mpv install ($(_system_deps_skip_reason)); install mpv >= $MPV_MIN_VERSION yourself -- program audio needs it, and 'vox doctor' reports it until then"
  _mpv_skipped=1
else
  info "Installing mpv..."
  if _install_mpv && command -v mpv >/dev/null 2>&1; then
    ok "mpv installed"
  else
    fail "Could not install mpv. Install it manually (macOS: brew install mpv; Linux: apt/dnf/pacman install mpv), then re-run. mpv is required for program audio."
  fi
fi

# Version gate -- runs for both an already-present and a just-installed mpv, so
# neither path can pass the installer while failing `vox doctor`. A skipped
# install has no mpv to gate; the warning above names the requirement.
_mpv_detected=""
[ "$_mpv_skipped" -eq 1 ] || _mpv_detected="$(_mpv_detected_version)"
if [ "$_mpv_skipped" -eq 1 ]; then
  :
elif [ -z "$_mpv_detected" ]; then
  fail "mpv is present but 'mpv --version' is unreadable. Verify it reports a version >= $MPV_MIN_VERSION, then re-run. mpv is required for program audio."
elif [ "$(_mpv_version_key "$_mpv_detected")" -lt "$(_mpv_version_key "$MPV_MIN_VERSION")" ]; then
  fail "mpv $_mpv_detected is too old — program audio needs >= $MPV_MIN_VERSION. Upgrade it ($(_mpv_upgrade_hint)), then re-run. mpv is required for program audio."
else
  ok "mpv $_mpv_detected (>= $MPV_MIN_VERSION)"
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
# tier as mpv: hard failure when it cannot be made present, a reported skip
# under VOX_NO_SYSTEM_DEPS=1 or a non-root user without sudo.

# Succeed when PortAudio can be found the way sounddevice finds it: python3
# asks ctypes.util.find_library, the exact call sounddevice makes. Without
# python3 (uv installs its own Python in Step 3), fall back to the dynamic
# loader's cache; ldconfig lives in /sbin on distros that keep it off a normal
# user's PATH. python3 runs isolated (-I): the installer runs in whatever
# directory the user is in, and without -I a ctypes.py there would be imported
# and run.
_portaudio_present() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -I -c "import ctypes.util,sys; sys.exit(ctypes.util.find_library('portaudio') is None)"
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

# Runs inside an `if` condition, so `set -e` is suspended: a failed package
# manager returns non-zero to the caller instead of aborting the script.
# apt-get refreshes its package lists first: a fresh container ships with
# none, and the install cannot resolve the package without them.
_install_portaudio() {
  if command -v apt-get >/dev/null 2>&1; then
    _as_root apt-get update || warn "apt-get update failed; trying the install with the existing package lists"
    _as_root apt-get install -y libportaudio2
  elif command -v dnf >/dev/null 2>&1; then
    _as_root dnf install -y portaudio
  elif command -v pacman >/dev/null 2>&1; then
    _as_root pacman -S --noconfirm portaudio
  else
    warn "no supported package manager (apt-get, dnf, pacman) found"
    return 1
  fi
}

_PORTAUDIO_PACKAGES="apt: libportaudio2; dnf or pacman: portaudio"
_portaudio_skipped=0
if [ "$(uname -s)" = "Linux" ]; then
  info "Checking PortAudio (microphone and streaming audio for vox call)..."
  if _portaudio_present; then
    ok "PortAudio found"
  elif [ -n "$(_system_deps_skip_reason)" ]; then
    warn "skipped PortAudio install ($(_system_deps_skip_reason)); install it yourself ($_PORTAUDIO_PACKAGES) -- vox call needs it, and 'vox doctor' reports it until then"
    _portaudio_skipped=1
  else
    info "Installing PortAudio..."
    if _install_portaudio && _portaudio_present; then
      ok "PortAudio installed"
    else
      fail "Could not install PortAudio. Install it manually ($_PORTAUDIO_PACKAGES), then re-run. vox call needs it."
    fi
  fi
fi

# --- Step 4: Install vox CLI ---

info "Installing $PACKAGE..."

# Clean up root-owned __pycache__ left by older ``sudo vox daemon install``
# flows (pre-sudo-scoping refactor). Without this, uv tool install fails
# with Permission denied on Linux upgrades from those older versions.
_uv_tools="${XDG_DATA_HOME:-$HOME/.local/share}/uv/tools/$PACKAGE"
# Needs privileges, so it follows the system-deps skip rule: with
# VOX_NO_SYSTEM_DEPS=1 (or no sudo) it never calls sudo.
if [ -d "$_uv_tools" ] && [ -n "$(find "$_uv_tools" -name __pycache__ -user root -print -quit 2>/dev/null)" ]; then
  if [ -n "$(_system_deps_skip_reason)" ]; then
    warn "skipped root-owned __pycache__ cleanup ($(_system_deps_skip_reason)); if the install below fails with Permission denied, remove $_uv_tools yourself"
  else
    _as_root find "$_uv_tools" -name __pycache__ -user root -exec rm -rf {} + 2>/dev/null || true
  fi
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
# Skipped as a unit when SKIP_PLUGIN=1 (--no-plugin, VOX_NO_PLUGIN=1, or the
# claude/git capability auto-skip from Step 1). The scope is exactly the
# marketplace-register + plugin-install steps.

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
"$BINARY" doctor || true
printf '\n'

# --- Done ---
#
# The final message is gated on the skip boolean, not on the reason for it, so
# the capability auto-skip and the explicit --no-plugin print the same
# CLI-only block -- and neither prints "Restart Claude Code" when no plugin was
# installed.

# What the run could not do is repeated here, after the long output above.
if [ "$_mpv_skipped" -eq 1 ]; then
  warn "mpv was NOT installed; program audio will not work until you install mpv >= $MPV_MIN_VERSION"
fi
if [ "$_portaudio_skipped" -eq 1 ]; then
  warn "PortAudio was NOT installed; vox call will not work until you install it ($_PORTAUDIO_PACKAGES)"
fi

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
  printf 'To add the Claude Code plugin later, re-run this installer without --no-plugin.\n\n'
fi
