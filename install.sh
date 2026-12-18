#!/usr/bin/env bash
# Installs Bernal's Upkeep Launcher: the upkeep command, its timers, the rescue screen and the
# Decky panel. Run it from this folder, as your normal user:
#   bash install.sh                  (works out by itself if this is Bazzite or SteamOS)
#   bash install.sh --distro steamos (force one)
#   bash install.sh --no-panel       (leave the Decky panel alone)
# Run it again to update. Your settings and your schedule stay as they are.
# Designed specifically for Bazzite; built to be compatible with SteamOS.
set -Eeuo pipefail
# "sudo bash", not just "sudo": a copy downloaded from GitHub's website isn't marked executable.
if [[ $EUID -ne 0 ]]; then
  [[ "${1:-}" != --root ]] || { echo "sudo didn't make this root, so nothing was changed."; exit 1; }
  exec sudo bash "$0" --root "$@"
fi
[[ "${1:-}" != --root ]] || shift
# -E makes this speak up for a step that fails inside a function too. Not inside $( ), where it would say it twice.
trap '(( BASH_SUBSHELL )) || { echo; echo "The install stopped at line $LINENO, before it was finished. Fix what it says above, then run it again:"; echo "running it twice does no harm."; }' ERR
PROBLEMS=()
# A step that may fail without stopping the rest. What went wrong is listed again at the end.
soft() {  # soft "what it was for" command...
  local what="$1"; shift
  "$@" || { PROBLEMS+=("$what"); echo "   ! Didn't work: $what"; }
}

USER_NAME="${SUDO_USER:-}"
if [[ -z "$USER_NAME" || "$USER_NAME" == root ]]; then
  echo "Run this as your normal user (it will ask for sudo itself)."; exit 1
fi
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
HERE="$(cd "$(dirname "$0")" && pwd)"
[[ -n "$USER_HOME" && -d "$USER_HOME" ]] || { echo "Couldn't find the home folder of $USER_NAME."; exit 1; }
# The name and the home folder are written into the services' files as they are, and there a space
# or one of these signs would mean something else.
case "$USER_NAME$USER_HOME" in
  *[[:space:]]*|*%*|*\"*|*\'*|*\\*|*\$*|*\;*)
    echo "Upkeep can't be set up for a user name or a home folder with a space, %, \", ', \\, \$ or ; in it."; exit 1 ;;
esac
as_owner() { runuser -u "$USER_NAME" -- "$@"; }   # for what lives in your home: done as you, never as root

DISTRO="" PANEL=yes
while [[ $# -gt 0 ]]; do
  case "$1" in
    --distro)   DISTRO="${2:-}"; shift 2 || { echo "--distro needs bazzite or steamos"; exit 1; } ;;
    --no-panel) PANEL=no; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

# ---- which distro?
if [[ -z "$DISTRO" ]]; then
  . /etc/os-release
  case "${ID:-} ${ID_LIKE:-} ${VARIANT_ID:-} ${NAME:-}" in
    *[Ss]team[Oo][Ss]*) DISTRO=steamos ;;
    *[Bb]azzite*)       DISTRO=bazzite ;;
    *) echo "Couldn't tell if this is Bazzite or SteamOS."
       echo "Run it again with: bash install.sh --distro bazzite   (or steamos)"; exit 1 ;;
  esac
fi
[[ "$DISTRO" == bazzite || "$DISTRO" == steamos ]] || { echo "Unknown distro: $DISTRO"; exit 1; }
echo "→ Setting up for: $DISTRO"

# ---- is everything here, and does it start? Asked before anything of an older version is replaced.
UNITS=(upkeep-boot.service upkeep-boot.timer upkeep-request.socket upkeep-request@.service
       upkeep-run.service upkeep-run.timer upkeep-watch.path upkeep-watch.service)
for f in upkeep.py upkeep-rescue upkeep.conf "${UNITS[@]/#/systemd/}"; do
  [[ -f "$HERE/$f" ]] || {
    echo "This folder is missing $f. Copy the whole Upkeep folder here again, then run this once more."
    echo "Nothing was changed."; exit 1; }
done
VERSION="$(python3 -B "$HERE/upkeep.py" version 2>/dev/null || true)"
if [[ -z "$VERSION" ]]; then
  echo "This copy of Upkeep doesn't start on this PC:"
  python3 -B "$HERE/upkeep.py" version 2>&1 | tail -n 3 || true
  echo "Nothing was changed."; exit 1
fi

