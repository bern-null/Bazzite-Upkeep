#!/usr/bin/env python3
"""
upkeep - the engine behind Bernal's Upkeep Launcher. Keeps a Bazzite or SteamOS
gaming PC and its Decky plugins up to date, works out what broke, and puts it back.

Updates
  sudo upkeep run               update everything, then check it (nightly timer)
  sudo upkeep run --manual      same, but don't wait for games to close
  sudo upkeep run --manual --only ITEM...   update just the things you name
  sudo upkeep check             see what updates are available, change nothing

When something broke
  sudo upkeep scan              look for problems now, and say what caused them
  sudo upkeep saves             list the save points
  sudo upkeep save              make a save point now
  sudo upkeep load ID [ITEM...] go back to a save point (everything, or just these items)
  sudo upkeep undo              undo the last fix
  sudo upkeep off PLUGIN...     turn plugins off until you turn them on again
  sudo upkeep on PLUGIN...      turn them back on
  sudo upkeep reinstall-decky   fresh copy of the Decky version you have now
  sudo upkeep rollback-decky    go back to the Decky version you had before
  sudo upkeep release-steam     let Steam update itself again
  upkeep manual                 what you can do yourself, for this system

Reading
  upkeep show                   print the latest report
  sudo upkeep rollback-info     show what rollback-decky would do
  upkeep version                print the version

--only takes: system, decky, runtimes, plugin:<folder>, flatpak:<system|user>:<app id>
load takes:   steam, decky, plugin:<folder>

Reports:     ~/upkeep/latest.txt  ~/upkeep/latest.json  ~/upkeep/reports/
Live state:  ~/upkeep/status.json (what the panel and the rescue screen show)
Save points: .upkeep/saves/ beside your home folder (root's own, so nothing else can change them)
Settings:    /etc/upkeep.conf
"""
import argparse
import base64
import contextlib
import datetime as dt
import errno
import fcntl
import hashlib
import json
import os
import platform
import pwd
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

# The one version number. decky-plugin/package.json must say the same
# (tests/test_upkeep.py checks), and a GitHub release is tagged v<VERSION>.
VERSION = "1.1.0"
# The name people see: in Decky's list, in the panel and on the rescue screen. Change it here and in
# decky-plugin/plugin.json and decky-plugin/src/name.ts (a test checks that they agree).
APP_NAME = "Bernal's Upkeep Launcher"
TAGLINE = "Tactical Upkeep Action"
UPKEEP_REPO = "bern-null/Bazzite-Upkeep"
UPKEEP_FOLDER = "Upkeep"   # our panel's folder in ~/homebrew/plugins; it stays the same whatever the name is

CONF_PATH = "/etc/upkeep.conf"
DEFAULTS = {
    "USER": "",
    "DISTRO": "",          # bazzite | steamos  (blank = auto-detect)
    "UPKEEP_PATH": "",     # where this script is installed (set by install.sh)
    "UPDATE_SYSTEM": "yes",
    "UPDATE_FLATPAKS": "yes",
    "UPDATE_DECKY": "yes",
    "UPDATE_PLUGINS": "yes",
    "HOLD_PLUGINS": "",    # comma-separated plugin names to report on but never update
    # Plugins that aren't in the Decky store: Name=owner/repo, comma-separated.
    "GITHUB_PLUGINS": "Guided=Chiko751/Guided, Steamcord=Necrosiak/Steamcord, "
                      "Hydra=hydralauncher/decky-hydra-launcher",
    "FIX_SCRIPTS": "",     # Name=/path/to/script, comma-separated: puts your own plugin changes back
    "RESCUE_SCREEN": "yes",  # open the rescue screen by itself when Decky is down
    "SLEEP_AFTER_WAKE": "yes",
    "GAME_WAIT_HOURS": "6",
    "KEEP_REPORTS_DAYS": "30",
    "KEEP_BACKUPS": "5",   # save points to keep
    "STORE_DIR": "",       # where save points live (blank = .upkeep beside your home folder)
}
DECKY_SERVICE = "plugin_loader.service"
DECKY_PORT = 1337
DECKY_REPO_API = "https://api.github.com/repos/SteamDeckHomebrew/decky-loader/releases"
DECKY_RELEASE_API = DECKY_REPO_API + "/latest"
DECKY_RELEASES_API = DECKY_REPO_API + "?per_page=30"
DECKY_ASSET = "PluginLoader-arm64" if platform.machine().lower() in ("aarch64", "arm64") else "PluginLoader"
STORE_URL = "https://plugins.deckbrew.xyz/plugins"
STORE_CDN = "https://cdn.tzatzikiweeb.moe/file/steam-deck-homebrew/versions/{hash}.zip"
GITHUB_RELEASES_API = "https://api.github.com/repos/{repo}/releases?per_page=100"
STEAM_DEBUG = "http://127.0.0.1:8080/json"   # Steam's own debug port, which Decky already switches on
LOCK_PATH = "/run/upkeep.lock"
DISTRO_NAMES = {"bazzite": "Bazzite", "steamos": "SteamOS"}
OWNER_UID = None    # the owner's user id and login name, known once the settings are read (see Ctx)
OWNER_NAME = None

# Plugins that install their own updates, so a hold in Upkeep can't keep them back.
SELF_UPDATERS = {"steamcord", "guided"}
# Plugins that lean on each other or patch the same spot in Steam. One of them can take the others
# down, so together they count as one problem and not as several unrelated ones.
TIES = ({"steamcord", "guided"}, {"css loader", "audio loader"},
        {"playcount", "protondb badges", "game theme music"})
# Steam and Decky versions seen together on a real PC (2026-12-16, from its logs). What this PC sees for
# itself is added from its history (known_pairs), except that a crash listed here stays a crash.
KNOWN_PAIRS = {("1794536281", "3.3.1"): "ok", ("1797451042", "3.3.1"): "crash",
               ("1797451042", "4.0.0"): "ok", ("1794536281", "4.0.0"): "crash"}

LOG_STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:[.,]\d+)?(Z|[+-]\d\d:?\d\d)?")


# ----------------------------------------------------------------- helpers

LOG_TO = None   # where log() writes; None = standard output


def plain_paths(text):
    """While a job runs, Decky's plugins folder is reached through a number and not through its path (see
    pinned_plugins). Whatever a person gets to read names the folder again."""
    return re.sub(r"/proc/\d+/fd/\d+", "~/homebrew/plugins", str(text))


def log(msg):
    print(f"[upkeep] {plain_paths(msg)}", file=LOG_TO, flush=True)  # ends up in journalctl -u upkeep-*


def yes(v):
    return str(v).strip().lower() in ("1", "yes", "true", "on")


def iso(ts):
    return None if ts is None else dt.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def now_iso():
    return iso(time.time())


def epoch(text):
    """Seconds since 1970 for one of our ISO times, or None."""
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return None


def fmt_time(text):
    try:
        d = dt.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return str(text)
    return f"{d:%a %b} {d.day} · {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"


def when(ts, now=None):
    """"at 22:49", or "on December 16 at 22:49" when that wasn't today."""
    if ts is None:
        return "at an unknown time"
    d, n = dt.datetime.fromtimestamp(ts), dt.datetime.fromtimestamp(now or time.time())
    if d.date() == n.date():
        return f"at {d:%H:%M}"
    return f"on {d:%B} {d.day} at {d:%H:%M}"


def day_of(ts):
    d = dt.datetime.fromtimestamp(ts)
    return f"{d:%B} {d.day}"


def plural(n, word, words=None):
    return f"{n} {word if n == 1 else words or word + 's'}"


def join_words(items, last="and"):
    items = list(items)
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}" if items else ""


def tail(text, n=40):
    return "\n".join((text or "").strip().splitlines()[-n:])


def last_line(text, width=90):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1][:width] if lines else "No details given"


def load_conf():
    conf = dict(DEFAULTS)
    try:
        with open(CONF_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                k = k[7:].strip() if k.startswith("export ") else k
                conf[k] = v.strip().strip("\"'")
    except FileNotFoundError:
        pass
    return conf


def conf_int(conf, key, lowest=1):
    try:
        return max(lowest, int(float(conf.get(key) or DEFAULTS[key])))
    except ValueError:
        return int(DEFAULTS[key])


def os_release():
    info = {}
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    info[k] = v.strip('"')
    except FileNotFoundError:
        pass
    return info


def detect_distro():
    info = os_release()
    ids = " ".join([info.get("ID", ""), info.get("ID_LIKE", ""), info.get("VARIANT_ID", ""),
                    info.get("NAME", "")]).lower()
    if "steamos" in ids:
        return "steamos"
    if "bazzite" in ids:
        return "bazzite"
    return None


def store_dir(home):
    """Root's own folder for copies and history. It sits beside the home folder: on the same disk, so
    copies cost next to nothing there, and in a folder only root can write to."""
    parent = os.path.dirname(os.path.realpath(home))
    try:
        st = os.stat(parent)
        if st.st_uid == 0 and not st.st_mode & 0o022:
            return os.path.join(parent, ".upkeep")
    except OSError:
        pass
    return "/var/lib/upkeep"


class Ctx:
    def __init__(self, conf):
        self.conf = conf
        d = (conf.get("DISTRO") or "").lower() or detect_distro() or "bazzite"
        self.distro = d if d in DISTRO_NAMES else "bazzite"
        self.os_name = DISTRO_NAMES[self.distro]
        user = conf.get("USER") or os.environ.get("SUDO_USER") or ""
        if not user or user == "root":
            sys.exit("Set USER= in /etc/upkeep.conf (your normal login name).")
        pw = pwd.getpwnam(user)
        self.user, self.uid, self.gid, self.home = user, pw.pw_uid, pw.pw_gid, pw.pw_dir
        self.paths(conf.get("STORE_DIR") or store_dir(self.home))
        owner(self)

    def paths(self, store):
        self.homebrew = os.path.join(self.home, "homebrew")
        self.plugins_dir = os.path.join(self.homebrew, "plugins")
        self.settings_dir = os.path.join(self.homebrew, "settings")
        self.logs_dir = os.path.join(self.homebrew, "logs")
        self.loader_bin = os.path.join(self.homebrew, "services", "PluginLoader")
        self.loader_ver = os.path.join(self.homebrew, "services", ".loader.version")
        # Where a plugin is put together before it is swapped in. Root's own, see open_staging().
        self.staging = os.path.join(store, "staging")
        self.plugins_ours = True   # False: the plugins folder isn't root's own, so plugins are left alone
        self.steam = os.path.join(self.home, ".local", "share", "Steam")
        self.base = os.path.join(self.home, "upkeep")
        self.reports = os.path.join(self.base, "reports")
        self.backups = os.path.join(self.base, "backups")   # copies made by versions before 1.1.0
        self.latest_json = os.path.join(self.base, "latest.json")
        self.latest_txt = os.path.join(self.base, "latest.txt")
        self.check_json = os.path.join(self.base, "check.json")
        self.status_json = os.path.join(self.base, "status.json")
        self.action_json = os.path.join(self.base, "action.json")
        self.store = store
        self.saves = os.path.join(store, "saves")
        self.state_path = os.path.join(store, "state.json")
        self.history_path = os.path.join(store, "history.jsonl")
        self.hello_path = "/run/upkeep/hello.json"   # written by the panel's backend every few minutes
        self.swap_path = os.path.join(store, "unfinished.json")


def owner(ctx):
    """Remember whose PC this is, for the helpers that have no ctx at hand."""
    global OWNER_UID, OWNER_NAME
    OWNER_UID, OWNER_NAME = ctx.uid, ctx.user


def euid():
    return os.geteuid() if hasattr(os, "geteuid") else 1000   # no such thing on Windows, where only tests run


def clean_env():
    env = os.environ.copy()
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("LD_PRELOAD", None)
    return env


def user_cmd(ctx, cmd):
    """The same command, run as the user with their own session (so it can reach Steam)."""
    if euid() != 0:
        return cmd
    run = f"/run/user/{ctx.uid}"
    return ["runuser", "-u", ctx.user, "--", "env", f"HOME={ctx.home}", f"XDG_RUNTIME_DIR={run}",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path={run}/bus"] + cmd


def sh(cmd, ctx_user=None, timeout=600):
    """Run a command. ctx_user=(name, home) runs it as that user."""
    env = clean_env()
    if ctx_user:
        name, home = ctx_user
        cmd = ["runuser", "-u", name, "--", "env", f"HOME={home}"] + cmd
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"Timed out after {timeout}s: {' '.join(cmd)}"
    except (FileNotFoundError, PermissionError):
        return 127, "", f"Command not found: {cmd[0]}"


def sh_stream(cmd, on_line, ctx_user=None, timeout=3600):
    """Like sh(), but hands each line of output to on_line as it arrives.
    Returns (exit code, all output)."""
    env = clean_env()
    if ctx_user:
        name, home = ctx_user
        cmd = ["runuser", "-u", name, "--", "env", f"HOME={home}"] + cmd
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace", env=env)
    except FileNotFoundError:
        return 127, f"Command not found: {cmd[0]}"
    timer = threading.Timer(timeout, p.kill)
    timer.start()
    lines = []
    try:
        for raw in p.stdout:
            line = raw.rstrip()
            if not line:
                continue
            lines.append(line)
            try:
                on_line(line)
            except Exception as e:  # a display problem must never stop an update
                log(f"progress: {e}")
        rc = p.wait()
    finally:
        timer.cancel()
    return rc, "\n".join(lines)


def in_words(e, limit=90):
    """Why something online failed, the way a person would say it. The system's own words go to the log."""
    text = str(e)
    if isinstance(e, urllib.error.HTTPError):
        return f"The server answered with error {e.code}"
    if isinstance(e, (TimeoutError, socket.timeout)) or "timed out" in text:
        return "The server didn't answer in time"
    if isinstance(e, (urllib.error.URLError, ConnectionError, socket.gaierror)):
        offline = ("name resolution", "not known", "unreachable", "No address", "getaddrinfo")
        return "No internet connection" if any(w in text for w in offline) else "Couldn't connect to the server"
    return text[:limit]


def http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "bazzite-upkeep/1.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_download(url, dest, on_pct=None, timeout=300):
    """Download to a file, calling on_pct(0-100) as it goes. Returns the sha256."""
    req = urllib.request.Request(url, headers={"User-Agent": "bazzite-upkeep/1.1"})
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            f.write(chunk)
            digest.update(chunk)
            got += len(chunk)
            if on_pct and total:
                on_pct(min(100, got * 100 // total))
    return digest.hexdigest()


@contextlib.contextmanager
def as_user(ctx):
    """Write into the user's own folders with the user's own rights. Then nothing they could leave
    there (a link, say) can point root at a file it shouldn't touch."""
    if ctx is None or euid() != 0:
        yield
        return
    os.setegid(ctx.gid)
    os.seteuid(ctx.uid)
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)


def write_text(path, text, ctx=None, mode=0o644):
    """Replace a file in one step, so a crash leaves either the old one or the new one, never half.
    ctx: the file is in the user's home, so write it as them."""
    with as_user(ctx):
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".upkeep-", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                if ctx is None:
                    os.fsync(f.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise


def write_json(path, data, ctx=None, mode=0o644):
    write_text(path, json.dumps(data, indent=1), ctx, mode)


def open_plain(path):
    """Open a file for reading, but only if it is an ordinary file. Much of what Upkeep reads lies in the
    user's home, where a pipe or a device left in a file's place would make root wait, or read, for ever."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "Not an ordinary file", path)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_bytes(path, limit=20_000_000, ctx=None):
    """What is in an ordinary file, or OSError. Nothing Upkeep reads whole is bigger than `limit`.
    ctx: the file is in the user's home, so read it as them: a link to a file only root may see fails."""
    with as_user(ctx), open_plain(path) as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise OSError(errno.EFBIG, "Too big to read", path)
    return data


def read_text(path, limit=1_000_000, ctx=None):
    return read_bytes(path, limit, ctx).decode("utf-8", "replace")


def read_json(path, default=None, ctx=None):
    try:
        return json.loads(read_bytes(path, ctx=ctx))
    except (OSError, ValueError, RecursionError):
        return default


def read_tail(path, limit=4_000_000):
    """The end of a text file ("" if it isn't there)."""
    try:
        with open_plain(path) as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - limit))
            text = f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""
    return text if size <= limit else text.partition("\n")[2]


def sha256_file(path):
    h = hashlib.sha256()
    with open_plain(path) as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class StoreError(RuntimeError):
    """Upkeep's own folder can't be used, so nothing can be done safely."""


def ensure_store(ctx):
    """Make root's own folder, and refuse to use one somebody else could have prepared. Other users may
    pass through it, because Game Mode runs the script that puts a kept Steam back as you, but only the
    kept Steam can be looked at: copies of plugins and their settings are root's alone."""
    items = os.path.join(ctx.store, "items")
    folders = [(ctx.store, 0o711), (ctx.saves, 0o700), (items, 0o711), (os.path.join(items, "steam"), 0o755)]
    folders += [(os.path.join(items, kind), 0o700) for kind in ("decky", "plugin", "settings")]
    for path, mode in folders:
        try:
            try:
                os.mkdir(path, mode)
            except FileExistsError:
                pass
            st = os.lstat(path)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != euid() or st.st_mode & 0o022:
                raise StoreError(f"{path} isn't a folder only root can change. Remove it, then try again.")
            if stat.S_IMODE(st.st_mode) != mode:
                os.chmod(path, mode)
        except OSError as e:
            raise StoreError(f"Upkeep can't use its own folder {ctx.store} ({e.strerror or e}). If you set "
                             "STORE_DIR in /etc/upkeep.conf, check it.")


def load_state(ctx):
    """What Upkeep remembers between runs. Versions before 1.1.0 kept it in ~/upkeep/state.json, which
    the user's programs can write, so only known values of the right shape are taken from there."""
    state = read_json(ctx.state_path)
    if isinstance(state, dict):
        return state
    old, state = read_json(os.path.join(ctx.base, "state.json"), {}, ctx), {}
    if isinstance(old, dict):
        for key, shape in (("decky_skip", r"v?\d[\w.+-]{0,30}"), ("booted_version", r"[\w.+() -]{1,60}"),
                           ("distro", r"bazzite|steamos")):
            if isinstance(old.get(key), str) and re.fullmatch(shape, old[key]):
                state[key] = old[key]
    return state


def save_state(ctx, state):
    write_json(ctx.state_path, state, mode=0o600)


class Busy(Exception):
    """Another Upkeep job was still going when the wait ran out."""


@contextlib.contextmanager
def lock(wait=None):
    """One Upkeep job at a time: waits until the one before it is done. wait: give up after this many
    seconds (Busy). For the checks that start by themselves: the job in their way ends with a check too."""
    with open(LOCK_PATH, "a") as f:
        if wait is None:
            fcntl.flock(f, fcntl.LOCK_EX)
        else:
            end = time.time() + wait
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() >= end:
                        raise Busy()
                    time.sleep(5)
        yield


def busy():
    """Is another Upkeep job running?"""
    try:
        with open(LOCK_PATH, "a") as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)   # shared: two that only ask don't get in each other's way
            return False
    except OSError:
        return True


# ----------------------------------------------------------------- live progress
# While `upkeep run` is going, ~/upkeep/progress.json lists what it is working
# on, so the Decky panel can show a percentage beside each thing being updated.

class Progress:
    FINISHED = ("done", "error", "skipped")

    def __init__(self, ctx, kind):
        self.ctx = ctx
        self.path = os.path.join(ctx.base, "progress.json")
        self.data = {"kind": kind, "running": True, "started": now_iso(),
                     "updated": now_iso(), "items": []}
        self.runtimes = {"total": 0, "done": 0}   # Flatpak runtimes share one row
        self._written = 0.0
        self.write(force=True)   # at once: the screens then know a job is going before it has a first row

    def _get(self, key):
        return next((i for i in self.data["items"] if i["key"] == key), None)

    def add(self, key, name, group, state="waiting", detail=None, before=()):
        """Add a row. `before` names rows it should sit above (first one found wins)."""
        if self._get(key) is None:
            items = self.data["items"]
            pos = len(items)
            for anchor in before:
                found = next((n for n, i in enumerate(items) if i["key"] == anchor), None)
                if found is not None:
                    pos = found
                    break
            items.insert(pos, {"key": key, "name": name, "group": group, "state": state,
                               "percent": None, "detail": detail})
        self.write(force=True)

    def set(self, key, **fields):
        item = self._get(key)
        if item is None:
            return
        changed_state = "state" in fields and fields["state"] != item["state"]
        item.update(fields)
        if item["state"] in self.FINISHED:
            item["percent"] = None
        self.write(force=changed_state)

    def remove(self, key):
        self.data["items"] = [i for i in self.data["items"] if i["key"] != key]
        self.write(force=True)

    def write(self, force=False):
        now = time.time()
        if not force and now - self._written < 0.4:
            return
        self._written = now
        self.data["updated"] = now_iso()
        try:
            write_json(self.path, self.data, self.ctx)
        except OSError as e:
            log(f"progress: {e}")

    def finish(self):
        self.data["running"] = False
        self.write(force=True)


PROG = None   # a Progress while `upkeep run` is going, otherwise None


def prog(key, **fields):
    if PROG:
        PROG.set(key, **fields)


class Selection:
    """What a run may update. No keys = everything switched on in upkeep.conf.
    Keys: system, decky, runtimes, plugin:<folder>, flatpak:<system|user>:<app id>."""

    def __init__(self, keys=None):
        self.all = not keys
        self.keys = set(keys or [])

    def system(self):
        return self.all or "system" in self.keys

    def decky(self):
        return self.all or "decky" in self.keys

    def runtimes(self):
        return self.all or "runtimes" in self.keys

    def plugin(self, folder):
        return self.all or f"plugin:{folder}" in self.keys

    def any_plugins(self):
        return self.all or any(k.startswith("plugin:") for k in self.keys)

    def flatpak_apps(self, scope):
        prefix = f"flatpak:{scope}:"
        return sorted(k[len(prefix):] for k in self.keys if k.startswith(prefix))

    def any_flatpaks(self):
        return self.all or "runtimes" in self.keys or any(k.startswith("flatpak:") for k in self.keys)


# ----------------------------------------------------------------- report model

def new_report():
    return {
        "generated": now_iso(),
        "health_checked": None,
        "issues": [],
        "system": [],
        "plugins": [],
        "flatpaks": [],
        "runtimes_updated": 0,
        "health": [],
    }


def row(name, old=None, new=None, status="unchanged", note=None, **extra):
    d = {"name": name, "old": old, "new": new, "status": status, "note": note}
    d.update(extra)
    return d


def add_issue(r, name, problem, reason=None, action=None, action_detail=None,
              log_text=None, hint=None, phase="update"):
    """reason and log_text often come from the system's own messages, so what names a person is taken out."""
    r["issues"].append({
        "name": name, "problem": problem, "reason": scrub(reason) if reason else reason, "action": action,
        "action_detail": action_detail, "log": scrub(log_text) if log_text else None, "hint": hint, "phase": phase,
    })


# ----------------------------------------------------------------- games / sleep / network

def game_running(anywhere=False):
    """Is a game open? Upkeep's own rescue screen is started by Steam too, so it doesn't count. Only the
    owner's own programs count. anywhere: also count Windows games started outside Steam (Lutris, Heroic,
    Battle.net), but not a launcher that only sits there."""
    who = ["-u", str(OWNER_UID)] if OWNER_UID is not None else []
    rc, out, _ = sh(["pgrep", *who, "-af", "SteamLaunch"])
    if rc == 0 and any("AppId=" in l and "upkeep-rescue" not in l for l in out.splitlines()):
        return True
    return anywhere and sh(["pgrep", *who, "-x", "wineserver"])[0] == 0 and wine_busy()


def wine_busy(seconds=3.0):
    """Is a Windows program doing real work right now? A launcher left open idles, while a game keeps a good
    part of a processor core busy even in its menu. If that can't be measured, it counts as a game."""
    def ticks():
        total = 0
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    first = f.read(4096).split(b"\0", 1)[0].lower()
                if b".exe" not in first and b"wineserver" not in first and b"wine-preloader" not in first \
                        and b"wine64-preloader" not in first:
                    continue
                with open(f"/proc/{pid}/stat", "rb") as f:
                    fields = f.read().rsplit(b")", 1)[1].split()
                total += int(fields[11]) + int(fields[12])   # time spent in the program and in the kernel for it
            except (OSError, ValueError, IndexError):
                continue
        return total
    try:
        before = ticks()
        time.sleep(seconds)
        return (ticks() - before) / os.sysconf("SC_CLK_TCK") / seconds >= 0.25
    except (OSError, ValueError, AttributeError):
        return True


def wait_for_idle(hours):
    deadline = time.time() + hours * 3600
    while game_running(anywhere=True):
        if time.time() > deadline:
            return False
        log("A game is running - waiting 15 minutes so nothing hitches.")
        time.sleep(900)
    return True


# ----- going back to sleep after a run that woke the PC
# The nightly timer wakes a sleeping PC. Afterwards the PC goes back to sleep, but only when it is certain
# that the timer woke it and that nobody is using it: every doubt leaves the PC on.

def last_resume():
    """When the PC last woke from sleep, in seconds since 1970, or None (not in the last 15 minutes)."""
    rc, out, _ = sh(["journalctl", "-k", "--since=-15min", "--no-pager", "-o", "short-unix",
                     "-g", "PM: suspend exit"])
    lines = [l for l in out.splitlines() if "suspend exit" in l] if rc == 0 else []
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s", lines[-1]) if lines else None
    return float(m.group(1)) if m else None


def nightly_times():
    """The times of day the nightly run is set to, as [(hour, minute)]. Empty if that can't be read."""
    _, out, _ = sh(["systemctl", "show", "upkeep-run.timer", "-p", "TimersCalendar", "--value"])
    found = []
    for spec in re.findall(r"OnCalendar=([^;}]*)", out):
        m = re.search(r"\b(\d{1,2}):(\d\d)(?::\d\d)?\s*$", spec.strip())
        if m:
            found.append((int(m.group(1)), int(m.group(2))))
    return found


def woke_for_this(started, resume=None, times=None):
    """Did the nightly timer wake the PC for the run that started at `started`? Only if the PC woke up in the
    three minutes before it, and at the time of day the run is set to (the timer may be up to ten minutes
    late on purpose). A PC that somebody woke at any other moment is never put back to sleep."""
    resume = last_resume() if resume is None else resume
    if not resume or not 0 <= started - resume <= 180:
        return False
    t = dt.datetime.fromtimestamp(resume)
    minute = t.hour * 60 + t.minute + t.second / 60
    return any((minute - (h * 60 + m) + 1) % 1440 <= 13 for h, m in (nightly_times() if times is None else times))


class Presence:
    """Notices whether anybody touches a controller, a keyboard or a mouse while a run is going. It is used
    for one thing: the PC is never put back to sleep under somebody's hands. It only looks at what kind of
    event came in (a press, a move of the mouse or the D-pad), never at which key it was."""
    EVENT = struct.Struct("llHHi")   # the kernel's input_event: a time, then kind, code and value

    def __init__(self, folder="/dev/input", info="/sys/class/input"):
        self.folder, self.info, self.seen, self.stop, self.files = folder, info, False, False, {}
        with contextlib.suppress(OSError):
            self.open_new()   # here and now, while this certainly runs with root's rights
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def wanted(self, name):
        """Only devices with keys, buttons or a mouse: a controller's motion sensor never stops talking."""
        for kind in ("key", "rel"):
            with contextlib.suppress(OSError, ValueError):
                with open(os.path.join(self.info, name, "device", "capabilities", kind)) as f:
                    if any(int(word, 16) for word in f.read().split()):
                        return True
        return False

    def open_new(self):
        for name in os.listdir(self.folder):
            path = os.path.join(self.folder, name)
            if name.startswith("event") and path not in self.files:
                if not self.wanted(name):
                    self.files[path] = None
                    continue
                # One that can't be opened is tried again the next time round: the rest of Upkeep writes into
                # the home folder with the user's rights for a moment now and then, and that moment may be now.
                with contextlib.suppress(OSError):
                    self.files[path] = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)

    def read(self, path):
        try:
            data = os.read(self.files[path], self.EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:        # unplugged
            with contextlib.suppress(OSError):
                os.close(self.files[path])
            del self.files[path]
            return
        self.seen = self.seen or self.touched(data)

    @classmethod
    def touched(cls, data):
        """A press of a key or button, a move of the mouse, or the D-pad."""
        for i in range(0, len(data) - cls.EVENT.size + 1, cls.EVENT.size):
            _, _, kind, code, value = cls.EVENT.unpack_from(data, i)
            if kind == 1 and value in (1, 2) or kind == 2 or kind == 3 and 0x10 <= code <= 0x17 and value:
                return True
        return False

    def run(self):
        try:
            while not self.stop and not self.seen:
                self.open_new()
                fds = {fd: path for path, fd in self.files.items() if fd is not None}
                for fd in select.select(list(fds), [], [], 2)[0]:
                    self.read(fds[fd])
        except Exception as e:   # not being able to look means not knowing, and then the PC stays on
            log(f"Couldn't watch for input: {e}")
            self.seen = True
        for fd in self.files.values():
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)

    def anybody(self):
        """Stop looking, and say whether anybody was there."""
        self.stop = True
        self.thread.join(5)
        return self.seen


