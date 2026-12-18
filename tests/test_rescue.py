"""Tests for the rescue screen: every page draws, every button asks for something Upkeep knows, and a
controller can do it all. Linux only (it needs cairo, Pango and the pretend PC)."""
import importlib.machinery
import importlib.util
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
try:
    import cairo
    from pretend_pc import STEAM_NEW, Pc, u
    loader = importlib.machinery.SourceFileLoader("upkeep_rescue", os.path.join(ROOT, "upkeep-rescue"))
    r = importlib.util.module_from_spec(importlib.util.spec_from_loader("upkeep_rescue", loader))
    loader.exec_module(r)
except (ImportError, ValueError, AttributeError) as e:
    raise unittest.SkipTest(f"needs Linux with cairo and Pango: {e}")


def views():
    """What the status file says in all sorts of trouble."""
    found = {}
    pc = Pc(plugins=(("Steamcord", "1.49.9"), ("SteamGridDB", "1.8.1"), ("CSS Loader", "2.1.3")))
    pc.do("cmd_scan")
    pc.clock.now += 90000
    found["clear"] = pc.view()
    pc.put_plugin("Steamcord", "1.50.0")
    pc.steam_updates_itself(STEAM_NEW)
    pc.clock.now += 120
    pc.do("cmd_scan", after_steam=True)
    found["alert"] = pc.view()
    pc.do("cmd_load", found["alert"]["fixes"][0]["save"], found["alert"]["fixes"][0]["items"])
    found["fixed"] = pc.view()
    pc.bad = {("CSS Loader", "2.1.4")}
    pc.put_plugin("CSS Loader", "2.1.4")
    pc.start_decky()
    pc.clock.now += 100
    pc.do("cmd_scan")
    found["one"] = pc.view()
    pc.decky_on = False
    pc.do("cmd_scan")
    found["service"] = pc.view()
    pc.clean()
    return found


VIEWS = views()


def app(view, **kw):
    a = r.App(**kw)
    a.feed(view=view)
    return a


def draw(a, w=1280, h=720):
    s = cairo.ImageSurface(cairo.Format.RGB24, w, h)
    a.draw(cairo.Context(s), w, h)
    return bytes(s.get_data())


class Drawing(unittest.TestCase):
    def test_every_page_in_every_state(self):
        for name, view in VIEWS.items():
            for page in ("main", "evidence", "saves", "plugins", "manual"):
                for plain in (False, True):
                    a = app(view, plain=plain)
                    if page != "main":
                        a.stack.append(page)
                    for n in range(len(a.page().items)):
                        a.focus[page] = n
                        self.assertGreater(len(set(draw(a))), 20, f"{name} {page}")

    def test_the_selected_button_is_always_on_the_screen(self):
        for view in VIEWS.values():
            for page in ("main", "saves", "plugins", "manual"):
                a = app(view)
                if page != "main":
                    a.stack.append(page)
                n = len(a.page().items)
                for k in [*range(n), *reversed(range(n))]:
                    a.focus[page] = k
                    draw(a)
                    (x, y, w, h), _ = next(hit for hit in a.hits if hit[1] == k)
                    self.assertTrue(100 < y and y + h < 660, f"{page} {k}: {y}..{y + h}")

    def test_empty_or_odd_files_do_not_crash_it(self):
        draw(r.App())
        odd = dict.fromkeys(VIEWS["alert"])
        for view in (odd, {"phase": "alert"}, dict(VIEWS["alert"], verdict={}, broken=None, saves=None),
                     dict(VIEWS["clear"], phase="new in some later version", time="yesterday")):
            for page in ("main", "evidence", "saves", "plugins", "manual"):
                a = app(view)
                if page != "main":
                    a.stack.append(page)
                draw(a)

    def test_progress_and_the_minute_after(self):
        now = r.dt.datetime.now().astimezone()
        a = app(VIEWS["alert"])
        a.feed(progress={"kind": "load", "running": True, "started": now.isoformat(), "updated": now.isoformat(), "items": [
            {"key": "steam", "name": "Steam", "state": "working", "percent": None, "detail": "Closing Steam"},
            {"key": "plugin:X", "name": "X", "state": "working", "percent": 41, "detail": None}]})
        self.assertTrue(a.working())
        draw(a)
        a.feed(view=dict(VIEWS["fixed"], phase="evasion", watch={"until": (now + r.dt.timedelta(seconds=60)).isoformat(), "text": "x"}))
        self.assertIn(a.watching(), (59, 60))
        draw(a)

    def test_a_job_that_died_is_not_shown_for_ever(self):
        old = (r.dt.datetime.now().astimezone() - r.dt.timedelta(hours=1)).isoformat()
        a = app(VIEWS["clear"])
        a.feed(progress={"kind": "load", "running": True, "started": old, "updated": old, "items": []})
        self.assertFalse(a.working())

    def test_library_pictures(self):
        with tempfile.TemporaryDirectory() as d:
            r.art(d)
            self.assertEqual(sorted(os.listdir(d)), ["hero.png", "logo.png", "tall.png", "wide.png"])


