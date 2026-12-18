"""Tests for the checks and the cause finder. The log lines are real ones from 2026-12-16, when a Steam
update broke Decky on the PC Upkeep was made for, with names and numbers of people taken out.
No network, nothing installed:  python3 -m unittest discover tests"""
import copy
import datetime as dt
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
for name in ("fcntl", "pwd"):   # Linux-only; lets the tests run on Windows too
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = types.ModuleType(name)
import upkeep as u  # noqa: E402

OLD, NEW = "1794536281", "1797451042"   # the Steam that worked, and the one that came that night


def at(clock, day=16):
    return dt.datetime(2026, 12, day, *(int(x) for x in clock.split(":"))).timestamp()


# The process numbers, times and messages are the real ones.
CRASH = '''[4523:4523:1216/224957.681229:INFO:CONSOLE(54)] "Uncaught (in promise) TypeError: Cannot read properties of undefined (reading 'push')", source: http://localhost:1337/frontend/chunk-CFxgpTYP.js (54)
[4523:4523:1216/225201.361692:INFO:CONSOLE(54)] "Uncaught (in promise) TypeError: Cannot read properties of undefined (reading 'push')", source: http://localhost:1337/frontend/chunk-CFxgpTYP.js (54)
'''
NEW_DECKY = '''[11142:11142:1216/225556.649625:INFO:CONSOLE(16)] "Game Theme Music: game menu not found, "Change theme music" will be missing from it TypeError: Cannot convert undefined or null to object", source: https://steamloopback.host/chunk~3126832f23.js?contenthash=CGzBZlWe (16)
[11142:11142:1216/225556.667920:INFO:CONSOLE(16)] "%c Decky %c PluginLoader %c background: #16a085; color: black; background: #FF0000; background: transparent; Error loading plugin SteamGridDB (v1.8.1) TypeError: Cannot convert undefined or null to object", source: https://steamloopback.host/chunk~3126832f23.js?contenthash=CGzBZlWe (16)
'''
HEALTHY = '''[29321:29321:1216/230955.638012:WARNING:chrome_main_delegate.cc(748)] This is Chrome version 126.0.6478.183 (not a warning)
[29321:29321:1217/134259.323446:INFO:CONSOLE(11169)] "Uncaught TypeError: Cannot read properties of undefined (reading 'catch')", source: http://127.0.0.1:1337/plugins/Guided/dist/index.js?t=1797480597622 (11169)
[29321:29321:1217/134301.000001:INFO:CONSOLE(1)] "Trying to use ConfigContext without a provider!", source: https://steamloopback.host/library.js (1)
[29321:29321:1217/134302.000001:INFO:CONSOLE(1)] "[Hydra] Failed to connect WS: HTTPError: Request failed with status code 410 Gone: GET https://hydra-api", source: http://127.0.0.1:1337/plugins/Hydra/dist/index.js (1)
'''
LOADER = "%c Decky %c PluginLoader %c background: #16a085; color: black; background: #1abc9c; color: black; background: transparent; "


def loads(clock, *names, day=16):
    """What Steam's interface log says when Decky loads these plugins."""
    stamp = f"[2026-12-{day} {clock}] SteamUI: INFO: {LOADER}"
    return "".join(f"{stamp}Trying to load {n}\n{stamp}Loaded {n} in 89.10000000149012ms\n" for n in names)


PLUGINS = [("SteamGridDB", "1.8.1"), ("Game Theme Music", "1.7.1-1"), ("Steamcord", "1.49.9"), ("Guided", "1.6.0"),
           ("CSS Loader", "2.1.3"), ("Audio Loader", "1.6.1"), ("Volume Mixer", "1.2.1-1"), ("Speed Test", "1.0.2")]


def part(name, version, since=None):
    return {"name": name, "version": version, "id": version, "since": since}


