#!/usr/bin/env bash
# Installs or upgrades Eyeball:
#
#   curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash
#
# It checks the computer, installs uv if you agree, downloads the release, compares it with its
# published checksums, and installs it with `uv tool install`. Then it hands over to `eyeball setup`,
# which asks about the rest. Run it as your normal user: it never uses sudo.
#
# Everything is in functions, called on the last line: a download cut short runs nothing.
# Questions use the terminal, because the pipe takes standard input.
set +o posix # with POSIXLY_CORRECT set, bash would end without a word where a file cannot be opened
set -euo pipefail

VERSION="0.4.0"
RELEASES="https://github.com/antoniobruchidev/eyeball/releases/download"
COMMAND="curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash"
UV_INSTALLER="https://astral.sh/uv/install.sh"
WHEEL="eyeball-$VERSION-py3-none-any.whl"
NEEDED_GB=1
# Eyeball uses the Claude Code of the computer. Without this, uv would bring a second one of 312 MB along: what Eyeball's
# pyproject.toml says about that, uv reads only in Eyeball's own folder.
OWN_CLAUDE="--no-binary-package claude-agent-sdk"
UPDATE_UV="To update it, run uv self update, or update it the way you installed it."
UNIT_MARKER="# Written by Eyeball, which replaces any change made here." # as in src/eyeball/runner.py
KEPT="Your checks, their history and your settings stay."

CHANGED=no # yes from the first step that changes the computer
TEMPORARY=""

say() { printf '%s\n' "$*"; }

die() { printf '\n%s\n' "$*" >&2; exit 1; }

# Before the first change.
refuse() {
  if [ "$CHANGED" = yes ]; then die_resumable "$1"; fi # a check that is made again after uv was installed
  die "$1
Nothing was changed."
}

# From the first change on, or where the person can put something right: how to go on.
die_resumable() { die "$1
To continue, run the same command again:
  $COMMAND"; }

stopped() {
  if [ "$CHANGED" = yes ]; then
    printf '\nStopped. To continue, run the same command again:\n  %s\n' "$COMMAND" >&2
  else
    printf '\nStopped. Nothing was changed.\n' >&2
  fi
  exit 130
}

clean_up() {
  if [ -n "$TEMPORARY" ]; then rm -rf -- "$TEMPORARY"; fi
  TEMPORARY=""
}

# --- the made-up computer, the terminal and the lock ---

# The tests run this script on a made-up computer, whose root folder is EYEBALL_TEST_ROOT. It counts
# only when that folder holds a file named .eyeball-test-root; otherwise the script stops, so a
# variable set by accident changes nothing.
set_root() {
  ROOT="${EYEBALL_TEST_ROOT:-}"
  if [ -n "$ROOT" ] && [ ! -f "$ROOT/.eyeball-test-root" ]; then
    refuse "EYEBALL_TEST_ROOT is only for Eyeball's own tests. Unset it and try again."
  fi
}

# Descriptor 3 reads answers, 4 writes questions.
open_terminal() {
  { exec 3</dev/tty 4>/dev/tty; } 2>/dev/null ||
    refuse "This installer asks questions, so it needs a terminal. Open one and run the command there."
}

# Enter, or a terminal that went away, is a no.
ask_yes() {
  local answer
  while :; do
    printf '%s [y/N] ' "$1" >&4
    IFS= read -r answer <&3 || { printf '\n' >&4; return 1; }
    case "$answer" in
      [yY] | [yY][eE][sS]) return 0 ;;
      "" | [nN] | [nN][oO]) return 1 ;;
      *) printf 'Please answer y or n.\n' >&4 ;;
    esac
  done
}

# Two copies would undo each other's work. The lock is on the home folder, so nothing is written.
# Another installer can use the same one, so the message does not say which of them it is. Programs
# that could go on after this script get 9<&-, so that they never hold it.
allow_one_copy() {
  local status=0
  command -v flock >/dev/null || refuse "This installer needs the command flock, from the package util-linux. Install it and try again."
  { exec 9<"$HOME"; } 2>/dev/null || refuse "Your home folder, $HOME, cannot be read."
  flock -n 9 || status=$?
  case "$status" in
    0) ;;
    1) refuse "An installer is already running in another terminal. Finish that one first." ;;
    *) refuse "This installer could not make sure that it runs only once, so it stopped." ;;
  esac
}

