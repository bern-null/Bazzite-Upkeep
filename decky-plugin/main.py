"""The panel's backend. It shows what the upkeep script writes in ~/upkeep, hands it requests, and keeps the
panel's own settings. It never repairs or updates anything itself: `upkeep start` checks every request and
runs it as a service of its own, so the work goes on while Decky restarts."""
import asyncio
import base64
import datetime
import fcntl
import json
import os
import re
import stat
import subprocess
import tempfile
import time

import decky

HOME = decky.DECKY_USER_HOME
BASE = os.path.join(HOME, "upkeep")
FILES = {"status": "status.json", "progress": "progress.json", "action": "action.json",
         "check": "check.json", "report": "latest.json"}
SETTINGS = decky.DECKY_PLUGIN_SETTINGS_DIR
CONF = "/etc/upkeep.conf"
LOCK = "/run/upkeep.lock"
HELLO = "/run/upkeep/hello.json"
TIMER = "upkeep-run.timer"
DROPIN = "/etc/systemd/system/upkeep-run.timer.d/schedule.conf"
STAMP = "/var/lib/systemd/timers/stamp-upkeep-run.timer"   # systemd's note of when the schedule last ran
MAX_READ = 4 * 1024 * 1024
UPKEEP_CANDIDATES = ("/usr/local/bin/upkeep", os.path.join(HOME, "homebrew", "upkeep", "upkeep"))
DISTROS = ("bazzite", "steamos")
FREQUENCIES = ("daily", "every_other_day", "weekly", "manual")
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DEFAULT_SCHEDULE = {"frequency": "daily", "hour": 4, "minute": 0, "weekday": "Sun"}
# Settings in /etc/upkeep.conf that the panel may switch, with what they are when the line is missing.
SWITCHES = {"UPDATE_SYSTEM": "yes", "UPDATE_FLATPAKS": "yes", "UPDATE_DECKY": "yes", "UPDATE_PLUGINS": "yes",
            "RESCUE_SCREEN": "yes", "SLEEP_AFTER_WAKE": "yes"}


def _env():
    # Decky's bundled libraries can break system tools; drop them.
    env = os.environ.copy()
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("LD_PRELOAD", None)
    return env


def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=_env(), timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


async def _later(fn, *args):
    """Run something slow without holding up the panel's other calls."""
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