def parts(steam=OLD, decky="3.3.1", steam_at=None, decky_at=None, **changed):
    """changed: Folder=(version, when)"""
    p = {"steam": part("Steam", steam, steam_at), "decky": part("Decky", decky, decky_at),
         "system": part("Bazzite", "45.20261104")}
    for name, version in PLUGINS:
        key = name.replace(" ", "")
        p[f"plugin:{key}"] = part(name, *changed.get(key, (version, at("12:00", day=1))))
    return p


class Session:
    """One Steam session as the checks see it."""

    def __init__(self, web="", ui="", pid=4523, since="22:49:51", now="22:55:00", day=16, dead=(), hello=None,
                 service=True, known=(), off=(), crashed=None):
        self.now = at(now, day)
        start = at(since, day)
        plugins = [{"dir": n.replace(" ", ""), "name": n, "version": v, "path": ROOT, "backend": True} for n, v in PLUGINS]
        seen = u.read_browser_log(web, pid, start, self.now, plugins)
        logs = u.read_ui_log(ui, start, plugins)
        files, os.path.isfile = os.path.isfile, lambda p: True   # every plugin has its files
        try:
            self.got = u.weigh(self.now, plugins, set(off), service, start, {"pid": pid, "version": None, "since": start},
                               logs, seen, hello and at(hello, day), {p["dir"] for p in plugins} - set(dead),
                               crashed or {}, {}, known, True)
        finally:
            os.path.isfile = files
        self.fails, self.notes = self.got["failures"], self.got["notes"]

    def judge(self, now_parts, good_parts, pairs=None, learned=()):
        first = min([u.epoch(e["time"]) for f in self.fails for e in f["events"]] or [self.now])
        return u.diagnose(self.fails, now_parts, good_parts, first, pairs or {}, learned)


ALL = [f"{n} (v{v})" for n, v in PLUGINS]
THAT_NIGHT = parts(NEW, steam_at=at("22:49:01"), Steamcord=("1.50.0", at("22:49:55")))