# --- checks: nothing is changed here ---

check_account() {
  local number
  number="$(id -u)" || refuse "Your user could not be read."
  [ "$number" != 0 ] ||
    refuse "Run this as your normal user, not as root or with sudo: Eyeball belongs to one person's account."
  case "${HOME:-}" in
    /*) [ -d "$HOME" ] || refuse "Your home folder, $HOME, is not there." ;;
    *) refuse "HOME is not set, so this installer cannot tell where your files are." ;;
  esac
}

# The one place that knows which systems are supported.
check_system() {
  local system machine
  system="$(uname -s)"
  case "$system" in
    Linux) ;;
    Darwin) refuse "Eyeball does not support macOS yet. For now it installs on Linux only." ;;
    MINGW* | MSYS* | CYGWIN*) refuse "Eyeball does not support Windows. It installs on Linux only." ;;
    *) refuse "Eyeball does not support $system. It installs on Linux only." ;;
  esac
  machine="$(uname -m)"
  case "$machine" in
    x86_64 | aarch64 | arm64) ;;
    *) refuse "Eyeball needs a 64-bit Intel, AMD or ARM processor (x86_64 or arm64). This one is $machine." ;;
  esac
  [ "$(getconf LONG_BIT 2>/dev/null)" != 32 ] ||
    refuse "This computer has a 64-bit processor but a 32-bit system, and Eyeball needs a 64-bit one."
  # Not by looking for musl's files: a system with glibc can have those too.
  getconf GNU_LIBC_VERSION >/dev/null 2>&1 ||
    refuse "This Linux does not use glibc, the usual system library, and Eyeball needs it. Alpine Linux is one of those."
}

say_if_untested() {
  local line value id="" version="" name="this Linux"
  if [ -r "$ROOT/etc/os-release" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      value="${line#*=}"
      value="${value#[\"\']}"
      value="${value%[\"\']}"
      case "$line" in
        ID=*) id="$value" ;;
        VERSION_ID=*) version="${value%%.*}" ;;
        PRETTY_NAME=*) name="$value" ;;
      esac
    done <"$ROOT/etc/os-release"
  fi
  case "$version" in "" | *[!0-9]*) version=0 ;; esac
  if [ "$id" = ubuntu ] && [ "$version" -ge 24 ]; then return 0; fi
  if [ "$id" = debian ] && [ "$version" -ge 12 ]; then return 0; fi
  say "Eyeball isn't tested on $name. It will probably work, so the install goes on."
}

# Sets UV to one that runs, or to nothing. pyenv can put a `uv` on the PATH that only fails, or that
# runs only in a folder with a .python-version. So it is tried from another one.
find_uv() {
  local candidate
  UV=""
  while IFS= read -r candidate; do
    case "$candidate" in /*) ;; *) continue ;; esac
    if [ -x "$candidate" ] && (cd / && exec "$candidate" --version) </dev/null >/dev/null 2>&1 9<&-; then
      UV="$candidate"
      return 0
    fi
  done <<EOF_CANDIDATES
$(type -ap uv || true)
${UV_INSTALL_DIR:-}/uv
${XDG_BIN_HOME:-}/uv
${XDG_DATA_HOME:-$HOME/.local/share}/../bin/uv
$HOME/.local/bin/uv
$HOME/.cargo/bin/uv
EOF_CANDIDATES
}

# ask_uv WORD...: for what this script reads. uv colours that too where these variables are set.
ask_uv() { (unset FORCE_COLOR CLICOLOR_FORCE && cd / && exec "$UV" "$@") 9<&-; }

is_path() { case "$1" in *[[:cntrl:]]*) return 1 ;; /*) return 0 ;; *) return 1 ;; esac; }

# refuse_half_a_path NAME...: the first of these variables that holds a path, but not a full one, stops
# the script. uv would read it from whatever folder it runs in.
refuse_half_a_path() {
  local name
  for name in "$@"; do
    case "${!name:-}" in
      "" | /*) ;;
      *) refuse "$name is set to a path that does not start with /, so this installer cannot tell where things would go. Unset $name, or give it a path that starts with /, and run the same command again." ;;
    esac
  done
}

# Sets TOOL, uv's folder for Eyeball, and BIN, where the command goes. Without uv, its defaults.
find_places() {
  local tools
  # uv makes these full from its own folder, and installs from one that is deleted at the end.
  # XDG_CONFIG_HOME is Eyeball's: its settings would be in another place from each folder.
  refuse_half_a_path UV_TOOL_DIR UV_TOOL_BIN_DIR XDG_CONFIG_HOME
  if [ -n "$UV" ]; then
    { tools="$(ask_uv tool dir 2>/dev/null)" && BIN="$(ask_uv tool dir --bin 2>/dev/null)"; } ||
      die_resumable "The uv on this computer, $UV, cannot install programs. It may be too old. $UPDATE_UV"
  else
    tools="${UV_TOOL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/uv/tools}"
    BIN="${UV_TOOL_BIN_DIR:-${XDG_BIN_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/../bin}}"
    if [ "$BIN" = "$HOME/.local/share/../bin" ]; then BIN="$HOME/.local/bin"; fi
  fi
  # With a wrong folder, an Eyeball that is here would not be seen, and replaced without a question.
  if ! { is_path "$tools" && is_path "$BIN"; }; then
    refuse_half_a_path XDG_DATA_HOME XDG_BIN_HOME # uv passes over these, so only now
    refuse "This installer could not find out where uv keeps its programs and where it puts programs for your shell. ${UV:+To see what uv says, run: $(quote "$UV") tool dir}"
  fi
  BIN="${BIN%/}"
  TOOL="${tools%/}/eyeball"
  UNFINISHED="${XDG_CONFIG_HOME:-$HOME/.config}/eyeball/upgrade-unfinished"
  # The repo manager's list and settings: there once a setup came as far as to run it. Also there,
  # though nothing is set up now, after an uninstall that kept the settings, or where somebody only
  # tried eyeball manager. A repair then asks less, and eyeball setup asks the rest later.
  SET_UP="${UNFINISHED%/*}/manager.json"
}

is_from_uv() { # is_from_uv FILE
  if [ "$1" -ef "$TOOL/bin/eyeball" ]; then return 0; fi
  # A link that leads nowhere is left where an install was cut short.
  [ -L "$1" ] && case "$(readlink "$1")" in "$TOOL"/*) true ;; *) false ;; esac
}

refuse_other_eyeball() {
  local file
  while IFS= read -r file; do
    if [ -z "$file" ] || { [ ! -e "$file" ] && [ ! -L "$file" ]; } || is_from_uv "$file"; then continue; fi
    refuse "There is another program named eyeball: $file
It was not installed with uv tool, so this installer leaves it alone. If you no longer need it, remove it the way you installed it, and run this again. If it belongs to a Python environment that is active in this terminal, run this in a new one."
  done <<EOF_FILES
$(type -ap eyeball || true)
$BIN/eyeball
EOF_FILES
}

# --- the Eyeball that is here ---

# One word that a shell reads as exactly this text.
quote() {
  local LC_ALL=C one="'" escaped="'\\''"
  case "$1" in
    "" | *[!A-Za-z0-9_@%+=:,./-]*) printf "'%s'" "${1//$one/$escaped}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# Sets ENTRY to what uv noted about Eyeball's own source, without running or trusting any of it.
read_entry() {
  local line inside=no text="" pattern='\{ name = "eyeball"((, [^{}]*)?) \}'
  ENTRY="unreadable"
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in "requirements = ["*) inside=yes ;; esac
    if [ "$inside" = yes ]; then
      text="$text $line"
      case "$line" in *"]") break ;; esac
    fi
  done <"$TOOL/uv-receipt.toml"
  if [[ "$text" =~ $pattern ]]; then ENTRY="${BASH_REMATCH[1]}"; fi
}

# noted KEY: sets VALUE from ENTRY. A text with escapes in it counts as not there.
noted() {
  local pattern=', '"$1"' = ("([^"\]+)"|'"'([^']+)'"')(,|$)'
  VALUE=""
  [[ "$ENTRY" =~ $pattern ]] || return 1
  VALUE="${BASH_REMATCH[2]}${BASH_REMATCH[3]}"
  case "$VALUE" in *[[:cntrl:]]*) VALUE=""; return 1 ;; esac
}

# Takes a name and password out of the address in VALUE: it is shown, saved and given to a command.
hide_password() {
  local web='^(https?://)[^/@]*@(.*)$' ssh='^(ssh://[^/@:]*):[^/@]*(@.*)$'
  if [[ "$VALUE" =~ $web ]] || [[ "$VALUE" =~ $ssh ]]; then
    VALUE="${BASH_REMATCH[1]}${BASH_REMATCH[2]}"
    HIDDEN=yes
  fi
}

# Sets SOURCE and PREVIOUS for a git address, which uv notes as address?rev=...&subdirectory=...
read_git() {
  local address query part ref="" folder="" known=yes
  hide_password
  address="${VALUE%%\?*}"
  query="${VALUE#"$address"}"
  query="${query#\?}"
  SOURCE="the git repository $address"
  while [ -n "$query" ]; do
    part="${query%%&*}"
    query="${query#"$part"}"
    query="${query#&}"
    part="${part//%2F//}"
    case "$part" in
      *%*) known=no ;;
      rev=* | tag=* | branch=*) ref="${part#*=}" ;;
      subdirectory=*) folder="${part#*=}" ;;
      *) known=no ;;
    esac
  done
  if [ -n "$ref" ]; then SOURCE="$SOURCE ($ref)"; fi
  case "$address" in *"#"*) known=no ;; esac
  if [ "$known" = yes ]; then
    PREVIOUS="uv tool install --force $OWN_CLAUDE $(quote "git+$address${ref:+@$ref}${folder:+#subdirectory=$folder}")"
  fi
}

# Sets PREVIOUS for the release INSTALLED, as install_eyeball does it: with the same Python, and with the versions
# of its libraries, which every release has beside it.
name_release() {
  PREVIOUS="uv tool install --force $OWN_CLAUDE --python 3.13 --constraints $RELEASES/v$INSTALLED/constraints.txt $RELEASES/v$INSTALLED/eyeball-$INSTALLED-py3-none-any.whl"
}

# Sets FOUND: none, release (its version in INSTALLED) or source (what it is in SOURCE), and
# PREVIOUS, the command that installs the same again, as far as there is one.
read_installed() {
  local release='eyeball-([0-9]+\.[0-9]+\.[0-9]+)-py3-none-any\.whl$'
  FOUND=none INSTALLED="" SOURCE="" PREVIOUS="" HIDDEN=no
  if [ ! -r "$TOOL/uv-receipt.toml" ]; then return 0; fi
  FOUND=source
  read_entry
  if noted directory; then
    SOURCE="the folder $VALUE"
    PREVIOUS="uv tool install --force $OWN_CLAUDE $(quote "$VALUE")"
  elif noted editable; then
    SOURCE="the folder $VALUE, and follows every change there"
    PREVIOUS="uv tool install --force $OWN_CLAUDE --editable $(quote "$VALUE")"
  elif noted git; then
    read_git
  elif noted url; then
    if [[ "$VALUE" =~ $release ]]; then INSTALLED="${BASH_REMATCH[1]}"; fi
    if [ "$VALUE" = "$RELEASES/v$INSTALLED/eyeball-$INSTALLED-py3-none-any.whl" ]; then FOUND=release; fi
    hide_password
    case "$VALUE" in
      "$RELEASES/v$INSTALLED/eyeball-$INSTALLED-py3-none-any.whl") name_release ;;
      *[?#]*) ;; # what follows can be a password too
      *) PREVIOUS="uv tool install --force $OWN_CLAUDE $(quote "$VALUE")" ;;
    esac
    SOURCE="the address ${VALUE%%[?#]*}"
  elif noted path; then
    if [[ "$VALUE" =~ $release ]]; then INSTALLED="${BASH_REMATCH[1]}"; fi
    case "$VALUE" in
      */eyeball-install.??????/"eyeball-$INSTALLED-py3-none-any.whl") # by this script, see make_temporary
        FOUND=release
        name_release ;;
      *)
        SOURCE="the file $VALUE"
        if [ -e "$VALUE" ]; then PREVIOUS="uv tool install --force $OWN_CLAUDE $(quote "$VALUE")"; fi ;;
    esac
  elif [ "$ENTRY" = "" ] || [[ "$ENTRY" = ", specifier = "* ]]; then
    SOURCE="a package index, so it may even be another program with the same name"
  else
    SOURCE="a place that this installer cannot make out. uv noted it in $TOOL/uv-receipt.toml"
  fi
}