# ---- nothing to disturb?
[[ "$PANEL" == no || -d "$USER_HOME/homebrew/plugins" ]] || PANEL=none   # none = Decky isn't installed here
if [[ "$PANEL" == yes ]] && pgrep -af SteamLaunch | grep -v upkeep-rescue | grep 'AppId=' >/dev/null; then
  echo
  echo "A game is open. Installing the panel restarts Decky, which reloads Steam's menus."
  read -rp "Close the game first, or go on anyway? [y = go on / N = stop] " ans || ans=n
  [[ "$ans" =~ ^[Yy] ]] || { echo "Stopped. Nothing was changed."; exit 1; }
fi
# An update or a check that is running holds this lock from its start to its end.
if [[ -e /run/upkeep.lock ]] && ! flock -w 2 /run/upkeep.lock true; then
  echo "Upkeep is in the middle of something. Waiting for it to finish (5 minutes at most)…"
  if ! flock -w 300 /run/upkeep.lock true; then
    echo "It is still busy."
    read -rp "Run this again later, or go on anyway? [y = go on / N = stop] " ans || ans=n
    [[ "$ans" =~ ^[Yy] ]] || { echo "Stopped. Nothing was changed."; exit 1; }
  fi
fi

# ---- where the programs live
# Bazzite keeps /usr/local writable. SteamOS's system folders are read-only and
# get replaced on updates, so there they live next to Decky in ~/homebrew instead.
if [[ "$DISTRO" == bazzite ]]; then
  UPKEEP=/usr/local/bin/upkeep
else
  UPKEEP="$USER_HOME/homebrew/upkeep/upkeep"
fi
RESCUE="$(dirname "$UPKEEP")/upkeep-rescue"
install -d "$(dirname "$UPKEEP")"
install -m 0755 "$HERE/upkeep.py" "$UPKEEP"
install -m 0755 "$HERE/upkeep-rescue" "$RESCUE"
echo "→ Installed $UPKEEP and $RESCUE"

# ---- settings
CONF=/etc/upkeep.conf
# This file stays until a first install has started its schedule. A second try after one that
# stopped halfway finds the settings there already, and would otherwise take it for an update.
FIRST=/etc/upkeep.first-install
esc() { printf '%s' "$1" | sed 's/[\\&#]/\\&/g'; }   # so that sed writes a value just as it is
set_conf() {  # set_conf KEY VALUE: on the setting's own line, however it was typed, or on a new line at the end
  local line="^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*="
  if grep -Eq "$line" "$CONF"; then
    sed -E -i "s#$line.*#$1=$(esc "$2")#" "$CONF"
  else
    [[ -z "$(tail -c1 "$CONF")" ]] || echo >> "$CONF"   # a last line without its end would swallow the new one
    echo "$1=$2" >> "$CONF"
  fi
}
FRESH=no   # yes = first install on this PC
if [[ ! -f "$CONF" ]]; then
  FRESH=yes
  : > "$FIRST"
  install -m 0644 "$HERE/upkeep.conf" "$CONF"