class ThatNight(unittest.TestCase):
    """22:49 on 2026-12-16: Steam updates itself, Steamcord updates itself a minute later, Decky's menu dies."""

    def test_steam_is_named_and_steamcord_is_not(self):
        s = Session(CRASH)
        self.assertEqual([f["kind"] for f in s.fails], ["menu"])
        self.assertEqual(s.fails[0]["times"], 2)
        v = s.judge(THAT_NIGHT, parts())
        self.assertEqual((v["cause"], v["word"], v["sure"], v["scope"]), ("steam", "Very likely", True, "menu"))
        steamcord = next(x for x in v["suspects"] if x["name"] == "Steamcord")
        self.assertEqual(steamcord["word"], "Unlikely")
        self.assertEqual(len(v["suspects"]), 2)
        cleared = " ".join(c["name"] for c in v["cleared"])
        for name in ("Decky 3.3.1", "Bazzite", "7 other plugins"):
            self.assertIn(name, cleared)
        self.assertIn(f"{OLD} → {NEW}", v["text"])

    def test_without_the_crash_lines_it_is_not_sure(self):
        """Same night, but nothing in the logs: only that Decky's menu never appeared."""
        s = Session(ui="[2026-12-16 22:40:00] SteamUI: INFO: something else\n"
                       "[2026-12-16 22:51:00] SteamUI: INFO: and more\n")
        self.assertEqual([(f["kind"], f["direct"]) for f in s.fails], [("menu", False)])
        v = s.judge(THAT_NIGHT, parts())
        self.assertEqual((v["sure"], v["word"], v["cause"]), (False, "Not sure", None))
        self.assertEqual({x["name"] for x in v["suspects"] if x["word"] == "Possibly"}, {"Steam", "Steamcord"})

    def test_the_way_back_is_steam_and_decky_together(self):
        v = Session(CRASH).judge(THAT_NIGHT, parts())
        saves = [save("2026-12-16_204700", OLD, "v3.3.1", good=True)]
        here = {"steam": NEW, "decky": "v3.3.1-x", "plugin:Steamcord": "1.50.0"}
        fixes = u.suggest(v, THAT_NIGHT, saves, [], {}, True, here)
        self.assertEqual((fixes[0]["do"], fixes[0]["items"]), ("load", ["steam"]))
        self.assertIn(f"Steam {OLD}", fixes[0]["title"])
        by_hand = u.suggest(v, THAT_NIGHT, saves, [], {}, False, here)[0]
        self.assertEqual((by_hand["do"], by_hand["page"]), ("manual", "steam"))
        no_copy = u.suggest(v, THAT_NIGHT, [], [], {"decky": "v4.0.0"}, True, here)[0]
        self.assertEqual((no_copy["do"], no_copy["items"]), ("run", ["decky"]))

    def test_a_known_bad_pair_without_a_copy(self):
        """Nothing changed and nothing was saved: never advise what would only crash the same way again."""
        for steam, decky, do in ((OLD, "4.0.0", "rollback"), (NEW, "3.3.1", "run")):
            now = parts(steam, decky)
            v = Session(CRASH).judge(now, copy.deepcopy(now), dict(u.KNOWN_PAIRS))
            self.assertEqual((v["word"], v["cause"], v["sure"], v["suspects"]), ("Very likely", "pair", True, []))
            self.assertEqual([f["do"] for f in u.suggest(v, now, [], [], {}, True, {})], [do])

    def test_after_the_new_decky(self):
        """22:55: Decky 4.0.0 is in. Its menu works, two plugins don't, and the logs name them."""
        ui = loads("22:55:56", "Steamcord (v1.50.0)", "Guided (v1.6.0)", "CSS Loader (v2.1.3)", "Audio Loader (v1.6.1)",
                   "Volume Mixer (v1.2.1-1)", "Speed Test (v1.0.2)", "Game Theme Music (v1.7.1-1)")
        s = Session(NEW_DECKY, ui, pid=11142, since="22:55:51", now="22:58:00")
        self.assertEqual(s.got["menu"], "ok")
        self.assertEqual([f["name"] for f in s.fails], ["SteamGridDB"])
        self.assertEqual([n["name"] for n in s.notes], ["Game Theme Music"])
        now = parts(NEW, "4.0.0", at("22:49:01"), at("22:55:51"), Steamcord=("1.50.0", at("22:49:55")))
        v = s.judge(now, parts())
        self.assertFalse(v["sure"])
        self.assertEqual({x["key"] for x in v["suspects"] if x["bars"] == 2}, {"steam", "decky"})

    def test_steam_back_and_everything_fine_confirms_it(self):
        state, good = {}, Session(HEALTHY, loads("23:10:00", *ALL), 29321, "23:09:55", "23:12:00")
        self.assertEqual((good.fails, good.notes), ([], []))
        self.assertTrue(u.is_good(good.got))
        back = dict(good.got, parts=parts(), off=[], time=good.now)
        before = {"state": "bad", "parts": parts(NEW), "off": [], "scope": "menu"}
        proof = u.learn(state, [before], back)
        self.assertEqual((proof["key"], proof["bad"], proof["good"]), ("steam", NEW, OLD))
        self.assertEqual(state["pairs"], {f"{OLD}|3.3.1": "ok", f"{NEW}|3.3.1": "crash"})
        # The same pair again, later: nothing left to guess.
        v = Session(CRASH).judge(THAT_NIGHT, parts(), u.known_pairs(state), {(NEW, "3.3.1")})
        self.assertEqual((v["word"], v["pair"]), ("Confirmed", True))

    def test_two_things_changed_confirms_nothing(self):
        state = {}
        back = {"parts": parts(), "off": [], "time": at("23:12:00")}
        self.assertIsNone(u.learn(state, [{"state": "bad", "parts": THAT_NIGHT, "off": [], "scope": "menu"}], back))
        self.assertNotIn("crash", state["pairs"].values())