class Pressing(unittest.TestCase):
    def setUp(self):
        self.asked = []

    def app(self, view):
        a = app(view)
        a.request = self.asked.append
        return a

    def test_every_button_asks_for_something_upkeep_knows(self):
        pressed = 0
        for view in VIEWS.values():
            for page in ("main", "saves", "plugins", "manual", "evidence"):
                for n in range(60):
                    a = self.app(view)
                    if page != "main":
                        a.stack.append(page)
                    if n >= len(a.page().items):
                        break
                    a.focus[page] = n
                    a.press("ok")
                    if a.stack[-1] == "confirm":
                        self.assertTrue(a.confirming[1], a.confirming)   # it says what will happen
                        draw(a)
                        a.opened -= 1       # a second later
                        a.press("ok")
                        self.assertEqual(a.stack, ["main"])
                        pressed += 1
        self.assertGreater(pressed, 15)
        for words in self.asked:
            u.arguments_for(words)
        self.assertEqual({w[0] for w in self.asked}, {"load", "off", "scan", "undo", "restart", "repair"})

    def test_best_fix_first_and_never_without_asking(self):
        a = self.app(VIEWS["alert"])
        a.press("ok")
        self.assertEqual(self.asked, [])
        a.opened -= 1        # a second later
        a.press("down")      # Not now
        a.press("ok")
        self.assertEqual((self.asked, a.stack), ([], ["main"]))
        a.press("ok")
        a.opened -= 1
        a.press("ok")
        fix = VIEWS["alert"]["fixes"][0]
        self.assertEqual(self.asked, [["load", fix["save"], *fix["items"]]])

    def test_a_press_that_comes_twice_is_not_an_answer(self):
        a = self.app(VIEWS["alert"])
        a.press("ok")        # the question comes up
        a.press("ok")        # the button bounced, or it was pressed twice in a hurry
        a.click(*[n + 5 for n in (draw(a), a.hits[0][0][:2])[1]])
        self.assertEqual((self.asked, a.stack[-1]), ([], "confirm"))
        a.opened -= r.WAIT_TO_CONFIRM
        a.press("ok")
        self.assertEqual(len(self.asked), 1)

    def test_it_draws_no_more_often_than_it_has_to(self):
        a = app(VIEWS["clear"], plain=True)
        self.assertEqual(a.pace(), 2)                # nothing moves
        a = app(VIEWS["clear"])
        a.said = 1                                   # the operator has finished talking
        self.assertEqual(a.pace(), r.RADAR_PACE)     # only the radar turns
        a.go("saves")()
        a.said = 1
        self.assertEqual(a.pace(), 2)
        a.asked = time.time()
        self.assertEqual(a.pace(), 10)               # work is going on
        a.active = False
        self.assertEqual(a.pace(), 1)                # another program is in front

    def test_back_and_close(self):
        a = self.app(VIEWS["clear"])
        a.go("saves")()
        a.press("back")
        self.assertEqual((a.stack, a.quit), (["main"], False))
        a.press("back")
        self.assertTrue(a.quit)

    def test_nothing_can_be_pressed_while_it_works(self):
        a = self.app(VIEWS["alert"])
        a.asked = time.time()
        a.press("ok")
        draw(a)
        a.click(700, 380)
        self.assertEqual((self.asked, a.stack), ([], ["main"]))

    def test_mouse_and_touch(self):
        a = self.app(VIEWS["alert"])
        draw(a)
        (x, y, w, h), n = a.hits[1]
        a.click(x + 5, y + 5)
        self.assertEqual(a.focus["main"], n)

    def test_upkeep_never_offers_its_own_panel(self):
        view = json.loads(json.dumps(VIEWS["alert"]))
        for s in view["saves"]:
            s["items"].append({"key": "plugin:Upkeep", "name": "Upkeep", "version": "1", "same": False, "have": True, "gone": False})
        a = self.app(view)
        a.stack.append("saves")
        for it in a.page().items:
            self.assertNotIn("plugin:Upkeep", [i["key"] for i in getattr(it, "todo", [])])

    def test_the_result_is_shown_once(self):
        a = self.app(VIEWS["alert"])
        a.feed(action={"action": "load", "ok": True, "message": "old news", "time": "1"})
        self.assertIsNone(a.notice)      # from before this screen was opened
        a.asked = time.time()
        a.feed(action={"action": "load", "ok": False, "message": "A game is open.", "time": "2"})
        self.assertEqual(a.notice[:2], (False, "A game is open."))
        self.assertFalse(a.working())

    def test_the_first_result_counts_when_none_was_on_file(self):
        a = self.app(VIEWS["alert"])
        a.ready()            # everything on file was read, and there was no result among it
        a.asked = time.time()
        a.feed(action={"action": "load", "ok": False, "message": "A game is open.", "time": "1"})
        self.assertEqual(a.notice[:2], (False, "A game is open."))
        self.assertFalse(a.working())
        b = self.app(VIEWS["alert"])
        b.feed(action={"action": "load", "ok": True, "message": "old news", "time": "1"})
        b.ready()
        self.assertIsNone(b.notice)


