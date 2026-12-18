"""Tests for the update check: version numbers, GitHub releases, and what gets reported.
No network and nothing installed:  python3 -m unittest discover tests"""
import email.message
import json
import os
import sys
import tempfile
import types
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
for name in ("fcntl", "pwd"):   # Linux-only; lets the tests run on Windows too
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = types.ModuleType(name)
import upkeep  # noqa: E402


def rel(tag, *assets, pre=False, draft=False):
    return {"tag_name": tag, "prerelease": pre, "draft": draft,
            "assets": [{"name": a, "digest": "sha256:" + "ab" * 32, "browser_download_url": f"https://github.com/{a}"}
                       for a in assets]}


def http_error(code, **headers):
    h = email.message.Message()
    for k, v in headers.items():
        h[k.replace("_", "-")] = v
    return urllib.error.HTTPError("https://api.github.com/x", code, "no", h, None)


GUIDED = [   # the shape of the real list on 2026-12-17
    rel("windows-v9.0.0", "Guided-Windows-v9.0.0.zip"),
    rel("v1.6.0", "Guided-v1.6.0.zip"),
    rel("v1.7.1", "Guided-v1.7.1.zip"),
    rel("v1.8.0-beta.1", "Guided-v1.8.0-beta.1.zip"),
    rel("v1.9.0", "Guided-v1.9.0.zip", pre=True),
    rel("windows-v1.5.0-beta.4", "Guided-Windows-v1.5.0-beta.4.zip", pre=True),
    rel("v1.7.0", "Guided-v1.7.0.zip"),
]


class Versions(unittest.TestCase):
    def test_order(self):
        v = upkeep.installed_version
        self.assertLess(v("1.49.12"), v("v1.50.0"))
        self.assertLess(v("1.9.0"), v("1.10.0"))
        self.assertLess(v("1.7.1"), v("1.7.1-1"))
        self.assertLess(v("1.7.1"), v("1.7.1.2"))
        self.assertLess(v("1.8.0-beta.2"), v("1.8.0"))
        self.assertLess(v("1.7.9"), v("1.8.0-beta.2"))
        self.assertEqual(v("v1.7"), v("1.7.0"))
        self.assertEqual(v("1.7.1+abc"), v("1.7.1"))

    def test_not_a_release_number(self):
        for t in ("windows-v1.5.0", "v1.3.0-beta.2", "nightly", "", None):
            self.assertIsNone(upkeep.release_version(t), t)
        for t in ("dev", "", None):
            self.assertIsNone(upkeep.installed_version(t), t)


class Releases(unittest.TestCase):
    def test_stable_only_and_this_platform_only(self):
        self.assertEqual(upkeep.newest_release(GUIDED), "1.7.1")

    def test_highest_not_latest_published(self):
        self.assertEqual(upkeep.newest_release([rel("v1.6.9", "P.zip"), rel("v1.7.0", "P.zip")]), "1.7.0")

    def test_needs_a_zip_for_this_platform(self):
        rels = [rel("v3.0.0"), rel("v2.1.0", "P-win64.zip"), rel("v2.0.0", "P.zip.sha256"),
                rel("v1.9.0", "P.zip", draft=True), rel("1.0.0", "Darwinia.zip")]
        self.assertEqual(upkeep.newest_release(rels), "1.0.0")
        self.assertEqual(upkeep.newest_release(rels, need_zip=False), "3.0.0")

    def test_none(self):
        self.assertIsNone(upkeep.newest_release([]))
        self.assertIsNone(upkeep.newest_release([rel("v0.1.0", pre=True)], need_zip=False))