def save(ident, steam, decky, good=False, **plugins):
    return {"id": ident, "time": "2026-12-16T20:47:00-05:00", "why": "", "good": good, "kind": "auto", "off": [],
            "steam": {"version": steam}, "decky": {"version": decky, "item": decky + "-x"},
            "plugins": {d: {"name": d, "version": v, "item": v} for d, v in plugins.items()}}


class OnePlugin(unittest.TestCase):
    def test_broken_by_its_own_update(self):
        web = NEW_DECKY.splitlines()[1] + "\n"
        s = Session(web, loads("22:55:56", *ALL[1:]), 11142, "22:55:51", "22:58:00")
        now = parts(SteamGridDB=("1.8.2", at("22:50:00")))
        v = s.judge(now, parts())
        self.assertEqual((v["cause"], v["word"], v["scope"]), ("plugin:SteamGridDB", "Very likely", "one"))
        fixes = u.suggest(v, now, [save("2026-12-16_204700", OLD, "v3.3.1", True, SteamGridDB="1.8.1")], [], {},
                          True, {"steam": OLD, "decky": "v3.3.1-x", "plugin:SteamGridDB": "1.8.2"})
        self.assertEqual((fixes[0]["do"], fixes[0]["items"]), ("load", ["plugin:SteamGridDB"]))
        self.assertEqual((fixes[1]["do"], fixes[1]["items"]), ("off", ["plugin:SteamGridDB"]))

    def test_broken_by_steam(self):
        web = NEW_DECKY.splitlines()[1] + "\n"
        s = Session(web, loads("22:55:56", *ALL[1:]), 11142, "22:55:51", "22:58:00")
        now = parts(NEW, steam_at=at("22:49:01"))
        v = s.judge(now, parts())
        self.assertEqual((v["cause"], v["word"], v["scope"]), ("steam", "Likely", "one"))
        fix = u.suggest(v, now, [], [], {"plugin:SteamGridDB": "1.9.0"}, True, {})[0]
        self.assertEqual((fix["do"], fix["items"]), ("run", ["plugin:SteamGridDB"]))

    def test_a_partner_that_changed(self):
        s = Session(ui=loads("22:55:56", *ALL), pid=1, since="22:55:51", now="22:58:00", dead=["Guided"])
        self.assertEqual(s.fails[0]["text"], "Its background part isn't running")
        v = s.judge(parts(Steamcord=("1.50.0", at("22:49:55"))), parts())
        self.assertEqual((v["cause"], v["word"]), ("plugin:Steamcord", "Likely"))

    def test_nothing_changed(self):
        s = Session(ui=loads("22:55:56", *ALL), pid=1, since="22:55:51", now="22:58:00", dead=["Guided"])
        v = s.judge(parts(), parts())
        self.assertEqual((v["cause"], v["word"], v["suspects"]), (None, "Not sure", []))
        self.assertEqual(u.suggest(v, parts(), [], [], {}, True, {})[0]["do"], "restart")

    def test_a_change_after_the_trouble_is_cleared(self):
        s = Session(CRASH)
        now = parts(NEW, steam_at=at("22:49:01"), SpeedTest=("1.0.3", at("22:53:00")))
        v = s.judge(now, parts())
        self.assertNotIn("Speed Test", [x["name"] for x in v["suspects"]])
        self.assertIn("Speed Test 1.0.3", [c["name"] for c in v["cleared"]])

    def test_started_and_never_finished(self):
        ui = loads("22:55:56", *ALL[:-1]) + f"[2026-12-16 22:55:57] SteamUI: INFO: {LOADER}Trying to load Speed Test (v1.0.2)\n"
        s = Session(ui=ui, pid=1, since="22:55:51", now="22:58:00")
        self.assertEqual([(f["name"], f["text"]) for f in s.fails], [("Speed Test", "It started loading and never finished")])