class Asking(unittest.TestCase):
    def answer(self, line):
        """Send a request to a helper that answers with `line`. Returns (what it was asked, the notice)."""
        with tempfile.TemporaryDirectory() as d:
            r.SOCKET, got = os.path.join(d, "s"), []
            server = socket.socket(socket.AF_UNIX)
            server.bind(r.SOCKET)
            server.listen()

            def serve():
                c, _ = server.accept()
                got.append(json.loads(c.makefile("rb").readline()))
                c.sendall(line)
                c.close()
            t = threading.Thread(target=serve, daemon=True)
            t.start()
            a = app(VIEWS["clear"])
            a.request(["scan"])
            t.join(5)
            for _ in range(100):
                if a.notice or a.asked:
                    time.sleep(.01)
            server.close()
            return got, a

    def test_started(self):
        got, a = self.answer(b'{"ok": true, "message": "Started"}\n')
        self.assertEqual((got, a.notice), ([["scan"]], None))
        self.assertTrue(a.working())

    def test_refused_or_garbled(self):
        _, a = self.answer(b'{"ok": false, "message": "Upkeep is already working on something"}\n')
        self.assertEqual(a.notice[:2], (False, "Upkeep is already working on something"))
        self.assertFalse(a.working())
        for line in (b"", b"no\n", b"[]\n", b"{}\n"):
            _, a = self.answer(line)
            self.assertIn("didn't answer", a.notice[1])

    def test_no_helper(self):
        r.SOCKET = "/nonexistent/socket"
        a = app(VIEWS["clear"])
        a.request(["scan"])
        for _ in range(200):
            if not a.notice:
                time.sleep(.01)
        self.assertIn("didn't answer", a.notice[1])


class FakeLoop:
    IO_IN = IO_HUP = IO_ERR = 1

    def __init__(self):
        self.timers = {}

    def timeout_add(self, ms, fn, *args):
        self.timers[len(self.timers) + 1] = (ms, fn, args)
        return len(self.timers)

    def source_remove(self, n):
        self.timers.pop(n, None)

    def io_add_watch(self, *a):
        return 0


class Controllers(unittest.TestCase):
    """Events as the kernel sends them: time, value, kind, number."""

    def setUp(self):
        self.said, self.ends = [], []
        self.pads = r.Pads.__new__(r.Pads)
        self.loop = FakeLoop()
        self.pads.__dict__.update(glib=self.loop, press=self.said.append, open={}, held=None, timer=None)

    def tearDown(self):
        for fd in self.ends:
            os.close(fd)

    def plug_in(self, name, steam=False, axes=(0, 1, 2, 3, 4, 5, 0x10, 0x11), buttons=(0x130, 0x131, 0x133, 0x134)):
        there, here = os.pipe()
        os.set_blocking(there, False)
        self.ends += [there, here]
        self.pads.open[name] = {"fd": there, "steam": steam, "maps": (list(axes), list(buttons))}
        return lambda *events: (os.write(here, b"".join(struct.pack("<IhBB", 0, *e) for e in events)),
                                self.pads.read(there, 1, name))

    def test_buttons_d_pad_and_stick(self):
        pad = self.plug_in("js0")
        pad((1, 1, 0), (0, 1, 0))                       # A down, A up
        pad((1, 1, 1), (0, 1, 1))                       # B
        pad((-32767, 2, 7), (0, 2, 7))                  # d-pad up, let go
        pad((32767, 2, 1), (0, 2, 1))                   # stick down
        pad((1, 1, 3), (9000, 2, 1), (-32767, 2, 0))    # Y, a small nudge, and left do nothing
        self.assertEqual(self.said, ["ok", "back", "up", "down"])

    def test_the_state_at_the_start_is_not_a_press(self):
        self.plug_in("js0")((1, 1 | 0x80, 0), (32767, 2 | 0x80, 7))
        self.assertEqual(self.said, [])

    def test_steam_s_own_pad_wins(self):
        real, steam = self.plug_in("js0"), self.plug_in("js1", steam=True)
        real((1, 1, 0))
        steam((1, 1, 0))
        self.assertEqual(self.said, ["ok"])

    def test_holding_repeats(self):
        pad = self.plug_in("js0")
        pad((32767, 2, 7))
        ms, fn, args = self.loop.timers[1]
        self.assertFalse(fn(*args))
        ms, fn, args = self.loop.timers[2]
        self.assertTrue(fn(*args))
        pad((0, 2, 7))
        self.assertEqual((self.said, self.pads.timer), (["down"] * 3, None))

    def test_unplugged_while_holding(self):
        pad = self.plug_in("js0")
        pad((32767, 2, 7))
        os.close(self.ends.pop())
        self.pads.read(self.ends.pop(), 1, "js0")
        self.assertEqual((self.pads.open, self.pads.timer), ({}, None))

    def test_d_pad_made_of_buttons(self):
        pad = self.plug_in("js0", buttons=(0x130, 0x131, 0x220, 0x221))
        pad((1, 1, 3), (0, 1, 3))
        self.assertEqual(self.said, ["down"])


if __name__ == "__main__":
    unittest.main()