class GitHubErrors(unittest.TestCase):
    def ask(self, failure):
        gh = upkeep.GitHub()
        with mock.patch.object(upkeep, "http_get", side_effect=failure) as get:
            msgs = []
            for _ in range(2):
                with self.assertRaises(upkeep.GitHubError) as e:
                    gh.releases("a/b")
                msgs.append(str(e.exception))
        return msgs[0], get.call_count

    def test_offline_and_rate_limit_stop_asking(self):
        for failure, text in ((urllib.error.URLError("down"), "reach"), (TimeoutError(), "reach"),
                              (http_error(403, X_RateLimit_Remaining="0"), "limit"),
                              (http_error(429), "limit")):
            msg, calls = self.ask(failure)
            self.assertIn(text, msg)
            self.assertEqual(calls, 1)

    def test_one_bad_project_does_not_stop_the_rest(self):
        for failure in (http_error(404), http_error(403, X_RateLimit_Remaining="12"), http_error(500)):
            self.assertEqual(self.ask(failure)[1], 2)

    def test_garbage(self):
        for body in (b"<html>", b'{"message": "x"}'):
            with mock.patch.object(upkeep, "http_get", return_value=body):
                with self.assertRaises(upkeep.GitHubError):
                    upkeep.GitHub().releases("a/b")


class Check(unittest.TestCase):
    """update_plugins + check_self against a made-up plugins folder."""
    STORE = [{"name": "Stored", "versions": [{"name": "2.0", "hash": "x"}, {"name": "1.0", "hash": "y"}]}]

    def run_check(self, plugins, store=STORE, github=None, pick=None, **conf):
        """pick: None = only look, [] = update everything, [names] = update just these."""
        github = github or {}

        def get(url, timeout=30):
            got = store if url == upkeep.STORE_URL else github.get(url.split("/repos/")[1].split("/releases")[0])
            if isinstance(got, Exception):
                raise got
            return json.dumps(got if got is not None else []).encode()

        with tempfile.TemporaryDirectory() as d:
            for name, version in plugins.items():
                os.makedirs(os.path.join(d, name))
                for f, data in (("plugin.json", {"name": name}), ("package.json", {"version": version})):
                    with open(os.path.join(d, name, f), "w") as fh:
                        json.dump(data, fh)
            ctx = types.SimpleNamespace(plugins_dir=d, conf=dict(upkeep.DEFAULTS, **conf), base=d,
                                        state_path=os.path.join(d, "state.json"))
            r = upkeep.new_report()
            with mock.patch.object(upkeep, "http_get", side_effect=get), \
                    mock.patch.object(upkeep, "game_running", return_value=False), \
                    mock.patch.object(upkeep, "install_plugin") as install:
                gh = upkeep.GitHub()
                upkeep.check_self(r, gh)
                sel = None if pick is None else upkeep.Selection([f"plugin:{n}" for n in pick])
                upkeep.update_plugins(ctx, r, sel, gh)
        self.installed = [c.args[1]["name"] for c in install.call_args_list]
        self.report = r
        return {p["name"]: p for p in r["plugins"] + r["system"]}

    def test_github_plugin_waits_to_be_picked(self):
        both = {"Guided": "1.6.0", "Stored": "1.0"}
        g = self.run_check(both, github={"Chiko751/Guided": GUIDED}, pick=[])["Guided"]
        self.assertEqual((g["status"], g["old"], g["new"], g["key"]), ("available", "1.6.0", "1.7.1", "plugin:Guided"))
        self.assertEqual(self.installed, ["Stored"])
        g = self.run_check(both, github={"Chiko751/Guided": GUIDED}, pick=["Guided"])["Guided"]
        self.assertEqual((g["status"], self.installed), ("updated", ["Guided"]))

    def test_github_plugin_without_a_checksum_is_only_reported(self):
        plain = [dict(r, assets=[dict(a, digest=None) for a in r["assets"]]) for r in GUIDED]
        g = self.run_check({"Guided": "1.6.0"}, github={"Chiko751/Guided": plain}, pick=["Guided"])["Guided"]
        self.assertEqual((g["status"], g["locked"], self.installed), ("available", True, []))
        self.assertNotIn("key", g)

    def test_up_to_date_or_newer(self):
        for v in ("1.7.1", "1.8.0"):
            rows = self.run_check({"Guided": v}, github={"Chiko751/Guided": GUIDED})
            self.assertEqual(rows["Guided"]["status"], "unchanged")

    def test_hold(self):
        g = self.run_check({"Guided": "1.6.0"}, github={"Chiko751/Guided": GUIDED},
                           HOLD_PLUGINS="guided")["Guided"]
        self.assertTrue(g["held"] and g["status"] == "available")

    def test_unknown_source_is_not_checked(self):
        rows = self.run_check({"Mystery": "1.0", "Stored": "0.5-dev"})
        self.assertEqual(rows["Mystery"]["status"], "unchecked")
        self.assertEqual(rows["Stored"]["status"], "unchecked")
        txt = upkeep.render_check(self.report)
        self.assertIn("Not checked: Mystery", txt)
        self.assertNotIn("Everything is up to date", txt)

    def test_github_down_leaves_the_store_check_alone(self):
        down = urllib.error.URLError("down")
        rows = self.run_check({"Guided": "1.6.0", "Stored": "1.0"},
                              github={"Chiko751/Guided": down, upkeep.UPKEEP_REPO: down})
        self.assertEqual(rows["Guided"]["status"], "unchecked")
        self.assertEqual(rows[upkeep.APP_NAME]["status"], "unchecked")
        self.assertEqual(rows["Stored"]["status"], "available")
        self.assertEqual(self.report["issues"], [])

    def test_store_down_leaves_github_alone(self):
        rows = self.run_check({"Guided": "1.6.0", "Stored": "2.0"}, store=OSError("down"),
                              github={"Chiko751/Guided": GUIDED})
        self.assertEqual(rows["Guided"]["status"], "available")
        self.assertEqual(rows["Stored"]["status"], "unchecked")

    def test_upkeep_itself(self):
        new = self.run_check({}, github={upkeep.UPKEEP_REPO: [rel("v99.0")]})[upkeep.APP_NAME]
        self.assertEqual((new["status"], new["new"]), ("available", "99.0"))
        self.assertIn("Version 99.0 is available", new["note"])
        for rels, status in (([rel("v" + upkeep.VERSION)], "unchanged"), ([rel("v99.0", pre=True)], "unchecked")):
            self.assertEqual(self.run_check({}, github={upkeep.UPKEEP_REPO: rels})[upkeep.APP_NAME]["status"], status)

    def test_panel_that_does_not_match_the_script(self):
        self.run_check({"Upkeep": "0.0.1"})
        self.assertEqual(self.report["plugins"][0]["status"], "error")
        self.run_check({"Upkeep": upkeep.VERSION})
        self.assertEqual(self.report["plugins"][0]["status"], "unchanged")