class Guesses(unittest.TestCase):
    def test_steam_and_decky_both_changed(self):
        v = Session(CRASH).judge(parts(NEW, "4.0.0", at("22:49:01"), at("22:49:10")), parts())
        self.assertEqual((v["sure"], v["cause"]), (False, "pair"))
        self.assertIn("Steam or Decky", v["text"])

    def test_no_history_uses_the_dates(self):
        v = Session(CRASH).judge(THAT_NIGHT, None)
        self.assertEqual((v["cause"], v["known_good"]), ("steam", False))

    def test_only_the_owner_noticed(self):
        p = parts(NEW, steam_at=at("22:49:01"))
        fails = u.reported_failures({"reported": {"keys": ["plugin:CSSLoader", "plugin:Gone"]}}, p)
        self.assertEqual([f["name"] for f in fails], ["CSS Loader"])
        v = u.diagnose(fails, p, parts(), at("23:00:00"), {})
        self.assertEqual((v["cause"], v["word"]), (None, "Not sure"))
        self.assertEqual(v["suspects"][0]["word"], "Possibly")

    def test_decky_service_down_after_its_update(self):
        s = Session(service=False)
        self.assertEqual({f["kind"] for f in s.fails}, {"service"})
        v = s.judge(parts(decky="4.0.0", decky_at=at("22:49:01")), parts())
        self.assertEqual((v["cause"], v["word"]), ("decky", "Very likely"))

    def test_text_never_mentions_nothing(self):
        """Every combination gives whole sentences, with no "None" in them."""
        good = parts()
        for steam in (OLD, NEW):
            for decky in ("3.3.1", "4.0.0"):
                for plug in ({}, {"Steamcord": ("1.50.0", at("22:49:55"))}, {"SpeedTest": ("2", at("22:49:55"))}):
                    for s in (Session(CRASH), Session(service=False), Session(NEW_DECKY, loads("22:55:56", *ALL[1:]), 11142),
                              Session(ui=loads("22:50:00", *ALL), dead=["Guided", "SpeedTest"])):
                        for g in (good, None):
                            now = parts(steam, decky, at("22:49:01"), at("22:49:01"), **plug)
                            v = s.judge(now, copy.deepcopy(g))
                            words = " ".join([v["headline"], v["text"], v["prove"]] + [x["why"] for x in v["suspects"]])
                            self.assertNotIn("None", words)
                            self.assertNotIn("  ", words)
                            self.assertNotIn("()", words)
                            for f in u.suggest(v, now, [save("2026-12-16_204700", OLD, "v3.3.1", True)], [], {}, True,
                                               {"steam": steam, "decky": f"v{decky}-x"}):
                                self.assertNotIn("None", f["title"] + f["text"])


