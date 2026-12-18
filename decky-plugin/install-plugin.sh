#!/usr/bin/env bash
# Installs the Decky panel. install.sh runs this for you; run it by itself after changing the panel.
#   bash install-plugin.sh            (uses the panel that's already built, in dist/)
#   bash install-plugin.sh --rebuild  (builds it again first, after editing src/)
# Builds with pnpm or Homebrew, or in a temporary container that leaves nothing behind.
set -Eeuo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

REBUILD=no ASKED=no ROOT=no
for a in "$@"; do
  case "$a" in
    --rebuild) REBUILD=yes ;;
    --asked)   ASKED=yes ;;   # install.sh has asked about an open game already
    --root)    ROOT=yes ;;    # this is the second go, the one sudo started
    *) echo "Unknown option: $a"; exit 1 ;;
  esac
done

# ---- build it, as you. Then the rest again as root.
if [[ $EUID -ne 0 ]]; then
  [[ "$ROOT" == no ]] || { echo "sudo didn't make this root, so nothing was changed."; exit 1; }
  if [[ -f dist/index.js && "$REBUILD" == no ]]; then
    echo "→ Using the panel that's already built"
  elif command -v pnpm >/dev/null; then
    echo "→ Building with local pnpm"
    pnpm install && pnpm run build
  elif command -v brew >/dev/null; then
    echo "→ Installing Node + pnpm with Homebrew"
    brew install node pnpm
    pnpm install && pnpm run build
  elif command -v podman >/dev/null; then
    echo "→ Building inside a temporary Node container (nothing gets installed)"
    podman run --rm -v "$HERE":/w:Z -w /w docker.io/library/node:22 \
      sh -c "npm install -g pnpm@9 && pnpm install && pnpm run build"
  else
    echo "Need pnpm, Homebrew or podman to build the panel."; exit 1
  fi
  if [[ "$ASKED" == yes ]]; then exec sudo bash "$0" --root --asked; else exec sudo bash "$0" --root; fi
fi
if [[ "$REBUILD" == yes || ! -f dist/index.js ]]; then
  echo "Build the panel as your normal user: bash install-plugin.sh --rebuild"; exit 1
fi

USER_NAME="${SUDO_USER:-}"
if [[ -z "$USER_NAME" || "$USER_NAME" == root ]]; then
  echo "Run this as your normal user (it will ask for sudo itself)."; exit 1
fi
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
for f in dist/index.js main.py plugin.json package.json; do
  [[ -f "$f" && ! -L "$f" ]] || { echo "The panel's $f is missing from this folder. Nothing was changed."; exit 1; }
done

# ---- Decky's plugins folder: the real one, and root's own
# Your home is yours to change, so a link could stand where a folder should be. Root goes into the
# folder once, makes sure it is the right one, and does everything else from the inside. Nothing a
# program of yours moves around afterwards can send these files anywhere else.
HOME_REAL="$(cd -P -- "$USER_HOME" && pwd -P)"
PLUGINS="$HOME_REAL/homebrew/plugins"
cd -P -- "$PLUGINS" 2>/dev/null || { echo "Decky isn't installed here (there is no $PLUGINS). Nothing was changed."; exit 1; }
if [[ "$(pwd -P)" != "$PLUGINS" || "$(stat -c %u .)" != 0 || -n "$(find . -maxdepth 0 -perm /022)" ]]; then
  echo "Decky's plugins folder isn't root's own here, or a link stands in its place. The panel was not installed."
  exit 1
fi

if [[ "$ASKED" == no ]] && pgrep -af SteamLaunch | grep -v upkeep-rescue | grep 'AppId=' >/dev/null; then
  echo "A game is open. Installing the panel restarts Decky, which reloads Steam's menus."
  read -rp "Close the game first, or go on anyway? [y = go on / N = stop] " ans || ans=n
  [[ "$ans" =~ ^[Yy] ]] || { echo "Stopped. Nothing was changed."; exit 1; }
fi

# ---- put it together out of Decky's sight, then swap it in
echo "→ Installing the panel to $PLUGINS/Upkeep"   # the folder keeps this name, whatever the panel is called
NEW=.upkeep-panel-new   # Decky passes over a folder that has no plugin.json of its own
rm -rf -- "$NEW"
install -d -m 0755 "$NEW/Upkeep/dist"
install -m 0644 "$HERE/dist/index.js" "$NEW/Upkeep/dist/index.js"
install -m 0644 "$HERE/main.py" "$HERE/plugin.json" "$HERE/package.json" "$NEW/Upkeep/"
[[ ! -e Upkeep && ! -L Upkeep ]] || mv -T -- Upkeep "$NEW/old"
mv -T -- "$NEW/Upkeep" Upkeep
rm -rf -- "$NEW"

if systemctl restart plugin_loader; then
  echo "→ Decky restarted. The panel is in the Quick Access menu (…) → Decky → Bernal's Upkeep Launcher"
else
  echo "   ! Decky didn't restart. The panel is in place and shows up the next time Decky starts."
  exit 3
fi