# compare VERSION OTHER: prints older, same or newer.
compare() {
  local a b c d e f
  IFS=. read -r a b c <<<"$1"
  IFS=. read -r d e f <<<"$2"
  if ((10#$a != 10#$d)); then ((10#$a < 10#$d)) && echo older || echo newer
  elif ((10#$b != 10#$e)); then ((10#$b < 10#$e)) && echo older || echo newer
  elif ((10#$c != 10#$f)); then ((10#$c < 10#$f)) && echo older || echo newer
  else echo same; fi
}

# An upgrade that was cut short left this file: the version it was to install, and the command that
# installs what was there before. `eyeball setup` deletes it when it is through.
read_unfinished() {
  local version="" command=""
  UNFINISHED_VERSION="" UNFINISHED_PREVIOUS=""
  [ -r "$UNFINISHED" ] && [ -f "$UNFINISHED" ] || return 0
  { IFS= read -r version && IFS= read -r command; } <"$UNFINISHED" || true
  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 0
  UNFINISHED_VERSION="$version"
  case "$command" in
    *[[:cntrl:]]*) ;;
    "uv tool install --force "*) UNFINISHED_PREVIOUS="$command" ;;
  esac
}

# It runs, and has the command that this script hands over to.
works() { [ -x "$BIN/eyeball" ] && "$BIN/eyeball" setup --help >/dev/null 2>&1 9<&-; }

# Sets PLAN: ready (nothing to install), repair, fresh or upgrade; and UPGRADED for eyeball setup.
make_plan() {
  UPGRADED=no
  read_unfinished
  read_installed
  case "$FOUND" in
    none)
      PLAN=fresh
      if [ -n "$UNFINISHED_VERSION" ]; then
        say "An upgrade of Eyeball was cut short. It goes on now."
        PLAN=upgrade PREVIOUS="$UNFINISHED_PREVIOUS"
      fi ;;
    release)
      case "$(compare "$INSTALLED" "$VERSION")" in
        newer) refuse "Eyeball $INSTALLED is installed, which is newer than the $VERSION that this command installs." ;;
        older)
          PLAN=upgrade
          # Its own setup never got to the end: the version before it is the last one that worked.
          if [ "$UNFINISHED_VERSION" = "$INSTALLED" ] && [ -n "$UNFINISHED_PREVIOUS" ]; then
            PREVIOUS="$UNFINISHED_PREVIOUS"
          fi ;;
        same)
          PREVIOUS=""
          if [ "$UNFINISHED_VERSION" = "$VERSION" ]; then
            UPGRADED=yes PREVIOUS="$UNFINISHED_PREVIOUS"
          fi
          if works; then PLAN=ready; else PLAN=repair; fi ;;
      esac ;;
    source) PLAN=upgrade ;;
  esac
}