def wait_for_network(seconds=120):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with socket.create_connection(("flathub.org", 443), timeout=5):
                return True
        except OSError:
            time.sleep(5)
    log("No network after waiting; continuing anyway (updates will report errors).")
    return False


# ----------------------------------------------------------------- Bazzite system image

def ostree_deployments():
    try:
        found = json.loads(sh(["rpm-ostree", "status", "--json"])[1]).get("deployments", [])
    except (ValueError, AttributeError):
        return []
    return [d for d in found if isinstance(d, dict)]


def ostree_base(d):
    """The system image itself, without the packages added on top of it."""
    return d.get("container-image-reference-digest") or d.get("base-checksum") or d.get("checksum")


def ostree_versions():
    booted = staged = None
    for d in ostree_deployments():
        if d.get("booted"):
            booted = d.get("version")
        if d.get("staged"):
            staged = d.get("version")
    return booted, staged


def update_system_bazzite(r):
    booted, _ = ostree_versions()
    log("Updating Bazzite system image...")
    prog("system", state="working", detail="Checking")
    seen = {"need": 0, "got": 0}

    def on_line(line):
        # rpm-ostree says how many image layers it needs, then prints one line
        # per layer fetched. No such lines = no percentage, just "working".
        m = re.search(r"layers needed:\s*(\d+)", line)
        if m:
            seen["need"] += int(m.group(1))
        elif line.startswith("Fetched "):
            seen["got"] += 1
        elif "Staging deployment" in line:
            prog("system", percent=95, detail="Finishing")
            return
        if seen["need"]:
            prog("system", percent=min(94, seen["got"] * 100 // seen["need"]), detail="Downloading")

    rc, out = sh_stream(["rpm-ostree", "upgrade", "--unchanged-exit-77"], on_line, timeout=3600)
    booted, staged = ostree_versions()
    if rc not in (0, 77):
        r["system"].append(row("Bazzite", booted, None, "error"))
        add_issue(r, "Bazzite", "System update failed", last_line(out),
                  log_text=tail(out),
                  hint="Nothing was changed. It will try again next run.")
        prog("system", state="error", detail="Update failed")
    elif staged and staged != booted:
        r["system"].append(row("Bazzite", booted, staged, "staged", note="Installs on next restart"))
        prog("system", state="done", detail="Installs on next restart")
    else:
        r["system"].append(row("Bazzite", booted))
        prog("system", state="done", detail="Up to date")


# ----------------------------------------------------------------- SteamOS system image
# SteamOS uses A/B partitions: steamos-update writes the new version to the
# other slot, and it becomes active on the next restart.
STEAMOS_NO_UPDATE = 7  # steamos-update exit code for "already up to date"


def steamos_version():
    info = os_release()
    v, b = info.get("VERSION_ID"), info.get("BUILD_ID")
    return f"{v} ({b})" if v and b else (v or b)


def steamos_offered_version(text):
    v = re.search(r'"?version"?\s*[:=]\s*"?(\d+(?:\.\d+)+)', text or "", re.I)
    b = re.search(r'"?build_?id"?\s*[:=]\s*"?(\d{8}(?:\.\d+)?)', text or "", re.I)
    if v and b:
        return f"{v.group(1)} ({b.group(1)})"
    return v.group(1) if v else (b.group(1) if b else None)


def steamos_check():
    """Returns (available: bool|None, offered_version, output). None = check failed."""
    rc, out, err = sh(["steamos-update", "check"], timeout=300)
    text = (out or "") + (err or "")
    if rc == STEAMOS_NO_UPDATE or "no update" in text.lower():
        return False, None, text
    if rc != 0:
        return None, None, text
    return True, steamos_offered_version(text), text


def update_system_steamos(r):
    cur = steamos_version()
    log("Checking for SteamOS updates...")
    prog("system", state="working", detail="Checking")
    avail, offered, text = steamos_check()
    if avail is None:
        r["system"].append(row("SteamOS", cur, None, "error"))
        add_issue(r, "SteamOS", "Couldn't check for system updates", last_line(text), log_text=tail(text),
                  hint="Nothing was changed. It will try again next run.")
        prog("system", state="error", detail="Couldn't check")
        return
    if not avail:
        r["system"].append(row("SteamOS", cur))
        prog("system", state="done", detail="Up to date")
        return
    log("Installing SteamOS update...")
    prog("system", detail="Downloading")

    def on_line(line):
        m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", line)   # if steamos-update prints a percentage, show it
        if m and float(m.group(1)) <= 100:
            prog("system", percent=int(float(m.group(1))))

    rc, out = sh_stream(["steamos-update"], on_line, timeout=3600)
    if rc == 0:
        r["system"].append(row("SteamOS", cur, offered, "staged", note="Installs on next restart"))
        prog("system", state="done", detail="Installs on next restart")
    elif rc == STEAMOS_NO_UPDATE:
        r["system"].append(row("SteamOS", cur))
        prog("system", state="done", detail="Up to date")
    else:
        r["system"].append(row("SteamOS", cur, None, "error"))
        add_issue(r, "SteamOS", "System update failed", last_line(out), log_text=tail(out),
                  hint="Your current version is untouched. It will try again next run.")
        prog("system", state="error", detail="Update failed")


def check_system_steamos(r):
    cur = steamos_version()
    avail, offered, text = steamos_check()
    if avail is None:
        r["system"].append(row("SteamOS", cur, None, "error"))
        add_issue(r, "SteamOS", "Couldn't check for system updates", last_line(text), log_text=tail(text))
    elif avail:
        r["system"].append(row("SteamOS", cur, offered, "available", key="system"))
    else:
        r["system"].append(row("SteamOS", cur))


# ----------------------------------------------------------------- distro dispatch

def system_version(ctx):
    return steamos_version() if ctx.distro == "steamos" else ostree_versions()[0]


def update_system(ctx, r):
    (update_system_steamos if ctx.distro == "steamos" else update_system_bazzite)(r)


def check_system(ctx, r):
    (check_system_steamos if ctx.distro == "steamos" else check_system_bazzite)(r)


# ----------------------------------------------------------------- Flatpaks

def flatpak_list(scope, kind, as_user=None):
    cols = "application,name,version,active" if kind == "app" else "application,branch,active"
    rc, out, _ = sh(["flatpak", "list", f"--{scope}", f"--{kind}", f"--columns={cols}"], ctx_user=as_user)
    res = {}
    for line in out.splitlines():
        p = line.split("\t")
        if kind == "app" and len(p) >= 4:
            res[p[0]] = {"name": p[1] or p[0], "version": p[2], "commit": p[3]}
        elif kind == "runtime" and len(p) >= 3:
            res[f"{p[0]}//{p[1]}"] = {"commit": p[2]}
    return res


def version_change(old, new):
    """(old, new) if that really is a step up, else (None, None): some apps publish a version
    number that is lower than the one installed, or none at all."""
    if not old:
        return None, new or None
    if not new or old == new or (vtuple(old) and vtuple(new) and vtuple(new) < vtuple(old)):
        return None, None
    return old, new


def flatpak_worker(scope, everything, runtimes, apps):
    """Does the actual Flatpak update for one installation, through Flatpak's own
    library so it can report a percentage per app. Runs as a child of `upkeep run`
    (as root for the system installation, as the user for theirs) and prints one
    JSON object per line: plan, op, pct, done, err, end."""
    def emit(**ev):
        print(json.dumps(ev), flush=True)

    try:
        import warnings
        warnings.simplefilter("ignore")   # the bindings grumble about a value this code never reads
        import gi
        gi.require_version("Flatpak", "1.0")
        from gi.repository import Flatpak, GLib
    except Exception as e:  # no Python bindings here: the caller falls back to the flatpak command
        emit(ev="nogi", msg=str(e))
        return 3

    def kind_of(ref):
        return "app" if ref.startswith("app/") else "runtime"

    try:
        inst = Flatpak.Installation.new_user(None) if scope == "user" else Flatpak.Installation.new_system(None)
        tx = Flatpak.Transaction.new_for_installation(inst, None)
        tx.set_no_interaction(True)
        tx.add_default_dependency_sources()   # user apps may rely on system-wide runtimes
        if everything:
            tx.set_include_unused_uninstall_ops(True)   # same tidy-up `flatpak update` does

        added = 0
        for ref in inst.list_installed_refs(None):
            is_app = ref.get_kind() == Flatpak.RefKind.APP
            if not (everything or (is_app and ref.get_name() in apps) or (runtimes and not is_app)):
                continue
            try:
                tx.add_update(ref.format_ref(), None, None)
                added += 1
            except GLib.Error as e:   # e.g. its remote was removed: skip it, keep going
                emit(ev="skip", ref=ref.format_ref(), msg=e.message)
        if not added:
            emit(ev="end", ok=True)
            return 0

        counted = set()

        def on_ready(t):
            ops = []
            for op in t.get_operations():
                if op.get_is_skipped() or op.get_operation_type() == Flatpak.TransactionOperationType.UNINSTALL:
                    continue
                counted.add(op.get_ref())
                ops.append({"ref": op.get_ref(), "kind": kind_of(op.get_ref()),
                            "id": op.get_ref().split("/")[1], "size": op.get_download_size()})
            emit(ev="plan", ops=ops)
            return True

        def on_new_operation(t, op, progress):
            ref = op.get_ref()
            if ref not in counted:
                return
            emit(ev="op", ref=ref)
            last = [-1]

            def changed(p):
                pct = int(p.get_progress())
                if pct != last[0]:
                    last[0] = pct
                    emit(ev="pct", ref=ref, pct=pct)

            progress.set_update_frequency(250)
            progress.connect("changed", changed)

        def on_done(t, op, commit, result):
            if op.get_ref() in counted:
                emit(ev="done", ref=op.get_ref())

        def on_error(t, op, error, details):
            emit(ev="err", ref=op.get_ref(), msg=error.message)
            return True   # carry on with the other apps

        def on_rebase(t, remote, ref, reason, rebased_to_ref, previous_ids):
            # The app moved to a new name. `flatpak update -y` follows the move, so do the same.
            try:
                t.add_rebase_and_uninstall(remote, rebased_to_ref, ref, None, previous_ids)
                return True
            except Exception as e:
                emit(ev="skip", ref=ref, msg=str(e))
                return False

        tx.connect("ready", on_ready)
        tx.connect("new-operation", on_new_operation)
        tx.connect("operation-done", on_done)
        tx.connect("operation-error", on_error)
        tx.connect("end-of-lifed-with-rebase", on_rebase)
        tx.run(None)
        emit(ev="end", ok=True)
        return 0
    except Exception as e:
        emit(ev="end", ok=False, msg=getattr(e, "message", None) or str(e))
        return 1


def flatpak_cli_update(scope, as_user, apps, runtimes, everything):
    """Plain `flatpak update`, for systems without the Python Flatpak bindings.
    Works the same, just without live percentages."""
    base = ["flatpak", "update", f"--{scope}", "-y", "--noninteractive"]
    cmds = [base] if everything else ([base + list(apps)] if apps else []) + ([base + ["--runtime"]] if runtimes else [])
    ok, text = True, []
    for cmd in cmds:
        rc, out, err = sh(cmd, ctx_user=as_user, timeout=3600)
        if rc != 0:
            ok = False
            text.append(err or out)
    return ok, "\n".join(text)


def flatpak_update_scope(scope, as_user, apps, runtimes, everything, names):
    """Update one Flatpak installation, feeding the live progress as it goes.
    Returns (ok, error text, how many things it set out to update)."""
    cmd = [sys.executable or "python3", os.path.abspath(__file__), "_flatpak-worker", "--scope", scope]
    if everything:
        cmd.append("--all")
    elif runtimes:
        cmd.append("--runtimes")
    for app in apps or []:
        cmd += ["--app", app]
    seen = {"nogi": False, "end": None, "errors": [], "count": 0, "runtimes": set()}
    anchors = ("flatpaks", "decky", "plugins", "health")

    def runtime_row(current=0, started=True):
        t = PROG.runtimes
        if t["done"] >= t["total"]:
            PROG.set("runtimes", state="done", detail=f"{t['total']} updated")
        elif started:
            pct = int((t["done"] + current / 100) * 100 / t["total"])
            PROG.set("runtimes", state="working", percent=min(99, pct),
                     detail=f"{t['done'] + 1} of {t['total']}")
        else:
            PROG.set("runtimes", state="waiting", detail=f"{t['total']} to update")

    def on_line(line):
        if not line.startswith("{"):
            return
        try:
            ev = json.loads(line)
        except ValueError:
            return
        kind, ref = ev.get("ev"), ev.get("ref") or ""
        if kind == "nogi":
            seen["nogi"] = True
        elif kind == "end":
            seen["end"] = ev
        elif kind == "plan":
            for op in ev.get("ops", []):
                seen["count"] += 1
                if op["kind"] != "app":
                    seen["runtimes"].add(op["ref"])
                    if PROG:
                        PROG.runtimes["total"] += 1
                elif PROG:
                    PROG.add(f"flatpak:{scope}:{op['id']}", (names.get(op["id"]) or {}).get("name") or op["id"],
                             "flatpaks", before=anchors)
            if PROG and seen["runtimes"]:
                PROG.add("runtimes", "Shared parts", "flatpaks", before=anchors)   # the panel's name for them
                runtime_row(started=PROG.runtimes["done"] > 0)
            if PROG and seen["count"]:
                PROG.remove("flatpaks")
        elif kind in ("op", "pct", "done", "err"):
            if kind == "err":
                seen["errors"].append(f"{ref.split('/')[1] if '/' in ref else ref}: {ev.get('msg')}")
            if not PROG:
                return
            if ref in seen["runtimes"]:
                if kind in ("done", "err"):
                    PROG.runtimes["done"] += 1
                runtime_row(ev.get("pct", 0) if kind == "pct" else 0)
                return
            key = f"flatpak:{scope}:{ref.split('/')[1]}" if "/" in ref else ref
            if kind == "op":
                PROG.set(key, state="working", percent=0)
            elif kind == "pct":
                PROG.set(key, state="working", percent=ev.get("pct", 0))
            elif kind == "done":
                PROG.set(key, state="done")
            else:
                PROG.set(key, state="error", detail="Update failed")

    rc, out = sh_stream(cmd, on_line, ctx_user=as_user, timeout=3600)
    if seen["nogi"]:
        log("Python Flatpak bindings not found - updating without live percentages.")
        prog("flatpaks", detail="Updating")
        ok, text = flatpak_cli_update(scope, as_user, apps, runtimes, everything)
        return ok, text, 0
    if seen["errors"]:
        return False, "\n".join(seen["errors"]), seen["count"]
    end = seen["end"]
    if end is None or not end.get("ok"):
        plain = "\n".join(l for l in out.splitlines() if not l.startswith("{"))
        return False, (end or {}).get("msg") or plain or f"Flatpak update stopped (exit {rc})", seen["count"]
    return True, "", seen["count"]


def update_flatpaks(ctx, r, sel):
    scopes = [("system", None), ("user", (ctx.user, ctx.home))]
    prog("flatpaks", state="working", detail="Checking")
    for scope, as_user in scopes:
        apps = [] if sel.all else sel.flatpak_apps(scope)
        if not sel.all and not apps and not sel.runtimes():
            continue
        apps_before = flatpak_list(scope, "app", as_user)
        rts_before = flatpak_list(scope, "runtime", as_user)
        log(f"Updating {scope} Flatpaks...")
        ok, detail, _ = flatpak_update_scope(scope, as_user, apps, sel.runtimes(), sel.all, apps_before)
        if not ok:
            add_issue(r, "Flatpaks", f"Some {scope} Flatpaks didn't update",
                      last_line(detail), log_text=tail(detail))
        apps_after = flatpak_list(scope, "app", as_user)
        rts_after = flatpak_list(scope, "runtime", as_user)

        for app_id, a in sorted(apps_after.items(), key=lambda kv: kv[1]["name"].lower()):
            b = apps_before.get(app_id)
            if not b or b["commit"] == a["commit"]:
                continue
            r["flatpaks"].append(row(a["name"], *version_change(b["version"], a["version"]), "updated"))
        r["runtimes_updated"] += sum(
            1 for k, v in rts_after.items() if k in rts_before and rts_before[k]["commit"] != v["commit"])
    prog("flatpaks", state="done", detail="Up to date")   # only still listed if nothing needed updating


def check_system_bazzite(r):
    booted, staged = ostree_versions()
    rc, out, err = sh(["rpm-ostree", "upgrade", "--check"], timeout=600)
    avail = None
    try:
        avail = (json.loads(sh(["rpm-ostree", "status", "--json"])[1]).get("cached-update") or {}).get("version")
    except json.JSONDecodeError:
        pass
    if not avail:
        m = re.search(r"Version:\s*(\S+)", out)
        avail = m.group(1) if m else None
    if staged and staged != booted:
        r["system"].append(row("Bazzite", booted, staged, "staged", note="Already downloaded, installs on next restart"))
    elif avail and avail != booted:
        r["system"].append(row("Bazzite", booted, avail, "available", key="system"))
    elif rc not in (0, 77) and "error" in (out + err).lower():
        r["system"].append(row("Bazzite", booted, None, "error"))
        add_issue(r, "Bazzite", "Couldn't check for system updates", last_line(err or out), log_text=tail(err or out))
    else:
        r["system"].append(row("Bazzite", booted))


def check_flatpaks(ctx, r):
    for scope, as_user in (("system", None), ("user", (ctx.user, ctx.home))):
        installed = flatpak_list(scope, "app", as_user)
        rc, out, err = sh(["flatpak", "remote-ls", "--updates", f"--{scope}", "--app",
                           "--columns=application,name,version"], ctx_user=as_user, timeout=300)
        if rc != 0:
            add_issue(r, "Flatpaks", f"Couldn't check {scope} Flatpaks", last_line(err or out))
            continue
        for line in out.splitlines():
            p = line.split("\t")
            if not p or not p[0]:
                continue
            name = (p[1] if len(p) > 1 and p[1] else None) or installed.get(p[0], {}).get("name") or p[0]
            new = p[2] if len(p) > 2 and p[2] else None
            r["flatpaks"].append(row(name, *version_change(installed.get(p[0], {}).get("version"), new),
                                     "available", key=f"flatpak:{scope}:{p[0]}"))
        rc, out, _ = sh(["flatpak", "remote-ls", "--updates", f"--{scope}", "--runtime",
                         "--columns=application"], ctx_user=as_user, timeout=300)
        if rc == 0:
            r["runtimes_updated"] += sum(1 for l in out.splitlines() if l.strip())
    r["flatpaks"].sort(key=lambda x: x["name"].lower())


# ----------------------------------------------------------------- Decky Loader

# Checksums GitHub gives for these releases (x86_64), so an old copy can be trusted without a connection.
DECKY_SHA256 = {
    "v3.3.1": "7bb73b0502c49e7194f34f9ce4ddb6777764e9277d7a5e54665f66460d50c315",
    "v4.0.0": "e8f10df8b2f7e213c70edf64567575bcffffe361518b03b5b023f1e9688560b5",
}


# What a Decky version looks like. The version file lies in a folder the user's programs can write to, and
# its text ends up in file names, so anything else is not taken for a version.
DECKY_TAG = re.compile(r"v?\d+(?:\.\d+){1,3}(?:-[\w.]+)?")

_programs = {}   # {file: checksum}, so one run reads Decky's program only once


def decky_version(ctx):
    """The installed Decky's version. Decky's own updater writes the version file before it swaps the program,
    so after a power cut the file can be wrong. A program that Upkeep knows goes by what it really is."""
    try:
        st = os.stat(ctx.loader_bin)
        key = (ctx.loader_bin, st.st_ino, st.st_size, st.st_mtime_ns)
        if key not in _programs:
            _programs[key] = sha256_file(ctx.loader_bin)
        sha = _programs[key]
    except OSError:
        sha = "-"
    known = [v for v, s in DECKY_SHA256.items() if s == sha]
    known += [c["version"] for c in decky_copies(ctx) if c["name"].endswith("-" + sha[:12])]
    if known:
        return known[0]
    try:
        said = read_text(ctx.loader_ver, 200, ctx).strip()
    except OSError:
        return None
    return said if DECKY_TAG.fullmatch(said) else None


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3])


def is_newer(latest, cur):
    a, b = vtuple(latest), vtuple(cur)
    if a != b:
        return a > b
    return "pre" in (cur or "").lower() and "pre" not in (latest or "").lower()


def decky_asset(rel):
    """(download address, sha256 or None) of Decky's program in one GitHub release, or None."""
    for a in rel.get("assets") or []:
        if a.get("name") == DECKY_ASSET and str(a.get("browser_download_url")).startswith("https://github.com/"):
            return a["browser_download_url"], asset_sha256(a)
    return None


def asset_sha256(asset):
    m = re.fullmatch(r"sha256:([0-9a-f]{64})", str(asset.get("digest") or "").lower())
    return m.group(1) if m else None


def latest_decky_release():
    """(version, download address, sha256 or None)"""
    rel = json.loads(http_get(DECKY_RELEASE_API))
    found = decky_asset(rel)
    if not found:
        raise RuntimeError(f"Latest Decky release has no {DECKY_ASSET} file")
    return (rel["tag_name"], *found)


def decky_release(tag):
    """One particular Decky release, like latest_decky_release()."""
    rel = json.loads(http_get(DECKY_REPO_API + "/tags/" + urllib.parse.quote(tag, safe="")))
    found = decky_asset(rel)
    if not found:
        raise RuntimeError(f"Decky {tag} has no {DECKY_ASSET} file on GitHub")
    return (tag, *found)


def previous_decky_release(cur):
    """The newest full Decky release older than `cur`, like latest_decky_release(), or None."""
    best = None
    for rel in json.loads(http_get(DECKY_RELEASES_API)):
        tag = rel.get("tag_name") or ""
        if rel.get("draft") or rel.get("prerelease") or not is_newer(cur, tag):
            continue
        found = decky_asset(rel)
        if found and (best is None or is_newer(tag, best[0])):
            best = (tag, *found)
    return best


def is_program(path):
    try:
        with open_plain(path) as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def keep_decky(ctx, path, version, sha=None):
    """Put a Decky program among root's own copies. Returns its name there."""
    if not DECKY_TAG.fullmatch(version or ""):
        raise RuntimeError("That isn't a Decky version number")
    sha = sha or sha256_file(path)
    name = f"{version}-{sha[:12]}"
    folder = os.path.join(ctx.store, "items", "decky", name)
    if not os.path.isfile(os.path.join(folder, "PluginLoader")):
        with making(ctx, folder) as tmp:
            shutil.copyfile(path, os.path.join(tmp, "PluginLoader"))
            if sha256_file(os.path.join(tmp, "PluginLoader")) != sha:
                raise RuntimeError("The copy of Decky came out damaged")
            write_text(os.path.join(tmp, "sha256"), sha)
    return name


def kept_decky(ctx, name):
    """Path of one of root's own Decky copies, if it is still in one piece, else None."""
    folder = os.path.join(ctx.store, "items", "decky", name or "-")
    path = os.path.join(folder, "PluginLoader")
    if not os.path.isfile(path):
        return None
    if sha256_file(path)[:12] != name.rsplit("-", 1)[-1]:
        log(f"The saved copy {name} is damaged, not using it.")
        return None
    return path


def decky_copies(ctx):
    """Decky versions that can be put back without downloading, newest first: [{"version", "name"}]."""
    root = os.path.join(ctx.store, "items", "decky")
    names = os.listdir(root) if os.path.isdir(root) else []
    found = [{"version": n.rsplit("-", 1)[0], "name": n} for n in names if re.search(r"-[0-9a-f]{12}$", n)]
    return sorted(found, key=lambda x: vtuple(x["version"]), reverse=True)


def fetch_decky(ctx, tag, url, want, on_pct=None):
    """Download one Decky version, check it, and keep it among root's copies. Returns its name there."""
    want = want or (DECKY_SHA256.get(tag) if DECKY_ASSET == "PluginLoader" else None)
    if not want:   # Decky runs as root, so a download nobody can check doesn't go in
        raise RuntimeError(f"GitHub gives no checksum for Decky {tag}, so Upkeep can't tell if the download is genuine")
    with scratch(ctx) as tmp:
        path = os.path.join(tmp, "PluginLoader")
        got = http_download(url, path, on_pct)
        if got != want:
            raise RuntimeError("The download didn't match GitHub's checksum")
        if not is_program(path):
            raise RuntimeError("The download wasn't a program")
        return keep_decky(ctx, path, tag, got)


def put_decky(ctx, src, version):
    """Swap in a Decky program and its version file. The old one stays in place until the new one is
    complete, and a note says what to finish if the PC stops halfway (see finish_unfinished)."""
    folder = os.path.dirname(ctx.loader_bin)
    if os.path.islink(folder):
        raise RuntimeError("Decky's services folder is a link")
    tmp = os.path.join(folder, ".upkeep-new")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(tmp)
    sha = sha256_file(src)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o755)
    try:
        with os.fdopen(fd, "wb") as out, open(src, "rb") as f:
            shutil.copyfileobj(f, out, 1 << 20)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o755)
        if sha256_file(tmp) != sha:
            raise RuntimeError("The new Decky file came out damaged")
        if os.path.exists(ctx.loader_bin):
            sh(["chcon", "--reference", ctx.loader_bin, tmp])
        write_json(ctx.swap_path, {"decky": version, "sha": sha})
        os.replace(tmp, ctx.loader_bin)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    write_text(ctx.loader_ver, version)
    os.unlink(ctx.swap_path)


def service_active(name):
    _, out, _ = sh(["systemctl", "is-active", name])
    return out.strip() == "active"


def decky_answers():
    try:
        with socket.create_connection(("127.0.0.1", DECKY_PORT), timeout=3):
            return True
    except OSError:
        return False


def decky_healthy(timeout=60):
    """Is Decky's service running and answering? This says nothing about its menu inside Steam."""
    deadline = time.time() + timeout
    while True:
        if service_active(DECKY_SERVICE) and decky_answers():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(3)


def restart_decky():
    log("Restarting Decky...")
    sh(["systemctl", "reset-failed", DECKY_SERVICE])
    sh(["systemctl", "restart", DECKY_SERVICE], timeout=120)


def decky_journal(pattern=None):
    """What Decky has logged since it last started (only lines matching pattern, if given)."""
    _, inv, _ = sh(["systemctl", "show", "-p", "InvocationID", "--value", DECKY_SERVICE])
    if not inv.strip():
        return []
    cmd = ["journalctl", f"_SYSTEMD_INVOCATION_ID={inv.strip()}", "--no-pager", "-o", "cat", "-n", "20000"]
    rc, out, _ = sh(cmd + (["-g", pattern] if pattern else []), timeout=60)
    return out.splitlines()


def decky_started_ts():
    """When Decky's service last started, or None. (Not the "monotonic" time: that one stops while the PC sleeps.)"""
    _, out, _ = sh(["systemctl", "show", "-p", "ActiveEnterTimestamp", "--value", "--timestamp=unix", DECKY_SERVICE])
    try:
        return float(out.strip().lstrip("@"))
    except ValueError:
        return None


def repair_decky(ctx, stop=None):
    """Put a fresh copy of the SAME Decky version in place. Never a newer one: the version that fits the
    running Steam is the one that worked before. stop(): asked once the copy is ready; True = leave it.
    Returns (ok, what happened)."""
    cur = decky_version(ctx)
    if not cur:
        return False, "Upkeep can't tell which Decky version you had"
    copy = next((c["name"] for c in decky_copies(ctx) if c["version"] == cur and kept_decky(ctx, c["name"])), None)
    try:
        if not copy:
            wait_for_network(60)
            copy = fetch_decky(ctx, *decky_release(cur))
        if stop and stop():
            return False, "A game was opened meanwhile, so nothing was changed"
        put_decky(ctx, kept_decky(ctx, copy), cur)
    except Exception as e:
        log(f"Decky repair failed: {e}")
        return False, f"Couldn't get a fresh copy of Decky {cur} ({in_words(e, 80)})"
    restart_decky()
    if decky_healthy():
        return True, f"Put a fresh copy of Decky {cur} in place"
    return False, f"A fresh copy of Decky {cur} didn't start either"


