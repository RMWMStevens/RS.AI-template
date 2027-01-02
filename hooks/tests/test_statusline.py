"""Tests for scripts/statusline.py, run as Claude Code runs it: JSON on stdin, one line out."""

import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "statusline.py"
YELLOW, RED, RESET = "\033[33m", "\033[91m", "\033[0m"


def plain_env() -> dict:
    """This process's environment without CLAUDE_CONFIG_DIR: the status line reads the login from the folder it names,
    so a chat with a config folder of its own must not leak into these tests."""
    return {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}


NO_AUTOPILOT = str(Path(__file__).resolve().parent / "no-autopilot-folder")  # never made: no test reads or writes the real folder


def show(stdin: str) -> str:
    result = subprocess.run([sys.executable, "-I", str(SCRIPT)], input=stdin, env={**os.environ, "RS_AUTOPILOT_HOME": NO_AUTOPILOT},
                            capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout.strip()


def with_tokens(tokens, prompt_cache=None, model="claude-opus-5-6") -> str:
    data = {"context_window": {"total_input_tokens": tokens}, "model": {"id": model}}
    if prompt_cache is not None:
        data["prompt_cache"] = prompt_cache
    return show(json.dumps(data))


def warm() -> dict:
    return {"warm": True, "caching_observed": True, "ttl": "1h", "expires_at": time.time() + 1800}


def shown(tokens, colour="", cold=False) -> str:
    return f"{colour}{tokens // 1000}K context{', no cache' if cold else ''}{RESET if colour else ''}"


SIZE_1K, SIZE_112K = shown(1000), shown(112_000)


class WarmCacheTests(unittest.TestCase):
    def test_the_size_is_all_it_says_plain_then_yellow_then_red_and_both_earlier_in_a_sonnet_chat(self):
        for model, tokens, colour in (("claude-opus-5-6", 0, ""), ("claude-opus-5-6", 299_999, ""),
                                      ("claude-opus-5-6", 300_000, YELLOW), ("claude-opus-5-6", 349_999, YELLOW),
                                      ("claude-opus-5-6", 350_000, RED), ("claude-opus-5-6", 900_000, RED),
                                      ("claude-sonnet-5-6", 214_999, ""), ("claude-sonnet-5-6", 215_000, YELLOW),
                                      ("claude-sonnet-5-5[1m]", 234_999, YELLOW), ("claude-sonnet-5-6", 235_000, RED)):
            with self.subTest(model=model, tokens=tokens):
                self.assertEqual(with_tokens(tokens, warm(), model), shown(tokens, colour))

    def test_without_cache_data_the_chat_counts_as_warm(self):
        self.assertEqual(with_tokens(305_000), shown(305_000, YELLOW))

    def test_a_chat_with_no_caching_seen_never_shows_cache_gone(self):
        cache = {"warm": False, "caching_observed": False}
        self.assertEqual(with_tokens(305_000, cache), shown(305_000, YELLOW))


class ColdCacheTests(unittest.TestCase):
    def test_a_cold_chat_from_150k_is_red(self):
        cold = {"warm": False, "caching_observed": True, "ttl": "1h", "expires_at": time.time() - 60}
        for tokens in (150_000, 285_000):
            with self.subTest(tokens=tokens):
                self.assertEqual(with_tokens(tokens, cold), shown(tokens, RED, cold=True))

    def test_a_passed_expiry_counts_as_cold_even_when_warm_is_still_true(self):
        expired = {"warm": True, "caching_observed": True, "ttl": "1h", "expires_at": time.time() - 1}
        self.assertEqual(with_tokens(285_000, expired), shown(285_000, RED, cold=True))

    def test_a_cold_chat_below_150k_has_no_colour(self):
        cold = {"warm": False, "caching_observed": True, "ttl": "1h"}
        self.assertEqual(with_tokens(149_999, cold), shown(149_999, cold=True))

    def test_a_five_minute_cache_gives_no_colour_when_cold(self):
        for ttl in ["5m", None]:
            with self.subTest(ttl=ttl):
                cold = {"warm": False, "caching_observed": True, "ttl": ttl}
                self.assertEqual(with_tokens(285_000, cold), shown(285_000, cold=True))

    def test_an_expiry_of_true_is_not_a_time(self):
        cache = {"warm": True, "caching_observed": True, "ttl": "1h", "expires_at": True}
        self.assertEqual(with_tokens(305_000, cache), shown(305_000, YELLOW))


class BadDataTests(unittest.TestCase):
    def test_missing_or_bad_data_shows_a_question_mark(self):
        for stdin in ["{}", "", "null", '"12x"', '{"context_window": {}}',
                      '{"context_window": {"total_input_tokens": "12x"}}',
                      '{"context_window": {"total_input_tokens": 1e999}}',
                      '{"context_window": {"total_input_tokens": -5000}}',
                      '{"context_window": {"total_input_tokens": true}}',
                      '{"context_window": {"total_input_tokens": %s}}' % ("9" * 400)]:
            with self.subTest(stdin=stdin):
                self.assertEqual(show(stdin), "? context")

    def test_bad_cache_data_counts_as_warm(self):
        for cache in ["x", 3, {"expires_at": "soon"}]:
            with self.subTest(cache=cache):
                self.assertEqual(with_tokens(305_000, cache), shown(305_000, YELLOW))


_spec = importlib.util.spec_from_file_location("statusline_under_test", SCRIPT)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
usage_text = _module.usage_text


class UsageTextTests(unittest.TestCase):
    def test_shows_both_windows_coloured_by_how_full_they_are(self):
        text = usage_text({"five_hour": {"used_percentage": 34.4}, "seven_day": {"used_percentage": 98}})
        self.assertEqual(text, f"34%/{RED}98%{RESET}")
        text = usage_text({"five_hour": {"used_percentage": 69.9}, "seven_day": {"used_percentage": 84.9}})
        self.assertEqual(text, f"69%/{YELLOW}84%{RESET}")  # the colour follows the shown number
        text = usage_text({"five_hour": {"used_percentage": 70}, "seven_day": {"used_percentage": 85}})
        self.assertEqual(text, f"{YELLOW}70%{RESET}/{RED}85%{RESET}")

    def test_the_resets_follow_both_numbers_as_a_clock_time_and_as_time_left_rounded_up(self):
        now = 1_800_000_000
        clock = time.strftime("%H:%M", time.localtime(now + 3000))
        text = usage_text({"five_hour": {"used_percentage": 71, "resets_at": now + 3000},
                           "seven_day": {"used_percentage": 40, "resets_at": now + 2 * 86400 + 5 * 3600 + 600}}, now)
        self.assertEqual(text, f"{YELLOW}71%{RESET}/40% ({clock}/2d 6h)")
        for seconds, shown in ((5 * 3600, "5h"), (600, "1h"), (48 * 3600, "2d"), (48 * 3600 + 1, "2d 1h"), (3600, "1h")):
            with self.subTest(seconds=seconds):
                weekly = {"seven_day": {"used_percentage": 1, "resets_at": now + seconds}}
                self.assertEqual(usage_text(weekly, now), f"0%/1% (-/{shown})")
        for resets_at in (None, "x", float("nan"), float("inf"), 1e20, 10**400, 1.8e12):  # unusable: no time, the number stays
            self.assertEqual(usage_text({"five_hour": {"used_percentage": 9, "resets_at": resets_at}}, now), "9%/0%")
        for resets_at in (now - 5, now):  # a window past its reset is closed, as one Claude Code left out
            windows = {"five_hour": {"used_percentage": 9, "resets_at": resets_at}, "seven_day": {"used_percentage": 5}}
            self.assertEqual(usage_text(windows, now), "0%/5%")

    def test_a_missing_window_shows_zero_a_broken_one_a_question_mark_and_no_number_shows_nothing(self):
        self.assertEqual(usage_text({"seven_day": {"used_percentage": 5}}), "0%/5%")  # Claude Code drops a window after its reset
        self.assertEqual(usage_text({"five_hour": {"used_percentage": "x"}, "seven_day": {"used_percentage": 5}}), "?/5%")
        self.assertEqual(usage_text({"five_hour": {"used_percentage": 0}, "seven_day": {"used_percentage": 0}}), "0%/0%")
        for rate_limits in (None, {}, "x", {"five_hour": {"used_percentage": "x"}},
                            {"five_hour": {"used_percentage": float("nan")}, "seven_day": {"used_percentage": float("inf")}},
                            {"five_hour": {"used_percentage": 10**400}, "seven_day": {"used_percentage": 1e20}}):
            self.assertEqual(usage_text(rate_limits), "")


    def test_a_window_without_a_reset_shows_a_dash_and_two_without_one_show_no_brackets(self):
        now = 1_800_000_000
        clock = time.strftime("%H:%M", time.localtime(now + 3000))
        five, week = {"used_percentage": 34, "resets_at": now + 3000}, {"used_percentage": 51, "resets_at": now + 3 * 86400}
        bare = {"used_percentage": 34}
        for rate_limits, shown in (({"five_hour": five, "seven_day": week}, f"34%/51% ({clock}/3d)"),
                                   ({"five_hour": five, "seven_day": {"used_percentage": 51}}, f"34%/51% ({clock}/-)"),
                                   ({"five_hour": bare, "seven_day": week}, "34%/51% (-/3d)"),
                                   ({"five_hour": bare, "seven_day": {"used_percentage": 51}}, "34%/51%"),
                                   ({"seven_day": week}, "0%/51% (-/3d)"),
                                   ({"five_hour": five}, f"34%/0% ({clock}/-)"),
                                   ({"five_hour": {"used_percentage": "x", "resets_at": now + 3000}, "seven_day": week}, "?/51% (-/3d)")):
            with self.subTest(shown=shown):
                self.assertEqual(usage_text(rate_limits, now), shown)


class VibeTextTests(unittest.TestCase):
    """Vibe's saved plan usage (scripts/vibe_plan.py) comes last on the line until its window resets."""

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.folder = self._folder.name

    def save(self, content):
        Path(self.folder, "usage.vibe.json").write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")

    def run_line(self):
        env = {**plain_env(), "RS_AUTOPILOT_HOME": self.folder, "USERPROFILE": self.folder, "HOME": self.folder}
        data = {"context_window": {"total_input_tokens": 112_000}}
        return subprocess.run([sys.executable, "-I", str(SCRIPT)], input=json.dumps(data), env=env,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()

    def test_a_reading_shows_the_month_and_the_week_first_when_there_is_one(self):
        self.save({"at": time.time(), "month": {"percent": 42, "resets": time.time() + 60}})
        self.assertEqual(self.run_line(), f"{SIZE_112K} \u00b7 Vibe: 42%")
        self.save({"at": time.time() - 20 * 86400, "month": {"percent": 42, "resets": time.time() + 60},
                   "week": {"percent": 7, "resets": time.time() + 60}})
        self.assertEqual(self.run_line(), f"{SIZE_112K} \u00b7 Vibe: 7%/42%")

    def test_a_window_past_its_reset_is_left_out(self):
        now = 1_800_000_000
        for week, month, shown in ((now + 1, now + 1, "Vibe: 7%/42%"), (now, now + 1, "Vibe: 42%"), (now + 1, now, ""),
                                   (now, now, ""), (None, now + 1, "Vibe: 42%"), ("x", now + 1, "Vibe: 42%"), (now + 1, None, "")):
            with self.subTest(week=week, month=month):
                self.save({"at": now - 5 * 86400, "month": {"percent": 42, "resets": month}, "week": {"percent": 7, "resets": week}})
                with unittest.mock.patch.dict(os.environ, {"RS_AUTOPILOT_HOME": self.folder}):
                    self.assertEqual(_module.vibe_text(now), shown)

    def test_each_number_has_its_own_colour(self):
        now = 1_800_000_000
        for month, week, shown in ((69, None, "Vibe: 69%"), (70, None, f"Vibe: {YELLOW}70%{RESET}"),
                                   (84.9, None, f"Vibe: {YELLOW}84%{RESET}"), (85, None, f"Vibe: {RED}85%{RESET}"),
                                   (112, None, f"Vibe: {RED}112%{RESET}"), (0, 0, "Vibe: 0%/0%"),
                                   (42, 90, f"Vibe: {RED}90%{RESET}/42%"), (70, 10, f"Vibe: 10%/{YELLOW}70%{RESET}")):
            with self.subTest(month=month, week=week):
                self.save({"at": now, **{name: {"percent": percent, "resets": now + 60} for name, percent in (("month", month), ("week", week))
                                         if percent is not None}})
                with unittest.mock.patch.dict(os.environ, {"RS_AUTOPILOT_HOME": self.folder}):
                    self.assertEqual(_module.vibe_text(now), shown)

    def test_a_broken_or_absent_reading_shows_nothing(self):
        self.assertEqual(self.run_line(), SIZE_112K)  # no file
        now = time.time()
        for content in ("", "{bad", "[]", "5", "{}", '{"month": {"percent": 1, "resets": NaN}}', {"at": now, "month": {"percent": 42}},
                        {"at": now}, {"at": now, "month": "x"}, {"at": now, "month": {"percent": "42", "resets": now + 60}},
                        {"at": now, "week": {"percent": 5, "resets": now + 60}}, "[" * 100_000):
            with self.subTest(content=str(content)[:60]):
                self.save(content)
                self.assertEqual(self.run_line(), SIZE_112K)
        self.save({"at": now, "month": {"percent": 42, "resets": now + 60}, "week": {"percent": "x", "resets": now + 60}})  # a broken week: the month stays
        self.assertEqual(self.run_line(), f"{SIZE_112K} \u00b7 Vibe: 42%")


class UsageFileTests(unittest.TestCase):
    def run_with(self, folder, rate_limits):
        env = {**plain_env(), "RS_AUTOPILOT_HOME": folder}
        data = {"context_window": {"total_input_tokens": 1000}, "rate_limits": rate_limits}
        return subprocess.run([sys.executable, "-I", str(SCRIPT)], input=json.dumps(data), env=env,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()

    def test_a_cold_chat_does_not_replace_the_saved_reading(self):
        with tempfile.TemporaryDirectory() as folder:
            limits = {"five_hour": {"used_percentage": 5, "resets_at": time.time() + 3600}}
            data = {"context_window": {"total_input_tokens": 1000}, "rate_limits": limits, "prompt_cache": {"warm": False}}
            subprocess.run([sys.executable, "-I", str(SCRIPT)], input=json.dumps(data),
                           env={**plain_env(), "RS_AUTOPILOT_HOME": folder}, capture_output=True, text=True, check=True)
            self.assertFalse(os.path.exists(os.path.join(folder, "usage.json")))

    def test_saves_both_windows_and_still_shows_the_size(self):
        with tempfile.TemporaryDirectory() as folder:
            now = int(time.time())
            limits = {"five_hour": {"used_percentage": 42.5, "resets_at": now + 3600},
                      "seven_day": {"used_percentage": 10, "resets_at": now + 3 * 86400 + 600}}
            self.assertRegex(self.run_with(folder, limits), r"^42%/10% \(\d\d:\d\d/\d+d( \d+h)?\) \u00b7 " + re.escape(SIZE_1K) + "$")
            with open(os.path.join(folder, "usage.json"), encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["fiveHour"], {"percent": 42.5, "resetsAt": now + 3600})
            self.assertEqual(saved["sevenDay"], {"percent": 10, "resetsAt": now + 3 * 86400 + 600})
            self.assertAlmostEqual(saved["at"], time.time(), delta=60)

    def test_saves_the_logged_in_account_with_the_reading_and_null_when_it_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as home:
            limits = {"five_hour": {"used_percentage": 42.5, "resets_at": time.time() + 3600}}
            saved = os.path.join(folder, "usage.json")
            env = {**plain_env(), "RS_AUTOPILOT_HOME": folder, "USERPROFILE": home, "HOME": home}
            data = {"context_window": {"total_input_tokens": 1000}, "rate_limits": limits}

            def run():
                return subprocess.run([sys.executable, "-I", str(SCRIPT)], input=json.dumps(data), env=env,
                                      capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()

            line = r"^42%/0% \(\d\d:\d\d/-\) \u00b7 " + re.escape(SIZE_1K) + "$"
            self.assertRegex(run(), line)  # no login file: the status line still prints
            with open(saved, encoding="utf-8") as f:
                self.assertIsNone(json.load(f)["account"])
            with open(os.path.join(home, ".claude.json"), "w", encoding="utf-8") as f:
                json.dump({"oauthAccount": {"emailAddress": "test@example.test"}}, f)
            self.assertRegex(run(), line)
            with open(saved, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["account"], "test@example.test")

    def test_a_save_deletes_temp_files_older_than_a_day_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as folder:
            day_old = time.time() - 86400 - 60
            for name in ("usage.111.tmp", "usage.222.tmp", "usage.333.tmp", "other.444.tmp", "usage.json.bak"):
                Path(folder, name).write_text("", encoding="utf-8")
            for name in ("usage.111.tmp", "usage.222.tmp", "other.444.tmp", "usage.json.bak"):
                os.utime(os.path.join(folder, name), (day_old, day_old))
            limits = {"five_hour": {"used_percentage": 42, "resets_at": time.time() + 3600}}
            self.run_with(folder, limits)
            self.assertEqual(sorted(os.listdir(folder)), ["other.444.tmp", "usage.333.tmp", "usage.json", "usage.json.bak"])

    def test_saves_nothing_when_the_folder_is_missing_or_a_window_is_malformed(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = os.path.join(folder, "none")
            limits = {"five_hour": {"used_percentage": 42, "resets_at": time.time() + 3600}}
            self.assertRegex(self.run_with(missing, limits), r"^42%/0% \(\d\d:\d\d/-\) \u00b7 " + re.escape(SIZE_1K) + "$")
            self.assertFalse(os.path.exists(missing))
            self.assertEqual(self.run_with(folder, {"five_hour": {"used_percentage": "x", "resets_at": None}}), SIZE_1K)
            self.assertFalse(os.path.exists(os.path.join(folder, "usage.json")))

if __name__ == "__main__":
    unittest.main()