check_space() {
  local place="$TOOL" free pattern='([0-9]+) +[0-9]+%'
  while [ ! -d "$place" ]; do place="$(dirname "$place")"; done
  free="$(LC_ALL=C df -Pk "$place" 2>/dev/null 9<&-)" || return 0 # unknown is no reason to stop
  [[ "$free" =~ $pattern ]] || return 0
  [ "${BASH_REMATCH[1]}" -ge $((NEEDED_GB * 1024 * 1024)) ] ||
    refuse "Eyeball needs $NEEDED_GB GB free on the disk that holds $place. Make some space and try again."
}

ask_to_replace() {
  if [ "$FOUND" = release ]; then
    say "Eyeball $INSTALLED is installed. This upgrades it to $VERSION. $KEPT"
    if ! ask_yes "Upgrade Eyeball $INSTALLED to $VERSION?"; then
      say "Eyeball $INSTALLED stays as it is. Nothing was changed."
      exit 0
    fi
    return 0
  fi
  say "Eyeball is installed here from $SOURCE."
  say "This puts the release $VERSION in its place, and Eyeball no longer comes from there. What is there stays as it is. $KEPT"
  if [ -z "$PREVIOUS" ]; then
    say "This installer cannot give you a command that brings the present one back."
  elif [ "$HIDDEN" = yes ]; then
    say "The name and password in that address are not kept. If you ever go back, git or uv may ask for them."
  fi
  if ! ask_yes "Replace it with the release $VERSION?"; then
    say "Eyeball stays as it is. Nothing was changed."
    exit 0
  fi
}

