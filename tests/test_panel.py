"""Tests for the panel's backend (decky-plugin/main.py), with a stand-in for Decky and for systemctl. Linux only.
python3 -m unittest discover tests"""
import asyncio
import importlib.util
import json
import logging
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("needs Linux")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = d = tempfile.mkdtemp(prefix="upkeep-panel-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        decky = types.ModuleType("decky")
        decky.DECKY_USER_HOME = os.path.join(d, "home")
        decky.DECKY_PLUGIN_SETTINGS_DIR = os.path.join(d, "settings")
        decky.logger = logging.getLogger("decky-stand-in")
        decky.logger.addHandler(logging.NullHandler())
        decky.logger.propagate = False
        with mock.patch.dict(sys.modules, decky=decky):
            spec = importlib.util.spec_from_file_location("panel_main", os.path.join(ROOT, "decky-plugin", "main.py"))
            self.m = m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
        self.upkeep = os.path.join(d, "bin", "upkeep")
        m.CONF, m.LOCK, m.HELLO = (os.path.join(d, n) for n in ("upkeep.conf", "upkeep.lock", "run/upkeep/hello.json"))
        m.DROPIN = os.path.join(d, "systemd", "schedule.conf")
        m.STAMP = os.path.join(d, "timers", "stamp-upkeep-run.timer")
        m.UPKEEP_CANDIDATES = (self.upkeep,)
        self.ran, self.says = [], {}
        m._run = self.run_stand_in
        self.p = m.Plugin()

    def run_stand_in(self, cmd, timeout=60):
        self.ran.append(cmd)
        for words, answer in self.says.items():
            if words in " ".join(cmd):
                return answer
        return 0, "", ""

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def do(self, name, *args):
        return asyncio.run(getattr(self.p, name)(*args))


class Showing(Case):
    def test_only_what_changed_is_sent(self):
        status = os.path.join(self.m.BASE, "status.json")
        self.put(status, '{"phase": "clear"}')
        self.put(os.path.join(self.m.BASE, "check.json"), "{half a file")
        first = self.do("poll", {})
        self.assertEqual((first["status"], first["busy"]), ({"phase": "clear"}, False))
        self.assertIsNone(first["check"])
        self.assertIsNone(first["action"])      # there is no such file
        self.assertEqual(set(self.do("poll", first["stamps"])), {"stamps", "busy"})
        self.put(status, '{"phase": "alert"}')
        self.assertEqual(self.do("poll", first["stamps"])["status"], {"phase": "alert"})
        os.unlink(status)
        self.assertIsNone(self.do("poll", first["stamps"])["status"])
        self.assertIn("stamps", self.do("poll", "nonsense"))

    def test_only_an_ordinary_file_is_read(self):
        # The folder is in your home, where any program of yours can write, and the backend is root.
        secret = os.path.join(self.dir, "roots-own.json")
        self.put(secret, '{"password": "x"}')
        os.makedirs(self.m.BASE)
        os.symlink(secret, os.path.join(self.m.BASE, "status.json"))
        os.mkfifo(os.path.join(self.m.BASE, "check.json"))          # a pipe nobody writes to: reading it never ends
        self.put(os.path.join(self.m.BASE, "action.json"), '"' + "x" * self.m.MAX_READ + '"')
        self.put(os.path.join(self.m.BASE, "progress.json"), '{"rows": []}')
        got = self.do("poll", {})
        self.assertEqual((got["status"], got["check"], got["action"]), (None, None, None))
        self.assertEqual(got["progress"], {"rows": []})

    def test_busy_while_a_job_holds_the_lock(self):
        with open(self.m.LOCK, "w") as f:
            self.m.fcntl.flock(f, self.m.fcntl.LOCK_EX)
            self.assertTrue(self.do("poll", {})["busy"])
        self.assertFalse(self.do("poll", {})["busy"])

    def test_hello(self):
        self.do("hello")
        said = json.loads(self.read(self.m.HELLO))
        self.assertEqual(set(said), {"time", "clock"})
        self.assertIsInstance(said["clock"], float)

    def test_a_message_is_shown_once(self):
        self.assertFalse(self.do("was_seen", "action", "a"))
        self.do("mark_seen", "action", "a")
        self.do("mark_seen", "report", "b")
        self.assertTrue(self.do("was_seen", "action", "a") and self.do("was_seen", "report", "b"))
        self.assertFalse(self.do("was_seen", "action", "b"))


class Asking(Case):
    def test_the_answer_comes_from_the_script(self):
        self.put(self.upkeep, "")
        self.says["start load"] = (0, 'noise\n{"ok": true, "message": "Started"}\n', "")
        self.assertEqual(self.do("start", ["load", "last", "plugin:A B"]), {"ok": True, "message": "Started"})
        self.assertEqual(self.ran, [[self.upkeep, "start", "load", "last", "plugin:A B"]])

    def test_refusals(self):
        self.assertIn("isn't installed", self.do("start", ["scan"])["message"])
        self.put(self.upkeep, "")
        for words in ([], None, "scan", [1], [""], ["scan", "--help"], ["-x"]):
            self.assertFalse(self.do("start", words)["ok"], words)
        self.assertEqual(self.ran, [])
        for out in ("", "Traceback", "[]", '{"ok": true}'):
            self.says["start"] = (1, out, "boom")
            self.assertIn("didn't answer", self.do("start", ["scan"])["message"], out)

    def test_rollback_info(self):
        self.says["rollback-info"] = (0, '{"current": "v3.3.1", "target": null}', "")
        self.assertEqual(self.do("rollback_info")["current"], "v3.3.1")
        self.says["rollback-info"] = (1, "", "offline")
        self.assertIsNone(self.do("rollback_info"))


class Settings(Case):
    CONF = '# My notes\nUSER=player\nDISTRO=bazzite\nUPDATE_SYSTEM=yes\nHOLD_PLUGINS=Game Theme Music\n\n# The end\n'

    def setUp(self):
        super().setUp()
        self.put(self.m.CONF, self.CONF)
        os.chmod(self.m.CONF, 0o640)

    def test_switches(self):
        s = self.do("get_setup")
        self.assertEqual((s["done"], s["distro"], s["installed"], s["rescue"], s["held"], s["plain"]),
                         (False, "bazzite", False, None, ["Game Theme Music"], False))
        self.assertTrue(all(s["switches"].values()))
        s = self.do("set_switch", "UPDATE_SYSTEM", False)
        self.assertFalse(s["switches"]["UPDATE_SYSTEM"])
        self.do("set_switch", "RESCUE_SCREEN", False)       # has no line yet
        self.do("set_switch", "USER", True)                 # not the panel's business
        self.assertEqual(self.read(self.m.CONF), self.CONF.replace("UPDATE_SYSTEM=yes", "UPDATE_SYSTEM=no") + "RESCUE_SCREEN=no\n")
        self.assertEqual(os.stat(self.m.CONF).st_mode & 0o777, 0o640)

    def test_keeping_a_plugin_on_its_version(self):
        self.assertEqual(self.do("set_held", "Guided", True)["held"], ["Game Theme Music", "Guided"])
        self.assertEqual(self.do("set_held", "GUIDED", True)["held"], ["Game Theme Music", "GUIDED"])
        self.assertEqual(self.do("set_held", "game theme music", False)["held"], ["GUIDED"])
        before = self.read(self.m.CONF)
        for name in ("A, B", "A\nUSER=root", 'A"', "A=B", "", "  ", None, "x" * 200):
            self.do("set_held", name, True)
        self.assertEqual(self.read(self.m.CONF), before)

    def test_first_start(self):
        self.assertEqual(self.do("set_distro", "windows")["distro"], "bazzite")
        s = self.do("set_distro", "steamos")
        self.assertEqual((s["done"], s["distro"]), (True, "steamos"))
        self.assertIn("DISTRO=steamos\n", self.read(self.m.CONF))

    def test_settings_typed_by_hand(self):
        # The upkeep script reads these spellings, so the panel has to see the same lines as the same settings.
        self.put(self.m.CONF, "USER=player\n  UPDATE_SYSTEM = no\nexport UPDATE_DECKY=no\nHOLD_PLUGINS='Guided'\n# UPDATE_PLUGINS=no\n")
        s = self.do("get_setup")
        self.assertEqual((s["switches"]["UPDATE_SYSTEM"], s["switches"]["UPDATE_DECKY"], s["switches"]["UPDATE_PLUGINS"], s["held"]),
                         (False, False, True, ["Guided"]))
        self.do("set_switch", "UPDATE_SYSTEM", True)
        self.do("set_switch", "UPDATE_DECKY", True)
        self.do("set_switch", "UPDATE_PLUGINS", False)
        self.assertEqual(self.read(self.m.CONF),
                         "USER=player\nUPDATE_SYSTEM=yes\nUPDATE_DECKY=yes\nHOLD_PLUGINS='Guided'\n# UPDATE_PLUGINS=no\nUPDATE_PLUGINS=no\n")

    def test_a_note_that_is_not_text_stays_as_it_was(self):
        with open(self.m.CONF, "wb") as f:
            f.write(b"# caf\xe9\nUPDATE_SYSTEM=yes\n")
        self.assertFalse(self.do("set_switch", "UPDATE_SYSTEM", False)["switches"]["UPDATE_SYSTEM"])
        with open(self.m.CONF, "rb") as f:
            self.assertEqual(f.read(), b"# caf\xe9\nUPDATE_SYSTEM=no\n")

    def test_without_a_settings_file(self):
        os.unlink(self.m.CONF)
        self.assertEqual(self.do("get_setup")["held"], [])
        self.do("set_switch", "UPDATE_DECKY", False)
        self.assertEqual(self.read(self.m.CONF), "UPDATE_DECKY=no\n")

    def test_plain_look(self):
        self.assertTrue(self.do("set_plain", True)["plain"])
        # The rescue screen reads the same file
        self.assertEqual(json.loads(self.read(os.path.join(self.m.SETTINGS, "look.json"))), {"plain": True})

    def test_where_the_script_is(self):
        other = os.path.join(self.dir, "elsewhere", "upkeep")
        self.put(other, "")
        self.put(self.m.CONF, f'UPKEEP_PATH="{other}"\n')
        self.assertEqual(self.m._upkeep(), other)
        self.put(os.path.join(os.path.dirname(other), "upkeep-rescue"), "")
        self.assertEqual(self.do("get_setup")["rescue"], os.path.join(os.path.dirname(other), "upkeep-rescue"))

    def test_a_script_that_others_can_change_is_never_run(self):
        self.put(self.upkeep, "")
        self.assertTrue(self.do("get_setup")["installed"])
        os.chmod(self.upkeep, 0o666)
        self.assertFalse(self.do("get_setup")["installed"])
        self.assertIn("isn't installed", self.do("start", ["scan"])["message"])
        self.assertEqual(self.ran, [])

    def test_art(self):
        self.assertEqual(self.do("rescue_art"), {})
        self.put(self.upkeep, "")
        self.put(os.path.join(os.path.dirname(self.upkeep), "upkeep-rescue"), "")

        def draw(cmd, timeout=60):
            self.put(os.path.join(cmd[-1], "tall.png"), "tall")
            return 0, "", ""
        self.m._run = draw
        self.assertEqual(self.do("rescue_art"), {"0": "dGFsbA=="})


class Schedule(Case):
    def test_saving_one(self):
        self.says["is-enabled"] = (0, "enabled\n", "")
        self.says["NextElapse"] = (0, "Sun 2026-12-20 04:30:00 CST\n", "")
        self.says["date -d"] = (0, "2026-12-20T04:30:00-06:00\n", "")
        s = self.do("set_schedule", "weekly", 4, 30, "Sun")
        self.assertEqual((s["frequency"], s["next_run"]), ("weekly", "2026-12-20T04:30:00-06:00"))
        self.assertIn("OnCalendar=\nOnCalendar=Sun *-*-* 04:30:00\n", self.read(self.m.DROPIN))
        self.assertEqual(self.do("get_schedule")["hour"], 4)

    def test_switching_it_on_never_starts_an_update(self):
        # A schedule that starts with an old stamp, or none for a time that has passed today, runs at once.
        self.put(self.m.STAMP, "")
        os.utime(self.m.STAMP, (1_000_000_000, 1_000_000_000))
        seen = []

        def run(cmd, timeout=60):
            seen.append((cmd[1:], os.path.getmtime(self.m.STAMP) > 1_700_000_000))
            return 0, "", ""
        self.m._run = run
        self.do("set_schedule", "daily", 4, 0, "Sun")
        steps = [(words, fresh) for words, fresh in seen if words[0] in ("daemon-reload", "stop", "enable", "start", "restart")]
        self.assertEqual(steps, [(["daemon-reload"], False), (["stop", "upkeep-run.timer"], False),
                                 (["enable", "--now", "upkeep-run.timer"], True)])

    def test_every_kind(self):
        for frequency, want in (("daily", "*-*-* 23:15:00"), ("every_other_day", "*-*-1/2 23:15:00"), ("weekly", "Fri *-*-* 23:15:00"),
                                ("rubbish", "*-*-* 23:15:00")):
            self.do("set_schedule", frequency, 23, 15, "Fri")
            self.assertIn(f"OnCalendar={want}\n", self.read(self.m.DROPIN))
        self.do("set_schedule", "daily", 99, -4, "Someday")
        self.assertIn("OnCalendar=*-*-* 23:00:00\n", self.read(self.m.DROPIN))

    def test_only_by_hand(self):
        s = self.do("set_schedule", "manual", 4, 0, "Sun")
        self.assertEqual((s["frequency"], s["next_run"]), ("manual", None))
        self.assertIn(["systemctl", "disable", "--now", "upkeep-run.timer"], self.ran)

    def test_switched_off_from_konsole(self):
        self.put(os.path.join(self.m.SETTINGS, "schedule.json"), '{"frequency": "daily", "hour": 6}')
        self.says["is-enabled"] = (1, "disabled\n", "")
        self.assertEqual(self.do("get_schedule")["frequency"], "manual")


if __name__ == "__main__":
    unittest.main()
