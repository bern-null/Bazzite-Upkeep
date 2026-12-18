"""Tests for everything that changes the PC, on a make-believe one (see pretend_pc.py). Linux only.
python3 -m unittest discover tests"""
import io
import json
import os
import struct
import subprocess
import sys
import unittest
import zipfile
from unittest import mock

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("needs Linux")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pretend_pc import STEAM_NEW, STEAM_OLD, Pc, decky_program, sha, u  # noqa: E402


class Case(unittest.TestCase):
    def pc(self, **kw):
        pc = Pc(**kw)
        self.addCleanup(pc.clean)
        return pc

    def good_pc(self, **kw):
        """A PC that Upkeep has seen working, so there is a save point."""
        pc = self.pc(**kw)
        pc.do("cmd_scan")
        self.assertEqual(pc.view()["phase"], "clear", pc.view()["checks"])
        self.assertEqual(len(pc.do("all_saves")), 1)
        return pc


class Saves(Case):
    def test_a_good_scan_makes_one_save_point_and_the_next_reuses_it(self):
        pc = self.good_pc()
        s = pc.do("all_saves")[0]
        self.assertTrue(s["good"])
        self.assertEqual((s["decky"]["version"], s["steam"]["version"], sorted(s["plugins"])),
                         ("v3.3.1", STEAM_OLD, ["Alpha", "Beta", "Gamma"]))
        pc.do("cmd_scan")
        self.assertEqual(len(pc.do("all_saves")), 1)
        pc.do("cmd_save")
        self.assertEqual(sorted(x["kind"] for x in pc.do("all_saves")), ["auto", "yours"])

    def test_a_bad_scan_makes_none(self):
        pc = self.pc()
        pc.bad.add(("Alpha", "1.0"))
        pc.start_decky()
        pc.clock.now += 90
        pc.do("cmd_scan")
        self.assertEqual((pc.view()["phase"], pc.do("all_saves")), ("alert", []))

    def test_a_waiting_steam_update_is_not_saved_as_the_one_that_worked(self):
        pc = self.good_pc()
        pc.install_steam(STEAM_NEW)   # downloaded, but Steam still runs the old one
        pc.do("cmd_save")
        self.assertEqual({s["steam"]["version"] for s in pc.do("all_saves")}, {STEAM_OLD})
        fresh = self.pc()
        fresh.install_steam(STEAM_NEW)
        fresh.do("cmd_save")
        s = fresh.do("all_saves")[0]
        self.assertIsNone(s["steam"])
        self.assertIn("already waiting", s["notes"][0])

    def test_a_damaged_package_is_not_kept(self):
        pc = self.pc()
        folder = os.path.join(pc.ctx.steam, "package")
        name = next(n for n in os.listdir(folder) if n.startswith("client.zip.vz"))
        pc.write(os.path.join(folder, name), b"broken")
        pc.do("cmd_save")
        self.assertIsNone(pc.do("all_saves")[0]["steam"])
        self.assertEqual(os.listdir(os.path.join(pc.ctx.store, "items", "steam")), [])

    def test_old_decky_copies_are_only_taken_if_they_are_the_real_thing(self):
        pc = self.pc()
        real, fake = decky_program("v3.2.0"), b"\x7fELF something else"
        for stamp, version, data in (("2026-01-01_0000", "v3.2.0", real), ("2026-01-02_0000", "v3.1.0", fake)):
            pc.write(os.path.join(pc.ctx.backups, stamp, "decky", "PluginLoader"), data)
            pc.write(os.path.join(pc.ctx.backups, stamp, "decky", "version"), version)
        with mock.patch.dict(u.DECKY_SHA256, {"v3.2.0": sha(real), "v3.1.0": sha(b"real one")}):
            pc.do("cmd_scan")
        self.assertEqual([c["version"] for c in pc.do("decky_copies")], ["v3.3.1", "v3.2.0"])

    def test_pruning_keeps_what_matters(self):
        pc = self.good_pc(KEEP_BACKUPS="2")
        pc.do("cmd_save")
        yours = next(s["id"] for s in pc.do("all_saves") if s["kind"] == "yours")
        pc.install_steam(STEAM_NEW)
        pc.crash_pairs.clear()
        pc.start_steam()
        for n in range(6):
            pc.clock.now += 90
            pc.put_plugin("Alpha", f"1.{n + 1}")
            pc.start_decky()
            pc.clock.now += 90
            pc.do("cmd_scan", after_steam=True)
            self.assertEqual(pc.view()["phase"], "clear", pc.view()["checks"])
        left = pc.do("all_saves")
        self.assertIn(yours, [s["id"] for s in left])
        self.assertTrue(any(s["steam"]["version"] == STEAM_OLD for s in left))
        self.assertTrue(3 <= len(left) <= 6, len(left))
        for s in left:   # every copy a save point names is still there and whole
            self.assertTrue(pc.do("kept_steam", s["steam"]["version"]))
            self.assertTrue(pc.do("kept_decky", s["decky"]["item"]))
            for d, p in s["plugins"].items():
                self.assertTrue(pc.do("kept_tree", p["item"], "plugin", d))
        kept = os.listdir(os.path.join(pc.ctx.store, "items", "plugin", "Alpha"))
        self.assertEqual(len(kept), len({s["plugins"]["Alpha"]["item"] for s in left}))

    def test_settings_copies_are_private(self):
        pc = self.good_pc()
        root = os.path.join(pc.ctx.store, "items", "settings", "Alpha")
        self.assertEqual([oct(os.stat(os.path.join(root, n)).st_mode & 0o777) for n in os.listdir(root)], ["0o700"])

    def test_somebody_elses_folder_is_refused(self):
        pc = self.pc()
        os.mkdir(pc.ctx.store)
        os.chmod(pc.ctx.store, 0o777)
        with self.assertRaises(RuntimeError):
            pc.do("cmd_save")


