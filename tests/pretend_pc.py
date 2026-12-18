"""A make-believe gaming PC for the tests: Steam, Decky, plugins, their logs and the internet, all in a
temporary folder with its own clock. Upkeep's real code runs against it, so a fix can be tried, cut off
halfway or made to fail without a real PC in danger. Linux only (it uses the real cp and real file rights)."""
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time as real_time
import urllib.error
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
import upkeep as u  # noqa: E402

STEAM_OLD, STEAM_NEW = "1794536281", "1797451042"
LOADER = "%c Decky %c PluginLoader %c background: #16a085; color: black; background: #1abc9c; color: black; background: transparent; "
PID = 4242


def decky_program(version):
    return b"\x7fELF this is Decky " + version.encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Clock:
    """Time that only moves when somebody waits."""

    def __init__(self):
        self.now = real_time.time()

    def time(self):
        return self.now

    def monotonic(self):
        return self.now - 1_000_000

    def sleep(self, seconds):
        self.now += seconds

    def __getattr__(self, name):
        return getattr(real_time, name)


class Pc:
    def __init__(self, plugins=(("Alpha", "1.0"), ("Beta", "2.0"), ("Gamma", "3.0")), decky="v3.3.1", steam=STEAM_OLD,
                 distro="bazzite", **conf):
        self.dir = tempfile.mkdtemp(prefix="upkeep-test-")
        self.clock = Clock()
        self.ctx = ctx = u.Ctx.__new__(u.Ctx)
        ctx.conf = dict(u.DEFAULTS, GITHUB_PLUGINS="", **conf)
        ctx.distro, ctx.os_name = distro, u.DISTRO_NAMES[distro]
        ctx.user, ctx.uid, ctx.gid, ctx.home = "player", os.getuid(), os.getgid(), os.path.join(self.dir, "home", "player")
        ctx.paths(os.path.join(self.dir, "store"))
        ctx.hello_path = os.path.join(self.dir, "run", "hello.json")
        self.calls, self.store, self.releases = [], {}, {}
        self.net = {u.GITHUB_RELEASES_API.format(repo=u.UPKEEP_REPO): b"[]"}
        self.decky_on, self.decky_since = True, self.clock.now - 600
        self.wont_start, self.crash_pairs, self.bad = set(), {(STEAM_NEW, "v3.3.1")}, set()
        self.game = self.wine = False
        self.wine_working = True       # a Windows program that is open is also busy (a game, not a launcher)
        self.woke = self.somebody = False   # the nightly timer woke the PC; somebody touched a controller since
        self.plugins_real = ctx.plugins_dir
        self.game_mode, self.auto_steam, self.steam = True, True, None
        self.bash_ok = True
        for d in (ctx.plugins_dir, ctx.settings_dir, ctx.logs_dir, os.path.dirname(ctx.loader_bin),
                  os.path.join(ctx.steam, "logs"), os.path.join(ctx.steam, "package")):
            os.makedirs(d)
        self.write(ctx.loader_bin, decky_program(decky), 0o755)
        self.write(ctx.loader_ver, decky)
        self.write(os.path.join(ctx.settings_dir, "loader.json"), json.dumps({"branch": 0, "disabled_plugins": []}))
        for name, version in plugins:
            self.put_plugin(name, version)
        self.install_steam(steam)
        self.start_steam(ago=600)

    # ----- what is on the disk

    def write(self, path, data, mode=0o644):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        os.chmod(path, mode)

    def plugin_files(self, name, version, **extra):
        return {"plugin.json": json.dumps({"name": name}), "package.json": json.dumps({"version": version, **extra}),
                "main.py": f"# {name} {version}\n", "dist/index.js": f"// {name} {version}\n"}

    def put_plugin(self, name, version):
        top = os.path.join(self.ctx.plugins_dir, name)
        shutil.rmtree(top, ignore_errors=True)
        for f, text in self.plugin_files(name, version).items():
            self.write(os.path.join(top, f), text, 0o755)
        self.write(os.path.join(self.ctx.settings_dir, name, "settings.json"), json.dumps({"of": name}))

    def put_decky(self, version):
        self.write(self.ctx.loader_bin, decky_program(version), 0o755)
        self.write(self.ctx.loader_ver, version)

    def version(self, name):
        got = u.read_json(os.path.join(self.ctx.plugins_dir, name, "package.json"))
        return got and got["version"]

    def decky(self):
        """Decky's version, if the program and the version file agree; else a description of the mess."""
        with open(self.ctx.loader_bin, "rb") as f:
            program = f.read()
        with open(self.ctx.loader_ver) as f:
            said = f.read()
        return said if program == decky_program(said) else f"mismatch: {said} beside {program!r}"

    def install_steam(self, version):
        """Steam's package folder, as the real one looks."""
        folder, blocks = os.path.join(self.ctx.steam, "package"), ""
        for part in ("steamui", "client"):
            data, vz = f"{part} {version}".encode(), f"{part} {version} small".encode()
            self.write(os.path.join(folder, f"{part}.zip.vz.{sha(vz)[:8]}_9"), vz)
            blocks += (f'\t"{part}"\n\t{{\n\t\t"file"\t\t"{part}.zip.{sha(data)[:8]}"\n\t\t"size"\t\t"9"\n'
                       f'\t\t"sha2"\t\t"{sha(data)}"\n\t\t"zipvz"\t\t"{part}.zip.vz.{sha(vz)[:8]}_9"\n'
                       f'\t\t"sha2vz"\t\t"{sha(vz)}"\n\t}}\n')
        self.write(os.path.join(folder, "steam_client_steamdeck_stable_steamrt64.manifest"),
                   f'"steamrt64"\n{{\n\t"version"\t\t"{version}"\n{blocks}}}\n"kvsign2"\n{{\n\t"steamrt64"\t\t"ab"\n}}\n')

    def installed_steam(self):
        return u.steam_manifest(self.ctx)["version"]

    # ----- what happens by itself

    def log(self, name, text):
        with open(os.path.join(self.ctx.steam, "logs", name), "a") as f:
            f.write(text + "\n")

    def start_steam(self, ago=0):
        self.steam = {"pid": PID, "version": self.installed_steam(), "since": self.clock.now - ago}
        self.log("webhelper_js.txt", f"[{self.stamp(self.clock.now - ago - 100)}] SteamUI: INFO: hello")
        self.log("webhelper_js.txt", f"[{self.stamp(self.clock.now - ago + 1)}] SteamUI: INFO: started")
        self.load_menu(self.clock.now - ago)

    def steam_updates_itself(self, version):
        old = self.installed_steam()
        self.install_steam(version)
        self.log("bootstrap_log.txt", f"[{self.stamp()}] Downloaded new manifest: /steam version {version}, installed "
                                      f"version {old}, existing pending version 0\n[{self.stamp()}] Found pending update\n"
                                      f"[{self.stamp()}] Update complete, launching Steam...")
        self.clock.now += 5
        self.start_steam()

    def stamp(self, ts=None):
        return f"{dt.datetime.fromtimestamp(ts or self.clock.now):%Y-%m-%d %H:%M:%S}"

    def browser(self, ts, text, source, line=16):
        self.log("cef_log.txt", f"[{PID}:{PID}:{dt.datetime.fromtimestamp(ts):%m%d/%H%M%S}.000001:INFO:CONSOLE({line})] "
                                f"\"{text}\", source: {source} ({line})")

    def load_menu(self, ts=None):
        """Decky's menu starts inside Steam: both logs say how that went."""
        ts = (ts or self.clock.now) + 2
        if not (self.decky_on and self.steam):
            return
        with open(self.ctx.loader_ver) as f:
            version = f.read()
        if (self.steam["version"], version) in self.crash_pairs:
            self.browser(ts, "Uncaught (in promise) TypeError: Cannot read properties of undefined (reading 'push')",
                         "http://localhost:1337/frontend/chunk-CFxgpTYP.js", 54)
            return
        for pl in u.installed_plugins(self.ctx):
            if pl["name"] in u.switched_off(self.ctx):
                continue
            name = f"{pl['name']} (v{pl['version']})"
            self.log("webhelper_js.txt", f"[{self.stamp(ts)}] SteamUI: INFO: {LOADER}Trying to load {name}")
            if (pl["name"], pl["version"]) in self.bad or (pl["name"], self.steam["version"]) in self.bad:
                self.browser(ts, f"{LOADER}Error loading plugin {name} TypeError: Cannot convert undefined or null to object",
                             "https://steamloopback.host/chunk~1.js")
            else:
                self.log("webhelper_js.txt", f"[{self.stamp(ts)}] SteamUI: INFO: {LOADER}Loaded {name} in 89.1ms")

    def start_decky(self):
        with open(self.ctx.loader_bin, "rb") as f:
            program = f.read()
        self.decky_on = program not in {decky_program(v) for v in self.wont_start} and program.startswith(b"\x7fELF")
        self.decky_since = self.clock.now
        self.load_menu()

    def game_mode_restarts_steam(self):
        """Steam was closed: Game Mode starts it again, and runs Upkeep's note first if there is one."""
        hook = os.path.join(self.ctx.home, ".config", "environment.d", "98-upkeep-steam.conf")
        self.clock.now += 8
        if os.path.exists(hook):
            with open(hook) as f:
                folder = re.search(r'^STEAMCMD="(.*)/put-back.sh --session"$', f.read(), re.M).group(1)
            os.unlink(hook)
            version = os.path.basename(folder)
            assert u.kept_steam(self.ctx, version), "the saved Steam must be complete"
            self.install_steam(version)
            self.write(os.path.join(self.ctx.steam, "steam.cfg"), u.STEAM_HOLD)
            self.clock.now += 40
        self.start_steam()

    # ----- the outside world

    def release_decky(self, tag, latest=True, digest=True):
        url = f"https://github.com/decky/{tag}/PluginLoader"
        self.net[url] = decky_program(tag)
        rel = {"tag_name": tag, "prerelease": False, "draft": False,
               "assets": [{"name": u.DECKY_ASSET, "browser_download_url": url,
                           "digest": "sha256:" + sha(self.net[url]) if digest else None}]}
        self.releases.setdefault("decky", []).insert(0, rel)
        self.net[u.DECKY_REPO_API + "/tags/" + tag] = json.dumps(rel).encode()
        self.net[u.DECKY_RELEASES_API] = json.dumps(self.releases["decky"]).encode()
        if latest:
            self.net[u.DECKY_RELEASE_API] = json.dumps(rel).encode()

    def zip_of(self, name, version, **extra):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for f, text in self.plugin_files(name, version, **extra).items():
                z.writestr(f"{name}/{f}", text)
        return buf.getvalue()

    def store_has(self, name, *versions):
        """versions: newest first"""
        entry = {"name": name, "versions": []}
        for v in versions:
            data = self.zip_of(name, v)
            entry["versions"].append({"name": v, "hash": sha(data)})
            self.net[u.STORE_CDN.format(hash=sha(data))] = data
        self.store[name] = entry
        self.net[u.STORE_URL] = json.dumps(list(self.store.values())).encode()

    def store_zip(self, name, data):
        """The store's newest version of this plugin turns out to be these bytes."""
        self.store[name]["versions"][0]["hash"] = sha(data)
        self.net[u.STORE_CDN.format(hash=sha(data))] = data
        self.net[u.STORE_URL] = json.dumps(list(self.store.values())).encode()

    def github_has(self, repo, name, version, digest=True):
        data, url = self.zip_of(name, version), f"https://github.com/{repo}/{version}.zip"
        self.net[url] = data
        rel = {"tag_name": "v" + version, "assets": [{"name": f"{name}.zip", "browser_download_url": url,
                                                      "digest": "sha256:" + sha(data) if digest else None}]}
        self.net[u.GITHUB_RELEASES_API.format(repo=repo)] = json.dumps([rel]).encode()

    # ----- the parts of Upkeep that touch the real PC

    def sh(self, cmd, ctx_user=None, timeout=600):
        self.calls.append(cmd)
        name, rest = cmd[0], cmd[1:]
        if name in ("cp", "chmod"):
            return REAL_SH(cmd, ctx_user, timeout)
        if name == "systemctl" and rest[0] in ("start", "restart", "stop"):
            self.decky_on = False
            self.clock.now += 1
            if rest[0] != "stop":
                self.start_decky()
        elif name == "systemctl" and rest[0] == "is-active":
            return (0, "active\n", "") if self.decky_on else (3, "failed\n", "")
        elif name == "systemctl" and rest[0] == "show":
            return 0, f"@{int(self.decky_since)}\n" if "ActiveEnterTimestamp" in rest else "\n", ""
        elif name == "pgrep":
            hit = {"-af": self.game, "-x": self.wine, "-f": self.game_mode}[rest[0]]
            text = "77 /x/reaper SteamLaunch AppId=2694490 -- game\n" if rest[0] == "-af" else "77\n"
            return (0, text, "") if hit else (1, "", "")
        elif name == "steam":
            self.steam = None
            self.game_mode_restarts_steam()
        elif name == "rpm-ostree":
            return 0, json.dumps({"deployments": [{"booted": True, "version": "45.1", "base-checksum": "abc"}]}), ""
        elif name == "bash":
            return (0, "ok\n", "") if self.bash_ok else (1, "", "patch failed\n")
        elif name not in ("chown", "chcon", "systemctl", "journalctl", "flatpak"):
            raise AssertionError(f"Upkeep ran something new: {cmd}")
        return 0, "", ""

    def sh_stream(self, cmd, on_line, ctx_user=None, timeout=3600):
        self.calls.append(cmd)
        if "_flatpak-worker" in cmd:
            on_line('{"ev": "end", "ok": true}')
            return 0, ""
        return 77, ""

    def processes(self):
        if self.steam:
            yield PID, ["/x/steamwebhelper", f"-buildid={self.steam['version']}"], self.steam["since"]
        for n, pl in enumerate(u.installed_plugins(self.ctx)) if self.decky_on else ():
            if pl["name"] not in u.switched_off(self.ctx):
                yield 100 + n, [f"{pl['name']} ({self.plugins_real}/{pl['dir']}/main.py)"], self.decky_since

    def get(self, url, timeout=30):
        if url not in self.net:
            raise urllib.error.URLError(f"offline: {url}")
        return self.net[url]

    def download(self, url, dest, on_pct=None, timeout=300):
        data = self.get(url)
        with open(dest, "wb") as f:
            f.write(data)
        if on_pct:
            on_pct(100)
        return sha(data)

    @contextlib.contextmanager
    def running(self):
        """Inside this, Upkeep's code sees the make-believe PC."""
        swaps = {"time": self.clock, "sh": self.sh, "sh_stream": self.sh_stream, "processes": self.processes,
                 "http_get": self.get, "http_download": self.download, "wait_for_network": lambda seconds=0: True,
                 "decky_answers": lambda: self.decky_on, "wine_busy": lambda seconds=3.0: self.wine_working,
                 "woke_for_this": lambda started, resume=None, times=None: self.woke, "Presence": lambda: Watcher(self),
                 "can_restart_steam": lambda ctx: self.auto_steam, "LOCK_PATH": os.path.join(self.dir, "lock"),
                 "print": lambda *a, **k: None}
        old = {k: u.__dict__.get(k, MISSING) for k in swaps}
        u.__dict__.update(swaps)
        try:
            yield self
        finally:
            for k, v in old.items():
                if v is MISSING:
                    del u.__dict__[k]
                else:
                    u.__dict__[k] = v

    # ----- shortcuts for the tests

    def do(self, name, *args, **kw):
        with self.running():
            return getattr(u, name)(self.ctx, *args, **kw)

    def view(self):
        return u.read_json(self.ctx.status_json)

    def said(self):
        return u.read_json(self.ctx.action_json)["message"]

    def state(self):
        return u.read_json(self.ctx.state_path) or {}

    def report(self):
        return u.read_json(self.ctx.latest_json)

    def ran(self, *words):
        return [c for c in self.calls if all(w in c for w in words)]

    def clean(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Watcher:
    """Stands in for the watch on controllers and keyboards."""

    def __init__(self, pc):
        self.pc = pc

    def anybody(self):
        return self.pc.somebody


REAL_SH, MISSING = u.sh, object()