# --- steps that change the computer ---

make_temporary() {
  local place="${TMPDIR:-/tmp}"
  if [ -n "$TEMPORARY" ]; then return 0; fi
  case "$place" in /*) ;; *) place=/tmp ;; esac
  # read_installed knows an Eyeball from this script by the name of this folder.
  TEMPORARY="$(mktemp -d "${place%/}/eyeball-install.XXXXXX")" ||
    die_resumable "A temporary folder could not be made in $place. If that disk is full, make some space."
}

fetch() { # fetch URL NAME. A minute with almost nothing coming in is a failure.
  curl -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 30 --speed-limit 1000 --speed-time 60 \
    --retry 3 -o "$TEMPORARY/$2" "$1" 9<&- ||
    die_resumable "The download failed: $1
Check the internet connection."
}

install_uv() {
  say "Eyeball needs uv, a free program that installs Python programs, each in a folder of its own. It is not on this computer."
  say "This is the official installer of uv: $UV_INSTALLER"
  say "It puts uv in your home folder and adds uv to your shell's settings. It needs no administrator rights."
  ask_yes "Download and run it?" || die_resumable "Eyeball cannot be installed without uv. You can also install uv yourself: https://docs.astral.sh/uv/"
  make_temporary
  fetch "$UV_INSTALLER" uv-installer.sh
  [ -s "$TEMPORARY/uv-installer.sh" ] || die_resumable "The installer of uv arrived empty."
  CHANGED=yes
  sh "$TEMPORARY/uv-installer.sh" 9<&- || die_resumable "uv could not be installed. The reason is above."
  find_uv
  [ -n "$UV" ] || die_resumable "The installer of uv ended, but uv was not found."
  find_places
}

check_sum() { # check_sum NAME
  local sum name found=""
  while read -r sum name || [ -n "$sum" ]; do
    if [ "${name#\*}" = "$1" ]; then found="$sum"; break; fi
  done <"$TEMPORARY/SHA256SUMS"
  [[ "$found" =~ ^[0-9a-f]{64}$ ]] ||
    die_resumable "The published checksums do not name $1, so the download is not used."
  (cd "$TEMPORARY" && printf '%s  %s\n' "$found" "$1" | sha256sum -c - >/dev/null 2>&1) ||
    die_resumable "$1 does not match its published checksum, so it was probably damaged on the way. It is not used."
}

download() {
  local name
  say "Downloading Eyeball $VERSION."
  make_temporary
  for name in SHA256SUMS "$WHEEL" constraints.txt; do fetch "$RELEASES/v$VERSION/$name" "$name"; done
  check_sum "$WHEEL"
  check_sum constraints.txt
}

# Before anything is replaced, so that no interruption can lose it. All of it or nothing.
note_upgrade() {
  local folder new
  folder="$(dirname "$UNFINISHED")"
  { (umask 077 && mkdir -p "$folder") && new="$(mktemp "$folder/.upgrade-unfinished.XXXXXX.tmp")" &&
    printf '%s\n%s\n' "$VERSION" "$PREVIOUS" >"$new" && mv -f -- "$new" "$UNFINISHED"; } ||
    die_resumable "The upgrade could not be noted in $folder. If that disk is full, make some space."
}

# Whether Eyeball wrote this unit file: only then is the service its own.
is_our_unit() {
  local first=""
  [ -f "$1" ] && [ ! -L "$1" ] && { IFS= read -r first <"$1" || true; } 2>/dev/null && [ "$first" = "$UNIT_MARKER" ]
}

way_back() {
  local units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user" commands=""
  # An earlier setup of this upgrade may have made these services. Every release has a repo manager.
  case "$PREVIOUS" in
    "" | *" $RELEASES/"*) ;;
    *)
      if is_our_unit "$units/eyeball-manager.service"; then
        commands="
    systemctl --user disable --now eyeball-manager.service"
      fi
      if is_our_unit "$units/eyeball-repo@.service"; then
        commands="$commands
    systemctl --user disable eyeball-repo@.service
    systemctl --user stop 'eyeball-repo@*.service'"
      fi ;;
  esac
  if [ -n "$commands" ]; then
    printf '\nIf the version you had before has no repo manager, as 0.1.0 has none, first stop the new services. They would fail with it, and be started again and again:%s\n' "$commands"
  fi
  if [ -n "$PREVIOUS" ]; then
    printf '\nTo go back to the Eyeball you had before, run:\n    %s\n' "$PREVIOUS"
  fi
  if [ -n "$commands" ]; then
    printf '\nIf the repo manager took over a service of your own, turn that one on again after that, with its own name in place of my-app:\n    systemctl --user enable --now eyeball@my-app.service\n'
  fi
}

install_eyeball() {
  local again=""
  if [ "$PLAN" = repair ]; then
    say "Eyeball $VERSION is installed, but it does not run, so it is installed again."
    again=--reinstall
  fi
  download
  CHANGED=yes
  # After a repair too: what still runs has lost its files, so setup has to restart it. Not where
  # nothing was set up, as after a first install that failed: setup has its first questions to ask.
  if [ "$PLAN" = upgrade ] || { [ "$PLAN" = repair ] && { [ "$UPGRADED" = yes ] || [ -e "$SET_UP" ]; }; }; then
    note_upgrade
    UPGRADED=yes
  fi
  say "Installing Eyeball with uv. This can take a few minutes, because uv also downloads the libraries Eyeball needs, and Python if yours does not fit."
  # From an empty folder, so that no settings of a project count; and with BIN on the PATH, as uv
  # would otherwise tell the person to do what add_to_path does.
  (cd "$TEMPORARY" && PATH="$PATH:$BIN" exec "$UV" tool install --force $OWN_CLAUDE ${again:+"$again"} --python 3.13 \
    --constraints constraints.txt "$TEMPORARY/$WHEEL" 9<&-) ||
    die_resumable "Eyeball could not be installed. The reason is above. If it is about an option that uv does not know, uv is too old. $UPDATE_UV
$(way_back)"
  works || die_resumable "Eyeball was installed, but it does not run. To see why, run: $(quote "$BIN/eyeball") setup --help
$(way_back)"
  say "Eyeball $VERSION is installed."
}

is_on_path() { case ":$PATH:" in *":$BIN:"* | *":$BIN/:"*) return 0 ;; *) return 1 ;; esac; }

add_to_path() {
  local output
  if is_on_path; then return 0; fi
  say "The command eyeball is in $BIN, where your shell does not look yet. Adding that folder to the PATH in your shell's settings."
  if [ -z "$UV" ]; then
    say "That needs uv, which was not found. So instead of eyeball, always use $(quote "$BIN/eyeball")"
  elif output="$(ask_uv tool update-shell 2>&1)" || [[ "$output" = *"already up-to-date"* ]]; then
    say "Terminals that you open from now on know the command eyeball. In this one, use $(quote "$BIN/eyeball") instead."
  else
    say "That did not work: $output"
    say "So instead of eyeball, always use $(quote "$BIN/eyeball")"
  fi
}

# --- the end ---

hand_over() {
  local status=0
  clean_up
  set -- setup
  if [ "$UPGRADED" = yes ]; then
    set -- "$@" --upgraded
    if [ -n "$PREVIOUS" ]; then set -- "$@" --previous "$PREVIOUS"; fi
  fi
  # eyeball manager saves this PATH for the projects, whose hooks run eyeball.
  if ! is_on_path; then PATH="$PATH:$BIN"; fi
  export PATH
  say ""
  trap : INT # setup answers Ctrl-C itself
  "$BIN/eyeball" "$@" </dev/tty 3<&- 4>&- 9<&- || status=$?
  if [ "$status" != 0 ]; then
    printf '\nThe setup of Eyeball is not finished. If this terminal does not know the command eyeball, run the same command again:\n  %s\n' "$COMMAND" >&2
  fi
  exit "$status"
}

main() {
  # The script itself arrives on standard input: no command it runs may read from there.
  exec </dev/null
  # Settings of the person's shell that would change what Python does here.
  unset PYTHONPATH PYTHONHOME CDPATH
  trap stopped INT
  trap clean_up EXIT
  set_root
  check_account
  check_system
  open_terminal
  allow_one_copy
  command -v curl >/dev/null || refuse "This installer needs the command curl. Install it and try again."
  say "This installs Eyeball $VERSION."
  say_if_untested
  find_uv
  find_places
  refuse_other_eyeball
  make_plan
  if [ "$PLAN" != ready ]; then check_space; fi
  if [ "$PLAN" = upgrade ] && [ "$FOUND" != none ]; then ask_to_replace; fi
  if [ "$PLAN" = ready ]; then
    say "Eyeball $VERSION is installed already."
  else
    if [ -z "$UV" ]; then install_uv; fi
    install_eyeball
  fi
  add_to_path
  hand_over
}

main "$@"