class GoingBack(Case):
    def test_one_plugin_and_undo(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.put_plugin("Alpha", "1.1")
        pc.start_decky()
        self.assertTrue(pc.do("cmd_load", save, ["plugin:Alpha"]))
        self.assertEqual((pc.version("Alpha"), pc.version("Beta"), pc.decky()), ("1.0", "2.0", "v3.3.1"))
        self.assertEqual(pc.said(), "Went back to Alpha 1.0. It works.")
        self.assertEqual(pc.state()["plugin_skip"], {"Alpha": "1.1"})
        self.assertEqual(pc.view()["undo"]["text"], "Went back to Alpha 1.0")
        self.assertTrue(pc.do("cmd_undo"))
        self.assertEqual(pc.version("Alpha"), "1.1")
        self.assertFalse(os.path.exists(os.path.join(pc.ctx.store, "staging")))   # where plugins are put together
        self.assertEqual(sorted(os.listdir(pc.ctx.plugins_dir)), ["Alpha", "Beta", "Gamma"])

    def test_the_skipped_version_does_not_come_straight_back(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.put_plugin("Alpha", "1.1")
        pc.start_decky()
        pc.do("cmd_load", save, ["plugin:Alpha"])
        pc.release_decky("v3.3.1")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.do("cmd_run", False)
        self.assertEqual(pc.version("Alpha"), "1.0")
        self.assertIn("On hold since you went back", json.dumps(pc.report()))
        pc.store_has("Alpha", "1.2", "1.1", "1.0")
        pc.do("cmd_run", False)
        self.assertEqual(pc.version("Alpha"), "1.2")

    def test_everything_at_once(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        for name, v in (("Alpha", "9"), ("Beta", "9")):
            pc.put_plugin(name, v)
        pc.put_decky("v3.4.0")
        pc.start_decky()
        self.assertTrue(pc.do("cmd_load", "last", []), pc.said())
        self.assertEqual((pc.version("Alpha"), pc.version("Beta"), pc.version("Gamma"), pc.decky()),
                         ("1.0", "2.0", "3.0", "v3.3.1"))
        self.assertEqual(pc.state()["decky_skip"], "v3.4.0")
        self.assertTrue(pc.do("cmd_load", save, []))
        self.assertIn("already", pc.said())

    def test_steam_and_decky_together(self):
        """The night of December 16, with Upkeep there."""
        pc = self.good_pc()
        pc.steam_updates_itself(STEAM_NEW)
        pc.do("cmd_scan", after_steam=True)
        view = pc.view()
        self.assertEqual((view["phase"], view["verdict"]["cause"]), ("alert", "steam"))
        fix = view["fixes"][0]
        self.assertEqual((fix["do"], fix["items"]), ("load", ["steam"]))
        self.assertTrue(pc.do("cmd_load", fix["save"], fix["items"]), pc.said())
        self.assertEqual((pc.installed_steam(), pc.steam["version"]), (STEAM_OLD, STEAM_OLD))
        self.assertEqual(pc.view()["phase"], "clear")
        self.assertEqual(pc.view()["proof"]["key"], "steam")
        self.assertEqual(pc.state()["pairs"], {f"{STEAM_OLD}|3.3.1": "ok", f"{STEAM_NEW}|3.3.1": "crash"})
        self.assertTrue(pc.view()["steam"]["held"] and pc.view()["steam"]["ours"])

    def test_the_manual_never_sends_anyone_to_a_decky_that_crashes(self):
        def decky_page(pc):
            page = next(p for p in pc.view()["manual"] if p["id"] == "decky")
            return " ".join(s["text"] for s in page["steps"]), [s.get("cmd") for s in page["steps"]]
        text, cmds = decky_page(self.good_pc())             # the old Steam, where Decky 4.0.0 crashes
        self.assertNotIn("decky.xyz", text)
        self.assertIn("Decky 4.0.0 doesn't start", text)
        self.assertIn("sudo upkeep reinstall-decky", cmds)
        text, cmds = decky_page(self.good_pc(decky="v4.0.0", steam=STEAM_NEW))   # nothing newer is known to crash
        self.assertIn("decky.xyz", text)
        self.assertNotIn("sudo upkeep reinstall-decky", cmds)

    def test_steam_without_game_mode_is_left_to_the_owner(self):
        pc = self.good_pc()
        pc.auto_steam = False
        pc.steam_updates_itself(STEAM_NEW)
        pc.do("cmd_scan", after_steam=True)
        self.assertEqual(pc.view()["fixes"][0]["do"], "manual")
        self.assertFalse(pc.do("cmd_load", "last", ["steam"]))
        self.assertIn("Do it yourself page", pc.said())
        self.assertEqual(pc.installed_steam(), STEAM_NEW)
        self.assertFalse(pc.do("cmd_load", "last", []))     # nothing else differs, so say so here as well
        self.assertIn("Do it yourself page", pc.said())

    def test_steam_that_does_not_come_back(self):
        pc = self.good_pc()
        pc.steam_updates_itself(STEAM_NEW)
        pc.game_mode_restarts_steam = lambda: None
        self.assertFalse(pc.do("cmd_load", "last", ["steam"]))
        self.assertIn("nothing was changed", pc.said())
        self.assertFalse(os.path.exists(os.path.join(pc.ctx.home, ".config", "environment.d", "98-upkeep-steam.conf")))

    def test_steam_that_refuses_takes_decky_back_out(self):
        """Steam and Decky go back together or not at all: an old Decky under the new Steam is the crash itself."""
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.install_steam(STEAM_NEW)
        pc.put_decky("v4.0.0")
        pc.start_steam()
        pc.game_mode_restarts_steam = lambda: None      # Steam closes, and Game Mode never runs Upkeep's script
        self.assertFalse(pc.do("cmd_load", save, ["decky", "steam"]))
        self.assertIn("Everything else was put back the way it was", pc.said())
        self.assertEqual((pc.decky(), pc.installed_steam(), pc.decky_on), ("v4.0.0", STEAM_NEW, True))
        state = pc.state()
        self.assertTrue("undo" not in state and "decky_skip" not in state, state)

    def test_a_game_opened_before_steam_closes(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.install_steam(STEAM_NEW)
        pc.put_decky("v4.0.0")
        pc.start_steam()
        real = pc.start_decky

        def start_decky():      # Decky comes up with the old version, and right then somebody starts a game
            real()
            pc.game = True
        pc.start_decky = start_decky
        self.assertFalse(pc.do("cmd_load", save, ["decky", "steam"]))
        self.assertIn("A game was opened", pc.said())
        self.assertEqual((pc.decky(), pc.installed_steam()), ("v4.0.0", STEAM_NEW))
        self.assertFalse(pc.ran("steam", "-shutdown"))

    def test_a_copy_that_is_gone_is_never_passed_over(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.steam_updates_itself(STEAM_NEW)
        u.shutil.rmtree(os.path.join(pc.ctx.store, "items", "steam", STEAM_OLD))
        pc.do("cmd_scan", after_steam=True)
        fixes = pc.view()["fixes"]                                  # nothing it can't do is offered
        self.assertEqual([f["do"] for f in fixes], ["run", "manual"], fixes)
        self.assertFalse([f for f in fixes if "steam" in (f.get("items") or [])], fixes)
        self.assertFalse(pc.do("cmd_load", save, ["steam", "decky"]))
        self.assertEqual(pc.said(), f"The copy of Steam {STEAM_OLD} is gone, so nothing was changed")
        self.assertFalse(pc.do("cmd_load", save, ["plugin:Nope"]))
        self.assertEqual(pc.said(), "Nope isn't in that save point")

    def test_a_pair_that_crashes_is_refused(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.install_steam(STEAM_NEW)
        pc.put_decky("v4.0.0")
        pc.start_steam()
        self.assertFalse(pc.do("cmd_load", save, ["decky"]))
        self.assertIn("doesn't start on Steam", pc.said())
        self.assertEqual(pc.decky(), "v4.0.0")
        self.assertTrue(pc.do("cmd_load", save, ["decky", "steam"]), pc.said())
        self.assertEqual((pc.decky(), pc.installed_steam()), ("v3.3.1", STEAM_OLD))

    def test_an_old_decky_that_does_not_start_is_undone(self):
        pc = self.good_pc()
        save = pc.do("all_saves")[0]["id"]
        pc.put_decky("v3.4.0")
        pc.put_plugin("Alpha", "1.1")
        pc.start_decky()
        pc.wont_start.add("v3.3.1")
        self.assertFalse(pc.do("cmd_load", save, []))
        self.assertIn("left as it was", pc.said())
        self.assertEqual((pc.decky(), pc.version("Alpha"), pc.decky_on), ("v3.4.0", "1.1", True))
        self.assertNotIn("undo", pc.state())

    def test_a_damaged_copy_changes_nothing(self):
        pc = self.good_pc()
        s = pc.do("all_saves")[0]
        pc.put_plugin("Alpha", "1.1")
        pc.put_plugin("Beta", "2.1")
        pc.write(os.path.join(pc.ctx.store, "items", "plugin", "Beta", s["plugins"]["Beta"]["item"], "files", "main.py"), "oops")
        pc.start_decky()
        self.assertFalse(pc.do("cmd_load", s["id"], []))
        self.assertIn("Beta is damaged", pc.said())
        self.assertEqual((pc.version("Alpha"), pc.version("Beta")), ("1.1", "2.1"))

    def test_not_while_a_game_is_open(self):
        pc = self.good_pc()
        pc.put_plugin("Alpha", "1.1")
        pc.start_decky()
        pc.game = True
        before = len(pc.ran("systemctl", "restart"))
        for name, args in (("cmd_load", ("last", ["plugin:Alpha"])), ("cmd_switch", (["plugin:Alpha"], False)),
                           ("cmd_restart", ()), ("cmd_repair", ())):
            self.assertFalse(pc.do(name, *args), name)
            self.assertIn("A game is open", pc.said())
        self.assertEqual((pc.version("Alpha"), len(pc.ran("systemctl", "restart"))), ("1.1", before))

    def test_a_plugin_that_was_removed_since(self):
        pc = self.good_pc()
        u.shutil.rmtree(os.path.join(pc.ctx.plugins_dir, "Beta"))
        pc.put_plugin("Alpha", "1.1")
        pc.start_decky()
        self.assertTrue(pc.do("cmd_load", "last", []), pc.said())   # everything, but not what the owner took off
        self.assertEqual((pc.version("Alpha"), pc.version("Beta")), ("1.0", None))
        good = next(s["id"] for s in pc.do("all_saves") if "Beta" in s["plugins"])
        self.assertTrue(pc.do("cmd_load", good, ["plugin:Beta"]), pc.said())
        self.assertEqual(pc.version("Beta"), "2.0")


class Switches(Case):
    def test_off_undo_and_on(self):
        pc = self.good_pc()
        self.assertTrue(pc.do("cmd_switch", ["plugin:Alpha"], False))
        loader = os.path.join(pc.ctx.settings_dir, "loader.json")
        self.assertEqual(u.read_json(loader), {"branch": 0, "disabled_plugins": ["Alpha"]})
        self.assertTrue(next(e["off"] for e in pc.view()["equipment"] if e["name"] == "Alpha"))
        self.assertTrue(pc.do("cmd_undo"))
        self.assertEqual(u.read_json(loader)["disabled_plugins"], [])
        stop = pc.calls.index(["systemctl", "stop", u.DECKY_SERVICE])
        self.assertIn(["systemctl", "restart", u.DECKY_SERVICE], pc.calls[stop:])

    def test_upkeep_stays_on(self):
        pc = self.pc(plugins=[("Upkeep", u.VERSION)])
        self.assertFalse(pc.do("cmd_switch", ["plugin:Upkeep"], False))


class DeckyDown(Case):
    """The bug that mattered most: a Decky that didn't answer used to be "fixed" with the newest one."""

    def test_the_start_up_check_never_changes_the_version(self):
        pc = self.good_pc()
        pc.release_decky("v3.3.1")
        pc.release_decky("v4.0.0")
        pc.write(pc.ctx.loader_bin, b"damaged", 0o755)
        pc.start_decky()
        self.assertFalse(pc.decky_on)
        pc.do("cmd_boot")
        self.assertEqual((pc.decky(), pc.decky_on), ("v3.3.1", True))
        self.assertIn("Put a fresh copy of Decky v3.3.1 in place", json.dumps(pc.report()["health"]))

    def test_from_the_internet_it_is_the_same_version_too(self):
        pc = self.pc()
        pc.release_decky("v3.3.1")
        pc.release_decky("v4.0.0")
        pc.write(pc.ctx.loader_bin, b"damaged", 0o755)
        pc.start_decky()
        self.assertTrue(pc.do("cmd_repair"), pc.said())
        self.assertEqual(pc.decky(), "v3.3.1")

    def test_a_version_file_that_is_ahead_of_the_program(self):
        """Decky's own update was cut off halfway: the file says 4.0.0, the program is still 3.3.1."""
        pc = self.good_pc()
        pc.write(pc.ctx.loader_ver, "v4.0.0")
        self.assertEqual(pc.do("decky_version"), "v3.3.1")
        pc.do("cmd_scan")
        self.assertEqual(pc.view()["phase"], "clear")
        self.assertTrue(pc.do("cmd_repair"), pc.said())
        self.assertEqual(pc.decky(), "v3.3.1")

    def test_only_a_version_number_is_taken_from_the_version_file(self):
        pc = self.pc()
        for text in ("../../etc/passwd", "v3.3.1\n/x", "", "x" * 500):
            pc.write(pc.ctx.loader_ver, text)
            self.assertIsNone(pc.do("decky_version"), text)
        with self.assertRaises(RuntimeError):
            pc.do("keep_decky", pc.ctx.loader_bin, "../x")
        self.assertFalse(pc.do("cmd_repair"))
        self.assertIn("can't tell which Decky version", pc.said())

    def test_a_download_nobody_can_check_is_refused(self):
        pc = self.pc(decky="v3.9.9")
        pc.release_decky("v3.9.9", digest=False)
        pc.write(pc.ctx.loader_bin, b"damaged", 0o755)
        pc.start_decky()
        self.assertFalse(pc.do("cmd_repair"))
        self.assertIn("no checksum", pc.said())

    def test_a_wrong_download_is_refused(self):
        pc = self.pc()
        pc.release_decky("v3.3.1")
        pc.net["https://github.com/decky/v3.3.1/PluginLoader"] = b"\x7fELF not it"
        pc.write(pc.ctx.loader_bin, b"damaged", 0o755)
        pc.start_decky()
        self.assertFalse(pc.do("cmd_repair"))
        self.assertIn("checksum", pc.said())
        with open(pc.ctx.loader_bin, "rb") as f:
            self.assertEqual(f.read(), b"damaged")

    def test_hands_off_while_a_game_is_open(self):
        for kind in ("game", "wine"):
            pc = self.good_pc()
            pc.decky_on = False
            setattr(pc, kind, True)
            before = len(pc.calls)
            pc.do("cmd_boot")
            self.assertFalse(any("restart" in c for c in pc.calls[before:]))
            self.assertIn("because a game is open", json.dumps(pc.report()["health"]))

    def test_rollback_from_a_copy_and_from_github(self):
        pc = self.pc(decky="v3.4.0")
        pc.release_decky("v3.3.1", latest=False)
        pc.release_decky("v3.4.0")
        self.assertTrue(pc.do("cmd_rollback_decky"), pc.said())
        self.assertEqual((pc.decky(), pc.state()["decky_skip"]), ("v3.3.1", "v3.4.0"))
        pc.do("cmd_run", False)
        self.assertEqual(pc.decky(), "v3.3.1")
        self.assertIn("On hold since you went back", json.dumps(pc.report()))
        self.assertTrue(pc.do("cmd_undo"), pc.said())
        self.assertEqual(pc.decky(), "v3.4.0")
        pc.net.clear()   # now without internet
        self.assertTrue(pc.do("cmd_rollback_decky"), pc.said())
        self.assertEqual(pc.decky(), "v3.3.1")

    def test_rollback_that_does_not_start(self):
        pc = self.pc(decky="v3.4.0")
        pc.release_decky("v3.3.1", latest=False)
        pc.release_decky("v3.4.0")
        pc.wont_start.add("v3.3.1")
        self.assertFalse(pc.do("cmd_rollback_decky"))
        self.assertEqual((pc.decky(), pc.decky_on), ("v3.4.0", True))
        self.assertNotIn("decky_skip", pc.state())


class Updates(Case):
    def test_an_ordinary_night(self):
        pc = self.good_pc()
        pc.release_decky("v3.3.1")
        pc.release_decky("v3.4.0")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.store_has("Beta", "2.0")
        pc.do("cmd_run", False)
        self.assertEqual((pc.decky(), pc.version("Alpha"), pc.version("Beta")), ("v3.4.0", "1.1", "2.0"))
        self.assertEqual(pc.view()["phase"], "clear")
        self.assertEqual(pc.report()["issues"], [])
        newest = pc.do("all_saves")[0]
        self.assertTrue(newest["good"] and newest["decky"]["version"] == "v3.4.0")
        self.assertTrue(pc.do("cmd_load", pc.do("all_saves")[1]["id"], []), pc.said())
        self.assertEqual((pc.decky(), pc.version("Alpha")), ("v3.3.1", "1.0"))

    def test_decky_waits_while_steam_is_held_back(self):
        pc = self.good_pc()
        pc.write(os.path.join(pc.ctx.steam, "steam.cfg"), u.STEAM_HOLD)
        pc.release_decky("v5.0.0")
        pc.do("cmd_run", False)
        self.assertEqual(pc.decky(), "v3.3.1")
        pc.do("cmd_run", True, ["decky"])   # picked by name
        self.assertEqual(pc.decky(), "v5.0.0")

    def test_decky_that_is_known_to_crash_on_this_steam_waits(self):
        pc = self.good_pc()
        pc.release_decky("v4.0.0")
        pc.do("cmd_run", False)
        self.assertEqual(pc.decky(), "v3.3.1")
        self.assertIn("doesn't start on the Steam version you have", json.dumps(pc.report()))

    def test_a_decky_update_that_does_not_start(self):
        pc = self.good_pc()
        pc.release_decky("v3.4.0")
        pc.wont_start.add("v3.4.0")
        pc.do("cmd_run", False)
        self.assertEqual((pc.decky(), pc.decky_on), ("v3.3.1", True))
        issue = next(i for i in pc.report()["issues"] if i["name"] == "Decky")
        self.assertEqual((issue["problem"], issue["action"]), ("Update to v3.4.0 failed", "Put the previous version back"))
        self.assertEqual((pc.state()["decky_skip"], pc.state()["decky_skip_why"]), ("v3.4.0", "failed"))
        restarts = len(pc.ran("systemctl", "restart"))
        pc.do("cmd_run", False)                # the next night doesn't try the same one again
        self.assertEqual(len(pc.ran("systemctl", "restart")), restarts)
        self.assertIn("It didn't start here when Upkeep tried it", json.dumps(pc.report()))
        pc.wont_start.clear()
        pc.do("cmd_run", True, ["decky"])      # picked by name
        self.assertEqual(pc.decky(), "v3.4.0")
        self.assertNotIn("decky_skip", pc.state())

    def test_a_steam_update_that_waits_for_a_restart(self):
        """Two Steams to fit then: the one that runs, and the one that starts next."""
        pc = self.good_pc()
        pc.install_steam(STEAM_NEW)            # downloaded; the Steam that runs is still the old one
        pc.release_decky("v4.0.0")
        pc.do("cmd_run", True, ["decky"])      # picked by name, and still never put under a Steam it crashes on
        self.assertEqual(pc.decky(), "v3.3.1")
        row = next(x for x in pc.report()["system"] if x["name"] == "Decky")
        self.assertTrue(row["locked"] and row["held"], row)
        pc.release_decky("v3.4.0")             # nothing is known about this one
        pc.do("cmd_run", False)
        self.assertEqual(pc.decky(), "v3.3.1")
        self.assertIn("waiting for Steam to restart", json.dumps(pc.report()))
        self.assertFalse(pc.do("cmd_rollback_decky"))   # nothing older either

    def test_a_decky_that_crashes_here_gets_the_one_known_to_fit(self):
        pc = self.pc(steam=STEAM_NEW)          # Decky 3.3.1 under the new Steam: the menu is dead
        pc.release_decky("v4.0.0", latest=False)
        pc.release_decky("v4.1.0")             # the newest, and nothing is known about it
        pc.do("cmd_scan")
        self.assertIn("Update Decky to 4.0.0", [f["title"] for f in pc.view()["fixes"]])
        pc.do("cmd_run", True, ["decky"])
        self.assertEqual(pc.decky(), "v4.0.0")
        self.assertEqual(pc.view()["phase"], "clear")

    def test_a_decky_known_to_work_does_not_wait_for_a_held_steam(self):
        pc = self.pc(steam=STEAM_NEW)
        pc.write(os.path.join(pc.ctx.steam, "steam.cfg"), u.STEAM_HOLD)
        pc.release_decky("v4.0.0")
        pc.do("cmd_run", False)
        self.assertEqual(pc.decky(), "v4.0.0")

    def test_a_game_opened_while_decky_downloads(self):
        pc = self.good_pc()
        pc.release_decky("v3.4.0")
        real = pc.download

        def download(url, dest, on_pct=None, timeout=300):
            pc.game = True
            return real(url, dest, on_pct, timeout)
        pc.download = download
        restarts = len(pc.ran("systemctl", "restart"))
        pc.do("cmd_run", False)
        self.assertEqual((pc.decky(), len(pc.ran("systemctl", "restart"))), ("v3.3.1", restarts))
        self.assertIn("Left for later, because a game was opened", json.dumps(pc.report()))

    def test_a_game_opened_while_plugins_download(self):
        pc = self.good_pc()
        pc.release_decky("v3.3.1")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.store_has("Beta", "2.1", "2.0")
        real = pc.download

        def download(url, dest, on_pct=None, timeout=300):
            pc.game = True
            return real(url, dest, on_pct, timeout)
        pc.download = download
        restarts = len(pc.ran("systemctl", "restart"))
        pc.do("cmd_run", False)
        # Alpha was already on its way in; Beta is left for later; and Decky isn't restarted under the game.
        self.assertEqual((pc.version("Alpha"), pc.version("Beta")), ("1.1", "2.0"))
        self.assertEqual(len(pc.ran("systemctl", "restart")), restarts)
        self.assertIn("restart_due", pc.state())
        self.assertIn("Decky loads them the next time it restarts", json.dumps(pc.report()["health"]))
        pc.game, pc.download = False, real
        pc.do("cmd_run", False)
        self.assertEqual(len(pc.ran("systemctl", "restart")), restarts + 1)   # one restart loads both
        self.assertEqual((pc.version("Beta"), "restart_due" in pc.state()), ("2.1", False))

    def test_plugins_in_a_folder_that_is_not_roots_own_are_left_alone(self):
        pc = self.good_pc()
        pc.release_decky("v3.3.1")
        pc.store_has("Alpha", "1.1", "1.0")
        os.chmod(pc.ctx.plugins_dir, 0o777)
        pc.do("cmd_run", False)
        self.assertEqual(pc.version("Alpha"), "1.0")
        self.assertIn("isn't root's own", json.dumps(pc.report()["issues"]))
        os.chmod(pc.ctx.plugins_dir, 0o755)
        aside = pc.ctx.plugins_dir + "-real"
        os.rename(pc.ctx.plugins_dir, aside)
        os.symlink(aside, pc.ctx.plugins_dir)     # a link where the folder was
        pc.do("cmd_run", False)
        self.assertEqual(u.read_json(os.path.join(aside, "Alpha", "package.json"))["version"], "1.0")

    def test_a_plugin_broken_by_its_update_goes_back(self):
        pc = self.good_pc()
        pc.release_decky("v3.3.1")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.store_has("Beta", "2.1", "2.0")
        pc.bad.add(("Alpha", "1.1"))
        pc.do("cmd_run", False)
        self.assertEqual((pc.version("Alpha"), pc.version("Beta")), ("1.0", "2.1"))
        row = next(p for p in pc.report()["plugins"] if p["name"] == "Alpha")
        self.assertEqual((row["status"], row["old"], row["new"]), ("rolled_back", "1.0", "1.1"))
        self.assertEqual(pc.state()["plugin_skip"], {"Alpha": "1.1"})
        self.assertEqual(pc.view()["phase"], "clear")

    def test_a_plugin_broken_by_steam_is_not_rolled_back(self):
        """Its own update isn't to blame when Steam changed as well."""
        pc = self.good_pc()
        pc.crash_pairs.clear()
        pc.release_decky("v3.3.1")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.bad.add(("Alpha", STEAM_NEW))
        pc.steam_updates_itself(STEAM_NEW)
        pc.do("cmd_run", False)
        self.assertEqual(pc.version("Alpha"), "1.1")

    def test_game_open_on_update_now(self):
        pc = self.good_pc()
        pc.release_decky("v3.4.0")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.game = True
        pc.do("cmd_run", True)
        self.assertEqual((pc.decky(), pc.version("Alpha")), ("v3.3.1", "1.0"))
        self.assertIn("a game is open", json.dumps(pc.report()["health"]))
        self.assertTrue(pc.ran("rpm-ostree", "upgrade", "--unchanged-exit-77"))

    def test_update_now_says_how_it_went(self):
        pc = self.good_pc()
        pc.do("cmd_run", False)
        self.assertNotEqual(u.read_json(pc.ctx.action_json)["action"], "update")    # the night run leaves a report instead
        pc.release_decky("v3.3.1")
        pc.store_has("Beta", "2.0")
        pc.do("cmd_run", True)
        self.assertEqual(pc.said(), "Nothing new to install.")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.do("cmd_run", True)
        self.assertEqual(pc.said(), "Updated Alpha. Everything works.")
        pc.store_has("Beta", "2.1", "2.0")
        pc.bad.add(("Beta", "2.1"))
        pc.do("cmd_run", True, ["plugin:Beta"])
        self.assertEqual(pc.said(), "Nothing was installed. Beta: Stopped working after its update.")
        self.assertFalse(u.read_json(pc.ctx.action_json)["ok"])

    def test_how_a_run_is_summed_up(self):
        row = lambda name, status: {"name": name, "status": status}
        r = {"system": [], "plugins": [row("A", "updated"), row("B", "updated")], "flatpaks": [row("C", "updated")], "issues": []}
        self.assertEqual(u.run_text(r, None), "Updated A, B and C. Everything works.")
        r["runtimes_updated"] = 3
        self.assertEqual(u.run_text(r, None), "Installed 4 updates. Everything works.")
        r["system"].append(row("Bazzite", "staged"))
        self.assertEqual(u.run_text(r, None), "Installed 5 updates. Restart the PC to finish the system update. Everything works.")

    def test_the_night_run_waits_for_the_game(self):
        pc = self.good_pc()
        pc.wine = True
        before = len(pc.calls)
        pc.do("cmd_run", False)
        self.assertEqual({c[0] for c in pc.calls[before:]}, {"pgrep"})

    def test_back_to_sleep_only_when_the_timer_woke_the_pc_and_nobody_is_there(self):
        def night(manual=False, **what):
            pc = self.good_pc(**{k: v for k, v in what.items() if k.isupper()})
            for k, v in what.items():
                if not k.isupper():
                    setattr(pc, k, v)
            pc.do("cmd_run", manual)
            return bool(pc.ran("systemctl", "suspend"))
        self.assertTrue(night(woke=True))
        self.assertFalse(night())                                   # the PC was on anyway
        self.assertFalse(night(woke=True, somebody=True))           # a controller was touched meanwhile
        self.assertFalse(night(woke=True, manual=True))             # somebody pressed Update now
        self.assertFalse(night(woke=True, SLEEP_AFTER_WAKE="no"))

    def test_asleep_with_a_game_open_is_left_exactly_as_it_was(self):
        pc = self.good_pc()
        pc.release_decky("v3.4.0")
        pc.woke = pc.game = True
        before, then = len(pc.calls), pc.clock.now
        pc.do("cmd_run", False)
        self.assertEqual({c[0] for c in pc.calls[before:]}, {"pgrep", "systemctl"})   # nothing was updated
        self.assertTrue(pc.ran("systemctl", "suspend"))
        self.assertGreaterEqual(pc.clock.now - then, 180)           # after three minutes for somebody to show up
        self.assertEqual(pc.decky(), "v3.3.1")
        pc.calls.clear()
        pc.somebody = True
        pc.do("cmd_run", False)
        self.assertFalse(pc.ran("systemctl", "suspend"))

    def test_a_game_opened_during_the_night_run_keeps_the_pc_on(self):
        pc = self.good_pc()
        pc.woke = True
        real = pc.sh

        def sh(cmd, ctx_user=None, timeout=600):
            if cmd[0] == "rpm-ostree":      # somebody sits down while the system update runs
                pc.wine = True
            return real(cmd, ctx_user, timeout)
        pc.sh = sh
        pc.do("cmd_run", False)
        self.assertFalse(pc.ran("systemctl", "suspend"))

    def test_without_a_save_point_nothing_is_replaced(self):
        pc = self.good_pc()
        pc.release_decky("v3.4.0")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.put_plugin("Beta", "2.2")
        with mock.patch.object(u, "copy_tree", side_effect=RuntimeError("No space left on device")):
            pc.do("cmd_run", True)
        self.assertEqual((pc.decky(), pc.version("Alpha")), ("v3.3.1", "1.0"))
        self.assertEqual(pc.report()["issues"][0]["name"], "Save point")

    def test_a_bad_zip_changes_nothing(self):
        evil = io.BytesIO()
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../evil", "x")
        for why in ("checksum", "different plugin", "unsafe", "isn't a Decky plugin"):
            pc = self.good_pc()
            pc.release_decky("v3.3.1")
            pc.store_has("Alpha", "1.1", "1.0")
            if why == "checksum":
                pc.net[u.STORE_CDN.format(hash=pc.store["Alpha"]["versions"][0]["hash"])] += b"x"
            elif why == "different plugin":
                pc.store_zip("Alpha", pc.zip_of("Omega", "1.1"))
            elif why == "unsafe":
                pc.store_zip("Alpha", evil.getvalue())
            else:
                empty = io.BytesIO()
                with zipfile.ZipFile(empty, "w") as z:
                    z.writestr("readme.txt", "x")
                pc.store_zip("Alpha", empty.getvalue())
            pc.do("cmd_run", True, ["plugin:Alpha"])
            self.assertEqual(pc.version("Alpha"), "1.0", why)
            issue = pc.report()["issues"][0]
            self.assertEqual(issue["problem"], "Update to 1.1 failed")
            self.assertIn(why, issue["reason"])

    def test_held_and_hand_patched_plugins(self):
        script = os.path.abspath(__file__)
        pc = self.good_pc(HOLD_PLUGINS="Alpha", FIX_SCRIPTS=f"Beta={script}")
        pc.release_decky("v3.3.1")
        pc.store_has("Alpha", "1.1", "1.0")
        pc.store_has("Beta", "2.1", "2.0")
        pc.do("cmd_run", True, ["plugin:Alpha", "plugin:Beta"])
        self.assertEqual((pc.version("Alpha"), pc.version("Beta")), ("1.0", "2.1"))
        self.assertEqual(pc.ran("bash"), [["bash", script]])
        self.assertIn("Your own changes are back in", json.dumps(pc.report()))

    def test_github_plugins_only_when_picked(self):
        pc = self.good_pc()
        pc.ctx.conf["GITHUB_PLUGINS"] = "Alpha=a/alpha, Beta=b/beta"
        pc.release_decky("v3.3.1")
        pc.store_has("Gamma", "3.0")
        pc.github_has("a/alpha", "Alpha", "1.1")
        pc.github_has("b/beta", "Beta", "2.1", digest=False)
        pc.do("cmd_run", False)
        self.assertEqual(pc.version("Alpha"), "1.0")
        pc.do("cmd_run", True, ["plugin:Alpha", "plugin:Beta"])
        self.assertEqual((pc.version("Alpha"), pc.version("Beta")), ("1.1", "2.0"))   # Beta's has no checksum

    def test_progress_is_finished_at_the_end(self):
        pc = self.good_pc()
        pc.release_decky("v3.4.0")
        pc.do("cmd_run", True)
        p = u.read_json(os.path.join(pc.ctx.base, "progress.json"))
        self.assertFalse(p["running"])
        self.assertEqual({i["state"] for i in p["items"]} - {"done", "skipped"}, set(), p["items"])


class Owner(Case):
    def test_reporting_and_taking_it_back(self):
        pc = self.good_pc()
        pc.do("cmd_report", ["plugin:Alpha"])
        self.assertEqual((pc.view()["phase"], pc.view()["broken"][0]["name"]), ("caution", "Alpha"))
        self.assertTrue(pc.view()["fixes"])
        pc.do("cmd_report", ["other"])
        self.assertIn("Something stopped working", pc.view()["headline"])
        pc.do("cmd_report", [])
        self.assertEqual((pc.view()["phase"], pc.view()["reported"]), ("clear", []))

    def test_reporting_something_that_is_not_there(self):
        pc = self.good_pc()
        self.assertFalse(pc.do("cmd_report", ["plugin:Gone"]))      # never turned into "everything works"
        self.assertEqual(pc.said(), "That plugin isn't installed any more")
        self.assertEqual(pc.view()["reported"], [])
        self.assertTrue(pc.do("cmd_report", ["plugin:Gone", "plugin:Alpha"]))
        self.assertEqual(pc.view()["reported"], ["plugin:Alpha"])
        u.shutil.rmtree(os.path.join(pc.ctx.plugins_dir, "Alpha"))
        pc.start_decky()
        pc.do("cmd_scan")
        self.assertEqual(pc.view()["reported"], [])                 # what was removed can't be broken any more

    def test_an_error_from_deckys_menu_needs_the_owners_word(self):
        pc = self.pc()
        pc.browser(pc.clock.now - 500, "Uncaught (in promise) TypeError: x is not a function",
                   "http://localhost:1337/frontend/chunk-AAA.js", 54)
        pc.do("cmd_scan")
        self.assertEqual(pc.view()["phase"], "caution")
        self.assertEqual(pc.do("all_saves"), [])                    # not kept as "the one that worked"
        self.assertEqual(pc.state().get("pairs") or {}, {})         # and no proof that this Steam and Decky fit
        self.assertTrue(pc.do("cmd_report", []))                    # the owner: it works
        self.assertEqual(pc.view()["phase"], "clear")
        pc.do("cmd_scan")
        self.assertEqual(pc.view()["phase"], "clear")               # it stays known
        self.assertEqual(pc.state()["pairs"], {f"{STEAM_OLD}|3.3.1": "ok"})

    def test_your_own_script_never_runs_under_a_game(self):
        script = os.path.join(self.pc().dir, "fix.sh")
        pc = self.good_pc(FIX_SCRIPTS=f"Alpha={script}")
        pc.write(script, "true\n")
        pc.game = True
        self.assertFalse(pc.do("cmd_fix", ["plugin:Alpha"]))
        self.assertIn("A game is open", pc.said())
        self.assertFalse(pc.ran("bash", script))
        pc.game = False
        self.assertTrue(pc.do("cmd_fix", ["plugin:Alpha"]), pc.said())
        self.assertFalse(pc.do("cmd_fix", ["plugin:Beta"]))
        self.assertIn("No script of yours", pc.said())

    def test_steam_hold_switch(self):
        pc = self.good_pc()
        cfg = os.path.join(pc.ctx.steam, "steam.cfg")
        self.assertTrue(pc.do("cmd_steam_hold", True))
        self.assertTrue(pc.view()["steam"]["held"])
        self.assertTrue(pc.do("cmd_steam_hold", False))
        self.assertFalse(os.path.exists(cfg))
        pc.write(cfg, u.STEAM_HOLD + "SomethingElse=1\n")
        self.assertFalse(pc.do("cmd_steam_hold", False))
        self.assertTrue(os.path.exists(cfg))

    def test_old_state_is_taken_over_but_not_trusted(self):
        pc = self.pc()
        pc.write(os.path.join(pc.ctx.base, "state.json"), json.dumps(
            {"decky_skip": "v4.0.0", "booted_version": "45.1", "distro": "bazzite", "undo": {"do": "load"}, "x": 1}))
        self.assertEqual(pc.do("load_state"), {"decky_skip": "v4.0.0", "booted_version": "45.1", "distro": "bazzite"})
        pc.write(os.path.join(pc.ctx.base, "state.json"), json.dumps({"decky_skip": "../../x", "distro": ["a"]}))
        self.assertEqual(pc.do("load_state"), {})

    def test_a_strange_report_file_is_ignored(self):
        pc = self.good_pc()
        for junk in ("[]", "{", '{"issues": 3}', '{"generated": "x", "issues": [1], "system": [], "plugins": [], '
                                                 '"flatpaks": [], "health": []}'):
            pc.write(pc.ctx.latest_json, junk)
            pc.do("cmd_boot")
            self.assertEqual(pc.report()["system"][0]["name"], "Bazzite")


class PowerCuts(Case):
    """Cut the power before every single step that changes a file, then start the PC again."""

    def cut(self, prepare, action):
        """Runs `action` over and over in a process of its own, stopping it dead one step later each time."""
        n = 0
        while True:
            n += 1
            pc = prepare()
            pid = os.fork()
            if pid == 0:
                left = [n]

                def dying(real):
                    def call(*a, **k):
                        left[0] -= 1
                        if left[0] == 0:
                            os._exit(9)
                        return real(*a, **k)
                    return call
                try:
                    for name in ("rename", "replace", "unlink", "rmdir", "mkdir", "chmod"):
                        setattr(os, name, dying(getattr(os, name)))
                    u.shutil.rmtree = dying(u.shutil.rmtree)
                    pc.sh = dying(pc.sh)
                    action(pc)
                except BaseException:
                    os._exit(3)
                os._exit(0)
            code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
            self.assertIn(code, (0, 9), f"step {n}")
            pc.clock.now += 100   # the PC starts again
            pc.start_steam()
            pc.start_decky()
            pc.clock.now += 120
            pc.do("cmd_boot")
            yield n, pc
            pc.clean()
            if code == 0:
                return

    def test_going_back(self):
        def prepare():
            pc = self.good_pc()
            pc.put_plugin("Alpha", "1.1")
            pc.put_plugin("Beta", "2.1")
            pc.put_decky("v3.4.0")
            pc.start_decky()
            return pc
        steps = 0
        for n, pc in self.cut(prepare, lambda pc: pc.do("cmd_load", "last", [])):
            steps = n
            self.check_whole(n, pc, {"Alpha": ("1.0", "1.1"), "Beta": ("2.0", "2.1")}, ("v3.3.1", "v3.4.0"))
        self.assertGreater(steps, 30)

    def test_updating(self):
        def prepare():
            pc = self.good_pc()
            pc.release_decky("v3.4.0")
            pc.store_has("Alpha", "1.1", "1.0")
            return pc
        for n, pc in self.cut(prepare, lambda pc: pc.do("cmd_run", True)):
            self.check_whole(n, pc, {"Alpha": ("1.0", "1.1"), "Beta": ("2.0",)}, ("v3.3.1", "v3.4.0"))

    def check_whole(self, n, pc, plugins, decky):
        self.assertIn(pc.decky(), decky, f"step {n}")
        self.assertTrue(pc.decky_on, f"step {n}")
        for name, versions in plugins.items():
            self.assertIn(pc.version(name), versions, f"step {n}: {name}")
            for f, text in pc.plugin_files(name, pc.version(name)).items():
                with open(os.path.join(pc.ctx.plugins_dir, name, f)) as fh:
                    self.assertEqual(fh.read(), text, f"step {n}: {name}/{f}")
        self.assertFalse(os.path.exists(pc.ctx.staging), f"step {n}")
        self.assertFalse(os.path.exists(pc.ctx.swap_path), f"step {n}")
        self.assertEqual(pc.view()["phase"], "clear", f"step {n}: {pc.view()['checks']}")


class PutBackScript(Case):
    """The real put-back.sh, with a stand-in for Steam that does what Steam's updater does."""
    STEAM = r'''#!/bin/bash
[ -n "$STEAMCMD$UPKEEP_CLIENTCMD" ] && leaked=" LEAKED"
echo "$*$leaked" >>"$HOME/steam-calls"
case "$*" in *-overridepackageurl*) ;; *) exit 0 ;; esac
[ -e "$HOME/.local/share/Steam/steam.cfg" ] && exit 1   # a held Steam doesn't update
[ -e "$HOME/refuse" ] && exit 1
url=$(sed 's/.*-overridepackageurl \([^ ]*\).*/\1/' <<<"$*")
name=steam_client_steamdeck_stable_steamrt64
curl -fs "$url$name" -o "$HOME/.local/share/Steam/package/$name.manifest" || exit 2
for f in $(grep -o '[a-z]*\.zip\.vz\.[0-9a-f_]*' "$HOME/.local/share/Steam/package/$name.manifest" | sort -u); do
  curl -fs "$url$f" -o "$HOME/.local/share/Steam/package/$f" || exit 3
done
exit 254
'''

    def run_script(self, pc, *args, **env):
        tools = os.path.join(pc.dir, "bin")
        pc.write(os.path.join(tools, "steam"), self.STEAM, 0o755)
        for name in ("systemctl", "pgrep"):   # not the real session of whoever runs the tests
            pc.write(os.path.join(tools, name), "#!/bin/bash\nexit 1\n", 0o755)
        script = os.path.join(pc.ctx.store, "items", "steam", STEAM_OLD, "put-back.sh")
        p = subprocess.run(["bash", script, *args], capture_output=True, text=True, timeout=120,
                           env={"HOME": pc.ctx.home, "PATH": tools + ":" + os.environ["PATH"], **env})
        calls = os.path.join(pc.ctx.home, "steam-calls")
        with open(calls) as f:
            return p.returncode, p.stdout + p.stderr, f.read().splitlines()

    def updated(self):
        pc = self.good_pc()
        pc.steam_updates_itself(STEAM_NEW)
        return pc

    def test_in_game_mode(self):
        pc = self.updated()
        hook = os.path.join(pc.ctx.home, ".config", "environment.d", "98-upkeep-steam.conf")
        pc.write(hook, "x")
        code, out, calls = self.run_script(pc, "--session", UPKEEP_CLIENTCMD="steam -gamepadui -steamdeck", STEAMCMD="x")
        self.assertEqual((code, pc.installed_steam()), (0, STEAM_OLD), out)
        self.assertEqual(calls[-1], "-gamepadui -steamdeck")
        self.assertFalse(os.path.exists(hook))
        with open(os.path.join(pc.ctx.steam, "steam.cfg")) as f:
            self.assertEqual(f.read(), u.STEAM_HOLD)
        self.assertEqual(u.read_json(os.path.join(pc.ctx.base, "steam-put-back.json"))["ok"], True)
        # Started again without a note: it only starts Steam.
        _, _, again = self.run_script(pc, "--session", UPKEEP_CLIENTCMD="steam -gamepadui -steamdeck")
        self.assertEqual(again[len(calls):], ["-gamepadui -steamdeck"])

    def test_steam_starts_even_if_it_fails(self):
        pc = self.updated()
        pc.write(os.path.join(pc.ctx.home, ".config", "environment.d", "98-upkeep-steam.conf"), "x")
        pc.write(os.path.join(pc.ctx.steam, "steam.cfg"), "Mine=1\n")
        pc.write(os.path.join(pc.ctx.home, "refuse"), "")
        code, out, calls = self.run_script(pc, "--session")
        self.assertEqual((code, pc.installed_steam()), (0, STEAM_NEW), out)
        self.assertEqual(calls[-1], "-gamepadui -steamos3 -steampal -steamdeck")
        with open(os.path.join(pc.ctx.steam, "steam.cfg")) as f:
            self.assertEqual(f.read(), "Mine=1\n")
        self.assertEqual(u.read_json(os.path.join(pc.ctx.base, "steam-put-back.json"))["ok"], False)

    def test_by_hand(self):
        pc = self.updated()
        code, out, calls = self.run_script(pc)
        self.assertEqual((code, pc.installed_steam(), len(calls)), (0, STEAM_OLD, 1), out)
        code, out, calls = self.run_script(pc)
        self.assertIn("already", out)
        self.assertEqual(len(calls), 1)


class Rescue(Case):
    def shortcuts(self, *entries):
        out = b"\x00shortcuts\x00"
        for n, (appid, exe) in enumerate(entries):
            out += b"\x00%d\x00" % n + b"\x02appid\x00" + struct.pack("<I", appid) + b"\x01AppName\x00Some name\x00"
            out += b"\x01Exe\x00" + exe.encode() + b"\x00\x00tags\x00\x010\x00fav\x00\x08\x08"
        return out + b"\x08\x08"

    def test_finding_it_in_the_library(self):
        pc = self.pc()
        path = os.path.join(pc.ctx.steam, "userdata", "123", "config", "shortcuts.vdf")
        pc.write(path, self.shortcuts((3000000001, '"/usr/bin/other"'), (3000000002, '"/x/upkeep-rescue"')))
        self.assertEqual(pc.do("rescue_entry"), (3000000002 << 32) | 0x02000000)
        for junk in (b"", b"\x00shortcuts", b"\x00shortcuts\x00\x00", b"\x09\x09\x09", os.urandom(200)):
            pc.write(path, junk)
            self.assertIsNone(pc.do("rescue_entry"))

    def test_when_it_opens(self):
        pc = self.good_pc()
        pc.write(os.path.join(pc.ctx.steam, "userdata", "123", "config", "shortcuts.vdf"),
                 self.shortcuts((3000000002, '"/x/upkeep-rescue"')))
        with mock.patch.object(u, "steam_js") as js:
            pc.do("cmd_boot")
            self.assertEqual(js.call_count, 0)          # all is well
            pc.steam_updates_itself(STEAM_NEW)
            pc.game = True
            pc.do("cmd_scan", after_steam=True)
            self.assertEqual(js.call_count, 0)          # never over a game
            pc.game = False
            pc.do("cmd_scan", after_steam=True)
            self.assertEqual(js.call_count, 1)
            pc.do("cmd_scan", after_steam=True)
            self.assertEqual(js.call_count, 1)          # once per Steam session
        self.assertIn(str((3000000002 << 32) | 0x02000000), js.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