def steam_both(ctx):
    """(the Steam that is running, the Steam on the disk), each None if unknown. They are the same, except
    while a Steam update has been downloaded and waits for Steam to restart."""
    return (steam_session(processes()) or {}).get("version"), steam_version(ctx)


def crash_with(pairs, steams, decky):
    """The first of these Steam versions that Decky `decky` is known not to start on, or None."""
    return next((s for s in steams if s and pairs.get((s, plain_version(decky))) == "crash"), None)


def decky_that_fits(pairs, steam, cur):
    """The newest Decky that is known to work with this Steam and is newer than `cur`, or None."""
    fits = [d for (s, d), how in pairs.items() if s == steam and how == "ok" and is_newer(d, cur)]
    return max(fits, key=vtuple, default=None)


def hold_decky(state, version, why="back"):
    """Don't go to this Decky version, or an older one, without being asked. why: back (the owner left
    it) or failed (it didn't start here)."""
    skip = state.get("decky_skip")
    if not (skip and is_newer(skip, version)):
        state["decky_skip"], state["decky_skip_why"] = version, why


def update_decky(ctx, r, do_update, state, forced=False):
    """state: what Upkeep remembers (holds the version a rollback is steering clear of).
    forced: the user picked Decky by name, so a hold is lifted. A version that is known not to start on
    the Steam that is here never goes in, picked or not."""
    prog("decky", state="working", detail="Checking")
    cur = decky_version(ctx)
    if cur is None:
        r["system"].append(row("Decky", None, None, "error"))
        add_issue(r, "Decky", "Couldn't find Decky", "Its version file in ~/homebrew/services can't be read",
                  hint="Is Decky installed? Reinstall it, then this check will pick it up.")
        prog("decky", state="error", detail="Not found")
        return False
    steams = [s for s in dict.fromkeys(steam_both(ctx)) if s]
    pairs = known_pairs(state)
    try:
        tag, url, sha = latest_decky_release()
        # What is installed doesn't start on this Steam. Then the version to get is the one that is known
        # to work with it, and that isn't always the newest.
        fit = decky_that_fits(pairs, steams[0], cur) if len(steams) == 1 and crash_with(pairs, steams, cur) else None
        if fit and fit != plain_version(tag) and pairs.get((steams[0], plain_version(tag))) != "ok":
            tag, url, sha = decky_release("v" + fit)
    except Exception as e:
        log(f"Couldn't check Decky releases: {e}")
        r["system"].append(row("Decky", cur, status="unchecked", note="Couldn't check for updates"))
        prog("decky", state="error", detail="Couldn't check")
        return False
    if not is_newer(tag, cur):
        r["system"].append(row("Decky", cur))
        prog("decky", state="done", detail="Up to date")
        return False
    skip = state.get("decky_skip")
    why = warn = None
    locked = False
    if crash_with(pairs, steams, tag):
        why = warn = f"Decky {plain_version(tag)} doesn't start on the Steam version you have"
        locked = True
    elif len(steams) == 2:
        why = warn = "A Steam update is waiting for Steam to restart. Decky is updated after that."
    elif skip and not is_newer(tag, skip):
        why = "On hold since you went back. Updates again with the next release."
        if state.get("decky_skip_why") == "failed":
            why = "It didn't start here when Upkeep tried it. Pick it yourself to try again."
    elif steam_hold(ctx)["held"] and not (len(steams) == 1 and pairs.get((steams[0], plain_version(tag))) == "ok"):
        # (A version that is known to work with the Steam that is held back has nothing to wait for.)
        why = warn = "On hold while Steam is held back. The two are updated together."
    if why and (locked or not forced):
        r["system"].append(row("Decky", cur, tag, "available", key="decky", held=True, locked=locked, note=why, warn=warn))
        prog("decky", state="skipped", detail="Can't go in" if locked else "On hold")
        return False
    if not do_update:
        r["system"].append(row("Decky", cur, tag, "available", key="decky"))
        prog("decky", state="skipped")
        return False

    log(f"Updating Decky {cur} -> {tag}...")
    reason, old = None, None
    try:
        old = keep_decky(ctx, ctx.loader_bin, cur)
        new = fetch_decky(ctx, tag, url, sha, lambda p: prog("decky", percent=min(90, p), detail="Downloading"))
        if game_running():   # the download took a while: never restart Decky under a game
            r["system"].append(row("Decky", cur, tag, "available", key="decky", note="Left for later, because a game was opened"))
            prog("decky", state="skipped", detail="Left for later")
            return False
        put_decky(ctx, kept_decky(ctx, new), tag)
        prog("decky", percent=95, detail="Restarting")
        restart_decky()
        if decky_healthy():
            r["system"].append(row("Decky", cur, tag, "updated"))
            state.pop("decky_skip", None)
            state.pop("decky_skip_why", None)
            prog("decky", state="done")
            return True
        reason = "Didn't start after updating"
        if not forced:   # or it would be tried again every night
            hold_decky(state, tag, "failed")
    except Exception as e:
        reason = in_words(e)

    r["system"].append(row("Decky", cur, tag, "rolled_back"))
    done = "Kept the version you had"
    saved = kept_decky(ctx, old) if old else None
    if saved and (decky_version(ctx) != cur or sha256_file(ctx.loader_bin) != sha256_file(saved)):
        log("Decky update failed - putting the previous version back.")
        try:
            put_decky(ctx, saved, cur)
            restart_decky()
            done = "Put the previous version back" if decky_healthy() else "Put the previous version back, but it isn't running"
        except Exception as e:
            done = f"Couldn't put {cur} back: {str(e)[:80]}"
    add_issue(r, "Decky", f"Update to {tag} failed", reason, done, f"({tag} → {cur})",
              log_text=tail("\n".join(decky_journal())))
    prog("decky", state="error", detail="Update failed, old version kept")
    return True


def rollback_target(ctx):
    """The Decky version to go back to: {"version", "source": "copy"|"download", ...} or None."""
    cur = decky_version(ctx)
    if not cur:
        return None
    older = [c for c in decky_copies(ctx) if is_newer(cur, c["version"])]
    if older:
        return {"version": older[0]["version"], "source": "copy", "name": older[0]["name"]}
    try:
        prev = previous_decky_release(cur)
    except Exception as e:
        log(f"Couldn't look up Decky's earlier releases: {e}")
        prev = None
    return {"version": prev[0], "source": "download", "release": prev} if prev else None


# ----------------------------------------------------------------- GitHub releases
# For plugins that aren't in the Decky store, and for Upkeep itself.

RELEASE_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)(?:-(\d+))?", re.IGNORECASE)
PRE_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)-?[a-z].*", re.IGNORECASE)
OTHER_PLATFORM = re.compile(r"(?<![a-z])(windows|win(32|64)?|macos|darwin|osx)(?![a-z])", re.IGNORECASE)
REPO_NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")


class GitHubError(Exception):
    """The message is shown to the user as the reason something wasn't checked."""