def _read(path):
    """What a JSON file says, or None. These files are in your home folder, where any program of yours can write,
    and this backend is root. So it reads an ordinary file of a sensible size and nothing else: not a link to
    a file that is root's alone, and not a pipe that never ends."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_READ:
                return None
            return json.loads(f.read(MAX_READ + 1).decode("utf-8"))
    except (OSError, ValueError):
        return None


def _write(path, text):
    """Replace a file in one step, keeping the mode it had."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o644
    fd, tmp = tempfile.mkstemp(prefix=".upkeep-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _stamp(path):
    try:
        st = os.stat(path)
        return f"{st.st_mtime_ns}-{st.st_size}"
    except OSError:
        return ""


def _setting(name):
    data = _read(os.path.join(SETTINGS, name))
    return data if isinstance(data, dict) else {}


def _key(line):
    """The setting that a line of the settings file sets, or None. Read the way the upkeep script reads it, so
    "KEY = value" and "export KEY=value" count too, and the panel never adds a second line for the same thing."""
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    key = line.split("=", 1)[0].strip()
    return key[7:].strip() if key.startswith("export ") else key


def _conf():
    conf = {}
    try:
        with open(CONF, encoding="utf-8", errors="replace") as f:
            for line in f:
                key = _key(line)
                if key:
                    conf[key] = line.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return conf


def _set_conf(key, value):
    try:
        # surrogateescape: a byte that isn't text, in a note of yours, goes back exactly as it was
        with open(CONF, encoding="utf-8", errors="surrogateescape") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    at = [i for i, line in enumerate(lines) if _key(line) == key]
    if at:
        for i in at:
            lines[i] = f"{key}={value}"
    else:
        lines.append(f"{key}={value}")
    _write(CONF, "\n".join(lines) + "\n")


def _own(path):
    """An ordinary file that only root can change (or, in the tests, whoever runs them). This backend is root,
    and it runs nothing else."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid in (0, os.geteuid()) and not st.st_mode & 0o022


def _upkeep():
    path = _conf().get("UPKEEP_PATH")
    for p in (path, *UPKEEP_CANDIDATES):
        if p and _own(p):
            return p
    return UPKEEP_CANDIDATES[0]


def _rescue():
    return os.path.join(os.path.dirname(_upkeep()), "upkeep-rescue")


def _busy():
    """Is an Upkeep job running? Each job holds this lock for as long as it lasts."""
    try:
        with open(LOCK, "a") as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
    except OSError:
        return True


def _detect_distro():
    info = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    info[k] = v.strip('"')
    except OSError:
        pass
    ids = " ".join(info.get(k, "") for k in ("ID", "ID_LIKE", "VARIANT_ID", "NAME")).lower()
    return next((d for d in ("steamos", "bazzite") if d in ids), None)


def _start(words):
    if not isinstance(words, list) or not words or not all(isinstance(w, str) and w and w[0] != "-" for w in words):
        return {"ok": False, "message": "Upkeep doesn't know that request"}
    if not _own(_upkeep()):
        return {"ok": False, "message": "The upkeep script isn't installed. Run install.sh in Desktop Mode."}
    _, out, err = _run([_upkeep(), "start", *words])
    try:
        answer = json.loads(out.strip().splitlines()[-1])
        return {"ok": answer["ok"] is True, "message": str(answer["message"])}
    except (ValueError, IndexError, KeyError, TypeError):
        decky.logger.error(f"start {words[0]}: {(err or out).strip()[-400:]}")
        return {"ok": False, "message": "The upkeep script didn't answer. Run install.sh again in Desktop Mode."}


def _on_calendar(s):
    t = f"{s['hour']:02d}:{s['minute']:02d}:00"
    if s["frequency"] == "weekly":
        return f"{s['weekday']} *-*-* {t}"
    if s["frequency"] == "every_other_day":
        return f"*-*-1/2 {t}"
    return f"*-*-* {t}"


def _next_run():
    out = _run(["systemctl", "show", TIMER, "-p", "NextElapseUSecRealtime", "--value"])[1].strip()
    if not out or out == "n/a":
        return None
    return _run(["date", "-d", out, "--iso-8601=seconds"])[1].strip() or None


def _schedule():
    s = dict(DEFAULT_SCHEDULE)
    s.update(_setting("schedule.json"))
    # The timer is what counts: it can also have been switched off from Konsole.
    if _run(["systemctl", "is-enabled", TIMER])[1].strip() != "enabled":
        s["frequency"] = "manual"
    s["next_run"] = None if s["frequency"] == "manual" else _next_run()
    return s


def _touch(path):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a"):
            os.utime(path, None)
    except OSError as e:
        decky.logger.error(f"{path}: {e}")


def _set_schedule(s):
    _write(os.path.join(SETTINGS, "schedule.json"), json.dumps(s))
    if s["frequency"] == "manual":
        _run(["systemctl", "disable", "--now", TIMER])
    else:
        # Empty OnCalendar= clears the default 4 AM before setting ours
        _write(DROPIN, f"[Timer]\nOnCalendar=\nOnCalendar={_on_calendar(s)}\nRandomizedDelaySec=0\n")
        _run(["systemctl", "daemon-reload"])
        # A schedule that is switched on, or moved to a time that has passed today, runs at once to make up for
        # the night it thinks it missed: an update would start the moment you close Settings. Stopped first and
        # marked as "ran just now", it waits for its own time.
        _run(["systemctl", "stop", TIMER])
        _touch(STAMP)
        _run(["systemctl", "enable", "--now", TIMER])
    decky.logger.info(f"Schedule set: {s}")
    return _schedule()


class Plugin:
    # ---- what the panel shows
    async def poll(self, seen=None):
        """Everything on the screen, but only the files that changed since `seen`, the stamps of last time."""
        seen = seen if isinstance(seen, dict) else {}
        answer = {"stamps": {}, "busy": _busy()}
        for name, file in FILES.items():
            path = os.path.join(BASE, file)
            answer["stamps"][name] = _stamp(path)
            if answer["stamps"][name] != seen.get(name):
                answer[name] = _read(path)
        return answer

    async def hello(self):
        """The panel's own code says it is running inside Steam. That is the best proof there is that Decky's
        menu works, and only this panel can give it: Steam's logs don't name a menu that is fine."""
        _write(HELLO, json.dumps({"time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                  "clock": time.monotonic()}))

    # ---- doing things
    async def start(self, words):
        return await _later(_start, words)

    async def rollback_info(self):
        """Which Decky version a rollback would go back to (it may have to ask GitHub)."""
        out = (await _later(_run, [_upkeep(), "rollback-info"]))[1]
        try:
            return json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None

    # ---- remembering what was shown, so a message pops up once
    async def was_seen(self, ns, key):
        return _setting("seen.json").get(ns) == key

    async def mark_seen(self, ns, key):
        _write(os.path.join(SETTINGS, "seen.json"), json.dumps({**_setting("seen.json"), ns: key}))

    # ---- settings
    async def get_setup(self):
        conf, path = _conf(), _upkeep()
        held = [n.strip() for n in conf.get("HOLD_PLUGINS", "").split(",") if n.strip()]
        return {
            "done": bool(_setting("setup.json").get("done")),
            "distro": conf.get("DISTRO") or _detect_distro() or "bazzite",
            "detected": _detect_distro(),
            "installed": _own(path),
            # How to type the command in Konsole on this PC
            "cli": "upkeep" if path == "/usr/local/bin/upkeep" else path.replace(HOME, "~", 1),
            "rescue": _rescue() if _own(_rescue()) else None,
            "switches": {k: conf.get(k, d).lower() in ("1", "yes", "true", "on") for k, d in SWITCHES.items()},
            "held": held,
            "plain": bool(_setting("look.json").get("plain")),
        }

    async def set_distro(self, distro):
        if distro in DISTROS:
            _set_conf("DISTRO", distro)
            _write(os.path.join(SETTINGS, "setup.json"), json.dumps({"done": True, "distro": distro}))
            decky.logger.info(f"Distro set to {distro}")
        return await self.get_setup()

    async def set_switch(self, key, on):
        if key in SWITCHES:
            _set_conf(key, "yes" if on else "no")
        return await self.get_setup()

    async def set_plain(self, on):
        _write(os.path.join(SETTINGS, "look.json"), json.dumps({"plain": bool(on)}))
        return await self.get_setup()

    async def set_held(self, name, on):
        """Keep a plugin on its version, or let Upkeep update it again (HOLD_PLUGINS)."""
        if isinstance(name, str) and re.fullmatch(r"[^,\n\r\"=]{1,100}", name.strip()):
            held = [n for n in (await self.get_setup())["held"] if n.lower() != name.strip().lower()]
            _set_conf("HOLD_PLUGINS", ", ".join(held + [name.strip()] * bool(on)))
        return await self.get_setup()

    async def rescue_art(self):
        """Pictures for the rescue screen's entry in the Steam library, as {Steam's picture type: PNG}."""
        if not _own(_rescue()):
            return {}
        with tempfile.TemporaryDirectory(prefix="upkeep-art-") as d:
            await _later(_run, ["python3", _rescue(), "--art", d])
            found = {}
            for kind, name in (("0", "tall.png"), ("1", "hero.png"), ("2", "logo.png"), ("3", "wide.png")):
                try:
                    with open(os.path.join(d, name), "rb") as f:
                        found[kind] = base64.b64encode(f.read()).decode()
                except OSError:
                    pass
            return found

    # ---- schedule
    async def get_schedule(self):
        return await _later(_schedule)

    async def set_schedule(self, frequency, hour, minute, weekday):
        return await _later(_set_schedule, {
            "frequency": frequency if frequency in FREQUENCIES else "daily",
            "hour": min(23, max(0, int(hour))), "minute": min(59, max(0, int(minute))),
            "weekday": weekday if weekday in DAYS else "Sun"})

    async def _main(self):
        decky.logger.info("Upkeep's panel is ready")

    async def _unload(self):
        pass