else
  [[ ! -f "$FIRST" ]] || FRESH=yes
  # Settings this version added, each with the lines that explain it. What is there already stays, also
  # when it was typed as "KEY = value" or "export KEY=value": the upkeep script reads those the same way.
  NEW="$(awk '
    function key_of(line) {
      sub(/^[ \t]+/, "", line)
      if (line ~ /^#/ || index(line, "=") == 0) return ""
      line = substr(line, 1, index(line, "=") - 1)
      sub(/^export[ \t]+/, "", line); gsub(/^[ \t]+|[ \t]+$/, "", line)
      return line
    }
    FILENAME == ARGV[1] { k = key_of($0); if (k != "") have[k] = 1; next }
    /^#/                { about = about $0 "\n"; next }
                        { k = key_of($0); if (k != "" && !(k in have)) printf "\n%s%s\n", about, $0; about = "" }
  ' "$CONF" "$HERE/upkeep.conf")"
  [[ -z "$NEW" ]] || printf '%s\n' "$NEW" >> "$CONF"
fi
set_conf USER "$USER_NAME"
set_conf DISTRO "$DISTRO"
set_conf UPKEEP_PATH "$UPKEEP"
echo "→ Settings in $CONF"

# ---- services (/etc survives updates on both distros). Upkeep's own eight, whatever else is in the folder.
for u in "${UNITS[@]}"; do
  sed "s#@UPKEEP@#$(esc "$UPKEEP")#; s#@HOME@#$(esc "$USER_HOME")#; s#@USER@#$(esc "$USER_NAME")#" "$HERE/systemd/$u" \
    > "/etc/systemd/system/.$u.new"
  chmod 0644 "/etc/systemd/system/.$u.new"
  mv -fT "/etc/systemd/system/.$u.new" "/etc/systemd/system/$u"   # all of it or none of it
done
systemctl daemon-reload
if [[ "$FRESH" == yes ]]; then
  # A schedule that is switched on runs at once when it thinks it missed a night, and a stamp left
  # by an earlier install makes it think so. Marked as "ran just now", it waits for its own time.
  systemctl stop upkeep-run.timer 2>/dev/null || true
  mkdir -p /var/lib/systemd/timers
  touch /var/lib/systemd/timers/stamp-upkeep-run.timer
  # --now starts the schedule right away instead of after the next restart.
  if systemctl enable --now upkeep-run.timer; then
    SCHEDULE="Updates run every night at 4:00 AM."
    rm -f "$FIRST"
  else
    PROBLEMS+=("starting the nightly schedule"); SCHEDULE="The nightly schedule could NOT be started."
  fi
elif systemctl is-enabled --quiet upkeep-run.timer 2>/dev/null; then
  # Updating an existing install: the schedule stays however it was set.
  SCHEDULE="Your update schedule was left as it was: on."
else
  SCHEDULE="Your update schedule was left as it was: off, so updates only run when you start them."
fi
# The check after starting up is left to start at the next start (starting it now would run it right away).
soft "switching on the check after the PC starts" systemctl enable upkeep-boot.timer upkeep-watch.service
soft "switching on the watch for Steam updates" systemctl enable upkeep-watch.path
soft "starting the watch for Steam updates" systemctl restart upkeep-watch.path
soft "switching on the rescue screen's request line" systemctl enable upkeep-request.socket
soft "starting the rescue screen's request line" systemctl restart upkeep-request.socket

# ---- the folder in your home that the panel and the rescue screen read
SHOWN="$USER_HOME/upkeep"
# Your home is yours to change. A link standing here would send the files somewhere else, so it goes first.
[[ ! -L "$SHOWN" ]] || soft "clearing a link away from $SHOWN" as_owner rm -f -- "$SHOWN"
soft "making the folder $SHOWN" as_owner mkdir -p -- "$SHOWN"

# ---- Bazzite only: its own background auto-updater
if [[ "$DISTRO" == bazzite ]] && systemctl is-enabled uupd.timer &>/dev/null; then
  echo
  echo "Bazzite's built-in auto-updater (uupd.timer) is on."
  # No answer at all (nobody there to ask) counts as no: it stays on.
  read -rp "Turn it off so Upkeep handles (and reports) all updates? [Y/n] " ans || ans=n
  if [[ ! "$ans" =~ ^[Nn] ]]; then
    if systemctl disable --now uupd.timer; then
      echo "→ uupd.timer is off (to undo: sudo systemctl enable --now uupd.timer)"
    else
      PROBLEMS+=("switching off Bazzite's own auto-updater")
    fi
  fi
fi

# ---- the panel
PANEL_IN=no
case "$PANEL" in
  yes)
    rc=0; bash "$HERE/decky-plugin/install-plugin.sh" --asked || rc=$?
    case "$rc" in
      0) PANEL_IN=yes ;;
      3) PROBLEMS+=("restarting Decky: the panel is in place and shows up the next time Decky starts") ;;
      *) PROBLEMS+=("installing the Decky panel"); echo "   ! Didn't work: installing the Decky panel" ;;
    esac ;;
  no)   echo "→ The Decky panel was left alone. To install it: bash decky-plugin/install-plugin.sh" ;;
  none) echo "→ Decky isn't installed here, so there is no panel to put in. Everything else works without it." ;;
esac
# The first look around, which also makes the first save point. It waits until Decky has settled.
LOOK=no
if systemctl start --no-block upkeep-watch.service; then LOOK=yes
else PROBLEMS+=("starting the first look around"); echo "   ! Didn't work: starting the first look around"; fi

CMD=upkeep; [[ "$DISTRO" == bazzite ]] || CMD="$UPKEEP"
echo
if (( ${#PROBLEMS[@]} )); then
  echo "Installed, but ${#PROBLEMS[@]} step(s) didn't work:"
  printf '   - %s\n' "${PROBLEMS[@]}"
  echo "The rest is in place. Run this again after a restart. If the same steps fail again, they are the ones to look at."
  echo
fi
echo "Done: version $VERSION is in. $SCHEDULE"
[[ "$LOOK" != yes ]] || echo "In about 2 minutes it looks everything over and makes your first save point."
if [[ "$PANEL_IN" == yes ]]; then
  echo "Open it:      Quick Access menu (…) → Decky → Bernal's Upkeep Launcher"
  echo "Or type:      $CMD show"
else
  echo "To see it:    $CMD show"
fi