class Settings(unittest.TestCase):
    def test_github_plugins(self):
        got = upkeep.github_plugins({"GITHUB_PLUGINS": "A B=x/y , bad, C=no-slash, D=../../e, E=q/r.s"})
        self.assertEqual(got, {"a b": "x/y", "e": "q/r.s"})
        self.assertEqual(upkeep.github_plugins({"GITHUB_PLUGINS": ""}), {})

    def test_conf_file_matches_the_defaults(self):
        with mock.patch.object(upkeep, "CONF_PATH", os.path.join(ROOT, "upkeep.conf")):
            self.assertEqual(upkeep.github_plugins(upkeep.load_conf()), upkeep.github_plugins(upkeep.DEFAULTS))

    def test_one_version_number(self):
        with open(os.path.join(ROOT, "decky-plugin", "package.json")) as f:
            self.assertEqual(json.load(f)["version"], upkeep.VERSION)

    def test_one_name(self):
        """The name is in three places, because Decky, the panel and the engine each need it."""
        with open(os.path.join(ROOT, "decky-plugin", "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["name"], upkeep.APP_NAME)
        with open(os.path.join(ROOT, "decky-plugin", "src", "name.ts"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn(json.dumps(upkeep.APP_NAME), text)
        self.assertIn(json.dumps(upkeep.TAGLINE), text)


if __name__ == "__main__":
    unittest.main()