class Logs(unittest.TestCase):
    def test_a_healthy_session_stays_quiet(self):
        """Guided prints an uncaught error in its own file even when everything works."""
        s = Session(HEALTHY, loads("23:10:00", *ALL), 29321, "23:09:55", "23:12:00")
        self.assertEqual((s.fails, s.notes, s.got["menu"]), ([], [], "ok"))

    def test_another_session_does_not_count(self):
        s = Session(CRASH, loads("23:10:00", *ALL), 29321, "23:09:55", "23:12:00")
        self.assertEqual(s.fails, [])

    def test_unknown_is_not_ok(self):
        s = Session()   # the log doesn't reach back to the start of the session
        self.assertEqual((s.fails, s.got["menu"]), ([], "unknown"))
        self.assertFalse(u.is_good(s.got))

    def test_a_new_error_is_noted_and_a_known_one_is_not(self):
        web = NEW_DECKY.splitlines()[0] + "\n"
        ui = loads("22:55:56", *ALL)
        s = Session(web, ui, 11142, "22:55:51", "22:58:00")
        self.assertEqual([n["name"] for n in s.notes], ["Game Theme Music"])
        again = Session(web, ui, 11142, "22:55:51", "22:58:00", known={u.message_key(s.notes[0]["text"])})
        self.assertEqual(again.notes, [])

    def test_hello_from_the_panel_proves_the_menu(self):
        self.assertEqual(Session(hello="22:54:00").got["menu"], "ok")
        self.assertEqual(Session(hello="22:40:00").got["menu"], "unknown")   # from before this session

    def test_an_error_from_deckys_own_menu_is_never_fine_by_itself(self):
        """Decky's menu printed an error of its own and the panel answered afterwards. It may work, it may be
        half broken. That is for the owner to say: until then nothing counts as proven to fit."""
        s = Session(CRASH, hello="22:54:00")
        self.assertEqual((s.got["menu"], s.fails), ("warn", []))
        self.assertEqual([n["key"] for n in s.notes], ["decky"])
        self.assertFalse(u.is_good(s.got))
        loaded = Session(CRASH, loads("22:53:00", *ALL))   # plugins loading after the error change nothing
        self.assertEqual((loaded.got["menu"], [n["key"] for n in loaded.notes]), ("warn", ["decky"]))
        said_fine = {u.message_key(s.notes[0]["text"])}
        self.assertEqual(Session(CRASH, hello="22:54:00", known=said_fine).got["menu"], "ok")

    def test_a_log_that_ends_before_steam_started_proves_nothing(self):
        """Nothing in Steam's log is newer than Steam's own start (somebody moved the clock): then the log
        saying nothing about Decky isn't a dead menu."""
        s = Session(ui="[2026-12-16 22:40:00] SteamUI: INFO: something else\n")
        self.assertEqual((s.fails, s.got["menu"]), ([], "unknown"))

    def test_a_menu_that_dies_later(self):
        ui = loads("22:49:54", *ALL)
        self.assertEqual(Session(CRASH, ui).got["menu"], "warn")
        self.assertEqual(Session(CRASH, ui, hello="22:49:56", now="23:30:00").got["menu"], "fail")

    def test_a_plugin_that_is_off_is_left_alone(self):
        s = Session(ui=loads("22:55:56", *ALL[1:]), pid=1, since="22:55:51", now="22:58:00", off=["SteamGridDB"],
                    dead=["SteamGridDB"])
        self.assertEqual(s.fails, [])
        self.assertEqual(s.got["plugins"]["SteamGridDB"]["state"], "off")
        self.assertTrue(u.is_good(s.got))

    def test_steam_updates(self):
        text = '''[2026-12-16 16:25:53] Downloaded new manifest: /steam_client_steamdeck_stable_steamrt64 version 1797451042, installed version 1794536281, existing pending version 0
[2026-12-16 22:48:45] Found pending update
[2026-12-16 22:49:01] Update complete, launching Steam...
[2026-12-16 22:49:47] Download skipped: /steam_client_steamdeck_stable_steamrt64 version 1797451042, installed version 1797451042, existing pending version 0
[2026-12-16 23:05:43] Downloaded new manifest: /steam_client_steamdeck_stable_steamrt64 version 1794536281, installed version 1797451042, existing pending version 0
[2026-12-16 23:06:08] Update complete, launching Steam...
[2026-12-16 23:09:55] Suppressing Steam update
'''
        self.assertEqual([(x["time"], x["from"], x["to"]) for x in u.read_steam_updates(text)],
                         [(at("22:49:01"), OLD, NEW), (at("23:06:08"), NEW, OLD)])

    def test_times(self):
        self.assertEqual(u.log_ts("[2026-12-16 22:49:54,769][INFO]: [updater] v1.50.0"), at("22:49:54"))
        utc = dt.datetime(2026, 12, 17, 3, 49, 54, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(u.log_ts("2026-12-17T03:49:54.123Z INFO guided"), utc)
        self.assertEqual(u.log_ts("2026-12-17T03:49:54+0000 x"), utc)
        self.assertIsNone(u.log_ts("no time here"))

    def test_crash_in_a_plugin_log(self):
        old = ["2026-12-16 10:00:00 INFO hi", "2026-12-16 10:00:01 ERROR x", "Traceback (most recent call last):", "ValueError: old"]
        self.assertIsNone(u.crash_lines(old, at("12:00:00")))
        new = old + ["2026-12-16 13:00:00 ERROR boom", "Traceback (most recent call last):", "  File x", "KeyError: 'a'"]
        self.assertEqual(u.crash_reason(u.crash_lines(new, at("12:00:00"))), "KeyError: 'a'")
        self.assertIsNone(u.crash_lines(["2026-12-16 13:00:00 ERROR only an error"], at("12:00:00")))

    def test_nothing_personal_gets_stored(self):
        dirty = "user 76561198012345678 at /home/somebody/x and /var/home/somebody/y from 192.168.1.20 " \
                "id 123456789012345678 key 0123456789abcdef0123456789abcdef0123456789abcdef me@example.com somebody"
        clean = u.scrub(dirty, "somebody")
        for secret in ("7656119", "somebody", "192.168", "123456789", "abcdef", "example.com"):
            self.assertNotIn(secret, clean)
        keep = "http://127.0.0.1:1337/plugins/Guided v1.7.1 chunk-CFxgpTYP.js Uncaught (in promise) TypeError"
        self.assertEqual(u.scrub(keep, "somebody"), keep)


class Pairs(unittest.TestCase):
    """Which Steam and Decky versions go together."""

    def test_a_crash_in_the_list_stays_a_crash(self):
        seen = {"pairs": {f"{NEW}|3.3.1": "ok", f"{OLD}|4.0.0": "ok", "1|2": "ok", "3|4": "crash", 5: "ok", "6": "ok"}}
        pairs = u.known_pairs(seen)
        self.assertEqual((pairs[(NEW, "3.3.1")], pairs[(OLD, "4.0.0")]), ("crash", "crash"))
        self.assertEqual((pairs[("1", "2")], pairs[("3", "4")]), ("ok", "crash"))
        self.assertEqual(u.known_pairs({"pairs": {f"{OLD}|3.3.1": "crash"}})[(OLD, "3.3.1")], "crash")   # seen here

    def test_the_decky_that_fits(self):
        pairs = u.known_pairs({})
        self.assertEqual(u.decky_that_fits(pairs, NEW, "3.3.1"), "4.0.0")
        self.assertIsNone(u.decky_that_fits(pairs, OLD, "3.3.1"))   # nothing newer is known to work with it
        self.assertEqual(u.crash_with(pairs, [NEW, OLD], "v4.0.0"), OLD)
        self.assertIsNone(u.crash_with(pairs, [NEW, None], "4.0.0"))

    def test_holding_a_decky_version(self):
        state = {}
        u.hold_decky(state, "v4.0.0", "failed")
        u.hold_decky(state, "v3.9.0")            # an older one never lowers the bar
        self.assertEqual((state["decky_skip"], state["decky_skip_why"]), ("v4.0.0", "failed"))
        u.hold_decky(state, "v4.1.0")
        self.assertEqual((state["decky_skip"], state["decky_skip_why"]), ("v4.1.0", "back"))

    def test_only_a_version_number_is_a_decky_version(self):
        for good in ("v3.3.1", "3.3.1", "v4.0.0-pre2", "v3.2.1.4"):
            self.assertTrue(u.DECKY_TAG.fullmatch(good), good)
        for bad in ("", "v3", "../../etc", "v3.3.1\nx", "v3.3.1/..", "3.3.1 ; rm", "v" + "1." * 40 + "1"):
            self.assertFalse(u.DECKY_TAG.fullmatch(bad), bad)


class Sleep(unittest.TestCase):
    """The PC only goes back to sleep after a run when the nightly timer woke it, and nobody else did."""

    def test_only_the_nightly_timer_counts(self):
        four = dt.datetime(2026, 12, 17, 4, 0, 30).timestamp()
        times = [(4, 0)]
        self.assertTrue(u.woke_for_this(four + 5, four, times))
        self.assertTrue(u.woke_for_this(four + 620, four + 600, times))      # the timer is up to ten minutes late on purpose
        self.assertFalse(u.woke_for_this(four + 300, four, times))           # awake for five minutes already: somebody is there
        self.assertFalse(u.woke_for_this(four + 5, 0, times))                # the PC didn't sleep at all
        self.assertFalse(u.woke_for_this(four + 5, four + 60, times))        # the clock makes no sense
        self.assertFalse(u.woke_for_this(four + 905, four + 900, times))     # a quarter past is not the timer's doing
        self.assertFalse(u.woke_for_this(four + 5, four, []))                # no schedule that can be read
        evening = dt.datetime(2026, 12, 17, 18, 0, 0).timestamp()
        self.assertFalse(u.woke_for_this(evening + 5, evening, times))       # woken by hand; the missed run starts at once
        late = dt.datetime(2026, 12, 17, 23, 59, 40).timestamp()
        self.assertTrue(u.woke_for_this(late + 30, late, [(0, 0)]))          # across midnight

    def test_reading_the_schedule(self):
        real = u.sh
        u.sh = lambda cmd, **k: (0, "{ OnCalendar=*-*-* 04:00:00 ; next_elapse=(null) }\n"
                                    "{ OnCalendar=Mon,Thu *-*-* 21:30:00 ; next_elapse=Thu 2026-12-17 21:30:00 CST }\n", "")
        try:
            self.assertEqual(u.nightly_times(), [(4, 0), (21, 30)])
            u.sh = lambda cmd, **k: (1, "", "Unit upkeep-run.timer could not be found.")
            self.assertEqual(u.nightly_times(), [])
        finally:
            u.sh = real

    def test_what_counts_as_somebody(self):
        def events(*triples):
            return b"".join(u.Presence.EVENT.pack(1, 2, *t) for t in triples)
        touched = u.Presence.touched
        self.assertTrue(touched(events((0, 0, 0), (1, 304, 1))))      # a button goes down
        self.assertTrue(touched(events((1, 30, 2))))                  # a key is held
        self.assertTrue(touched(events((2, 0, -3))))                  # the mouse moves
        self.assertTrue(touched(events((3, 16, -1))))                 # the D-pad
        self.assertFalse(touched(events((1, 304, 0), (0, 0, 0))))     # a button comes up
        self.assertFalse(touched(events((3, 0, 1234), (3, 5, 80))))   # a stick that drifts, a trigger at rest
        self.assertFalse(touched(events((3, 16, 0))))                 # the D-pad back in the middle
        self.assertFalse(touched(events((1, 304, 1))[:-3]))           # half an event
        self.assertFalse(touched(b""))


class Requests(unittest.TestCase):
    """What the panel and the rescue screen may ask root to do."""

    def test_good(self):
        ok = u.arguments_for
        self.assertEqual(ok(["scan"]), ["scan"])
        self.assertEqual(ok(["load", "2026-12-16_204700", "steam", "decky", "plugin:SDH-CssLoader"]),
                         ["load", "2026-12-16_204700", "steam", "decky", "plugin:SDH-CssLoader"])
        self.assertEqual(ok(["load", "last"]), ["load", "last"])
        self.assertEqual(ok(["update"]), ["run", "--manual"])
        self.assertEqual(ok(["update", "decky", "flatpak:user:org.x.Y"]), ["run", "--manual", "--only", "decky", "flatpak:user:org.x.Y"])
        self.assertEqual(ok(["report", "plugin:Guided", "other"]), ["report", "plugin:Guided", "other"])

    def test_bad(self):
        for words in (None, [], "scan", ["rm"], ["scan", "x"], ["load"], ["load", "../x"], ["load", "2026-12-16_204700", "--x"],
                      ["off"], ["off", "decky"], ["off", "plugin:../x"], ["off", "plugin:.."], ["off", "plugin:a/b"],
                      ["update", "--only"], ["update", "flatpak:user:a b"], ["run"], ["_socket"], [1], ["fix", "plugin:a\nb"]):
            with self.assertRaises(ValueError, msg=words):
                u.arguments_for(words)


if __name__ == "__main__":
    unittest.main()