def release_version(text):
    """Sortable version for a plain release number (v1.7.1, 1.7, 1.7.1-1), else None.
    Tags like windows-v1.5.0 or v1.3.0-beta.2 are not plain release numbers."""
    m = RELEASE_VERSION.fullmatch((text or "").strip().split("+")[0])
    if not m:
        return None
    nums = [int(x) for x in m.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:   # 1.7.0 is the same as 1.7
        nums.pop()
    return tuple(nums), 1, int(m.group(2) or 0)


def installed_version(text):
    """Like release_version, but also places a test build just below its release."""
    v = release_version(text)
    if v:
        return v
    m = PRE_VERSION.fullmatch((text or "").strip().split("+")[0])
    return (release_version(m.group(1))[0], 0, 0) if m else None


def plain_version(tag):
    return re.sub(r"^v", "", (tag or "").strip(), flags=re.IGNORECASE)


def release_zip(rel):
    """The file in a release that is a plugin for this PC, or None."""
    for a in rel.get("assets") or []:
        name = a.get("name") or ""
        if name.lower().endswith(".zip") and not OTHER_PLATFORM.search(name):
            return a
    return None


def find_newest(releases, need_zip=True):
    """(version without a leading "v", release) of the highest stable version, or None."""
    best = None
    for rel in releases:
        v = release_version(rel.get("tag_name"))
        if not v or rel.get("draft") or rel.get("prerelease") or (need_zip and not release_zip(rel)):
            continue
        if best is None or v > best[0]:
            best = v, rel
    return (plain_version(best[1]["tag_name"]), best[1]) if best else None


def newest_release(releases, need_zip=True):
    found = find_newest(releases, need_zip)
    return found[0] if found else None


class GitHub:
    """Release lookups for one check. Once GitHub is unreachable or its hourly
    limit is used up, the remaining lookups fail straight away."""

    def __init__(self):
        self.down = None

    def releases(self, repo):
        if self.down:
            raise GitHubError(self.down)
        try:
            data = json.loads(http_get(GITHUB_RELEASES_API.format(repo=repo), timeout=15))
        except urllib.error.HTTPError as e:
            if e.code == 429 or (e.code == 403 and (e.headers.get("X-RateLimit-Remaining") == "0"
                                                    or e.headers.get("Retry-After"))):
                self.down = "GitHub's hourly limit was reached. Try again later."
                raise GitHubError(self.down)
            if e.code == 404:
                raise GitHubError(f"No GitHub project at {repo}")
            raise GitHubError(f"GitHub answered with error {e.code}")
        except ValueError:
            raise GitHubError("GitHub's answer couldn't be read")
        except Exception as e:   # no network, DNS, timeout, dropped connection
            log(f"GitHub: {e}")
            self.down = "Couldn't reach GitHub"
            raise GitHubError(self.down)
        if not isinstance(data, list):
            raise GitHubError("GitHub's answer couldn't be read")
        return [x for x in data if isinstance(x, dict)]


def conf_pairs(conf, key, good):
    """A setting like "Name=value, Other=value" as {lowercase name: value}."""
    res = {}
    for part in conf.get(key, "").split(","):
        if not part.strip():
            continue
        name, _, value = (x.strip() for x in part.partition("="))
        if name and good(value):
            res[name.lower()] = value
        else:
            log(f"{key}: ignoring {part.strip()!r}")
    return res


def github_plugins(conf):
    """GITHUB_PLUGINS from upkeep.conf as {lowercase plugin name: "owner/repo"}."""
    return conf_pairs(conf, "GITHUB_PLUGINS", REPO_NAME.fullmatch)


def fix_scripts(conf):
    """FIX_SCRIPTS from upkeep.conf as {lowercase plugin name: script}."""
    return conf_pairs(conf, "FIX_SCRIPTS", lambda v: v.startswith("/") and "\0" not in v)


def held_plugins(conf):
    return {x.strip().lower() for x in conf.get("HOLD_PLUGINS", "").split(",") if x.strip()}


def named(pl, table):
    """Look a plugin up by its name or its folder in {lowercase name: value} (or a set of names)."""
    for k in (pl["name"].lower(), pl["dir"].lower()):
        if k in table:
            return table[k] if isinstance(table, dict) else True
    return None


def github_plugin_row(pl, repo, gh, held):
    """Compare one plugin with its GitHub releases. Returns (row, what to install or None)."""
    def result(new=None, status="unchanged", note=None, **extra):
        return row(pl["name"], pl["version"], new, status, note, dir=pl["dir"], source="github", repo=repo,
                   self_updates=is_self_updater(pl), **extra)

    cur = installed_version(pl["version"])
    if cur is None:
        return result(status="unchecked", note="Its installed version number couldn't be read"), None
    try:
        found = find_newest(gh.releases(repo))
    except GitHubError as e:
        return result(status="unchecked", note=str(e)), None
    if found is None:
        return result(status="unchecked", note=f"No full release found at github.com/{repo}"), None
    latest, rel = found
    if release_version(latest) <= cur:
        return result(), None
    if held:
        return result(latest, "available", "On hold in upkeep.conf, not installed", held=True, locked=True), None
    asset = release_zip(rel)
    sha = asset_sha256(asset)
    if not sha or not str(asset.get("browser_download_url")).startswith("https://github.com/"):
        return result(latest, "available", "This release has no checksum, so Upkeep won't install it. Update "
                      f"it from the plugin itself or github.com/{repo}", locked=True), None
    note = "Usually updates itself" if is_self_updater(pl) else None
    return (result(latest, "available", note, key=f"plugin:{pl['dir']}"),
            {"name": latest, "url": asset["browser_download_url"], "sha256": sha})


def check_self(r, gh):
    """Is there a newer Upkeep? Reported only: installing it needs the user's password."""
    def add(*args, **kw):
        r["system"].append(row(APP_NAME, VERSION, *args, **kw))
    try:
        latest = newest_release(gh.releases(UPKEEP_REPO), need_zip=False)
    except GitHubError as e:
        return add(status="unchecked", note=str(e))
    if latest is None:
        return add(status="unchecked", note="No full release on GitHub to compare with yet")
    if release_version(latest) <= installed_version(VERSION):
        return add()
    add(latest, "available", f"Version {latest} is available. To update: in Desktop Mode, download it from "
        f"github.com/{UPKEEP_REPO}, then run install.sh", locked=True)


# ----------------------------------------------------------------- Decky plugins

FOLDER_NAME = re.compile(r"(?!\.)[^/\0]{1,120}")


def installed_plugins(ctx):
    res = []
    if not os.path.isdir(ctx.plugins_dir):
        return res
    for d in sorted(os.listdir(ctx.plugins_dir)):
        p = os.path.join(ctx.plugins_dir, d)
        meta = read_json(os.path.join(p, "plugin.json"))
        if not isinstance(meta, dict) or not FOLDER_NAME.fullmatch(d):
            continue
        pkg = read_json(os.path.join(p, "package.json"), {})
        version = pkg.get("version") if isinstance(pkg, dict) else None
        res.append({"dir": d, "name": str(meta.get("name") or d), "path": p,
                    "version": str(version) if version else None})
    return res


def is_upkeep(pl):
    return pl["dir"] == UPKEEP_FOLDER or pl["name"] in (APP_NAME, "Upkeep")


def is_self_updater(pl):
    return named(pl, SELF_UPDATERS) is not None


def fetch_remote_binaries(plugin_dir, on_pct=None):
    """Download the files a plugin lists under "remote_binary" in package.json
    into its bin/ folder, like Decky's own installer does. They aren't in the
    store zip (Game Theme Music's yt-dlp is one), so skipping this step leaves
    the plugin installed but not working."""
    pkg = read_json(os.path.join(plugin_dir, "package.json"), {}) or {}
    bins = (pkg.get("remote_binary") if isinstance(pkg, dict) else None) or []
    for n, b in enumerate(bins):
        name, url, want = str(b["name"]), str(b["url"]), str(b["sha256hash"]).lower()
        if not name or name in (".", "..") or os.path.basename(name) != name:
            raise RuntimeError("Plugin lists an extra file with an unsafe name")
        if not url.startswith("https://"):
            raise RuntimeError(f"Plugin's extra file {name} isn't an https download")
        log(f"  downloading {name}...")
        bindir = os.path.join(plugin_dir, "bin")
        os.makedirs(bindir, exist_ok=True)
        step = (lambda p, n=n: on_pct((n * 100 + p) // len(bins))) if on_pct else None
        if http_download(url, os.path.join(bindir, name), step, timeout=600) != want:
            raise RuntimeError(f"Extra file {name} didn't match the plugin's checksum")


def plugin_layout(path):
    """Who owns an installed plugin's files, and its SELinux label. Decky keeps
    the folder and plugin.json owned by root and the rest owned by the user
    (all root for plugins that run as root)."""
    def owner(p, fallback):
        try:
            st = os.stat(p)
            return st.st_uid, st.st_gid
        except OSError:
            return fallback
    top = owner(path, (0, 0))
    try:
        label = os.getxattr(path, "security.selinux").rstrip(b"\0").decode()
    except (OSError, AttributeError, UnicodeDecodeError):
        label = None
    return {"top": top,
            "manifest": owner(os.path.join(path, "plugin.json"), top),
            "files": owner(os.path.join(path, "package.json"), top),
            "label": label}


def apply_plugin_layout(path, layout):
    """Give freshly unpacked plugin files the owners, modes and SELinux label
    Decky's installer would have. Unpacked as-is they'd be root-owned, not
    executable, and carry the temp folder's label."""
    steps = [["chown", "-hR", "%d:%d" % layout["files"], path],   # -h: a link itself, never what it points at
             ["chown", "-h", "%d:%d" % layout["top"], path],
             ["chmod", "-R", "755", path]]
    if os.path.isfile(os.path.join(path, "plugin.json")) and not os.path.islink(os.path.join(path, "plugin.json")):
        steps.append(["chown", "-h", "%d:%d" % layout["manifest"], os.path.join(path, "plugin.json")])
    if layout["label"]:
        steps.append(["chcon", "-hR", layout["label"], path])
    for cmd in steps:
        rc, _, err = sh(cmd)
        if rc != 0:
            raise RuntimeError(err.strip() or f"{cmd[0]} failed")


def unpack_plugin(zpath, into):
    """Unpack a plugin zip and return the folder in it that holds plugin.json."""
    with zipfile.ZipFile(zpath) as z:
        total = 0
        for info in z.infolist():
            if info.filename.startswith("/") or ".." in info.filename.replace("\\", "/").split("/"):
                raise RuntimeError("Plugin zip has unsafe paths")
            total += info.file_size
        if total > 2_000_000_000:
            raise RuntimeError("Plugin zip is far too big")
        z.extractall(into)
    places = [into] + sorted(e.path for e in os.scandir(into) if e.is_dir(follow_symlinks=False))
    for p in places:
        if os.path.isfile(os.path.join(p, "plugin.json")):
            return p
    raise RuntimeError("The download isn't a Decky plugin")


@contextlib.contextmanager
def pinned_plugins(ctx):
    """While a job runs, reach Decky's plugins folder through the folder itself and not through its path.
    The path leads through ~/homebrew, which belongs to the user: a program of theirs could put a link
    there while root is working, and root would then rename and copy somewhere else entirely. A folder
    that has been opened, and seen to be root's own, can't be swapped that way. If it isn't root's own,
    plugins are left alone (ctx.plugins_ours)."""
    real, fd = ctx.plugins_dir, None
    try:
        if os.path.isdir("/proc/self/fd") and hasattr(os, "O_DIRECTORY"):
            try:
                fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
                st = os.fstat(fd)
                ctx.plugins_ours = st.st_uid == euid() and not st.st_mode & 0o022
                ctx.plugins_dir = f"/proc/{os.getpid()}/fd/{fd}"
            except OSError:
                ctx.plugins_ours = not os.path.lexists(real)   # no Decky yet is fine, a link in its place isn't
        yield
    finally:
        ctx.plugins_dir = real
        if fd is not None:
            os.close(fd)


def staging_places(ctx):
    """Where a plugin can be put together: Upkeep's own folder, or a hidden folder inside the plugins folder
    (Decky only loads folders that have a plugin.json of their own). Both are root's own."""
    return os.path.join(ctx.store, "staging"), os.path.join(ctx.plugins_dir, ".upkeep-staging")


def remove_any(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def open_staging(ctx):
    """A fresh folder of root's own to put a plugin together in. It has to be on the plugins' disk, so that
    the finished plugin can be swapped in by renaming it: Upkeep's own folder if a rename from there works,
    else the hidden folder inside the plugins folder. Sets ctx.staging."""
    if not ctx.plugins_ours:
        raise RuntimeError("Decky's plugins folder isn't root's own, so Upkeep leaves the plugins alone")
    finish_unfinished(ctx)
    probe = os.path.join(ctx.plugins_dir, ".upkeep-probe")
    with contextlib.suppress(OSError):
        os.rmdir(probe)
    for place in staging_places(ctx):
        remove_any(place)
        os.mkdir(place, 0o700)
        os.mkdir(os.path.join(place, "probe"))
        try:
            os.rename(os.path.join(place, "probe"), probe)
        except OSError as e:
            shutil.rmtree(place, ignore_errors=True)
            if e.errno != errno.EXDEV:
                raise
            continue
        os.rmdir(probe)
        ctx.staging = place
        return
    raise RuntimeError("Upkeep found no place on the plugins' disk to work in")


def swap_plugin(ctx, folder, ready):
    """Put the finished folder `ready` (in staging) where a plugin is now. The old one is only deleted
    once the new one is in place; if the PC stops in between, finish_unfinished() puts it back."""
    if not ctx.plugins_ours or not FOLDER_NAME.fullmatch(folder):
        raise RuntimeError("Upkeep leaves that plugin folder alone")
    live = os.path.join(ctx.plugins_dir, folder)
    old = os.path.join(ctx.staging, "old")
    if os.path.islink(live):
        raise RuntimeError("The plugin's folder is a link, so Upkeep leaves it alone")
    write_json(ctx.swap_path, {"plugin": folder}, mode=0o600)
    had = os.path.isdir(live)
    if had:
        os.rename(live, old)
    try:
        os.rename(ready, live)
    except OSError:
        if had:
            os.rename(old, live)   # if even this fails, the note stays, and the next job puts it back
        os.unlink(ctx.swap_path)
        raise
    os.unlink(ctx.swap_path)
    shutil.rmtree(ctx.staging, ignore_errors=True)


def finish_unfinished(ctx):
    """Tidy up after a job that was cut off (power cut, crash): never leave a plugin missing, or Decky
    with the wrong version number beside it."""
    todo = read_json(ctx.swap_path)
    if isinstance(todo, dict):
        folder = todo.get("plugin")
        if isinstance(folder, str) and FOLDER_NAME.fullmatch(folder) and ctx.plugins_ours:
            live = os.path.join(ctx.plugins_dir, folder)
            for place in staging_places(ctx):
                old = os.path.join(place, "old")
                if not os.path.lexists(live) and os.path.isdir(old) and not os.path.islink(old):
                    log(f"Finishing an interrupted job: putting {folder} back.")
                    os.rename(old, live)
        if isinstance(todo.get("decky"), str) and DECKY_TAG.fullmatch(todo["decky"]) and todo.get("sha") \
                and os.path.isfile(ctx.loader_bin) and sha256_file(ctx.loader_bin) == todo["sha"]:
            write_text(ctx.loader_ver, todo["decky"])
        os.unlink(ctx.swap_path)
    if ctx.plugins_ours:
        for place in staging_places(ctx):
            if os.path.isdir(place) and not os.path.islink(place):
                shutil.rmtree(place, ignore_errors=True)


def install_plugin(ctx, pl, url, sha256, on_pct=None):
    """Replace one plugin with a downloaded version. The installed one isn't touched until the new one is
    downloaded, checked and complete. on_pct(0-100): the download is the first half, any extra files the
    plugin needs take it to 90, and swapping the folders finishes it."""
    step = on_pct or (lambda p: None)
    with scratch(ctx) as tmp:
        zpath = os.path.join(tmp, "plugin.zip")
        if http_download(url, zpath, lambda p: step(p // 2)) != sha256:
            raise RuntimeError("The download didn't match its checksum")
        src = unpack_plugin(zpath, os.path.join(tmp, "x"))
        meta = read_json(os.path.join(src, "plugin.json"))
        if not isinstance(meta, dict) or meta.get("name") != pl["name"]:
            raise RuntimeError("The download is a different plugin")
        fetch_remote_binaries(src, lambda p: step(50 + p * 2 // 5))
        step(92)
        open_staging(ctx)
        ready = os.path.join(ctx.staging, "new")
        shutil.copytree(src, ready, symlinks=True)
        apply_plugin_layout(ready, plugin_layout(pl["path"]))
        swap_plugin(ctx, pl["dir"], ready)


def plugin_changes(ctx, r, sel, gh):
    """Compare every plugin with where it comes from. Adds a row for each to the report and returns the
    ones this run may install. sel: a Selection, or None to only look."""
    plugins = installed_plugins(ctx)
    try:
        store = json.loads(http_get(STORE_URL))
    except Exception as e:
        log(f"Couldn't reach the Decky plugin store: {e}")
        store = None
        add_issue(r, "Plugin store", "Couldn't check for plugin updates", in_words(e),
                  hint="Plugins weren't changed. It will try again next time.")
    by_name = {p.get("name"): p for p in store or [] if isinstance(p, dict)}
    held, repos, skips = held_plugins(ctx.conf), github_plugins(ctx.conf), load_state(ctx).get("plugin_skip") or {}

    todo = []
    for pl in plugins:
        is_held = bool(named(pl, held))
        key = f"plugin:{pl['dir']}"
        if is_upkeep(pl):   # new versions are check_self's job
            same = pl["version"] == VERSION
            r["plugins"].append(row(pl["name"], pl["version"], dir=pl["dir"], source="upkeep",
                                    status="unchanged" if same else "error",
                                    note=None if same else f"The panel doesn't match the Upkeep script ({VERSION}). "
                                                           "Run install.sh again in Desktop Mode"))
            continue
        repo = named(pl, repos)
        if repo:
            x, new = github_plugin_row(pl, repo, gh, is_held)
            r["plugins"].append(x)
            # Never by itself: some of these update themselves, and some carry changes of your own.
            if new and sel and not sel.all and sel.plugin(pl["dir"]):
                todo.append((pl, new, key, x))
            continue
        s = by_name.get(pl["name"])
        versions = [v for v in (s or {}).get("versions") or [] if isinstance(v, dict) and v.get("hash")]
        if versions and all("created" in v for v in versions):
            versions.sort(key=lambda v: v["created"], reverse=True)
        names = [v.get("name") for v in versions]
        # Only update if we're on an older store version (never "downgrade" dev builds)
        if pl["version"] not in names:
            why = ("Couldn't reach the Decky store" if store is None
                   else "The installed version isn't one from the Decky store" if versions
                   else "Not in the Decky store, and no GitHub project set for it")
            r["plugins"].append(row(pl["name"], pl["version"], status="unchecked", note=why, dir=pl["dir"],
                                    source="store" if versions or store is None else "other"))
            continue
        if pl["version"] == names[0]:
            r["plugins"].append(row(pl["name"], pl["version"], dir=pl["dir"], source="store"))
            continue
        new = {"name": names[0], "url": STORE_CDN.format(hash=versions[0]["hash"]), "sha256": versions[0]["hash"]}
        x = row(pl["name"], pl["version"], names[0], "available", dir=pl["dir"], source="store", key=key)
        r["plugins"].append(x)
        if is_held:
            # Hand-patched plugins: an update would replace the patch, so only report it.
            x.update(note="On hold in upkeep.conf, not installed", held=True, locked=True)
        elif skips.get(pl["dir"]) == names[0] and not (sel and not sel.all and sel.plugin(pl["dir"])):
            x.update(note="On hold since you went back. Updates again with its next version.", held=True)
        elif sel and sel.plugin(pl["dir"]):
            todo.append((pl, new, key, x))
    return todo


def update_plugins(ctx, r, sel=None, gh=None):
    """Update plugins from the Decky store, and GitHub ones the user picked by name. sel: a Selection,
    or None to only look. Returns {folder: {"old", "new"}} for the ones that were updated."""
    if sel:
        prog("plugins", state="working", detail="Checking")
    todo = plugin_changes(ctx, r, sel, gh or GitHub())
    if PROG and sel:
        for pl, _, key, _ in todo:
            PROG.add(key, pl["name"], "plugins", before=("plugins", "health"))
        if todo:
            PROG.remove("plugins")
        else:
            prog("plugins", state="done", detail="Nothing to install")

    changed = {}
    for pl, new, key, x in todo:
        if game_running():   # what came before can take an hour, and a new plugin makes Decky reload it
            x["note"] = "Left for later, because a game was opened"
            prog(key, state="skipped", detail="Left for later")
            continue
        log(f"Updating plugin {pl['name']} {pl['version']} -> {new['name']}...")
        prog(key, state="working", percent=0)
        try:
            install_plugin(ctx, pl, new["url"], new["sha256"], lambda p, key=key: prog(key, percent=p))
            x.update(status="updated", note=None)
            changed[pl["dir"]] = {"old": pl["version"], "new": new["name"]}
            fixed = put_fix_back(ctx, pl)
            if fixed:
                x["note"] = fixed[1]
            prog(key, state="done")
        except Exception as e:
            x.update(status="error", new=None)
            add_issue(r, pl["name"], f"Update to {new['name']} failed", in_words(e),
                      hint="The plugin was left on its current version.")
            prog(key, state="error", detail="Update failed")
    return changed


def put_fix_back(ctx, pl):
    """Run the owner's own script for this plugin, as the owner and never as root.
    Returns None if there is no script, else (ok, what happened)."""
    script = named(pl, fix_scripts(ctx.conf))
    if not script:
        return None
    if not os.path.isfile(script):
        return False, "Your own changes aren't back: the script set for it in /etc/upkeep.conf (FIX_SCRIPTS) is missing"
    log(f"Putting your own changes to {pl['name']} back...")
    rc, out, err = sh(user_cmd(ctx, ["bash", script]), timeout=180)
    if rc != 0:
        log(tail(out + err, 15))
        return False, f"Your own changes to it didn't go back in: {last_line(err or out)}"
    return True, "Your own changes are back in"


def switched_off(ctx):
    """Names of the plugins turned off in Decky."""
    data = read_json(os.path.join(ctx.settings_dir, "loader.json"), {}, ctx)
    names = data.get("disabled_plugins") if isinstance(data, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def switch_plugins(ctx, names, on):
    """Turn plugins on or off the way Decky does: by name, in its settings file, which it reads when it
    starts. Decky must be stopped meanwhile, or it would write its own copy over this one."""
    path = os.path.join(ctx.settings_dir, "loader.json")
    data = read_json(path, None, ctx)
    if not isinstance(data, dict) or os.path.islink(path):
        raise RuntimeError("Decky's settings file couldn't be read")
    off = [n for n in switched_off(ctx) if n not in names]
    data["disabled_plugins"] = off if on else off + sorted(names)
    # Decky's settings folder belongs to the user, so the file is written with the user's own rights:
    # whatever a program of theirs puts in its way, root isn't the one who follows it.
    write_text(path, json.dumps(data, indent=4, ensure_ascii=False), ctx)


# ----------------------------------------------------------------- save points
# Everything here lives in root's own folder (ctx.store), where the user's programs can't change it.
# A copy is stored once, under a name made from its contents (items/…), and a save point is a small
# file that lists copies (saves/<id>.json). So ten save points with the same Steam cost one Steam.

SAVE_ID = re.compile(r"\d{4}-\d\d-\d\d_\d{6}(?:_\d+)?")
STEAM_VERSION = re.compile(r"\d{6,12}")
STEAM_HOLD = "BootStrapperInhibitAll=enable\nBootStrapperForceSelfUpdate=disable\n"


@contextlib.contextmanager
def scratch(ctx):
    """A temporary folder only root can look into, gone afterwards."""
    root = os.path.join(ctx.store, "tmp")
    os.makedirs(root, mode=0o700, exist_ok=True)
    path = tempfile.mkdtemp(dir=root)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@contextlib.contextmanager
def making(ctx, folder, mode=0o755):
    """Fill a folder under a temporary name, and give it its real name only once it is complete."""
    parent = os.path.dirname(folder)
    os.makedirs(parent, mode=0o755, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".new-", dir=parent)
    try:
        yield tmp
        os.chmod(tmp, mode)
        os.rename(tmp, folder)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def tree_id(path):
    """A short name made from everything in a folder. Python's own cache files don't count."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files + [d for d in dirs if os.path.islink(os.path.join(root, d))]):
            p = os.path.join(root, name)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                what = "link " + os.readlink(p)
            elif stat.S_ISREG(st.st_mode):
                what = sha256_file(p)
            else:
                continue
            h.update(f"{os.path.relpath(p, path)}\0{what}\n".encode("utf-8", "surrogateescape"))
    return h.hexdigest()[:16]


def copy_tree(src, dest):
    """An exact copy: owners, modes, dates and labels. Shares the disk space where the disk can do that."""
    rc, _, err = sh(["cp", "-a", "--reflink=auto", "-T", "--", src, dest], timeout=900)
    if rc != 0:
        raise RuntimeError(last_line(err) if err.strip() else "The copy failed")


def keep_tree(ctx, path, *where, private=False):
    """Keep a copy of a folder. Returns its name."""
    name = tree_id(path)
    dest = os.path.join(ctx.store, "items", *where, name)
    if not os.path.isdir(dest):
        with making(ctx, dest, 0o700 if private else 0o755) as tmp:
            copy_tree(path, os.path.join(tmp, "files"))
            if tree_id(os.path.join(tmp, "files")) != name:
                raise RuntimeError("It changed while it was being copied")
    return name


def kept_tree(ctx, name, *where):
    """Path of a kept folder if it is still in one piece, else None."""
    path = os.path.join(ctx.store, "items", *where, name or "-", "files")
    return path if os.path.isdir(path) and tree_id(path) == name else None


# ----- Steam

def parse_steam_manifest(text):
    """Steam's own list of the packages it is made of: {"version", "files": [(name, sha256)]} or None."""
    m = re.search(r'"version"\s+"(\d+)"', text)
    files = []
    for block in re.findall(r'"[\w.-]+"\s*\{([^{}]*)\}', text):
        kv = dict(re.findall(r'"(\w+)"\s+"([^"]*)"', block))
        if "file" in kv:   # Steam downloads the smaller "vz" file where there is one
            name, sha = (kv["zipvz"], kv.get("sha2vz")) if kv.get("zipvz") else (kv["file"], kv.get("sha2"))
            if not re.fullmatch(r"[\w.-]+", name) or not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
                return None
            files.append((name, sha))
    return {"version": m.group(1), "files": files} if m and files else None


def steam_manifest(ctx):
    """The installed Steam: {"version", "files", "name", "time"} or None."""
    folder = os.path.join(ctx.steam, "package")
    try:
        found = [e for e in os.scandir(folder) if re.fullmatch(r"steam_client_[\w-]+\.manifest", e.name)]
        newest = max(found, key=lambda e: e.stat().st_mtime)
        got = parse_steam_manifest(read_text(newest.path, ctx=ctx))
    except (OSError, ValueError):
        return None
    return dict(got, name=newest.name[:-len(".manifest")], time=newest.stat().st_mtime) if got else None


def steam_hold(ctx):
    """Is Steam kept from updating itself (steam.cfg)? "ours": Upkeep's own two lines and nothing else."""
    path = os.path.join(ctx.steam, "steam.cfg")
    try:
        text = read_text(path, 100_000, ctx)
        since = os.stat(path).st_mtime
    except OSError:
        return {"held": False, "ours": False, "since": None}
    held = re.search(r"^\s*BootStrapperInhibitAll\s*=\s*(enable|1|true)", text, re.I | re.M) is not None
    ours = sorted(text.split()) == sorted(STEAM_HOLD.split())
    return {"held": held, "ours": ours, "since": since if held else None}


PUT_BACK = r'''#!/bin/bash
# Puts Steam @VERSION@ back on this PC, from the copy in this folder.
# Made by @APP@.
#
# By hand: go to Desktop Mode, open Konsole and run
#     bash "@HERE@/put-back.sh"
# With --session, Game Mode runs it once while it starts, and Steam starts as usual afterwards.
#
# Your games, saves and settings aren't touched. Steam is kept on this version afterwards. To let it
# update itself again, delete ~/.local/share/Steam/steam.cfg and restart Steam.
want=@VERSION@
name=@NAME@
here="@HERE@"
steam="$HOME/.local/share/Steam"
hook="$HOME/.config/environment.d/98-upkeep-steam.conf"
out="$HOME/upkeep"
mkdir -p "$out"
say() { echo "$*"; echo "$(date '+%F %T') $*" >>"$out/steam-put-back.log"; }
now() { sed -n 's/^[[:space:]]*"version"[[:space:]]*"\([0-9]*\)".*/\1/p' "$steam/package/$name.manifest" 2>/dev/null | head -1; }
result() { printf '{"ok": %s, "version": "%s", "message": "%s"}\n' "$1" "$(now)" "$2" >"$out/steam-put-back.json"; say "$2"; }

put_back() {
  local port server="" try was rc
  [ "$(now)" = "$want" ] && [ "$1" != "--again" ] && { hold; result true "Steam is already on $want"; return 0; }
  for try in 8765 8766 8767 8768; do
    python3 -I -m http.server "$try" --bind 127.0.0.1 --directory "$here/packages" >/dev/null 2>&1 &
    server=$!
    sleep 1
    if kill -0 "$server" 2>/dev/null && curl -fs -o /dev/null "http://127.0.0.1:$try/$name"; then port=$try; break; fi
    kill "$server" 2>/dev/null; server=""
  done
  [ -n "$server" ] || { result false "Couldn't hand Steam the saved files. Nothing was changed."; return 1; }
  was=$(now)
  say "Putting Steam $want back (it is on $was). This takes about a minute."
  [ -e "$steam/steam.cfg" ] && mv -f "$steam/steam.cfg" "$steam/steam.cfg.upkeep"   # a held Steam can't change version
  timeout -k 10 900 steam @FLAGS@ -forcesteamupdate -forcepackagedownload \
    -overridepackageurl "http://127.0.0.1:$port/" -exitsteam >>"$out/steam-put-back.log" 2>&1
  rc=$?
  say "Steam's updater finished with code $rc (254 is normal)"
  kill "$server" 2>/dev/null
  if [ "$(now)" = "$want" ]; then
    hold
    rm -f "$steam/steam.cfg.upkeep"
    result true "Steam is back on $want"
  else
    # Steam goes back on hold only if its updater ended by itself and left the version alone. A Steam
    # that was cut off halfway has to be free to repair itself the next time it starts.
    if [ "$(now)" = "$was" ] && [ "$rc" != 124 ] && [ "$rc" != 137 ]; then
      [ -e "$steam/steam.cfg.upkeep" ] && mv -f "$steam/steam.cfg.upkeep" "$steam/steam.cfg"
    else
      say "Steam's updater was cut off, so Steam is not held back now and can repair itself."
    fi
    result false "Steam is on $(now), it didn't take the saved version"
    return 1
  fi
}

hold() { printf 'BootStrapperInhibitAll=enable\nBootStrapperForceSelfUpdate=disable\n' >"$steam/steam.cfg"; }

if [ "$1" = "--session" ]; then
  client="$UPKEEP_CLIENTCMD"
  case "$client" in ""|*put-back.sh*) client="steam -gamepadui -steamos3 -steampal -steamdeck" ;; esac
  if [ -e "$hook" ] && rm -f "$hook" && [ ! -e "$hook" ]; then   # once only, whatever happens next
    systemctl --user unset-environment STEAMCMD UPKEEP_CLIENTCMD 2>/dev/null
    put_back
  fi
  unset STEAMCMD UPKEEP_CLIENTCMD
  exec $client
fi

if pgrep -x steam >/dev/null; then
  say "Closing Steam first..."
  steam -shutdown >/dev/null 2>&1
  for _ in $(seq 60); do pgrep -x steam >/dev/null || break; sleep 1; done
  pgrep -x steam >/dev/null && { say "Steam is still open. Close it, then run this again."; exit 1; }
fi
put_back "$1"
'''


def keep_steam(ctx, running=None):
    """Keep a copy of the installed Steam's own packages, so this version can be put back later (Valve only
    hands out the newest one). running: the version Steam is running now; while an update waits for a
    restart, the packages on disk are already the next one. Returns (version, None), or (None, why not)."""
    man = steam_manifest(ctx)
    if not man:
        return None, "Steam's package list couldn't be read"
    if running and running != man["version"]:
        return (running, None) if kept_steam(ctx, running, thorough=False) else (None, "A Steam update is already waiting")
    dest = os.path.join(ctx.store, "items", "steam", man["version"])
    if os.path.isdir(dest):
        return man["version"], None
    src = os.path.join(ctx.steam, "package")
    missing = [n for n, _ in man["files"] if not os.path.isfile(os.path.join(src, n))]
    if missing:
        return None, f"Steam doesn't have {plural(len(missing), 'of its files', 'of its files')} any more"
    need = sum(os.path.getsize(os.path.join(src, n)) for n, _ in man["files"])
    if shutil.disk_usage(ctx.store).free < need * 2 + 2_000_000_000:
        return None, "There isn't enough free space"
    flags = "-steamos3 -steampal -steamdeck" if "steamdeck" in man["name"] else ""
    try:
        with making(ctx, dest) as tmp:
            packages = os.path.join(tmp, "packages")
            os.mkdir(packages, 0o755)
            for n, sha in man["files"]:
                rc, _, err = sh(["cp", "--reflink=auto", "--no-preserve=all", "--", os.path.join(src, n),
                                 os.path.join(packages, n)], timeout=900)
                if rc != 0 or sha256_file(os.path.join(packages, n)) != sha:
                    raise RuntimeError(f"{n.split('.')[0]} doesn't match Steam's own checksum")
            body = read_bytes(os.path.join(src, man["name"] + ".manifest"), 1_000_000, ctx)
            if (parse_steam_manifest(body.decode("utf-8", "replace")) or {}).get("version") != man["version"]:
                raise RuntimeError("Steam was updating itself")
            for n in (man["name"], man["name"] + ".manifest"):   # the updater asks for it without the ending
                with open(os.path.join(packages, n), "wb") as f:
                    f.write(body)
            script = PUT_BACK
            for k, v in (("@VERSION@", man["version"]), ("@NAME@", man["name"]), ("@HERE@", dest),
                         ("@FLAGS@", flags), ("@APP@", APP_NAME)):
                script = script.replace(k, v)
            write_text(os.path.join(tmp, "put-back.sh"), script, mode=0o755)
    except (OSError, RuntimeError) as e:
        return None, str(e)[:120]
    log(f"Kept a copy of Steam {man['version']}.")
    return man["version"], None


def kept_steam(ctx, version, thorough=True):
    """Folder with a kept Steam version if every file is there (and undamaged, if thorough), else None."""
    if not STEAM_VERSION.fullmatch(version or ""):
        return None
    folder = os.path.join(ctx.store, "items", "steam", version)
    packages = os.path.join(folder, "packages")
    try:
        name = next(n for n in os.listdir(packages) if n.endswith(".manifest"))
        man = parse_steam_manifest(read_text(os.path.join(packages, name)))
    except (OSError, StopIteration):
        return None
    for n, sha in (man or {}).get("files", []):
        p = os.path.join(packages, n)
        if not os.path.isfile(p) or (thorough and sha256_file(p) != sha):
            log(f"The saved Steam {version} isn't complete ({n}).")
            return None
    return folder if man and os.path.isfile(os.path.join(folder, "put-back.sh")) else None


# ----- the save points themselves

def all_saves(ctx):
    """Every save point, newest first."""
    found = []
    for name in sorted(os.listdir(ctx.saves), reverse=True) if os.path.isdir(ctx.saves) else []:
        if name.endswith(".json") and SAVE_ID.fullmatch(name[:-5]):
            s = read_json(os.path.join(ctx.saves, name))
            if isinstance(s, dict) and s.get("id") == name[:-5]:
                found.append(s)
    return found


def get_save(ctx, ident):
    return next((s for s in all_saves(ctx) if s["id"] == ident), None) if SAVE_ID.fullmatch(ident or "") else None


def write_save(ctx, s):
    write_json(os.path.join(ctx.saves, s["id"] + ".json"), s)


def same_copies(a, b):
    """Do two save points hold the same versions? (Settings change all the time, so they don't count.)"""
    def key(s):
        return (s.get("decky") or {}).get("item"), (s.get("steam") or {}).get("version"), sorted(s.get("off") or []), \
            {k: v.get("item") for k, v in (s.get("plugins") or {}).items()}
    return key(a) == key(b)


def make_save(ctx, why, good=False, kind="auto"):
    """Keep a copy of Decky, every plugin with its settings, and Steam as they are now. If nothing changed
    since the newest save point, that one is used. Raises if Decky or a plugin can't be copied, because a
    change must not start without a way back."""
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    saves = all_saves(ctx)
    ident, n = stamp, 2
    while any(s["id"] == ident for s in saves):
        ident, n = f"{stamp}_{n}", n + 1
    s = {"id": ident, "time": now_iso(), "why": why, "good": good, "kind": kind, "off": switched_off(ctx),
         "system": system_version(ctx), "decky": None, "plugins": {}, "steam": None, "notes": []}
    cur = decky_version(ctx)
    if cur and os.path.isfile(ctx.loader_bin):
        s["decky"] = {"version": cur, "item": keep_decky(ctx, ctx.loader_bin, cur)}
    for pl in installed_plugins(ctx):
        if os.path.islink(pl["path"]):
            s["notes"].append(f"{pl['name']} isn't in it: its folder is a link")
            continue
        try:
            item = keep_tree(ctx, pl["path"], "plugin", pl["dir"])
        except (OSError, RuntimeError) as e:
            raise RuntimeError(f"Couldn't copy {pl['name']}: {str(e)[:90]}")
        s["plugins"][pl["dir"]] = {"name": pl["name"], "version": pl["version"], "item": item}
        settings = os.path.join(ctx.settings_dir, pl["dir"])
        if os.path.isdir(settings) and not os.path.islink(settings):
            try:   # worth having, but never a reason to stop
                s["plugins"][pl["dir"]]["settings"] = keep_tree(ctx, settings, "settings", pl["dir"], private=True)
            except (OSError, RuntimeError) as e:
                s["notes"].append(f"No copy of {pl['name']}'s settings: {str(e)[:60]}")
    version, problem = keep_steam(ctx, (steam_session(processes()) or {}).get("version"))
    if version:
        s["steam"] = {"version": version}
    else:
        s["notes"].append(f"No copy of Steam: {problem}")

    if saves and same_copies(saves[0], s) and (kind == "auto" or saves[0]["kind"] == kind):
        s = saves[0]
        if not good or s["good"]:
            return s
        s.update(good=True, why=why)
    write_save(ctx, s)
    log(f"Save point {s['id']}: {why}.")
    return s


def import_old_copies(ctx):
    """Decky copies made by older versions of Upkeep sit in the user's own folder, so only take the ones
    that match the checksum GitHub gives for that version."""
    try:
        stamps = os.listdir(ctx.backups)
    except OSError:
        return
    have = {c["version"] for c in decky_copies(ctx)}
    for stamp in sorted(stamps):
        folder = os.path.join(ctx.backups, stamp, "decky")
        try:
            version = read_text(os.path.join(folder, "version"), 200, ctx).strip()
        except OSError:
            continue
        path, want = os.path.join(folder, "PluginLoader"), DECKY_SHA256.get(version)
        if want and version not in have and os.path.isfile(path) and not os.path.islink(path):
            try:
                if sha256_file(path) == want:
                    keep_decky(ctx, path, version, want)
                    have.add(version)
            except (OSError, RuntimeError) as e:
                log(f"Old copy of Decky {version}: {e}")


def undo_of(state):
    """What Undo would do now, or None. After two weeks, an old fix is nobody's "last fix" any more."""
    undo = state.get("undo")
    if isinstance(undo, dict) and undo.get("items") and (epoch(undo.get("time")) or 0) > time.time() - 14 * 86400:
        return undo
    return None


def prune_saves(ctx, state):
    """Delete save points and copies nobody needs any more. What always stays: the newest few, the newest
    three that worked, yours, the one Undo needs, and the installed Decky."""
    saves = all_saves(ctx)
    worked = [s for s in saves if s["good"]]
    keep = {s["id"] for s in saves[:conf_int(ctx.conf, "KEEP_BACKUPS", 2)] + worked[:3]}
    keep |= {s["id"] for s in [s for s in saves if s["kind"] == "yours"][:5]}
    keep.add((undo_of(state) or {}).get("save"))
    # The newest one that worked on a Steam other than today's: the way back after a Steam update.
    today = steam_version(ctx)
    keep |= {s["id"] for s in [s for s in worked if (s.get("steam") or {}).get("version") not in (None, today)][:1]}
    for s in saves:
        if s["id"] not in keep:
            os.unlink(os.path.join(ctx.saves, s["id"] + ".json"))
    left = [s for s in saves if s["id"] in keep]

    items = os.path.join(ctx.store, "items")
    cur = decky_version(ctx)
    used = {os.path.join(items, "steam", s["steam"]["version"]) for s in left if s.get("steam")}
    used |= {os.path.join(items, "decky", s["decky"]["item"]) for s in left if s.get("decky")}
    copies = decky_copies(ctx)
    used |= {os.path.join(items, "decky", c["name"]) for c in copies[:4] + [c for c in copies if c["version"] == cur]}
    for s in left:
        for d, p in (s.get("plugins") or {}).items():
            used.add(os.path.join(items, "plugin", d, p["item"]))
            if p.get("settings"):
                used.add(os.path.join(items, "settings", d, p["settings"]))
    for kind, depth in (("steam", 1), ("decky", 1), ("plugin", 2), ("settings", 2)):
        folders = [os.path.join(items, kind)]
        for _ in range(depth):
            folders = [e.path for f in folders if os.path.isdir(f) for e in os.scandir(f)
                       if e.is_dir(follow_symlinks=False)]
        for f in folders:
            if f not in used:
                shutil.rmtree(f, ignore_errors=True)
    for f in (os.path.join(items, "plugin"), os.path.join(items, "settings")):
        for e in os.scandir(f) if os.path.isdir(f) else []:
            with contextlib.suppress(OSError):
                os.rmdir(e.path)   # only works once it is empty


def prune_reports(ctx):
    cutoff = time.time() - conf_int(ctx.conf, "KEEP_REPORTS_DAYS") * 86400
    with as_user(ctx):
        for f in os.listdir(ctx.reports) if os.path.isdir(ctx.reports) else []:
            p = os.path.join(ctx.reports, f)
            with contextlib.suppress(OSError):
                if os.lstat(p).st_mtime < cutoff:
                    os.unlink(p)


# ----------------------------------------------------------------- reading the logs
# These functions take text and times and return what they found, so the tests can feed them real lines.

PRIVATE = ((re.compile(r"\b7656119\d{10}\b"), "<steam id>"),
           (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
           (re.compile(r"(?:/var)?/home/[^/\s\"'()]+"), "~"),
           (re.compile(r"\b(?!127\.0\.0\.1\b)\d{1,3}(?:\.\d{1,3}){3}\b"), "<address>"),
           (re.compile(r"\b(?=[\w-]*\d)[\w-]{28,}\b"), "<code>"),
           (re.compile(r"\b\d{16,20}\b"), "<id>"))
# Seen in sessions where everything worked (this PC, December 2026).
NOISE = re.compile(r"flow-children|ResizeObserver loop|OS branch not in branch list|\b410\b|without a provider|"
                   r"no controller available|connect to host 127\.0\.0\.1:8080|GetGlobalAchievementPercentages|"
                   r"GetGameAchievements|Failed to fetch|NetworkError|AbortError|Upload test error|"
                   r"set_discord_status|WS DISCONNECTED", re.I)
TROUBLE = re.compile(r"error|exception|not found|fail|cannot|can't|undefined|traceback|missing", re.I)
CEF_LINE = re.compile(r"\[(\d+):\d+:(\d\d)(\d\d)/(\d\d)(\d\d)(\d\d)\.\d+:(\w+):([^\]]*)\] ?(.*)", re.S)
CONSOLE = re.compile(r'"(.*)", source: (\S*) \(\d+\)\s*', re.S)
UI_LINE = re.compile(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] SteamUI: \w+: (.*)")


def scrub(text, user=None):
    """Take out what identifies a person. People paste these lines into GitHub issues."""
    user = user or OWNER_NAME
    text = plain_paths(text)
    for pattern, instead in PRIVATE:
        text = pattern.sub(instead, text)
    return re.sub(rf"\b{re.escape(user)}\b", "<user>", text) if user and len(user) > 2 else text


def tidy(text, width=220):
    """A log message without the colour codes Decky prints around its name."""
    text = re.sub(r"%c ?|\b(?:background|color|font-weight|padding|border-radius): ?[^;]{1,40};", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= width else text[:width - 1] + "…"


def event(ts, text, source, user=None):
    return {"time": iso(ts), "text": scrub(tidy(text), user), "source": source}


def local_ts(text):
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def log_ts(line):
    """When a log line was written, or None. Guided writes UTC with a Z; most write local time."""
    m = LOG_STAMP.search(line[:60])
    if not m:
        return None
    if m.group(3):
        zone = "+00:00" if m.group(3) == "Z" else m.group(3)
        zone = zone if ":" in zone else zone[:3] + ":" + zone[3:]
        return epoch(f"{m.group(1)}T{m.group(2)}{zone}")
    return local_ts(f"{m.group(1)} {m.group(2)}")


def speaker(text, plugins):
    """Which plugin printed this? Many put their name in front: "[Steamcord] …", "Game Theme Music: …"."""
    low = text.lower()
    for pl in plugins:
        for name in (pl["name"].lower(), pl["dir"].lower()):
            if low.startswith((name + ":", f"[{name}]", f"[{name} ", f"[{name}:")):
                return pl["dir"]
    return None


def read_browser_log(text, pid, since, now, plugins, user=None):
    """Steam's browser log (cef_log.txt) for one Steam session: the process `pid`, from `since` on.
    menu: Decky's own menu crashed. failed: Decky couldn't load that plugin. said: the plugin itself
    printed an error. own: an error in the plugin's own file (seen in good sessions too)."""
    got = {"menu": [], "failed": {}, "said": {}, "own": {}}
    entries = []
    for line in text.splitlines():
        if CEF_LINE.match(line):
            entries.append(line)
        elif entries and len(entries[-1]) < 4000:
            entries[-1] += "\n" + line   # the rest of a message with more than one line
    by_name = sorted(plugins, key=lambda p: -len(p["name"]))
    year = dt.datetime.fromtimestamp(now).year
    for e in entries:
        m = CEF_LINE.match(e)
        if int(m.group(1)) != pid or not m.group(8).startswith("CONSOLE"):
            continue
        try:   # these lines carry no year
            when_ = dt.datetime(year, *(int(x) for x in m.group(2, 3, 4, 5, 6)))
            if when_.timestamp() > now + 86400:
                when_ = when_.replace(year=year - 1)
        except ValueError:
            continue
        ts = when_.timestamp()
        c = CONSOLE.match(m.group(9))
        if ts < since - 2 or not c:
            continue
        message, source = tidy(c.group(1)), c.group(2)
        note = event(ts, message, "Steam's browser log", user)
        failed = re.search(r"Error loading plugin (.*)", message)
        if failed:
            for pl in by_name:
                if failed.group(1).startswith(pl["name"]):
                    got["failed"].setdefault(pl["dir"], []).append(note)
                    break
        elif NOISE.search(message):
            continue
        elif re.match(r"https?://(localhost|127\.0\.0\.1):1337/frontend/", source) and message.startswith("Uncaught"):
            got["menu"].append(note)
        else:
            own = re.match(r"https?://(?:localhost|127\.0\.0\.1):1337/plugins/([^/]+)/", source)
            name = urllib.parse.unquote(own.group(1)) if own else None
            d = next((p["dir"] for p in plugins if p["name"] == name), None) if name else speaker(message, plugins)
            if d and TROUBLE.search(message):
                got["own" if name else "said"].setdefault(d, []).append(note)
    return got


def read_ui_log(text, since, plugins):
    """Steam's other log (webhelper_js.txt) says when Decky began and finished loading each plugin, which
    proves that Decky's menu ran. from, last: the oldest and the newest line in it. decky: Decky's loader
    wrote something."""
    got = {"from": None, "last": None, "decky": False, "plugins": {}}
    names = "|".join(re.escape(p["name"]) for p in sorted(plugins, key=lambda p: -len(p["name"])))
    loading = re.compile(rf"(Trying to load|Error loading plugin|Loaded) ({names})(?= \(v| in |\s|$)") if names else None
    folder = {p["name"]: p["dir"] for p in plugins}
    lines = text.splitlines()
    for line in reversed(lines):
        m = UI_LINE.match(line)
        if m and local_ts(m.group(1)) is not None:
            got["last"] = local_ts(m.group(1))
            break
    for line in lines:
        if got["from"] is None or "PluginLoader" in line:
            m = UI_LINE.match(line)
            ts = local_ts(m.group(1)) if m else None
            if ts is None:
                continue
            if got["from"] is None:
                got["from"] = ts
            if "PluginLoader" not in line or ts < since - 1:
                continue
            got["decky"] = True
            hit = loading.search(m.group(2)) if loading else None
            if hit:
                what = {"Trying to load": "tried", "Loaded": "loaded"}.get(hit.group(1), "error")
                p = got["plugins"].setdefault(folder[hit.group(2)], {})
                if what == "tried":
                    p.clear()   # a new attempt replaces what an earlier one ended in
                p[what] = ts
                if what == "error":
                    p["text"] = tidy(m.group(2))
    return got


def read_steam_updates(text, installed=None):
    """When Steam itself changed version, from its updater's log (bootstrap_log.txt), oldest first."""
    found, cur, target, waiting = [], None, None, None
    for line in text.splitlines():
        ts = log_ts(line)
        if ts is None:
            continue
        m = re.search(r"version (\d+), installed version (\d+)", line)
        if m:
            offered, inst = m.groups()
            if waiting and cur and inst != cur:
                found.append({"time": waiting, "from": cur, "to": inst})
            cur, waiting, target = inst, None, offered if offered != inst else None
        elif "Update complete" in line:
            if target and cur:
                found.append({"time": ts, "from": cur, "to": target})
                cur, target, waiting = target, None, None
            else:
                waiting = ts
    if waiting and cur and installed and installed != cur:
        found.append({"time": waiting, "from": cur, "to": installed})
    return found


def crash_lines(lines, since):
    """The first crash in a plugin's log after `since`: the lines around it, or None. Plain ERROR lines
    don't count (healthy plugins write those). Some plugins keep one file forever, so older lines are
    skipped; a line without a time belongs to the line above it."""
    current = True
    for i, l in enumerate(lines):
        ts = log_ts(l)
        if ts is not None:
            current = ts >= since - 5
        if current and re.search(r"Traceback \(most recent|\bCRITICAL\b", l) and not NOISE.search(l):
            return lines[max(0, i - 2):i + 15]
    return None


def crash_reason(lines):
    for l in reversed(lines):
        m = re.search(r"(\w+(?:Error|Exception)\b.*)", l)
        if m:
            return m.group(1).strip()[:90]
    return last_line("\n".join(lines))


# ----------------------------------------------------------------- what is here now

def proc_info(pid):
    """(command line as a list, when it started) of a process, or None."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            args = f.read().decode("utf-8", "replace").split("\0")
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            ticks = int(f.read().rsplit(")", 1)[1].split()[19])
        started = time.time() - (time.clock_gettime(time.CLOCK_BOOTTIME) - ticks / os.sysconf("SC_CLK_TCK"))
        return args, started
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def proc_uid(pid):
    """Whose process this is, or None. (The owner of its folder in /proc won't do: a process can make that root.)"""
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Uid:"):
                    return int(line.split()[2])
    except (OSError, ValueError, IndexError):
        pass
    return None


def processes():
    """The owner's and root's processes: (pid, command line, when it started). Nobody else's count, so
    another account on this PC can't pass something off as Steam or as a plugin."""
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if pid.isdigit():
            if OWNER_UID is not None and proc_uid(pid) not in (0, OWNER_UID):
                continue
            info = proc_info(pid)
            if info and info[0][0]:
                yield int(pid), info[0], info[1]


def steam_session(procs):
    """The running Steam: {"pid" (as in its browser log), "version", "since"} or None."""
    for pid, args, started in procs:
        if os.path.basename(args[0]) == "steamwebhelper" and not any(a.startswith("--type=") for a in args):
            build = next((a[9:] for a in args if a.startswith("-buildid=")), None)
            return {"pid": pid, "version": build, "since": started}
    return None


def steam_version(ctx):
    """The installed Steam version (the running one is the same, unless an update waits for a restart)."""
    return (steam_manifest(ctx) or {}).get("version")


def changed_at(*paths):
    """When the newest of these files was written, or None."""
    times = []
    for p in paths:
        with contextlib.suppress(OSError):
            times.append(os.stat(p).st_mtime)
    return max(times) if times else None


def quick_id(*paths):
    """A short name made from a few files' contents."""
    h = hashlib.sha256()
    for p in paths:
        h.update(sha256_file(p).encode() if os.path.isfile(p) else b"-")
    return h.hexdigest()[:12]


def system_id(ctx):
    if ctx.distro == "steamos":
        return os_release().get("BUILD_ID")
    return next((ostree_base(d) for d in ostree_deployments() if d.get("booted")), None)


def parts_now(ctx, session):
    """Every part that could be to blame, with its version, what it is made of, and when it last changed."""
    man = steam_manifest(ctx)
    running = (session or {}).get("version") or (man or {}).get("version")
    with as_user(ctx):
        boot_log = read_tail(os.path.join(ctx.steam, "logs", "bootstrap_log.txt"))
    updates = read_steam_updates(boot_log, (man or {}).get("version"))
    last = next((u["time"] for u in reversed(updates) if u["to"] == running), None)
    parts = {"steam": {"name": "Steam", "version": running, "id": running, "since": last}}
    parts["decky"] = {"name": "Decky", "version": plain_version(decky_version(ctx)) or None,
                      "id": quick_id(ctx.loader_bin), "since": changed_at(ctx.loader_ver)}
    parts["system"] = {"name": ctx.os_name, "version": system_version(ctx), "id": system_id(ctx), "since": None}
    for pl in installed_plugins(ctx):
        files = [os.path.join(pl["path"], *f) for f in (("package.json",), ("main.py",), ("dist", "index.js"))]
        parts[f"plugin:{pl['dir']}"] = {"name": pl["name"], "version": pl["version"], "id": quick_id(*files),
                                        "since": changed_at(*files)}
    return parts


# ----------------------------------------------------------------- the checks
# Every check answers ok, fail, warn or unknown. Unknown never counts as ok.

SETTLE = 60            # seconds Decky and its plugins get to load before silence means anything
HELLO_GAP = 15 * 60    # Upkeep's panel says hello every 5 minutes; this long without one means it is gone


def check(ident, name, state, text):
    return {"id": ident, "name": name, "state": state, "text": text}


def failure(kind, key, name, text, events=(), direct=True):
    """kind: service, menu, plugin or reported. direct: a log names it, rather than something missing."""
    return {"kind": kind, "key": key, "name": name, "text": text, "events": list(events)[:3], "direct": direct,
            "times": len(events)}


def weigh(now, plugins, off, service, started, session, ui, web, hello, running, crashed, refused, known=(),
          ui_works=False, silent=None):
    """Turn what was read into checks, failures and notes. Only looks at its arguments.
    started: when Decky started. ui, web: read_ui_log / read_browser_log. hello: when Upkeep's own panel last
    said it was loaded (None = it can't). running: folders of plugins whose own process was seen (None =
    can't tell). crashed: {folder: log lines}. refused: {folder: what Decky said}. known: messages these
    plugins also print when all is well. ui_works: that log has named plugins on this PC before. silent:
    seconds since that hello, not counting time the PC slept."""
    on = [p for p in plugins if p["name"] not in off]
    names = {p["dir"]: p["name"] for p in plugins}
    checks, fails, notes = [], [], []
    state = {p["dir"]: ("off", "Turned off") if p["name"] in off else ("unknown", "Not tested yet") for p in plugins}
    start = max(session["since"] if session else 0, started or 0)
    hello = hello if hello and hello >= start - 2 else 0
    proof = max([p["loaded"] for p in ui["plugins"].values() if p.get("loaded")] + [hello])
    crash = epoch(web["menu"][-1]["time"]) if web["menu"] else 0
    fresh = [e for e in web["menu"] if message_key(e["text"]) not in known]   # known: the owner said it is normal here

    checks.append(check("service", "Decky's service", "ok" if service else "fail", "Running" if service else "Not running"))
    if not service:
        fails.append(failure("service", "decky", "Decky", "Decky isn't running", direct=False))

    # ----- Decky's menu inside Steam
    menu, text = "unknown", None
    if not session:
        text = "Steam isn't running, so this can't be checked"
    elif not service:
        text = "Can't be checked while the service is down"
    elif crash and not proof:
        menu, text = "fail", f"It crashed ({plural(len(web['menu']), 'time')})"
        fails.append(failure("menu", "decky", "Decky's menu", "Decky's menu crashed inside Steam", web["menu"]))
    elif crash > proof and hello and (now - hello if silent is None else silent) > HELLO_GAP:
        menu, text = "fail", f"It crashed {when(crash, now)} and hasn't answered since"
        fails.append(failure("menu", "decky", "Decky's menu", "Decky's menu crashed inside Steam", web["menu"]))
    elif fresh and crash > proof:
        menu, text = "warn", f"It loaded, then printed an error {when(crash, now)}"
        notes.append(dict(fresh[-1], key="decky", name="Decky's menu"))
    elif fresh:
        # An error in Decky's own files, and plugins loading afterwards: it may work, it may be half broken.
        # Never proof that this Steam and this Decky fit, until the owner says it works.
        menu, text = "warn", f"It loaded, but printed an error {when(epoch(fresh[-1]['time']), now)}"
        notes.append(dict(fresh[-1], key="decky", name="Decky's menu"))
    elif proof:
        menu, text = "ok", f"Loaded {when(proof, now)}"
    elif now - start < SETTLE:
        text = "Steam or Decky only just started"
    elif ui_works and on and not ui["decky"] and ui["from"] is not None and ui["from"] <= start \
            and (ui.get("last") or 0) > start:
        # (Steam wrote to its log after it started, so the clock wasn't moved under it: the silence is real.)
        menu, text = "fail", "It never appeared in Steam"
        fails.append(failure("menu", "decky", "Decky's menu", "Decky's menu never appeared in Steam", direct=False))
    else:
        text = "Steam's log doesn't say"
    checks.append(check("menu", "Decky's menu", menu, text))

    # ----- each plugin
    bad = {}
    for p in on:
        d = p["dir"]
        seen = ui["plugins"].get(d, {})
        failed_at = max([epoch(e["time"]) for e in web["failed"].get(d, [])] + [seen.get("error") or 0])
        if not os.path.isfile(os.path.join(p["path"], "dist", "index.js")):
            bad[d] = failure("plugin", f"plugin:{d}", p["name"], "Some of its files are missing")
        elif d in refused:
            bad[d] = failure("plugin", f"plugin:{d}", p["name"], "Decky couldn't start its background part",
                             [event(started or now, refused[d], "Decky's log")])
        elif failed_at and failed_at >= (seen.get("loaded") or 0):
            events = web["failed"].get(d) or [event(failed_at, seen.get("text", ""), "Steam's interface log")]
            bad[d] = failure("plugin", f"plugin:{d}", p["name"], "Decky couldn't load its screen", events)
        elif running is not None and p.get("backend") and d not in running and service:
            bad[d] = failure("plugin", f"plugin:{d}", p["name"], "Its background part isn't running",
                             [event(started or now, crash_reason(crashed[d]), f"{p['name']}'s log")] if d in crashed else [],
                             direct=d in crashed)
        elif menu != "fail" and seen.get("tried") and not seen.get("loaded") and now - seen["tried"] > SETTLE:
            bad[d] = failure("plugin", f"plugin:{d}", p["name"], "It started loading and never finished", direct=False)
        elif seen.get("loaded"):
            state[d] = ("ok", f"Loaded {when(seen['loaded'], now)}")
        new = [e for e in web["said"].get(d, []) if message_key(e["text"]) not in known]
        if d not in bad and new:
            state[d] = ("warn", "Loaded, but it printed an error it doesn't normally print"
                        if state[d][0] == "ok" else "It printed an error it doesn't normally print")
            notes.append(dict(new[0], key=f"plugin:{d}", name=p["name"]))
        elif d not in bad and d in crashed and message_key(crash_reason(crashed[d])) not in known:
            state[d] = ("warn", "It is running, but its log has a crash in it")
            notes.append(dict(event(started or now, crash_reason(crashed[d]), f"{p['name']}'s log"),
                              key=f"plugin:{d}", name=p["name"]))
    for d, f in bad.items():
        state[d] = ("fail", f["text"])
        fails.append(f)

    broken = [names[d] for d in bad]
    quiet = [p["name"] for p in on if state[p["dir"]][0] == "unknown"]
    odd = [p["name"] for p in on if state[p["dir"]][0] == "warn"]
    if bad:
        answer = "fail", f"{join_words(broken)} didn't load"
    elif quiet and len(quiet) == len(on):
        answer = "unknown", "None of them could be checked"
    elif quiet:
        rest = join_words(quiet) if len(quiet) < 4 else f"the other {len(quiet)}"
        answer = "unknown", f"{len(on) - len(quiet)} of {len(on)} loaded, no answer about {rest}"
    elif odd:
        answer = "warn", f"All {len(on)} loaded, {join_words(odd[:4])} printed an error"
    else:
        answer = "ok", f"All {len(on)} loaded" if on else "None installed"
    checks.append(check("plugins", "Plugins", *answer))
    backends = [p for p in on if p.get("backend")]
    if running is None or not backends:
        checks.append(check("backends", "Plugins' background parts", "unknown", "Can't be seen on this system"))
    else:
        missing = [p["name"] for p in backends if p["dir"] not in running]
        checks.append(check("backends", "Plugins' background parts", "fail" if missing else "ok",
                            f"{join_words(missing)} stopped" if missing else f"All {len(backends)} running"))
    return {"checks": checks, "failures": fails, "notes": notes, "menu": menu, "quiet": quiet,
            "log_cut": bool(ui["from"] and ui["from"] > start),   # Steam's log begins after the plugins loaded
            "plugins": {d: {"state": s, "text": t} for d, (s, t) in state.items()}}


def message_key(text):
    """The same message again, whatever the numbers in it."""
    return re.sub(r"[\d.]+", "#", text.lower())[:120]


def look(ctx, state):
    """Find out how everything is doing, without changing anything. Remembers what it learned about the
    running Steam session in `state`, because Steam's own log only goes back about an hour."""
    now = time.time()
    procs = list(processes())
    session = steam_session(procs)
    plugins = installed_plugins(ctx)
    for pl in plugins:
        pl["backend"] = os.path.isfile(os.path.join(pl["path"], "main.py"))
    off = switched_off(ctx)
    service = decky_healthy(timeout=10)
    started = decky_started_ts() if service else None
    start = max(session["since"] if session else now, started or 0)

    logs = os.path.join(ctx.steam, "logs")
    with as_user(ctx):
        ui_text = "\n".join(read_tail(os.path.join(logs, f), 12_000_000)
                            for f in ("webhelper_js.previous.txt", "webhelper_js.txt"))
        web_text = read_tail(os.path.join(logs, "cef_log.txt")) if session else ""
        crashes = {pl["dir"]: newest_log_crash(ctx, pl, started) for pl in plugins} if started else {}
    ui = read_ui_log(ui_text, start, plugins)
    web = {"menu": [], "failed": {}, "said": {}, "own": {}}
    if session:
        web = read_browser_log(web_text, session["pid"], start, now, plugins, ctx.user)
    # What an earlier check saw in this same session still counts after the log has moved on.
    same = f"{int(session['since'])}/{int(started or 0)}" if session else None
    memo = state.get("session") or {}
    if same and abs_close(memo.get("id"), same):
        for d, seen in (memo.get("plugins") or {}).items():
            ui["plugins"].setdefault(d, seen)
        ui["decky"] = ui["decky"] or bool(memo.get("plugins"))
    if same:
        state["session"] = {"id": same, "plugins": {d: {k: v for k, v in p.items() if k != "text"}
                                                    for d, p in ui["plugins"].items()}}
    if ui["plugins"]:
        state["ui_works"] = True

    said = read_json(ctx.hello_path, {})
    said = said if isinstance(said, dict) else {}
    hello = epoch(said.get("time"))
    silent = time.monotonic() - said["clock"] if isinstance(said.get("clock"), (int, float)) else None
    running = None
    if service:
        lines = [" ".join(a) for _, a, _ in procs]
        running = {p["dir"] for p in plugins if any(f"/plugins/{p['dir']}/main.py)" in l for l in lines)}
        want = [p for p in plugins if p["backend"] and p["name"] not in off]
        if want and not running:
            running = None   # this Decky doesn't name its processes
        elif any(p["dir"] not in running for p in want):   # look twice before calling one dead
            time.sleep(8)
            lines = [" ".join(a) for _, a, _ in processes()]
            running |= {p["dir"] for p in want if any(f"/plugins/{p['dir']}/main.py)" in l for l in lines)}

    crashed, refused = {d: [scrub(l, ctx.user) for l in found] for d, found in crashes.items() if found}, {}
    if started:
        for l in decky_journal(r"Could not load"):
            m = re.search(r"Could not load (\S*?/plugins/)?([^/]+)/\S*\. (.*)", l)
            if m and any(p["dir"] == m.group(2) for p in plugins):
                refused[m.group(2)] = m.group(3)
        if refused:   # a plugin that was reloaded since then is fine
            for l in decky_journal(r"\]: Loaded "):
                for pl in plugins:
                    if f"Loaded {pl['name']}" in l and pl["dir"] in (running or ()):
                        refused.pop(pl["dir"], None)

    got = weigh(now, plugins, off, service, started, session, ui, web, hello, running, crashed, refused,
                set(state.get("known") or ()), bool(state.get("ui_works")), silent)
    free = shutil.disk_usage(ctx.home).free / 1e9
    got["checks"].append(check("disk", "Free space", "ok" if free >= 20 else "warn", f"{free:.0f} GB free"))
    got.update(time=now, parts=parts_now(ctx, session), off=off, session=session, web=web, crashed=crashed,
               service=service, hold=steam_hold(ctx))
    waiting = steam_version(ctx)
    got["steam_waiting"] = waiting if session and session["version"] and waiting and waiting != session["version"] else None
    return got


def abs_close(a, b):
    """The same Steam session and Decky start? Both times are worked out, so allow a few seconds."""
    try:
        return all(abs(int(x) - int(y)) <= 4 for x, y in zip(a.split("/"), b.split("/"), strict=True))
    except (AttributeError, ValueError):
        return False


def newest_log_crash(ctx, pl, since):
    for name in dict.fromkeys((pl["dir"], pl["name"])):
        d = os.path.join(ctx.logs_dir, name)
        if "/" in name or not os.path.isdir(d):
            continue
        files = [e for e in os.scandir(d) if e.name.endswith(".log") and e.is_file(follow_symlinks=False)
                 and e.stat().st_mtime >= since - 5]
        if files:
            newest = max(files, key=lambda e: e.stat().st_mtime)
            got = crash_lines(read_tail(newest.path, 1_000_000).splitlines(), since)
            if got:
                return got
    return None


# ----------------------------------------------------------------- what caused it
# A table, not a score: what changed since it last worked, against where the failure shows. Steam and
# Decky move as a pair, so most failures are about two versions that don't fit, not about one bad part.

WORDS = ("Not sure", "Unlikely", "Possibly", "Likely", "Very likely", "Confirmed")


def known_pairs(state):
    """{(Steam version, Decky version): "ok" or "crash"}: the built-in list plus what this PC saw itself.
    A crash this PC saw wins over the list. A pair the list calls a crash stays one: seeing it "work"
    here is more likely a check that missed something, and believing it would let that Decky in."""
    pairs = dict(KNOWN_PAIRS)
    for k, v in (state.get("pairs") or {}).items():
        if isinstance(k, str) and "|" in k and v in ("ok", "crash"):
            pair = tuple(k.split("|", 1))
            if not (v == "ok" and KNOWN_PAIRS.get(pair) == "crash"):
                pairs[pair] = v
    return pairs


def compare(before, after):
    """What differs between two sets of parts, as [{"key", "name", "from", "to", "since"}]."""
    found = []
    for key, a in after.items():
        b = before.get(key)
        same = b and (a["id"] == b["id"] if a.get("id") and b.get("id") else a["version"] == b["version"])
        if not same:
            found.append({"key": key, "name": a["name"], "from": b["version"] if b else None, "to": a["version"],
                          "since": a.get("since"), "new": not b})
    return found


def recent(parts, first, hours=48):
    """Without a check from when it worked: what changed in the two days before the trouble."""
    return [{"key": k, "name": p["name"], "from": None, "to": p["version"], "since": p["since"], "new": False}
            for k, p in parts.items() if p.get("since") and first - hours * 3600 <= p["since"] <= first + 5]


def tied(a, b):
    """Do these two plugins lean on each other, or patch the same spot in Steam?"""
    return a.lower() == b.lower() or any(a.lower() in t and b.lower() in t for t in TIES)


def unrelated(names):
    """How many separate problems these plugins are, counting plugins that lean on each other as one."""
    groups = []
    for n in names:
        if not any(tied(n, g) for g in groups):
            groups.append(n)
    return len(groups)


def version_of(part):
    return f"{part['name']} {part['version']}" if part.get("version") else part["name"]


def diagnose(fails, parts, good_parts, first, pairs, learned=()):
    """fails: what is broken. parts: what is installed. good_parts: the same from when it last worked (None =
    never seen working). first: when the trouble started. learned: pairs this PC confirmed by itself.
    Returns the verdict, or None if nothing is broken."""
    if not fails:
        return None
    changed = compare(good_parts, parts) if good_parts else recent(parts, first)
    late = [c for c in changed if c["since"] and c["since"] > first + 5]
    changed = [c for c in changed if c not in late]
    by_key = {c["key"]: c for c in changed}
    steam, decky, system = by_key.get("steam"), by_key.get("decky"), by_key.get("system")
    plugs = [c for c in changed if c["key"].startswith("plugin:")]
    failing = {f["key"]: f["name"] for f in fails if f["key"].startswith("plugin:")}
    kinds = {f["kind"] for f in fails}
    scope = ("service" if "service" in kinds else "menu" if "menu" in kinds
             else "many" if unrelated(failing.values()) > 1 else "one")
    direct = any(f["direct"] for f in fails if f["kind"] == ("plugin" if scope in ("many", "one") else scope))
    pair = (parts["steam"]["version"], parts["decky"]["version"])
    misfit = pairs.get(pair) == "crash" and scope != "one"
    names = f"{version_of(parts['steam'])} and {version_of(parts['decky'])}"
    broken = join_words(sorted(failing.values(), key=str.lower)) or ("Something" if kinds == {"reported"} else "Decky's menu")
    found = []

    def blame(c, bars, why):
        found.append({"key": c["key"], "name": c["name"], "from": c["from"], "to": c["to"], "since": iso(c["since"]),
                      "bars": bars, "word": WORDS[bars], "why": why})

    where = {"menu": "the crash is in Decky's own files" if direct else "Decky's menu runs inside Steam",
             "many": f"{unrelated(failing.values())} plugins that have nothing to do with each other broke at once",
             "service": "Decky itself doesn't start", "one": f"{broken} has to fit it"}[scope]
    movers = [c for c in (steam, decky) if c]

    if scope == "service":
        if decky:
            blame(decky, 4, "Decky changed, and now it doesn't start")
        for c in plugs:
            blame(c, 1 if decky else 2, "A plugin can keep Decky from starting, but that is rare")
        if steam:
            blame(steam, 1, "Decky's service doesn't need Steam to start")
        if system:
            blame(system, 1 if decky else 2, "The system under Decky changed")
    elif scope in ("menu", "many"):
        others = plugs + ([system] if system else [])
        if len(movers) == 2:
            for c in movers:
                blame(c, 3, f"Both changed, and nothing was tested in between; {where}")
        elif movers:
            sure = direct or not others or misfit
            blame(movers[0], 4 if sure else 2, where[0].upper() + where[1:])
        for c in plugs:
            if movers and (direct or misfit):
                blame(c, 1, "It changed too, but the error isn't in its files" if scope == "menu"
                      else "It changed too, but it can't break the others")
            elif scope == "many" and c["key"] in failing and not movers:
                blame(c, 3, "It changed, and it is one of the plugins that broke")
            elif scope == "many" and not any(tied(c["name"], n) for k, n in failing.items() if k != c["key"]):
                blame(c, 1, "It changed, but it has nothing to do with the others")
            else:
                blame(c, 2, "It changed just before this started")
        if system:
            blame(system, 1 if movers else 2, "The system changed, which rarely touches Decky's menu")
    elif not failing:   # "something else" isn't working, and nobody can say what
        for c in changed:
            blame(c, 3, "It changed just before this")
    else:
        own = [c for c in plugs if c["key"] in failing]
        partners = [c for c in plugs if c["key"] not in failing and any(tied(c["name"], n) for n in failing.values())]
        for c in own:
            blame(c, 3 if movers or partners else 4,
                  f"It {'was installed' if c['new'] else 'changed'}, and it is the one that broke")
        for c in partners:
            blame(c, 2 if own or movers else 3, f"{broken} works together with it")
        for c in movers:
            blame(c, 2 if own or len(movers) == 2 else 3, f"{broken} has to fit it, and probably needs an update")
        for c in plugs:
            if c not in own and c not in partners:
                blame(c, 1, f"It has nothing to do with {broken}")
        if system:
            blame(system, 1, "The system changed, which rarely breaks one plugin")

    if kinds == {"reported"}:   # nothing in the logs, so one step less sure
        for x in found:
            x["bars"] = max(1, x["bars"] - 1)
            x["word"] = WORDS[x["bars"]]
    if misfit:
        own_proof = pair in learned
        for x in found:
            if x["key"] in ("steam", "decky"):
                x.update(bars=5 if own_proof else 4, word=WORDS[5 if own_proof else 4],
                         why="These two versions were seen crashing together before")
    found.sort(key=lambda x: -x["bars"])

    top = found[0] if found else None
    rivals = [x for x in found if top and x["bars"] == top["bars"]]
    both = {x["key"] for x in rivals} == {"steam", "decky"}
    sure = misfit or bool(top) and top["bars"] >= 3 and len(rivals) == 1
    bars = (5 if pair in learned else 4) if misfit else top["bars"] if sure else 0
    fits = [d for (s, d), how in pairs.items() if s == pair[0] and how == "ok"]   # Deckys that work with this Steam
    v = {"scope": scope, "sure": sure, "bars": bars, "word": WORDS[bars], "fits": max(fits, key=vtuple, default=None),
         "suspects": found, "cause": top["key"] if top and sure and not both else "pair" if both or misfit else None,
         "first": iso(first), "known_good": bool(good_parts), "pair": misfit,
         "failing": [{"key": k, "name": n} for k, n in failing.items()]}
    v.update(verdict_text(v, top, rivals, broken, names, parts, len(failing)))

    v["cleared"] = [{"name": version_of(parts[k]), "why": "The same as when it last worked"}
                    for k in ("steam", "decky", "system") if good_parts and k not in {c["key"] for c in changed + late}]
    v["cleared"] += [{"name": f"{c['name']} {c['to'] or ''}".strip(), "why": "It changed after the trouble started"}
                     for c in late]
    calm = [p["name"] for k, p in parts.items() if k.startswith("plugin:") and k not in failing
            and k not in {c["key"] for c in changed + late}]
    if good_parts and calm:
        v["cleared"].append({"name": plural(len(calm), "other plugin"), "why": "The same as when it last worked"})
    return v


def verdict_text(v, top, rivals, broken, names, parts, count):
    """The verdict in plain words: headline, text, prove (what would settle it)."""
    what = {"service": "Decky doesn't start", "menu": "Decky's menu doesn't load",
            "many": f"{count} plugins stopped working", "one": f"{broken} stopped working"}[v["scope"]]
    if v["pair"]:
        return {"headline": "Your Steam and your Decky don't fit together",
                "text": f"{names} crash when they run together. One of the two has to change.",
                "prove": "This pair was already seen failing, so there is nothing left to prove."}
    if not top or top["bars"] < 2:
        known = "Nothing that could cause this has changed since it last worked." if v["known_good"] else \
            "Upkeep hasn't seen this PC working yet, so it has nothing to compare with."
        maybe = "Decky may have tripped while starting, or its files may be damaged" if v["scope"] in ("service", "menu") \
            else "It may be an online service the plugin uses, or something that went wrong while loading"
        return {"headline": what, "text": f"{known} {maybe}. A restart of Decky is a good first try.",
                "prove": "If it works again after a restart, nothing on this PC was broken."}
    if not v["sure"]:
        them = join_words([x["name"] for x in found_names(rivals)], "or")
        both = "Both" if len(rivals) == 2 else "They all"
        return {"headline": what, "text": f"It could be {them}. {both} changed before this started, and nothing was "
                "tested in between." if len(rivals) > 1 else f"It could be {top['name']}, but the logs don't prove it.",
                "prove": "Put one of them back. If it works again, that was the one." if len(rivals) > 1
                else f"Put {top['name']} back. If it works again, that was it."}
    step = f"{top['from']} → {top['to']}" if top["from"] and top["to"] else f"now {top['to'] or 'changed'}"
    they = {"one": f"{broken} doesn't", "many": "they don't"}.get(v["scope"])
    if top["key"] == "steam":
        line = f"Steam updated itself ({step}), and " + \
               (f"{they} fit the new Steam yet." if they else "your Decky doesn't fit the new Steam.")
    elif top["key"] == "decky":
        line = f"Decky was updated ({step}), and " + \
               (f"{they} fit it yet." if they else f"it doesn't {'start' if v['scope'] == 'service' else 'fit your Steam'}.")
    elif top["key"] == "system":
        line = f"{top['name']} was updated ({step})."
    else:
        line = f"{top['name']} {'was installed' if not top['from'] else 'was updated'} ({step}) just before this."
    back = f"{top['name']} {top['from']}" if top["from"] else f"the {top['name']} you had"
    return {"headline": what, "text": line, "prove": f"Go back to {back}. If it works again, this is confirmed."}


def found_names(rivals):
    return rivals[:3]


def suggest(v, parts, saves, off_names, updates, auto_steam, here, steam_have=None):
    """The best way out first, at most three. saves: save points, newest first. updates: {key: new version}
    from the last update check. here: {"steam", "decky", "plugin:…"} -> the copy installed now.
    steam_have: the Steam versions there still is a copy of (None = all that the save points name)."""
    failing = [f for f in v["failing"] if f["key"].startswith("plugin:") and f["name"] not in off_names]
    names = join_words([f["name"] for f in failing][:4])
    fixes = []

    def add(do, title, text, **more):
        if not any(f["title"] == title for f in fixes):
            fixes.append({"do": do, "title": title, "text": text, **more})

    def turn_off():
        if failing and len(failing) <= 6:
            add("off", f"Turn {names} off for now", "Everything else keeps working. Turn "
                f"{'it' if len(failing) == 1 else 'them'} back on whenever you like.", items=[f["key"] for f in failing])

    def copy(s, key):
        if key == "steam":   # a save point names its Steam even after the copy itself is gone
            version = (s.get("steam") or {}).get("version")
            return version if steam_have is None or version in steam_have else None
        if key == "decky":
            return (s.get("decky") or {}).get("item")
        return ((s.get("plugins") or {}).get(key[7:]) or {}).get("item")

    def version(s, key):
        part = s.get(key) if key in ("steam", "decky") else (s.get("plugins") or {}).get(key[7:])
        return (part or {}).get("version") or "?"

    def back(keys, only_good=True):
        """The newest save point that worked and holds another version of these."""
        for s in saves:
            if s["good"] or not only_good:
                items = [k for k in keys if copy(s, k) and copy(s, k) != here.get(k)]
                if keys[0] in items:
                    return s, items
        return None, []

    top = v["suspects"][0] if v["suspects"] else None
    about_pair = v["scope"] in ("menu", "many") and (v["cause"] in ("steam", "decky", "pair") or not v["cause"])
    steam_moved = any(x["key"] == "steam" and x["bars"] > 1 for x in v["suspects"])

    if about_pair and (steam_moved or v["pair"]):
        s, items = back(["steam", "decky"])
        if s:
            title = "Put " + join_words([("Steam " if k == "steam" else "Decky ") + plain_version(version(s, k))
                                         for k in items]) + " back"
            text = f"This is what worked {when(epoch(s['time']))}. Your games and saves aren't touched."
            if auto_steam:
                add("load", title, text + " Steam closes and comes back in about a minute.", save=s["id"], items=items)
            else:
                add("manual", title, text + " You do this one yourself. The steps are on the Do it yourself page.",
                    page="steam")
        elif "decky" in updates:
            add("run", f"Update Decky to {plain_version(updates['decky'])}", "There is no copy of the old Steam, so a "
                "newer Decky is the way forward. Some plugins may need an update too.", items=["decky"])
    if about_pair and any(x["key"] == "decky" and x["bars"] > 1 for x in v["suspects"]) or \
            v["scope"] == "service" and v["cause"] == "decky":
        s, items = back(["decky"])
        if s:
            add("load", f"Put Decky {plain_version(version(s, 'decky'))} back",
                f"The one that worked {when(epoch(s['time']))}. Takes a few seconds.", save=s["id"], items=items)
        elif v["cause"] == "decky" and not fixes:
            add("rollback", "Go back one Decky version", "There is no saved copy, so Upkeep gets the version before "
                "this one from Decky's own page. If that doesn't start either, nothing changes.")
    for x in v["suspects"]:
        if x["key"].startswith("plugin:") and x["bars"] > 1:
            s, items = back([x["key"]])
            if s:
                add("load", f"Put {x['name']} {version(s, x['key'])} back",
                    f"The one that worked {when(epoch(s['time']))}. Its settings stay as they are.", save=s["id"], items=items)
    if v["scope"] == "one":
        for f in failing:
            if f["key"] in updates and not any(x["key"] == f["key"] for x in v["suspects"]):
                add("run", f"Update {f['name']} to {updates[f['key']]}", "A newer version may already fit.", items=[f["key"]])
        movers = [x["key"] for x in v["suspects"] if x["key"] in ("steam", "decky") and x["bars"] > 1]
        if movers:
            turn_off()
            s, items = back(movers)
            if s and (auto_steam or "steam" not in items):
                add("load", "Put " + join_words([("Steam " if k == "steam" else "Decky ") + plain_version(version(s, k))
                                                 for k in items]) + " back",
                    f"This is what worked {when(epoch(s['time']))}. Your games and saves aren't touched.",
                    save=s["id"], items=items)
    if v["pair"] and not fixes:   # nothing to go back to, and a restart would only crash again
        if v["fits"] and is_newer(v["fits"], parts["decky"]["version"]):   # update_decky() picks this same version
            add("run", f"Update Decky to {v['fits']}", f"Decky {v['fits']} works with your Steam. Some plugins may "
                "need an update too.", items=["decky"])
        else:
            add("rollback", "Go back one Decky version", "Your Decky is too new for your Steam. Upkeep gets the version "
                "before it, and puts yours back if that one doesn't start.")
    if v["scope"] == "service" or not v["pair"] and (not top or top["bars"] < 2 or
                                                     not fixes and (not v["sure"] or not failing)):
        add("restart", "Restart Decky", "Takes a few seconds and changes nothing.")
        if v["scope"] in ("service", "menu"):
            add("repair", f"Put a fresh copy of Decky {parts['decky']['version'] or ''} in".replace("  ", " "),
                "The same version you have now, in case its files are damaged.")
    turn_off()
    if steam_moved and v["scope"] != "one" and not any(f["do"] == "manual" for f in fixes):
        add("manual", "Do it yourself", "The steps for your system, one by one.", page="steam")
    return fixes[:3]


def is_good(got, reported=()):
    """Proof that it works: Decky's menu ran, every plugin that is on loaded, and nobody complained."""
    return got["menu"] == "ok" and not got["failures"] and not got["quiet"] and not got["notes"] and not reported


def learn(state, history, got):
    """Everything works now. If the last check before it was bad and a single part differs, that part was it."""
    parts = got["parts"]
    here = f"{parts['steam']['version']}|{parts['decky']['version']}"
    pairs = state.setdefault("pairs", {})
    if parts["steam"]["version"] and parts["decky"]["version"] \
            and KNOWN_PAIRS.get((parts["steam"]["version"], parts["decky"]["version"])) != "crash":
        pairs[here] = "ok"
    bad = next((h for h in history if h["state"] == "bad"), None)
    if not bad or history[0] is not bad and any(h["state"] == "good" for h in history[:history.index(bad)]):
        return None
    changed = compare(parts, bad["parts"])
    if len(changed) != 1 or sorted(bad.get("off") or []) != sorted(got["off"]):
        return None
    c = changed[0]
    proof = {"key": c["key"], "name": c["name"], "bad": c["to"], "good": parts.get(c["key"], {}).get("version"),
             "time": iso(got["time"]), "scope": bad.get("scope")}
    if c["key"] in ("steam", "decky") and bad.get("scope") in ("menu", "many", "service"):
        pairs[f"{bad['parts']['steam']['version']}|{bad['parts']['decky']['version']}"] = "crash"
    for k in list(pairs)[:-40]:
        del pairs[k]
    return proof


# ----------------------------------------------------------------- history

def read_history(ctx, limit=60):
    """The last checks, newest first. A damaged line is skipped."""
    found = []
    for line in reversed(read_tail(ctx.history_path, 3_000_000).splitlines()):
        with contextlib.suppress(ValueError):
            h = json.loads(line)
            if isinstance(h, dict) and isinstance(h.get("parts"), dict):
                found.append(h)
        if len(found) >= limit:
            break
    return found


def add_history(ctx, entry, keep=200):
    fd = os.open(ctx.history_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())
    if os.path.getsize(ctx.history_path) > 2_500_000:
        rows = read_history(ctx, 10_000)
        good = [h for h in rows if h["state"] == "good"][:3]
        rows = rows[:keep] + [h for h in good if h not in rows[:keep]]
        write_text(ctx.history_path, "".join(json.dumps(h, separators=(",", ":")) + "\n" for h in reversed(rows)),
                   mode=0o600)


# ----------------------------------------------------------------- field manual
# What Upkeep can't undo itself, with the steps for this system. Which system it is comes from
# /etc/os-release alone (steamos-update also exists on Bazzite, where it does something else).

def step(text, cmd=None):
    return {"text": text, "cmd": cmd} if cmd else {"text": text}


def field_manual(ctx, steam_copies, hold, deployments=None, pairs=None):
    """Pages of {"id", "title", "wrong", "why", "steps", "tested"}. steam_copies: kept Steam versions.
    pairs: which Steam and Decky versions are known to work or crash together."""
    bazzite = ctx.distro == "bazzite"
    now = steam_version(ctx)
    other = [v for v in steam_copies if v != now]
    konsole = step("Switch to Desktop Mode (Steam button, Power, Switch to Desktop) and open Konsole.")
    pages = []

    page = {"id": "steam", "title": "Steam updated and things broke",
            "wrong": "Steam changes its own menus when it updates. Decky and plugins hook into those menus, so they "
                     "can stop working until they get an update too."}
    if other:
        script = os.path.join(ctx.store, "items", "steam", other[0], "put-back.sh")
        page.update(why=f"Upkeep can undo this one: it kept a copy of Steam {other[0]}. Use these steps if the button "
                        "isn't there or doesn't work.",
                    steps=[konsole,
                           step("Run this. It closes Steam, puts the old version back and keeps it there.",
                                f'bash "{script}"'),
                           step("Go back to Game Mode.")],
                    tested="The same steps were done by hand on Bazzite on December 16, 2026." if bazzite
                    else "Tested on Bazzite, not on SteamOS.")
    else:
        page.update(why="Valve only hands out the newest Steam, and Upkeep has no copy of an older one yet. It keeps "
                        "one from now on, so the next Steam update can be undone.",
                    steps=[step("Update Decky: it often gets a fix within a few days of a Steam update."),
                           step("Update the plugins that broke, or turn them off for now."),
                           step("If you are on a Steam beta, leave it: Steam Settings, System, Steam Client Update "
                                "Channel, Stable.")],
                    tested="Valve's server was asked for an older version on December 17, 2026. It no longer had it.")
    pages.append(page)

    if hold["held"]:
        pages.append({
            "id": "hold", "title": "Let Steam update itself again",
            "wrong": f"Steam is held back{' since ' + day_of(hold['since']) if hold['since'] else ''}. That keeps Decky "
                     "working, but Steam gets no new features or security fixes meanwhile.",
            "why": "Upkeep can do this one: Equipment, Steam, Let Steam update. By hand it is one file.",
            "steps": [konsole, step("Delete the file that holds Steam back.", "rm ~/.local/share/Steam/steam.cfg"),
                      step("Restart Steam. It downloads the newest version, so update Decky right after.")],
            "tested": "This only removes the two lines that Upkeep's put-back wrote."})

    if bazzite:
        booted = next((d for d in deployments or [] if d.get("booted")), None)
        others = [d for d in deployments or [] if not d.get("booted") and not d.get("staged")]
        same = booted and others and all(ostree_base(d) == ostree_base(booted) for d in others)
        page = {"id": "system", "title": "A Bazzite update broke something",
                "wrong": "The system itself changed: graphics driver, kernel, sound or Game Mode."}
        if same:
            page.update(why="Not the cause on this PC: both versions it can start use the same Bazzite image, so going "
                            "back would change nothing.", steps=[], tested="Read from this PC just now.")
        else:
            page.update(why="Upkeep never does this by itself, because it needs a restart. Your games and files stay.",
                        steps=[konsole, step("Choose the previous version for the next start.", "rpm-ostree rollback"),
                               step("Restart.", "systemctl reboot"),
                               step("Doesn't start at all? When the PC turns on, press Esc once, then pick the second "
                                    "Bazzite entry with the arrow keys."),
                               step("It works again? Keep that version, so it can't be cleaned up.",
                                    "sudo ostree admin pin 0")],
                        tested="From Bazzite's own documentation, not tried by us.")
    else:
        page = {"id": "system", "title": "A SteamOS update broke something",
                "wrong": "The system itself changed: graphics driver, kernel, sound or Game Mode.",
                "why": "Only the start-up menu can do this. Your games and saves stay.",
                "steps": [step("Steam Deck: hold the power button for 10 seconds, so it is really off."),
                          step("Hold the ... button, press power once, and keep holding ... until a menu appears."),
                          step("Choose the entry that says Previous."),
                          step("Steam Machine: from off, hold power until the light flashes white, let go, and press "
                               "power again when it is yellow."),
                          step("Never pick Erase user data. That deletes your games.")],
                "tested": "From Valve's support page. Not tried by us."}
    pages.append(page)

    # Decky's own installer always puts the newest Decky in. Don't send anyone there while a Decky newer
    # than theirs is known to crash on the Steam they have.
    have = plain_version(decky_version(ctx))
    bad = sorted((d for (s, d), how in (pairs or {}).items() if s == now and how == "crash" and is_newer(d, have)),
                 key=vtuple)
    # On SteamOS the command isn't on the search path, so its steps name the whole path.
    upkeep = "upkeep" if bazzite else ctx.conf.get("UPKEEP_PATH") or "~/homebrew/upkeep/upkeep"
    if bad:
        again = step(f"Put a fresh copy of the Decky you have in. Don't use Decky's own installer for now: it puts "
                     f"the newest Decky in, and Decky {bad[-1]} doesn't start on the Steam you have.",
                     f"sudo {upkeep} reinstall-decky")
    else:
        again = step("Download Decky's installer from decky.xyz and run it.")
    pages.append({
        "id": "decky", "title": "Decky won't start at all",
        "wrong": "Decky's program is damaged, or a plugin keeps it from starting.",
        "why": "Upkeep already tries a restart and a fresh copy. If both fail, install Decky again. Your plugins stay.",
        "steps": [konsole, step("See what Decky says. The last lines usually name the problem.",
                                "journalctl -u plugin_loader -b --no-pager | tail -30"),
                  again,
                  step("Still nothing? Move your plugins aside, restart Decky, and put them back one by one.",
                       "sudo mv ~/homebrew/plugins ~/homebrew/plugins-aside && sudo mkdir ~/homebrew/plugins && "
                       "sudo systemctl restart plugin_loader")],
        "tested": "Ordinary Decky steps, not tried by us."})
    pages.append({
        "id": "black", "title": "Game Mode doesn't come up",
        "wrong": "Steam or Game Mode keeps closing, so you never see a menu.",
        "why": "Upkeep's own screens need Game Mode, so this one is yours.",
        "steps": [step("Connect a keyboard and press Ctrl + Alt + F3, then log in with your name and password."),
                  step("See what Upkeep found.", f"{upkeep} show"),
                  step("Go back to the newest save point that worked.", f"sudo {upkeep} load last"),
                  step("Restart.", "systemctl reboot")],
        "tested": "Not tried by us."})
    return pages


# ----------------------------------------------------------------- what the panel and the rescue screen show

# What pressing a button does, so both screens can say it before you press it.
WATCHES = "Upkeep watches for a minute to see if it holds."
UNDOABLE = "Upkeep saves what you have now first, so you can undo this."
HAPPENS = {
    "load": [UNDOABLE, "The saved copies go back in and Decky restarts. That takes a few seconds.", WATCHES],
    "steam": [UNDOABLE, "Steam closes, the saved version goes back in, and Steam starts again. The screen goes black for "
              "about a minute.", "Steam then stays on that version until you let it update again.", WATCHES],
    "run": ["Upkeep makes a save point first.", "The update goes in and Decky restarts.",
            "Then it checks that everything works. A plugin that its own update broke goes back by itself."],
    "off": ["Decky restarts without it. That takes a few seconds.", "Its settings stay. Turn it back on whenever you like."],
    "on": ["Decky restarts with it. That takes a few seconds.", WATCHES],
    "restart": ["Decky closes and starts again. That takes a few seconds.", "Nothing is changed or deleted."],
    "repair": ["Upkeep gets the same Decky version again and checks that it is genuine.",
               "It goes in and Decky restarts. Your plugins and settings stay."],
    "rollback": [UNDOABLE, "The Decky version before this one goes in. If it doesn't start, yours goes back.",
                 "Upkeep then skips the version you left, until a newer one is out."],
    "fix": ["Upkeep runs your own script for this plugin, then restarts Decky."],
}


def reported_failures(state, parts):
    """What the owner said isn't working. Logs can't see everything."""
    keys = (state.get("reported") or {}).get("keys") or []
    return [failure("reported", k, parts[k]["name"] if k in parts else "Something else",
                    "You said it isn't working", direct=False) for k in keys if k in parts or k == "other"]


def plugin_source(ctx, pl, rows):
    """store, github, upkeep or other. rows: the last update check, which asked the Decky store."""
    if is_upkeep(pl):
        return "upkeep"
    if named(pl, github_plugins(ctx.conf)):
        return "github"
    return (rows.get(f"plugin:{pl['dir']}") or {}).get("source") or "store"


def clean_row(x):
    """One row of the last update check with every field the kind of thing it should be, or None. The
    file lies in the user's home, so nothing in it is taken on trust."""
    if not isinstance(x, dict):
        return None
    row_ = {"locked": x.get("locked") is True, "held": x.get("held") is True}
    for k in ("name", "old", "new", "status", "note", "dir", "source", "key", "repo"):
        if x.get(k) is not None:
            if not isinstance(x[k], str) or len(x[k]) > 400:
                return None
            row_[k] = x[k]
    return row_ if row_.get("name") else None


def check_rows(ctx):
    """The last update check as {key: row}. It is only shown, never acted on."""
    data = read_json(ctx.check_json, None, ctx)
    found = {}
    if isinstance(data, dict):
        for part_ in ("plugins", "system"):
            for x in data.get(part_) if isinstance(data.get(part_), list) else []:
                x = clean_row(x)
                if x:
                    key = f"plugin:{x['dir']}" if x.get("dir") else {"Decky": "decky"}.get(x["name"], x["name"])
                    found[key] = x
    return found


def available(rows, parts):
    """{key: new version} of what can be updated, leaving out what has been updated since that check."""
    return {k: x["new"] for k, x in rows.items() if x.get("status") == "available" and x.get("new")
            and not x.get("locked") and k in parts and plain_version(x.get("old")) == plain_version(parts[k]["version"])}


def steam_copies(ctx):
    root = os.path.join(ctx.store, "items", "steam")
    names = os.listdir(root) if os.path.isdir(root) else []
    return sorted((n for n in names if STEAM_VERSION.fullmatch(n) and kept_steam(ctx, n, thorough=False)), reverse=True)


def here_now(ctx, saves, parts):
    """{key: name of the copy that is the same as what is installed}, for comparing with save points."""
    here = {"steam": parts["steam"]["version"]}
    if os.path.isfile(ctx.loader_bin):
        here["decky"] = f"{decky_version(ctx)}-{sha256_file(ctx.loader_bin)[:12]}"
    if saves:
        for pl in installed_plugins(ctx):
            here[f"plugin:{pl['dir']}"] = tree_id(pl["path"])
    return here


def view_saves(ctx, saves, here, parts):
    """Save points for the panel: what is in each, and what would change."""
    copies, found = set(steam_copies(ctx)), []
    for s in saves[:12]:
        items = []
        if s.get("steam"):
            v = s["steam"]["version"]
            items.append({"key": "steam", "name": "Steam", "version": v, "same": v == here.get("steam"), "have": v in copies})
        if s.get("decky"):
            items.append({"key": "decky", "name": "Decky", "version": plain_version(s["decky"]["version"]),
                          "same": s["decky"]["item"] == here.get("decky"), "have": True})
        for d, p in sorted((s.get("plugins") or {}).items(), key=lambda kv: kv[1]["name"].lower()):
            items.append({"key": f"plugin:{d}", "name": p["name"], "version": p["version"],
                          "same": p["item"] == here.get(f"plugin:{d}"), "have": True, "gone": f"plugin:{d}" not in parts})
        found.append({"id": s["id"], "time": s["time"], "why": s["why"], "good": s["good"], "kind": s["kind"],
                      "items": items, "changes": sum(1 for i in items if not i["same"]), "notes": s.get("notes") or []})
    return found


def can_restart_steam(ctx):
    """Can Upkeep put a Steam version back by itself? Only in Bazzite's Game Mode, whose start script lets us
    run our script once in Steam's place."""
    try:
        with open("/usr/share/gamescope-session-plus/gamescope-session-plus", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False
    return "CLIENTCMD=$STEAMCMD" in text and ".config/environment.d" in text \
        and sh(["pgrep", "-f", "gamescope-session-plus"])[0] == 0


def phase(got, fails, reported, watch, waiting, hold_days):
    """Which state to show, and the two lines under it when nothing is broken."""
    count = len([p for p in got["plugins"].values() if p["state"] != "off"])
    if watch:
        return "evasion", "The fix is in", "Watching for a minute to see if it holds."
    if [f for f in fails if f["kind"] != "reported"]:
        return "alert", None, None
    if reported:
        return "caution", None, None
    if not got["session"]:
        return "standby", "Waiting for Steam", "Steam isn't running, so Decky's menu can't be checked."
    if got["notes"]:
        who = join_words(sorted({n["name"] for n in got["notes"]}, key=str.lower))
        return "caution", f"{who} printed an error", "Everything is running. If it works for you, say so and Upkeep " \
                                                     "will remember that this is normal."
    if waiting:
        return "caution", "A Steam update is waiting", "It installs when Steam restarts. Upkeep has kept a copy of the " \
                                                       "version you have now."
    if got["menu"] != "ok":
        return "standby", "Not sure yet", "Decky is running, but its menu hasn't been seen in Steam yet."
    if got["quiet"]:
        n = len(got["quiet"])
        who = join_words(got["quiet"]) if n < 4 else f"{n} of your {count} plugins"
        line = f"Decky and Steam work together. Nothing is known yet about {who}."
        if got["log_cut"]:
            line = f"Decky and Steam work together. {who[0].upper() + who[1:]} can't be checked until Decky restarts, " \
                   "because Steam's log doesn't go back that far."
        return "clear", "Nothing is broken", line
    line = f"Steam, Decky and {plural(count, 'plugin')} work together."
    if hold_days and hold_days > 45:
        line += f" Steam has been held back for {hold_days} days, so check if the new one works by now."
    return "clear", "Nothing is broken", line


def make_view(ctx, state, got, verdict, history, why):
    parts = got["parts"]
    saves = all_saves(ctx)
    here = here_now(ctx, saves, parts)
    rows = check_rows(ctx)
    updates = available(rows, parts)
    copies = steam_copies(ctx)
    reported = reported_failures(state, parts)
    fails = got["failures"] + reported
    watch = state.get("watch")
    watch = watch if isinstance(watch, dict) and (epoch(watch.get("until")) or 0) > time.time() - 5 else None
    hold = got["hold"]
    days = int((time.time() - hold["since"]) / 86400) if hold["held"] and hold["since"] else None
    waiting = got["steam_waiting"] if not hold["held"] else None
    ph, headline, line = phase(got, fails, reported, watch, waiting, days)
    auto = can_restart_steam(ctx)
    held, off = held_plugins(ctx.conf), got["off"]
    scripts = fix_scripts(ctx.conf)
    last_good = next((h for h in history if h["state"] == "good"), None)

    equipment = []
    for pl in installed_plugins(ctx):
        key = f"plugin:{pl['dir']}"
        st = got["plugins"].get(pl["dir"], {"state": "unknown", "text": ""})
        older = []
        for s in saves:
            p = (s.get("plugins") or {}).get(pl["dir"])
            if p and p["item"] != here.get(key) and p["item"] not in [o["item"] for o in older]:
                older.append({"save": s["id"], "version": p["version"], "time": s["time"], "item": p["item"],
                              "good": s["good"]})
        equipment.append({"key": key, "name": pl["name"], "version": pl["version"], "source": plugin_source(ctx, pl, rows),
                          "repo": named(pl, github_plugins(ctx.conf)), "off": pl["name"] in off,
                          "held": bool(named(pl, held)), "self": is_self_updater(pl), "fix": bool(named(pl, scripts)),
                          "state": st["state"], "text": st["text"], "since": iso(parts.get(key, {}).get("since")),
                          "older": older[:3]})
    equipment.sort(key=lambda x: x["name"].lower())

    view = {
        "app": APP_NAME, "tagline": TAGLINE, "version": VERSION, "os": ctx.distro, "os_name": ctx.os_name,
        "time": now_iso(), "why": why, "phase": ph, "headline": headline, "line": line, "watch": watch,
        "checks": got["checks"], "notes": got["notes"][:5],
        "broken": [{"key": f["key"], "name": f["name"], "text": f["text"], "kind": f["kind"], "events": f["events"],
                    "times": f["times"]} for f in fails],
        "verdict": None, "fixes": [], "proof": state.get("proof"), "undo": None,
        "steam": {"version": parts["steam"]["version"], "waiting": waiting, "held": hold["held"], "ours": hold["ours"],
                  "held_days": days, "copies": copies, "auto": auto, "since": iso(parts["steam"]["since"])},
        "decky": {"version": parts["decky"]["version"], "since": iso(parts["decky"]["since"]),
                  "skip": state.get("decky_skip"),
                  "older": [c["version"] for c in decky_copies(ctx) if is_newer(parts["decky"]["version"], c["version"])]},
        "system": {"version": parts["system"]["version"]},
        "equipment": equipment, "updates": updates,
        # Only what is still installed: a plugin that was removed since can't be said to be broken any more.
        "reported": [k for k in (state.get("reported") or {}).get("keys") or [] if k in parts or k == "other"],
        "saves": view_saves(ctx, saves, here, parts),
        "manual": field_manual(ctx, copies, hold, ostree_deployments() if ctx.distro == "bazzite" else None,
                               known_pairs(state)),
        "last_good": last_good["time"] if last_good else None, "rescue": rescue_entry(ctx) is not None,
        "happens": HAPPENS,
        "log": [{"time": h["time"], "state": h["state"], "text": h.get("text") or ""} for h in history[:8]],
    }
    undo = undo_of(state)
    if undo:
        # do: what pressing Undo does (load, on or off). steam: Steam is put back too, which takes a minute.
        view["undo"] = {"text": undo.get("text"), "time": undo.get("time"), "do": undo.get("do"),
                        "steam": undo.get("do") == "load" and "steam" in undo["items"]}
    if verdict and ph != "evasion":
        view["headline"], view["line"] = verdict["headline"], verdict["text"]
        view["verdict"] = {k: verdict[k] for k in ("sure", "bars", "word", "cause", "suspects", "cleared", "prove",
                                                   "first", "scope", "known_good")}
        view["fixes"] = suggest(verdict, parts, saves, off, updates, auto, here, set(copies))
    return view


# ----------------------------------------------------------------- the written report

ICON = {"updated": "✅", "unchanged": "✅", "staged": "⏳", "error": "⚠️",
        "rolled_back": "↩️", "available": "⬆️", "unchecked": "❔",
        "ok": "✅", "warn": "⚠️", "fail": "⚠️", "unknown": "❔"}
WIDTH = 31


def bar(title):
    t = f"── {title} "
    return t + "─" * max(3, WIDTH - len(t))


def change_text(x):
    s, o, n = x["status"], x.get("old"), x.get("new")
    if s == "unchanged":
        return "no change"
    if s == "unchecked":
        return f"{o} · not checked" if o else "not checked"
    if s == "rolled_back":
        return f"kept on {o}"
    if s == "available":
        if o and n:
            return f"{o} → {n}"
        return f"update available: {n}" if n else "update available"
    if s == "error":
        return o or "see issues"
    if s == "staged" and not n:
        return f"{o} → update downloaded" if o else "update downloaded"
    if o and n:
        return f"{o} → {n}"
    return "updated"


def rows_block(rows):
    if not rows:
        return []
    w = min(16, max(len(x["name"]) for x in rows))
    out = []
    for x in rows:
        out.append(f"{ICON.get(x['status'], '•')} {x['name']:<{w}}  {change_text(x)}")
        if x.get("note"):
            out.append(f"   {x['note']}")
    return out


def unchecked_block(rows):
    """Things with no answer, one line per reason (the store being down hits most plugins)."""
    reasons = {}
    for x in rows:
        if x["status"] == "unchecked":
            reasons.setdefault(x.get("note") or "No reason given", []).append(x["name"])
    out = []
    for note, names in reasons.items():
        out += [f"❔ Not checked: {', '.join(names)}", f"   {note}"]
    return out


def plugin_groups(rows):
    """Plugins from the Decky store and from GitHub are shown apart."""
    store = [x for x in rows if x.get("source") in ("store", "other", None)]
    # Upkeep's own panel has its line under SYSTEM, so here it only shows when something is wrong with it.
    rest = [x for x in rows if x not in store and not (x.get("source") == "upkeep" and x["status"] == "unchanged")]
    return [("DECKY STORE PLUGINS", store), ("GITHUB PLUGINS", rest)]


def render_text(r):
    n = len(r["issues"])
    good = "✅ Selected updates installed and working" if r.get("partial") else "✅ Everything updated and working"
    if not any(x.get("status") == "updated" for x in r["system"] + r["plugins"] + r["flatpaks"]):
        good = "✅ Nothing new to install, and everything works"
    L = [f"UPKEEP REPORT · {fmt_time(r['generated'])}",
         good if n == 0 else f"⚠️ {n} issue{'s need' if n > 1 else ' needs'} a look"]

    if r["issues"]:
        L += ["", bar("ISSUES")]
        for i in r["issues"]:
            L += [f"⚠️ {i['name']}", f"   {i['problem']}"]
            if i.get("reason"):
                L.append(f"   Reason: {i['reason']}")
            if i.get("action"):
                L.append(f"   ↩️ {i['action']}")
                if i.get("action_detail"):
                    L.append(f"      {i['action_detail']}")
            if i.get("hint"):
                L.append(f"   {i['hint']}")

    L += ["", bar("SYSTEM")] + rows_block(r["system"])

    for title, rows in plugin_groups(r["plugins"]):
        if not rows and title.startswith("GITHUB"):
            continue
        changed = [p for p in rows if p["status"] != "unchanged"]
        same = len(rows) - len(changed)
        L += ["", bar(title)] + rows_block([p for p in changed if p["status"] != "unchecked"])
        L += unchecked_block(changed)
        if same:
            L.append(f"   {'All ' if not changed and same > 1 else ''}{plural(same, 'plugin')} already up to date")
        elif not rows:
            L.append("   No plugins installed")

    L += ["", bar("FLATPAKS")] + rows_block(r["flatpaks"])
    if not r["flatpaks"]:
        L.append("   No app updates")
    ru = r.get("runtimes_updated", 0)
    if ru:
        L.append(f"   + {plural(ru, 'shared part')} that apps run on, updated")

    if r["health"]:
        L += ["", bar("HEALTH CHECK")]
        L += [f"{ICON.get(h.get('state'), '✅' if h.get('ok') else '⚠️')} {h['text']}" for h in r["health"]]
        if r.get("health_checked"):
            L.append(f"   Checked {fmt_time(r['health_checked'])}")
    return "\n".join(L) + "\n"


def write_report(ctx, r):
    txt = render_text(r)
    write_json(ctx.latest_json, r, ctx)
    stamp = dt.datetime.fromisoformat(r["generated"]).strftime("%Y-%m-%d_%H%M")
    for path in (ctx.latest_txt, os.path.join(ctx.reports, f"{stamp}.txt")):
        write_text(path, txt, ctx)
    print(txt, flush=True)


def render_check(r):
    groups = [("SYSTEM", r["system"])] + plugin_groups(r["plugins"]) + [("FLATPAKS", r["flatpaks"])]
    count = sum(1 for _, rows in groups for x in rows if x["status"] in ("available", "staged"))
    count += 1 if r.get("runtimes_updated") else 0
    unchecked = sum(1 for _, rows in groups for x in rows if x["status"] == "unchecked")
    L = [f"UPDATE CHECK · {fmt_time(r['generated'])}",
         f"⬆️ {plural(count, 'update')} available" if count
         else "No updates found" if unchecked else "✅ Everything is up to date"]
    if unchecked:
        L.append(f"❔ {unchecked} not checked")
    for i in r["issues"]:
        L += ["", f"⚠️ {i['name']}: {i['problem']}"]
        if i.get("reason"):
            L.append(f"   Reason: {i['reason']}")
    for title, rows in groups:
        if not rows and title.startswith("GITHUB"):
            continue
        avail = [x for x in rows if x["status"] in ("available", "staged", "error")]
        unknown = unchecked_block(rows)
        L += ["", bar(title)] + (rows_block(avail) + unknown or ["   Up to date"])
        same = sum(1 for x in rows if x["status"] == "unchanged")
        if same and (avail or unknown):
            L.append(f"   {same} already up to date")
        if title == "FLATPAKS" and r.get("runtimes_updated"):
            L.append(f"   + {plural(r['runtimes_updated'], 'shared part')} that apps run on, to update")
    if count:
        L += ["", "Nothing was changed. Use Update now to install."]
    return "\n".join(L) + "\n"


def write_check(ctx, r):
    write_json(ctx.check_json, r, ctx)
    txt = render_check(r)
    write_text(os.path.join(ctx.base, "check.txt"), txt, ctx)
    print(txt, flush=True)


def reset_health(r):
    """Clear the last health check's results before re-checking."""
    r["issues"] = [i for i in r["issues"] if i.get("phase") != "health"]
    r["plugins"] = [p for p in r["plugins"] if not p.get("health_only")]
    for p in r["plugins"]:
        if "prev_status" in p:
            p["status"] = p.pop("prev_status")
    r["health"] = []


def add_health(r, got, view, did=None):
    """Put what the checks found into the report. did: what Upkeep did about it already."""
    r["health_checked"] = now_iso()
    if did:
        r["health"].append({"ok": True, "state": "warn", "text": did})
    for c in got["checks"]:
        r["health"].append({"ok": c["state"] == "ok", "state": c["state"], "text": f"{c['name']}: {c['text']}"})
    for f in got["failures"]:
        d = f["key"][7:] if f["key"].startswith("plugin:") else None
        for p in r["plugins"]:
            if d and p.get("dir") == d and p["status"] != "error":
                p["prev_status"], p["status"] = p["status"], "error"
        add_issue(r, f["name"], f["text"], view["headline"] if view["verdict"] and view["verdict"]["sure"] else None,
                  log_text="\n".join(f"{e['time'][11:19]} {e['text']}" for e in f["events"]) or None, phase="health",
                  hint=(view["fixes"][0]["title"] + ": open Upkeep to do it.") if view["fixes"] else None)


# ----------------------------------------------------------------- looking, and remembering

def scan(ctx, state, why, keep=True):
    """Check everything, work out the cause of anything broken, remember it, and write what the screens show.
    Changes nothing on the PC. keep: make a save point if it all works. Returns (what was found, the view)."""
    got = look(ctx, state)
    history = read_history(ctx)
    parts = got["parts"]
    reported = reported_failures(state, parts)
    fails = got["failures"] + reported
    good_before = next((h for h in history if h["state"] == "good"), None)

    # When each trouble was first seen. What changed after that can't have caused it.
    seen = state.get("first_seen") or {}
    state["first_seen"] = {f["key"]: min([seen.get(f["key"], got["time"])] + [epoch(e["time"]) for e in f["events"]])
                           for f in fails}
    first = min(state["first_seen"].values(), default=got["time"])
    good = is_good(got, reported)
    proof = learn(state, history, got) if good else None
    if proof:
        state["proof"] = proof
    learned = {tuple(k.split("|", 1)) for k, how in (state.get("pairs") or {}).items() if how == "crash" and "|" in k}
    verdict = diagnose(fails, parts, good_before["parts"] if good_before else None, first, known_pairs(state), learned)

    # Messages printed while nothing changed since it last worked are normal here. So is everything on the
    # very first look, when there is nothing to compare with yet.
    all_fine = state.pop("all_fine", None)
    if all_fine or not fails and (not history or good_before and not compare(good_before["parts"], parts)):
        said = [e["text"] for l in got["web"]["said"].values() for e in l] + [crash_reason(l) for l in got["crashed"].values()]
        # An error from Decky's own menu is only ever called normal by the owner, never by Upkeep itself:
        # it could just as well be a Steam and a Decky that don't fit.
        said += [e["text"] for e in got["web"]["menu"]] if all_fine else []
        state["known"] = list(dict.fromkeys((state.get("known") or []) + [message_key(t) for t in said]))[-300:]
        stay = [] if all_fine else [n for n in got["notes"] if n["key"] == "decky"]
        if got["notes"] != stay:
            got["notes"] = stay
            for p in got["plugins"].values():
                if p["state"] == "warn":
                    p.update(state="ok", text="Loaded")
            for c in got["checks"]:
                if c["id"] == "plugins" and c["state"] == "warn":
                    c.update(state="ok", text=f"All {len([p for p in got['plugins'].values() if p['state'] != 'off'])} loaded")
                if c["id"] == "menu" and c["state"] == "warn" and all_fine:
                    c.update(state="ok", text="Loaded")
            if all_fine and got["menu"] == "warn":
                got["menu"] = "ok"
            good = is_good(got, reported)

    entry = {"time": iso(got["time"]), "why": why, "state": "bad" if fails else "good" if good else "unsure",
             "parts": {k: {f: p[f] for f in ("name", "version", "id", "since")} for k, p in parts.items()},
             "off": got["off"], "scope": verdict["scope"] if verdict else None,
             "text": verdict["headline"] if verdict else "Everything works" if good else "Nothing wrong found",
             "fails": [{"key": f["key"], "text": f["text"], "events": f["events"]} for f in fails][:10]}
    last = history[0] if history else None
    if not last or last["state"] != entry["state"] or last["text"] != entry["text"] or compare(last["parts"], parts) \
            or last.get("off") != got["off"] or got["time"] - (epoch(last["time"]) or 0) > 86400:
        add_history(ctx, entry)
        history.insert(0, entry)
    if good and keep:
        try:
            make_save(ctx, "Everything worked", good=True)
        except (OSError, RuntimeError) as e:
            log(f"No save point: {e}")
    view = make_view(ctx, state, got, verdict, history, why)
    write_json(ctx.status_json, view, ctx)
    save_state(ctx, state)
    return got, view


def settle(ctx, seconds=SETTLE + 15, limit=300, for_steam=False):
    """Wait until Steam and Decky have been up long enough for a check to mean something. Without a Steam
    there is little to wait for, unless for_steam: then it may be about to start."""
    end = time.time() + limit
    while time.time() < end:
        session = steam_session(processes())
        start = max(session["since"] if session else 0, decky_started_ts() or 0)
        age = time.time() - start
        if age >= seconds and (session or not for_steam) or not session and not for_steam and age > 30:
            return
        time.sleep(min(10, max(1, seconds - age)))


def keep_watch(ctx, state, why, text):
    """A change was just made. Say so, watch for about a minute, then look again."""
    state["watch"] = {"from": now_iso(), "until": iso(time.time() + SETTLE + 15), "text": text}
    scan(ctx, state, why, keep=False)
    prog("health", state="working", detail="Watching for a minute")
    settle(ctx)
    state["watch"] = None
    return scan(ctx, state, why)


# ----------------------------------------------------------------- the rescue screen

def parse_shortcuts(data):
    """Steam's list of things added to the library by hand (shortcuts.vdf, a binary format)."""
    def text(i):
        end = data.index(b"\0", i)
        return data[i:end].decode("utf-8", "replace"), end + 1

    def group(i):
        out = {}
        while True:
            kind, i = data[i], i + 1
            if kind == 8:
                return out, i
            key, i = text(i)
            key = key.lower()
            if kind == 0:
                out[key], i = group(i)
            elif kind == 1:
                out[key], i = text(i)
            elif kind == 2:
                out[key], i = struct.unpack_from("<I", data, i)[0], i + 4
            elif kind == 7:
                out[key], i = struct.unpack_from("<Q", data, i)[0], i + 8
            else:
                raise ValueError("unknown kind of value")

    try:
        return [v for v in group(0)[0].get("shortcuts", {}).values() if isinstance(v, dict)]
    except (ValueError, IndexError, struct.error, RecursionError):
        return []


def rescue_entry(ctx):
    """The rescue screen's number in the Steam library, or None if it hasn't been added."""
    root = os.path.join(ctx.steam, "userdata")
    for who in os.listdir(root) if os.path.isdir(root) else []:
        try:
            found = parse_shortcuts(read_bytes(os.path.join(root, who, "config", "shortcuts.vdf"), 5_000_000, ctx))
        except OSError:
            continue
        for s in found:
            if "upkeep-rescue" in f"{s.get('exe')} {s.get('launchoptions')}" and s.get("appid"):
                return (s["appid"] << 32) | 0x02000000
    return None


def steam_js(expression, timeout=8):
    """Run one line of JavaScript in Steam's own window, through the debug port on this PC that Decky needs
    switched on. Only ever called with fixed text from this file."""
    tabs = json.loads(http_get(STEAM_DEBUG, timeout=timeout))
    url = next(t["webSocketDebuggerUrl"] for t in tabs if t.get("title") == "SharedJSContext")
    host, _, path = url.split("://", 1)[1].partition("/")
    name, _, port = host.partition(":")
    with socket.create_connection((name, int(port or 80)), timeout=timeout) as s:
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        f = s.makefile("rb")
        if b" 101 " not in f.readline():
            raise RuntimeError("Steam's debug port refused")
        while f.readline().strip():
            pass
        body = json.dumps({"id": 1, "method": "Runtime.evaluate",
                           "params": {"expression": expression, "awaitPromise": True, "returnByValue": True}}).encode()
        mask = os.urandom(4)
        size = bytes([0x80 | len(body)]) if len(body) < 126 else b"\xfe" + struct.pack(">H", len(body))
        s.sendall(b"\x81" + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(body)))
        while True:
            message = b""
            while True:
                first, n = f.read(2)
                n &= 0x7F
                n = struct.unpack(">H", f.read(2))[0] if n == 126 else struct.unpack(">Q", f.read(8))[0] if n == 127 else n
                message += f.read(n)
                if first & 0x80:
                    break
            got = json.loads(message)
            if got.get("id") == 1:
                return got.get("result", {}).get("result", {}).get("value")


def offer_rescue(ctx, state, got):
    """Decky's menu is dead, so nobody can open Upkeep's panel: open the rescue screen on the TV instead.
    Once per Steam session, and never over a game."""
    dead = any(f["kind"] in ("menu", "service") for f in got["failures"])
    if not dead or not got["session"] or not yes(ctx.conf["RESCUE_SCREEN"]):
        return
    this = int(got["session"]["since"])
    entry = rescue_entry(ctx)
    if not entry or abs((state.get("rescued") or 0) - this) <= 4 or game_running(anywhere=True) \
            or sh(["pgrep", "-f", "gamescope-session"])[0] != 0:
        return
    state["rescued"] = this
    save_state(ctx, state)
    log("Decky's menu is down - opening the rescue screen.")
    try:
        steam_js(f'SteamClient.Apps.RunGame("{int(entry)}", "", -1, 100)')
    except Exception as e:
        log(f"Couldn't open the rescue screen: {e}")


# ----------------------------------------------------------------- putting things back

def put_copies(ctx, s, keys):
    """Put Decky and plugins from save point `s` in place. Checks every copy before touching anything."""
    ready = []
    for k in keys:
        p = s.get("decky") if k == "decky" else (s.get("plugins") or {}).get(k[7:])
        if not p:
            raise RuntimeError(f"{item_name(k)} isn't in that save point")
        if k == "decky":
            path, what = kept_decky(ctx, p["item"]), "Decky"
        else:
            path, what = kept_tree(ctx, p["item"], "plugin", k[7:]), p["name"]
        if not path:
            raise RuntimeError(f"The saved copy of {what} is damaged or gone")
        ready.append((k, path, what))
    for k, path, what in ready:
        prog(k, state="working")
        if k == "decky":
            put_decky(ctx, path, s["decky"]["version"])
        else:
            open_staging(ctx)
            new = os.path.join(ctx.staging, "new")
            copy_tree(path, new)
            swap_plugin(ctx, k[7:], new)
        prog(k, state="done")


def put_steam_back(ctx, version):
    """Have Game Mode put a kept Steam version back: leave a note for the next start of Steam, close Steam,
    and wait. The script it runs is root's own and does nothing but this. Returns (ok, message)."""
    folder = kept_steam(ctx, version)
    if not folder:
        return False, f"The saved copy of Steam {version} isn't complete"
    if not can_restart_steam(ctx):
        return False, "Upkeep can only do this in Bazzite's Game Mode. The steps are on the Do it yourself page."
    hook = os.path.join(ctx.home, ".config", "environment.d", "98-upkeep-steam.conf")
    result_path = os.path.join(ctx.base, "steam-put-back.json")
    with as_user(ctx), contextlib.suppress(FileNotFoundError):
        os.unlink(result_path)
    write_text(hook, f"# Made by {APP_NAME}. Used once, then deleted by the script it names.\n"
                     'UPKEEP_CLIENTCMD="${STEAMCMD:-$CLIENTCMD}"\n'
                     f'STEAMCMD="{folder}/put-back.sh --session"\n', ctx)
    try:
        prog("steam", state="working", detail="Closing Steam")
        sh(user_cmd(ctx, ["steam", "-shutdown"]), timeout=60)
        end = time.time() + 180
        while os.path.exists(hook):
            if time.time() > end:
                return False, "Game Mode didn't restart Steam, so nothing was changed"
            time.sleep(2)
        prog("steam", detail="Putting the old version back")
        end = time.time() + 900
        while time.time() < end:
            session = steam_session(processes())
            if session and session["version"] == version:
                return True, f"Steam is back on {version}"
            done = read_json(result_path, None, ctx)
            if isinstance(done, dict) and done.get("ok") is False and session:
                return False, str(done.get("message") or "Steam didn't take the old version")[:200]
            time.sleep(3)
        return False, "Steam didn't come back in 15 minutes"
    finally:
        with as_user(ctx), contextlib.suppress(OSError):
            os.unlink(hook)


def result(ctx, action, ok, message):
    """What the panel shows when a job is done."""
    message = plain_paths(message)
    write_json(ctx.action_json, {"action": action, "ok": ok, "message": message, "time": now_iso()}, ctx)
    log(message)
    return ok


@contextlib.contextmanager
def job(ctx, kind, rows=(), wait=None):
    """One change at a time, with progress on the screens. rows: (key, name) of what will be worked on.
    wait: how many seconds to wait for a job that is already going, before giving up (Busy)."""
    global PROG
    with lock(wait), pinned_plugins(ctx):
        ensure_store(ctx)
        os.makedirs(os.path.dirname(ctx.hello_path), exist_ok=True)
        shutil.rmtree(os.path.join(ctx.store, "tmp"), ignore_errors=True)   # left by a job that was cut off
        finish_unfinished(ctx)
        import_old_copies(ctx)
        state = load_state(ctx)
        PROG = Progress(ctx, kind)
        for key, name in rows:
            PROG.add(key, name, "fix")
        if rows:
            PROG.add("health", "Check that it works", "health")
        try:
            yield state
        finally:
            PROG.finish()
            PROG = None


def game_open(ctx, action):
    if not game_running():
        return False
    result(ctx, action, False, "A game is open. Close it first, then try again.")
    return True


def item_name(key):
    """steam, decky or plugin:<folder>, the way a person would say it."""
    return key[7:] if key.startswith("plugin:") else key.capitalize()


def finish_restart(ctx, state):
    """A run that put new plugin versions in just as a game was opened left Decky alone. Restart it now,
    unless it has restarted since or a game is open again. Returns True if Decky was restarted."""
    due = epoch(state.get("restart_due"))
    if not due:
        return False
    did = False
    if (decky_started_ts() or 0) <= due:
        if game_running():
            return False
        log("Restarting Decky, so it loads the plugin versions that went in earlier.")
        restart_decky()
        decky_healthy()
        did = True
    state.pop("restart_due", None)
    return did


def finish(ctx, state, action, why, text, steam=False):
    """After a change: watch it, judge it, and say how it went."""
    got, view = keep_watch(ctx, state, why, text)
    prog("health", state="done" if not got["failures"] else "error")
    prune_saves(ctx, state)
    if got["failures"]:
        return result(ctx, action, False, f"{text}, but {view['broken'][0]['text'][0].lower()}{view['broken'][0]['text'][1:]}")
    return result(ctx, action, True, f"{text}. It works." if view["phase"] == "clear" else f"{text}.")


# ----------------------------------------------------------------- commands that change something

ITEM = re.compile(r"steam|decky|plugin:(?!\.)[^/\0\n]{1,120}")


def cmd_load(ctx, ident, keys):
    """Go back to a save point: everything in it, or just the items named."""
    with job(ctx, "load") as state:
        saves = all_saves(ctx)
        s = next((x for x in saves if x["good"]), None) if ident == "last" else get_save(ctx, ident)
        if not s:
            return result(ctx, "load", False, "That save point doesn't exist any more")
        parts = parts_now(ctx, steam_session(processes()))
        here = here_now(ctx, saves, parts)
        have = {i["key"]: i for i in view_saves(ctx, [s], here, parts)[0]["items"]}
        wrong = [k for k in keys if k not in have]
        if wrong:
            return result(ctx, "load", False, f"{item_name(wrong[0])} isn't in that save point")
        gone = [have[k] for k in keys if not have[k]["have"]]
        if gone:   # asked for by name: never quietly go back to less than was asked for
            what = f"{gone[0]['name']} {gone[0]['version'] or ''}".strip()
            return result(ctx, "load", False, f"The copy of {what} is gone, so nothing was changed")
        # "Everything" leaves out Upkeep's own panel, and plugins that were uninstalled since.
        chosen = keys or [k for k in have if k != f"plugin:{UPKEEP_FOLDER}" and not have[k].get("gone")]
        todo = [k for k in chosen if not have[k]["same"] and have[k]["have"]]
        if not todo:
            return result(ctx, "load", True, "Everything in it is already the way it is now")
        steam_to = have["steam"]["version"] if "steam" in todo else None
        if steam_to and not can_restart_steam(ctx):
            if keys or todo == ["steam"]:
                return result(ctx, "load", False, "Upkeep can only put Steam back in Bazzite's Game Mode. "
                                                  "The steps for this PC are on the Do it yourself page.")
            todo.remove("steam")
            steam_to = None
        if steam_to or "decky" in todo:
            # One of the two moves: what comes out must not be a pair that is known to crash. While a Steam
            # update waits for a restart there are two Steams to fit, the one running and the one to come.
            decky_to = have["decky"]["version"] if "decky" in todo else parts["decky"]["version"]
            steams = [steam_to] if steam_to else list(dict.fromkeys((parts["steam"]["version"], steam_version(ctx))))
            bad = crash_with(known_pairs(state), steams, decky_to)
            if bad:
                return result(ctx, "load", False, f"Decky {decky_to} doesn't start on Steam {bad}. Go back to both together.")
        if game_open(ctx, "load"):
            return False
        names = [f"{have[k]['name']} {have[k]['version'] or ''}".strip() for k in todo]
        what = join_words(names) if len(names) < 4 else plural(len(names), "item")
        for k in sorted(todo, key=lambda k: k == "steam"):
            PROG.add(k, have[k]["name"], "fix")
        PROG.add("health", "Check that it works", "health")
        try:
            before = make_save(ctx, f"Before going back to {what}")
        except (OSError, RuntimeError) as e:
            return result(ctx, "load", False, f"{e}. Nothing was changed.")
        if game_open(ctx, "load"):   # copying can take a while, and Decky restarts next
            return False
        copies = [k for k in todo if k != "steam"]
        try:
            put_copies(ctx, s, copies)
            problem = None
        except (OSError, RuntimeError) as e:
            problem = str(e)[:150]
        if copies and not problem:
            restart_decky()
            if not decky_healthy() and "decky" in copies:
                problem = f"Decky {have['decky']['version']} didn't start"
        if problem:
            undo_copies(ctx, before, copies)
            scan(ctx, state, "after a failed try")
            return result(ctx, "load", False, f"{problem}, so everything was left as it was")
        # Only what the copy from before can bring back: a plugin that wasn't installed then isn't in it.
        there = ["steam"] * bool(before["steam"]) + ["decky"] * bool(before["decky"]) + [f"plugin:{d}" for d in before["plugins"]]
        remembered = ("undo", "decky_skip", "decky_skip_why", "plugin_skip")
        was = {k: json.loads(json.dumps(state[k])) for k in remembered if k in state}
        state["undo"] = {"do": "load", "save": before["id"], "items": [k for k in todo if k in there], "time": now_iso(),
                         "text": f"Went back to {what}"}
        remember_left(ctx, state, parts, todo, have)
        save_state(ctx, state)   # before Steam closes, so the way back is on disk whatever happens next
        if steam_to:
            if game_running():   # closing Steam would close the game with it
                ok, message = False, "A game was opened meanwhile"
            else:
                ok, message = put_steam_back(ctx, steam_to)
            prog("steam", state="done" if ok else "error", detail=None if ok else message)
            if not ok and steam_version(ctx) != steam_to:
                # Steam stayed as it was, so what went in with it comes back out: the Decky that was put in
                # belongs to the other Steam, and the two that are left might not fit.
                if copies:
                    undo_copies(ctx, before, copies)
                for k in remembered:
                    state.pop(k, None)
                state.update(was)
                scan(ctx, state, "after a failed try")
                return result(ctx, "load", False, f"{message.rstrip('.')}. Everything else was put back the way it was."
                              if copies else message)
            if not ok:   # the saved Steam is in, it just hasn't shown up
                scan(ctx, state, "after a failed try")
                return result(ctx, "load", False, f"{message}. The saved versions are in. Restart the PC if Steam "
                                                  "doesn't come back.")
        return finish(ctx, state, "load", f"after going back to {what}", f"Went back to {what}")


def undo_copies(ctx, before, keys):
    """Something went wrong halfway: put every one of these back as it was."""
    for k in keys:
        try:
            put_copies(ctx, before, [k])
        except (OSError, RuntimeError, KeyError, TypeError) as e:
            log(f"Couldn't restore {k}: {e}")
    restart_decky()
    decky_healthy()


def remember_left(ctx, state, parts, todo, have):
    """Don't let the next update bring straight back what was just left."""
    if "decky" in todo and is_newer(parts["decky"]["version"], have["decky"]["version"]):
        hold_decky(state, "v" + parts["decky"]["version"])
    skips = state.setdefault("plugin_skip", {})
    for k in todo:
        if k.startswith("plugin:") and k in parts:
            skips[k[7:]] = parts[k]["version"]


def cmd_undo(ctx):
    undo = undo_of(load_state(ctx))
    if not undo:
        return result(ctx, "undo", False, "There is nothing to undo")
    if undo.get("do") == "load":
        return cmd_load(ctx, undo["save"], undo["items"])
    return cmd_switch(ctx, undo.get("items") or [], undo.get("do") == "on")


def cmd_save(ctx):
    with job(ctx, "save") as state:
        try:
            s = make_save(ctx, "Saved by you", kind="yours")
        except (OSError, RuntimeError) as e:
            return result(ctx, "save", False, f"{e}. Nothing was saved.")
        scan(ctx, state, "after saving", keep=False)
        prune_saves(ctx, state)
        return result(ctx, "save", True, "Saved" if not s["notes"] else f"Saved. {s['notes'][0]}")


def cmd_switch(ctx, keys, on):
    """Turn plugins on or off."""
    word = "on" if on else "off"
    with job(ctx, "switch") as state:
        pls = [p for p in installed_plugins(ctx) if f"plugin:{p['dir']}" in keys]
        if any(is_upkeep(p) for p in pls) and not on:
            return result(ctx, word, False, "Upkeep can't turn itself off. Use Decky's own settings for that.")
        off = switched_off(ctx)
        pls = [p for p in pls if (p["name"] in off) == on]
        if not pls:
            return result(ctx, word, True, f"Already {word}")
        if game_open(ctx, word):
            return False
        names = join_words([p["name"] for p in pls])
        for p in pls:
            PROG.add(f"plugin:{p['dir']}", p["name"], "fix", state="working")
        PROG.add("health", "Check that it works", "health")
        sh(["systemctl", "stop", DECKY_SERVICE], timeout=120)
        try:
            switch_plugins(ctx, [p["name"] for p in pls], on)
            problem = None
        except (OSError, RuntimeError) as e:
            problem = str(e)
        restart_decky()
        decky_healthy()
        if problem:
            return result(ctx, word, False, problem)
        for p in pls:
            prog(f"plugin:{p['dir']}", state="done")
        state["undo"] = {"do": "off" if on else "on", "items": [f"plugin:{p['dir']}" for p in pls], "time": now_iso(),
                         "text": f"Turned {names} {word}"}
        return finish(ctx, state, word, f"after turning {names} {word}", f"Turned {names} {word}")


def cmd_restart(ctx):
    with job(ctx, "restart", [("decky", "Decky")]) as state:
        if game_open(ctx, "restart"):
            return False
        prog("decky", state="working", detail="Restarting")
        restart_decky()
        ok = decky_healthy()
        prog("decky", state="done" if ok else "error")
        return finish(ctx, state, "restart", "after restarting Decky", "Restarted Decky")


def cmd_repair(ctx):
    """A fresh copy of the Decky version that is installed now."""
    with job(ctx, "repair", [("decky", "Decky")]) as state:
        if game_open(ctx, "repair"):
            return False
        prog("decky", state="working", detail="Getting a fresh copy")
        ok, message = repair_decky(ctx, stop=game_running)
        prog("decky", state="done" if ok else "error")
        if not ok:
            scan(ctx, state, "after a failed repair")
            return result(ctx, "repair", False, message)
        return finish(ctx, state, "repair", "after putting a fresh copy of Decky in", message)


def cmd_rollback_info(ctx):
    """What rollback-decky would do, as JSON."""
    state, target = load_state(ctx), rollback_target(ctx)
    cur = decky_version(ctx)
    fits = None
    if target:
        crash = crash_with(known_pairs(state), steam_both(ctx), target["version"])
        fits = "crash" if crash else known_pairs(state).get((steam_version(ctx), plain_version(target["version"])))
    print(json.dumps({"current": cur, "held": state.get("decky_skip"), "fits": fits,
                      "target": {k: target.get(k) for k in ("version", "source")} if target else None}))


def cmd_rollback_decky(ctx):
    """Go back one Decky version, with or without a save point that holds it."""
    with job(ctx, "rollback", [("decky", "Decky")]) as state:
        cur, target = decky_version(ctx), rollback_target(ctx)
        if not cur or not os.path.isfile(ctx.loader_bin):
            return result(ctx, "rollback", False, "Couldn't find Decky, so there is nothing to go back from")
        if not target:
            return result(ctx, "rollback", False, "There is no older Decky to go back to")
        old = target["version"]
        if crash_with(known_pairs(state), steam_both(ctx), old):
            return result(ctx, "rollback", False, f"Decky {old} doesn't start on the Steam you have. Go back to a "
                                                  "save point with both instead.")
        if game_open(ctx, "rollback"):
            return False
        before = None
        try:
            before = make_save(ctx, f"Before going back to Decky {old}")
            prog("decky", state="working", detail="Getting the old version")
            name = target.get("name") or fetch_decky(ctx, *target["release"], lambda p: prog("decky", percent=p))
            path = kept_decky(ctx, name)
            if not path:
                raise RuntimeError("The saved copy of Decky is damaged")
            if game_running():   # the save point and the download took a while
                raise RuntimeError("A game was opened meanwhile")
            put_decky(ctx, path, old)
            restart_decky()
            problem = None if decky_healthy() else f"Decky {old} didn't start"
        except Exception as e:
            problem = str(e)[:150]
        prog("decky", state="error" if problem else "done")
        if problem:
            if before and decky_version(ctx) != cur:
                undo_copies(ctx, before, ["decky"])
            scan(ctx, state, "after a failed try")
            return result(ctx, "rollback", False, f"{problem}, so Decky {cur} was kept")
        hold_decky(state, cur)
        state["undo"] = {"do": "load", "save": before["id"], "items": ["decky"], "time": now_iso(),
                         "text": f"Went back to Decky {old}"}
        return finish(ctx, state, "rollback", f"after going back to Decky {old}", f"Went back to Decky {old} from {cur}")


def cmd_steam_hold(ctx, on):
    """Keep Steam on this version, or let it update itself again."""
    word = "hold-steam" if on else "release-steam"
    with job(ctx, "hold") as state:
        hold, path = steam_hold(ctx), os.path.join(ctx.steam, "steam.cfg")
        if on and not hold["held"]:
            if os.path.lexists(path):
                return result(ctx, word, False, "Steam already has a settings file of its own in that place "
                                                "(steam.cfg), so Upkeep left it alone")
            write_text(path, STEAM_HOLD, ctx)
            message = "Steam stays on this version from now on. It also gets no security fixes, so don't keep this forever."
        elif not on and hold["held"]:
            if not hold["ours"]:
                return result(ctx, word, False, "The file that holds Steam back (steam.cfg) has other settings in it "
                                                "too, so Upkeep left it alone. The steps are on the Do it yourself page.")
            with as_user(ctx):
                os.unlink(path)
            message = "Steam updates itself again the next time it starts. Update Decky right after that."
        else:
            return result(ctx, word, True, "Already set that way")
        scan(ctx, state, "after changing Steam's updates")
        return result(ctx, word, True, message)


def cmd_report(ctx, keys):
    """The owner says these don't work (none = everything works again)."""
    with job(ctx, "report") as state:
        there = {f"plugin:{p['dir']}" for p in installed_plugins(ctx)} | {"other"}
        asked, keys = bool(keys), sorted({k for k in keys if k in there})
        if asked and not keys:   # never turn "this is broken" into "everything works"
            return result(ctx, "report", False, "That plugin isn't installed any more")
        state["reported"] = {"keys": keys, "time": now_iso()} if keys else None
        state["all_fine"] = not keys   # what is printed now is normal, then
        _, view = scan(ctx, state, "you said something isn't working" if keys else "you said it works")
        return result(ctx, "report", True, "Looked again" if keys else "Noted: everything works")


def cmd_fix(ctx, keys):
    """Run the owner's own script that puts their changes to a plugin back."""
    with job(ctx, "fix") as state:
        pls = [p for p in installed_plugins(ctx) if f"plugin:{p['dir']}" in keys and named(p, fix_scripts(ctx.conf))]
        if not pls:
            return result(ctx, "fix", False, "No script of yours is set up for that plugin (FIX_SCRIPTS in /etc/upkeep.conf)")
        if game_open(ctx, "fix"):   # Decky restarts afterwards
            return False
        done = put_fix_back(ctx, pls[0])
        restart_decky()
        decky_healthy()
        scan(ctx, state, f"after putting your changes to {pls[0]['name']} back")
        return result(ctx, "fix", done[0], f"{pls[0]['name']}: {done[1]}")


# ----------------------------------------------------------------- updating and checking

def read_report(ctx):
    """The latest report, to add to it. It sits in the user's folder, so only take it if it has the right shape."""
    r, new = read_json(ctx.latest_json, None, ctx), new_report()
    lists = ("issues", "system", "plugins", "flatpaks", "health")
    if not isinstance(r, dict) or any(not isinstance(r.get(k), list) or any(not isinstance(x, dict) for x in r[k])
                                      for k in lists) or epoch(r.get("generated")) is None:
        return new
    for k in ("system", "plugins", "flatpaks"):
        r[k] = [x for x in r[k] if isinstance(x.get("name"), str) and x.get("status") in ICON]
    r["issues"] = [x for x in r["issues"] if isinstance(x.get("name"), str) and x.get("problem")]
    return dict(new, **r)


def wake_decky(ctx):
    """Decky's service isn't running: restart it, and if that doesn't help put a fresh copy of the SAME
    version in. Never while a game is open. Returns what was done, or None."""
    if decky_healthy():
        return None
    if game_running(anywhere=True):
        return "Decky isn't running. Left alone, because a game is open"
    restart_decky()
    if decky_healthy():
        return "Decky wasn't running, so Upkeep restarted it"
    return f"Decky didn't start. {repair_decky(ctx)[1]}"


def put_failed_back(ctx, state, r, before, updated, got, view):
    """A plugin that its own update broke goes back by itself, but only when it clearly is the cause: Steam
    and Decky didn't change, and nothing else fails. Returns (got, view) after another look."""
    v = view["verdict"]
    key = v["cause"] if v and v["sure"] and v["bars"] >= 4 and v["scope"] == "one" else None
    d = (key or "")[7:]
    if not (key or "").startswith("plugin:") or d not in updated or not before or game_running():
        return got, view
    x = next(p for p in r["plugins"] if p.get("dir") == d)
    broke = next((f for f in got["failures"] if f["key"] == key), None)
    log(f"{x['name']} broke through its update - putting the previous version back.")
    try:
        put_copies(ctx, before, [key])
    except (OSError, RuntimeError) as e:
        add_issue(r, x["name"], "Stopped working after its update", str(e)[:90],
                  hint="Open Upkeep to go back to the version you had.")
        return got, view
    state.setdefault("plugin_skip", {})[d] = updated[d]["new"]
    restart_decky()
    decky_healthy()
    got, view = keep_watch(ctx, state, f"after putting {x['name']} back", f"Put {x['name']} {updated[d]['old']} back")
    x.update(status="rolled_back", old=updated[d]["old"], new=updated[d]["new"])
    still = any(f["key"] == key for f in got["failures"])
    add_issue(r, x["name"], "Stopped working after its update", broke["text"] if broke else None,
              "Put the previous version back", f"({updated[d]['new']} → {updated[d]['old']})",
              log_text="\n".join(e["text"] for e in broke["events"]) if broke else None,
              hint="The old version has the same trouble." if still else None)
    return got, view


def run_text(r, left):
    """One line about a run, for the message on the screens."""
    done = [x["name"] for part in ("system", "plugins", "flatpaks") for x in r[part] if x["status"] in ("updated", "staged")]
    count = len(done) + (1 if r.get("runtimes_updated") else 0)
    said = [f"Updated {join_words(done)}" if 0 < count == len(done) < 4 else f"Installed {plural(count, 'update')}" if count
            else "Nothing new to install" if not r["issues"] else "Nothing was installed"]
    if any(x["status"] == "staged" for x in r["system"]):
        said.append("Restart the PC to finish the system update")
    if left:
        said.append(left)
    if r["issues"]:
        said.append(f"{r['issues'][0]['name']}: {r['issues'][0]['problem']}" if len(r["issues"]) == 1
                    else f"{plural(len(r['issues']), 'thing')} to look at")
    elif count:
        said.append("Everything works")
    return ". ".join(s.rstrip(".") for s in said) + "."


def back_to_sleep(watcher, started, game_ok=False):
    """The nightly timer woke the PC for a run. Put it back to sleep, unless anything says somebody is there.
    game_ok: a game was open when the PC was put to sleep, so it being open says nothing."""
    if watcher.anybody():
        return log("Somebody is using the PC, so it stays on.")
    if time.time() - started > 3 * 3600:
        return log("The run took hours, so the PC stays on.")
    if not game_ok and game_running(anywhere=True):
        return log("A game was opened, so the PC stays on.")
    log("Woke up just for this - going back to sleep.")
    sh(["systemctl", "suspend"])


def cmd_run(ctx, manual, only=None):
    """only: the things the user picked in the panel (see Selection). Picking
    something by name installs it even if its UPDATE_* switch is off."""
    conf = ctx.conf
    sel = Selection(only)
    started = time.time()
    # Did the nightly timer wake a sleeping PC for this run? Then the PC goes back to sleep afterwards, unless
    # somebody turns out to be there. From here on, a controller or key being pressed counts as somebody.
    woke = not manual and yes(conf["SLEEP_AFTER_WAKE"]) and woke_for_this(started)
    watcher = Presence() if woke else None
    if woke and game_running(anywhere=True):
        # The PC was put to sleep with a game open. Nothing is updated under a game, so leave it all exactly
        # as it was: give somebody three minutes to show they are there, then go back to sleep.
        log("The PC was asleep with a game open - skipping until next run.")
        time.sleep(max(0, 180 - (time.time() - started)))
        return back_to_sleep(watcher, started, game_ok=True)
    if not manual and not wait_for_idle(min(conf_int(conf, "GAME_WAIT_HOURS", 0), 6)):
        log("A game stayed open the whole time - skipping until next run.")
        return
    with job(ctx, "update") as state:
        wait_for_network()
        r = new_report()
        if not sel.all:
            r["partial"] = True

        booted = system_version(ctx)
        if state.get("distro") != ctx.distro:   # first run, or distro changed
            state["booted_version"] = booted
            state["distro"] = ctx.distro
        state.setdefault("booted_version", booted)

        do_system = sel.system() and (not sel.all or yes(conf["UPDATE_SYSTEM"]))
        do_flatpaks = sel.any_flatpaks() and (not sel.all or yes(conf["UPDATE_FLATPAKS"]))
        do_decky = sel.decky() and (not sel.all or yes(conf["UPDATE_DECKY"]))
        do_plugins = sel.any_plugins() and (not sel.all or yes(conf["UPDATE_PLUGINS"]))

        if do_system:
            PROG.add("system", ctx.os_name, "system")
        if do_flatpaks:
            PROG.add("flatpaks", "Flatpak apps", "flatpaks")
        if do_decky:
            PROG.add("decky", "Decky", "decky")
        if do_plugins:
            PROG.add("plugins", "Decky plugins", "plugins")
        PROG.add("health", "Health check", "health")

        # Both need Decky to restart, which reloads Steam's menus: not over a game, and not without a way back.
        left, before = None, None
        if (do_decky or do_plugins) and game_running():
            left = "Decky and plugins were left for later, because a game is open"
        elif do_decky or do_plugins:
            try:
                before = make_save(ctx, "Before an update")
            except (OSError, RuntimeError) as e:
                left = "Decky and plugins weren't updated"
                add_issue(r, "Save point", left, str(e)[:120],
                          hint="Upkeep only changes them when it can put them back.")
        if left:
            for key, on in (("decky", do_decky), ("plugins", do_plugins)):
                if on:
                    prog(key, state="skipped", detail="Left for later")
            do_decky = do_plugins = False

        if do_system:
            update_system(ctx, r)
        else:
            r["system"].append(row(ctx.os_name, booted))
        if do_flatpaks:
            update_flatpaks(ctx, r, sel)
        changed = update_decky(ctx, r, do_decky, state, forced=not sel.all and sel.decky())
        gh = GitHub()
        check_self(r, gh)
        updated = update_plugins(ctx, r, sel if do_plugins else None, gh)

        write_waiting(ctx, r, sel)
        prog("health", state="working", detail="Checking Decky and plugins")
        caught_up = False
        if updated and game_running():
            # A game was opened in the last moments. Restarting Decky would reload Steam's menus under it,
            # so that waits: for the next run, the next start of the PC, or "Restart Decky" in the panel.
            state["restart_due"] = now_iso()
            left = "New plugin versions are in. Decky loads them the next time it restarts, because a game was opened"
        elif updated:
            restart_decky()
            decky_healthy()
            state.pop("restart_due", None)
        else:
            caught_up = finish_restart(ctx, state)
        if updated and not state.get("restart_due") or changed or caught_up:
            got, view = keep_watch(ctx, state, "after an update", "The updates are in")
            got, view = put_failed_back(ctx, state, r, before, updated, got, view)
        else:
            got, view = scan(ctx, state, "after looking for updates")
        add_health(r, got, view, left)
        prog("health", state="done" if not got["failures"] else "error")
        save_state(ctx, state)
        write_report(ctx, r)
        prune_reports(ctx)
        prune_saves(ctx, state)
        if manual:
            result(ctx, "update", not r["issues"], run_text(r, left))
        offer_rescue(ctx, state, got)

    if woke:
        back_to_sleep(watcher, started)


def write_waiting(ctx, r, sel):
    """Bring the list of available updates up to date after a run, so the panel doesn't offer what is in."""
    old = read_json(ctx.check_json, None, ctx)
    old = old if isinstance(old, dict) and not sel.all else {}
    apps = [x for x in old.get("flatpaks") or [] if isinstance(x, dict) and x.get("key") not in sel.keys]
    write_json(ctx.check_json, dict(new_report(), kind="check", system=r["system"], plugins=r["plugins"], flatpaks=apps,
                                    runtimes_updated=0 if sel.runtimes() else old.get("runtimes_updated") or 0), ctx)


def cmd_boot(ctx):
    """A little after the PC starts: is everything up? Updates nothing, and never changes a version."""
    with job(ctx, "boot", wait=20 * 60) as state:
        r = read_report(ctx)
        booted = system_version(ctx)
        last = state.get("booted_version") if state.get("distro", ctx.distro) == ctx.distro else None
        state["distro"] = ctx.distro
        r["system"] = [x for x in r["system"] if x["name"] not in DISTRO_NAMES.values() or x["name"] == ctx.os_name]
        sysrow = next((x for x in r["system"] if x["name"] == ctx.os_name), None)
        if sysrow is None:
            sysrow = row(ctx.os_name, booted)
            r["system"].insert(0, sysrow)
        if last and booted and booted != last:
            sysrow.update(old=last, new=booted, status="updated", note=None)
        elif sysrow["status"] == "staged" and booted == sysrow.get("new"):
            sysrow.update(status="updated", note=None)
        if sysrow["status"] == "updated" and not sysrow.get("old"):
            sysrow["old"] = last
        state["booted_version"] = booted

        reset_health(r)
        did = wake_decky(ctx)
        finish_restart(ctx, state)
        settle(ctx)
        got, view = scan(ctx, state, "after the PC started")
        add_health(r, got, view, did)
        write_report(ctx, r)
        prune_saves(ctx, state)
        offer_rescue(ctx, state, got)


def cmd_scan(ctx, after_steam=False):
    """Look for problems now. after_steam: Steam or Decky just started (upkeep-watch.path and .service)."""
    if after_steam:
        time.sleep(20)   # a Steam that is about to make way for its new version still runs at first
        settle(ctx, SETTLE + 30, for_steam=True)
        if not steam_session(processes()):
            return
    with job(ctx, "scan", wait=10 * 60 if after_steam else None) as state:
        why = "after Steam or Decky started" if after_steam else "you asked for a check"
        got, view = scan(ctx, state, why)
        if not after_steam:
            return result(ctx, "scan", True, view["headline"])
        if any(f["kind"] == "menu" and not f["direct"] for f in got["failures"]):
            time.sleep(60)   # silence could also be a slow start: ask twice before raising the alarm
            got, view = scan(ctx, state, why)
        prune_saves(ctx, state)
        offer_rescue(ctx, state, got)


def cmd_check(ctx):
    """See what can be updated. Changes nothing."""
    with job(ctx, "check") as state:
        wait_for_network(60)
        r = new_report()
        r["kind"] = "check"
        check_system(ctx, r)
        update_decky(ctx, r, do_update=False, state=state)
        gh = GitHub()
        check_self(r, gh)
        update_plugins(ctx, r, gh=gh)
        check_flatpaks(ctx, r)
        write_check(ctx, r)
        scan(ctx, state, "after looking for updates")


# ----------------------------------------------------------------- requests from the screens
# The panel and the rescue screen never do anything themselves. They send a word and maybe some names, which
# are checked here against fixed patterns, and the work then runs as its own service with the lowest priority.

PLUGIN_KEY = re.compile(r"plugin:(?!\.)[^/\0\n]{1,120}")
UPDATE_KEY = re.compile(r"system|decky|runtimes|plugin:(?!\.)[^/\0\n]{1,120}|flatpak:(?:system|user):[A-Za-z0-9._-]{1,200}")
PLAIN = {"scan": "scan", "save": "save", "undo": "undo", "check": "check", "good": "good", "restart": "restart-decky",
         "repair": "reinstall-decky", "rollback": "rollback-decky", "hold": "hold-steam", "release": "release-steam"}


def arguments_for(words):
    """This script's own arguments for a request, or ValueError."""
    if not isinstance(words, list) or not words or len(words) > 400 or not all(isinstance(w, str) for w in words):
        raise ValueError("not a request")
    verb, args = words[0], words[1:]
    if verb in PLAIN and not args:
        return [PLAIN[verb]]
    if verb in ("off", "on", "fix") and args and all(PLUGIN_KEY.fullmatch(a) for a in args):
        return [verb, *args]
    if verb == "report" and args and all(a == "other" or PLUGIN_KEY.fullmatch(a) for a in args):
        return [verb, *args]
    if verb == "load" and args and (args[0] == "last" or SAVE_ID.fullmatch(args[0])) \
            and all(ITEM.fullmatch(a) for a in args[1:]):
        return [verb, *args]
    if verb == "update" and all(UPDATE_KEY.fullmatch(a) for a in args):
        return ["run", "--manual"] + (["--only", *args] if args else [])
    raise ValueError("unknown request")


def start_job(words):
    """Start a request as a service of its own. Returns (ok, message)."""
    try:
        args = arguments_for(words)
    except ValueError:
        return False, "Upkeep doesn't know that request"
    if busy():
        return False, "Upkeep is already working on something"
    # (RuntimeMaxSec: whatever a job gets stuck on, it can't stand in the way of every later one for ever.)
    rc, _, err = sh(["systemd-run", "--unit=upkeep-job", "--collect", "-p", "Nice=19", "-p", "IOSchedulingClass=idle",
                     "-p", "RuntimeMaxSec=6h", os.path.abspath(__file__), *args], timeout=30)
    if rc != 0 and "already" in err:   # two requests in the same moment: the other one won
        return False, "Upkeep is already working on something"
    return (True, "Started") if rc == 0 else (False, last_line(err))


def cmd_socket():
    """One request from the rescue screen, over /run/upkeep.sock (systemd hands it over as standard input)."""
    try:
        words = json.loads(sys.stdin.buffer.readline(60_000))
    except ValueError:
        words = None
    ok, message = start_job(words)
    print(json.dumps({"ok": ok, "message": message}), flush=True)


# ----------------------------------------------------------------- reading

def quietly(fn, *args):
    """For the checks that start by themselves. If another job is still going when their wait runs out, they
    are skipped: that job ends with a check of its own."""
    try:
        return fn(*args)
    except Busy:
        log("Another Upkeep job is still going, and it ends with a check of its own. Skipping this one.")


def show_saves(ctx):
    saves = all_saves(ctx)
    if not saves:
        print("No save points yet. Upkeep makes one when everything works. To make one now: sudo upkeep save")
    for s in saves:
        steam = f"Steam {s['steam']['version']}, " if s.get("steam") else ""
        decky = f"Decky {s['decky']['version']}, " if s.get("decky") else ""
        print(f"{s['id']}  {'worked  ' if s['good'] else '        '}{s['why']}\n"
              f"                   {steam}{decky}{plural(len(s['plugins']), 'plugin')}")


def show_manual(ctx):
    pages = field_manual(ctx, steam_copies(ctx), steam_hold(ctx),
                         ostree_deployments() if ctx.distro == "bazzite" else None, known_pairs(load_state(ctx)))
    for p in pages:
        print(f"\n{bar(p['title'].upper())}\n{p['wrong']}\n{p['why']}")
        for n, s in enumerate(p["steps"], 1):
            print(f"  {n}. {s['text']}" + (f"\n       {s['cmd']}" if s.get("cmd") else ""))
        print(f"  ({p['tested']})")


def main():
    global LOG_TO
    ap = argparse.ArgumentParser(prog="upkeep", description=f"{APP_NAME}: keeps Bazzite or SteamOS and Decky going")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="update everything, then check that it works")
    p.add_argument("--manual", action="store_true", help="don't wait for games to close")
    p.add_argument("--only", nargs="+", metavar="ITEM",
                   help="update just these: system, decky, runtimes, plugin:<folder>, "
                        "flatpak:<system|user>:<app id>")
    sub.add_parser("check", help="see what updates are available, change nothing")
    p = sub.add_parser("scan", help="look for problems now, and say what caused them")
    p.add_argument("--after-steam", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("boot", help="the check that runs after the PC starts")
    sub.add_parser("saves", help="list the save points")
    sub.add_parser("save", help="make a save point now")
    p = sub.add_parser("load", help="go back to a save point (last = the newest one that worked)")
    p.add_argument("id")
    p.add_argument("items", nargs="*", metavar="ITEM", help="steam, decky, plugin:<folder> (none = everything)")
    sub.add_parser("undo", help="undo the last fix")
    for name, text in (("off", "turn plugins off"), ("on", "turn plugins back on"),
                       ("fix", "run your own script for a plugin (FIX_SCRIPTS)"),
                       ("report", "say that plugins don't work, so Upkeep looks for the cause")):
        p = sub.add_parser(name, help=text)
        p.add_argument("items", nargs="+", metavar="PLUGIN", help="plugin:<folder>, or its name")
    sub.add_parser("good", help="say that everything works")
    sub.add_parser("restart-decky", help="restart Decky, then check that it works")
    sub.add_parser("reinstall-decky", help="fresh copy of the Decky version you have now")
    sub.add_parser("rollback-decky", help="go back to the Decky version you had before")
    sub.add_parser("rollback-info", help="show what rollback-decky would do")
    sub.add_parser("hold-steam", help="keep Steam on this version")
    sub.add_parser("release-steam", help="let Steam update itself again")
    sub.add_parser("manual", help="what you can do yourself, for this system")
    sub.add_parser("show", help="print the latest report")
    sub.add_parser("version", help="print Upkeep's version")
    p = sub.add_parser("start")   # internal: the panel starts jobs with this
    p.add_argument("words", nargs="+")
    sub.add_parser("_socket")     # internal: one request from the rescue screen
    w = sub.add_parser("_flatpak-worker")   # internal: started by `run`, see flatpak_worker()
    w.add_argument("--scope", choices=("system", "user"), required=True)
    w.add_argument("--all", action="store_true")
    w.add_argument("--runtimes", action="store_true")
    w.add_argument("--app", action="append", default=[])
    a = ap.parse_args()

    if a.cmd == "_flatpak-worker":
        sys.exit(flatpak_worker(a.scope, a.all, a.runtimes, set(a.app)))
    if a.cmd == "version":
        print(VERSION)
        return
    if a.cmd == "_socket":
        LOG_TO = sys.stderr
        return cmd_socket()
    if a.cmd == "start":
        LOG_TO = sys.stderr
        ok, message = start_job(a.words)
        print(json.dumps({"ok": ok, "message": message}))
        sys.exit(0 if ok else 1)

    ctx = Ctx(load_conf())
    if a.cmd == "show":
        try:
            print(read_text(ctx.latest_txt, ctx=ctx), end="")
        except OSError:
            print("No report yet. Run: sudo upkeep run --manual")
        return
    if a.cmd == "manual":
        return show_manual(ctx)
    if euid() != 0:
        sys.exit("Run with sudo.")
    if a.cmd in ("saves", "rollback-info"):   # the save points are root's own, so only root can list them
        return {"saves": show_saves, "rollback-info": cmd_rollback_info}[a.cmd](ctx)

    if a.cmd in ("off", "on", "fix", "report"):
        folders = {}
        for pl in installed_plugins(ctx):
            folders.update({pl["name"].lower(): pl["dir"], pl["dir"].lower(): pl["dir"], f"plugin:{pl['dir']}".lower(): pl["dir"]})
        known = [i for i in a.items if i == "other" or i.lower() in folders]
        # A screen can ask about a plugin that was removed a moment ago. It gets an answer it can show. When
        # saying what doesn't work, the ones that are still there count.
        if len(known) < len(a.items) and not (a.cmd == "report" and known):
            missing = next(i for i in a.items if i not in known)
            result(ctx, a.cmd, False, f"No plugin called {missing[7:] if missing.startswith('plugin:') else missing} "
                                      "is installed")
            sys.exit(1)
        a.items = [i if i == "other" else f"plugin:{folders[i.lower()]}" for i in known]
    try:
        ok = {"run": lambda: cmd_run(ctx, a.manual, a.only), "check": lambda: cmd_check(ctx),
              "scan": lambda: quietly(cmd_scan, ctx, True) if a.after_steam else cmd_scan(ctx),
              "boot": lambda: quietly(cmd_boot, ctx), "save": lambda: cmd_save(ctx),
              "load": lambda: cmd_load(ctx, a.id, a.items), "undo": lambda: cmd_undo(ctx),
              "off": lambda: cmd_switch(ctx, a.items, False), "on": lambda: cmd_switch(ctx, a.items, True),
              "fix": lambda: cmd_fix(ctx, a.items), "report": lambda: cmd_report(ctx, a.items),
              "good": lambda: cmd_report(ctx, []), "restart-decky": lambda: cmd_restart(ctx),
              "reinstall-decky": lambda: cmd_repair(ctx), "rollback-decky": lambda: cmd_rollback_decky(ctx),
              "hold-steam": lambda: cmd_steam_hold(ctx, True), "release-steam": lambda: cmd_steam_hold(ctx, False)}[a.cmd]()
    except StoreError as e:
        # Without its own folder Upkeep can't remember a hold or keep a copy, so it does nothing at all.
        result(ctx, a.cmd, False, str(e))
        sys.exit(1)
    sys.exit(1 if ok is False else 0)


if __name__ == "__main__":
    main()
