"""progress.py: the day files and the Progress page, with made-up GitHub answers, state and feature lists."""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import shutil
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location("progress", Path(__file__).resolve().parents[1] / "progress.py")
progress = importlib.util.module_from_spec(spec)
spec.loader.exec_module(progress)

ORDER = ["RS.AI", "Shop", "site"]
NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)  # a Wednesday


def utc(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def pr(repo, number, title, at="2026-12-23T09:00:00Z", oid=None, author="jane-example"):
    return {"number": number, "title": title, "url": f"https://github.com/o/{repo}/pull/{number}", "mergedAt": at,
            "author": {"login": author}, "repository": {"name": repo}, "mergeCommit": {"oid": oid or f"{repo}{number}"}}


class Github:
    """Stands in for `gh api graphql`: gives the PRs merged in the asked range, `page` at a time."""

    def __init__(self, prs, page=100):
        self.prs, self.page, self.calls = prs, page, []

    def __call__(self, args, timeout):
        self.calls.append(args)
        fields = dict(a.split("=", 1) for a in args if "=" in a)
        first, last = fields["q"].rsplit("merged:", 1)[1].split("..")
        found = [p for p in self.prs if utc(first) <= utc(p["mergedAt"]) <= utc(last)]
        start = int(fields.get("after", 0))
        more = start + self.page < len(found)
        return 0, json.dumps({"data": {"search": {"issueCount": len(found), "nodes": found[start:start + self.page],
                                                  "pageInfo": {"hasNextPage": more, "endCursor": str(start + self.page)}}}}), ""


class Case(unittest.TestCase):
    """A projects/ folder with RS.AI, two repos of mine and nothing else."""

    def setUp(self):
        self.notes = Path(tempfile.mkdtemp(prefix="progress-"))
        self.addCleanup(shutil.rmtree, self.notes, ignore_errors=True)
        self.links = {}
        for folder, names in (("claude-improvement", ("rs.ai", "rs.old")), ("shop", ("shop",)), ("site", ("site",))):
            (self.notes / folder).mkdir()
            self.links.update({n: [self.notes / folder] for n in names})
        self.page = self.notes / "progress" / "progress.md"
        self.state = {"items": {}, "pending": []}

    def item(self, key, title, oid=None, stage="done", repo="C:/Dev/Shop", **extra):
        self.state["items"][key] = {"key": key, "title": title, "repo": repo, "stage": stage, "mergeCommit": oid, **extra}

    def build(self, prs, now=NOW, run=None, **options):
        return progress.build(run or Github(prs), "o", self.notes, self.page, self.links, ORDER, self.state, now,
                              **options)

    def features(self, text, folder="shop"):
        (self.notes / folder / "20261223-features.md").write_text(text, encoding="utf-8")

    def text(self):
        return self.page.read_text(encoding="utf-8")

    def week(self):
        """The part of the page that lists RS.AI's week."""
        return self.text().split("## RS.AI this week: ")[1]

    def day(self, stamp):
        return (self.notes / "progress" / f"{stamp}-progress.md").read_text(encoding="utf-8")

    def days(self):
        return sorted(p.name[:8] for p in (self.notes / "progress").glob("*-progress.md"))


@unittest.skipUnless((time.timezone, time.altzone) == (-3600, -7200), "the dates below are Central European time")
class TimeTests(unittest.TestCase):
    """The days are this PC's."""

    def test_a_pr_counts_for_its_local_day_in_summer_and_winter(self):
        for at, day in (("2026-12-22T22:59:00Z", date(2026, 12, 22)), ("2026-12-22T23:00:00Z", date(2026, 12, 23)),
                        ("2026-07-01T21:59:00Z", date(2026, 7, 1)), ("2026-07-01T22:00:00Z", date(2026, 7, 2))):
            with self.subTest(at):
                [row] = progress.with_rows([pr("Shop", 1, "x", at=at)], {"shop": [Path("shop")]}, {})
                self.assertEqual(row["day"], day)

    def test_midnight_on_the_days_the_clock_changes(self):
        for day, start in ((date(2026, 3, 29), "2026-03-28T23:00:00Z"), (date(2026, 10, 25), "2026-10-24T22:00:00Z"),
                           (date(2026, 12, 23), "2026-12-22T23:00:00Z")):
            with self.subTest(day):
                self.assertEqual(progress.midnight_utc(day), utc(start))


class GithubTests(unittest.TestCase):
    def read(self, run):
        return progress.merged_prs(run, "o", date(2026, 12, 23), date(2026, 12, 23))

    def test_every_page_and_every_week_is_read(self):
        run = Github([pr("Shop", n, "t") for n in range(5)] + [pr("Shop", 9, "old", at="2026-12-07T09:00:00Z")], page=2)
        found = progress.merged_prs(run, "o", date(2026, 12, 6), date(2026, 12, 23))
        self.assertEqual(sorted(p["number"] for p in found), [0, 1, 2, 3, 4, 9])

    def test_a_read_that_is_not_whole_raises(self):
        def answer(**search):
            data = {"issueCount": 1, "nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}, **search}
            return lambda args, timeout: (0, json.dumps({"data": {"search": data}}), "")

        for name, run in (("gh fails", lambda args, timeout: (1, "", "no network")), ("fewer PRs", answer()),
                          ("more than the search gives", answer(issueCount=1001)),
                          ("errors", lambda args, timeout: (0, json.dumps({"errors": [{"message": "no"}]}), ""))):
            with self.subTest(name), self.assertRaises(RuntimeError):
                self.read(run)


class RowTests(Case):
    def test_each_kind_of_title_counts_for_its_row(self):
        self.item("a", "Dark theme: colours", "f1")
        self.item("b", "PR 1 of Help page: the page", "f2")
        self.item("c", "Bug list 2026-12-23", "f3")
        self.item("d", "Maintenance pass 2026-12-22", "f4")
        self.item("e", "PR B of Seen nearby 2026-01-05: server", "f5")
        self.item("f", "Help page: a follow-up", "f6")
        titles = {i["mergeCommit"]: i["title"] for i in self.state["items"].values()}
        prs = [pr("Shop", n, "x", oid=f"f{n}") for n in range(1, 7)]
        prs += [pr("Shop", 7, "Bump the thing from 1 to 2", author="dependabot"), pr("Shop", 8, "Fix a typo")]
        rows = {p["number"]: p["row"] for p in progress.with_rows(prs, self.links, titles)}
        upkeep, other = progress.UPKEEP_ROW, progress.OTHER_ROW
        self.assertEqual(rows, {1: "Dark theme: colours", 2: "Help page", 3: upkeep, 4: upkeep, 5: upkeep,
                                6: "Help page", 7: upkeep, 8: other})

    def test_only_my_own_repos_are_named_and_a_private_copy_counts_for_its_repo(self):
        self.build([pr("Shop-private", 1, "Made private"), pr("client-project", 2, "Secret work")])
        self.assertIn("Today: 1 merged", self.text())
        self.assertNotIn("client-project", self.text() + self.day("20261223"))
        self.assertNotIn("Secret work", self.text() + self.day("20261223"))


class DayFileTests(Case):
    def test_a_day_file_holds_each_pr_with_its_number_title_and_link(self):
        self.item("a", "Cart", "c1")
        self.build([pr("Shop", 4, "Add the cart", oid="c1")])
        text = self.day("20261223")
        self.assertIn("## Shop: 1 merged\n", text)
        self.assertIn("- Cart (1)\n  - [#4 Add the cart](https://github.com/o/Shop/pull/4)", text)

    def test_a_failed_read_writes_nothing(self):
        with self.assertRaises(RuntimeError):
            self.build([], run=lambda args, timeout: (1, "", "no network"))
        self.assertFalse((self.notes / "progress").exists())
        self.assertFalse(self.page.exists())

    def test_a_run_writes_the_last_day_again_and_fills_each_day_since(self):
        self.build([], now=utc("2026-12-19T10:00:00Z"))
        self.build([pr("Shop", 1, "Late", at="2026-12-19T20:00:00Z")], now=utc("2026-12-22T10:00:00Z"))
        self.assertEqual(self.days()[-4:], ["20261219", "20261220", "20261221", "20261222"])
        self.assertIn("Late", self.day("20261219"))
        self.assertIn("Nothing merged.", self.day("20261220"))

    def test_since_fills_the_past(self):
        self.build([pr("Shop", 1, "First", at="2026-12-06T09:00:00Z")], since=date(2026, 12, 6))
        self.assertEqual((self.days()[0], len(self.days())), ("20261206", 18))
        self.assertIn("First", self.day("20261206"))

    def test_without_write_flags_nothing_is_written(self):
        self.build([pr("Shop", 1, "One")], write_days=False, write_page=False)
        self.assertEqual(self.days(), [])
        self.assertFalse(self.page.exists())


class PageTests(Case):
    def test_the_parts_come_in_order(self):
        self.item("a", "Cart", "c1")
        self.features("- Done · A\n- Not started · B\n")
        prs = [pr("Shop", 1, "a", oid="c1"), pr("Shop", 2, "b", oid="c1"), pr("site", 3, "Old", at="2026-12-21T09:00:00Z"),
               pr("RS.AI", 4, "Tooling")]
        self.build(prs)
        text = self.text()
        order = [text.index(x) for x in ("# Progress", "## Shop: 1 of 2 features done",
                                         "## site", "## Today: 3 merged", "## Tue 22: 0 merged",
                                         "## Mon 21: 1 merged", "## RS.AI this week: 1 merged")]
        self.assertEqual(order, sorted(order))
        self.assertIn("- **RS.AI: 1**\n- **Shop: 2**. Cart (2)", text)

    def test_no_design_work_queue_small_points_or_priorities_show(self):
        self.item("d", "Gift cards", stage="design")
        self.item("w", "Wishlist", stage="build")
        self.state["pending"] = [{"repo": "C:/Dev/Shop", "title": "Vouchers"}]
        self.features("- Must · Done · A\n- Should · Partly · B\n- Could · Designed · C\n- Not started · D\n")
        (self.notes / "claude-improvement" / "20261222-seen-nearby.md").write_text("- one\n", encoding="utf-8")
        self.build([pr("Shop", 1, "x")])
        for hidden in ("Gift cards", "Wishlist", "Vouchers", "esign", "At work", "In line", "Small points", "Must",
                       "Should", "Could", "Partly", "Not started", "Left"):
            self.assertNotIn(hidden, self.text())

    def test_the_week_starts_on_monday_newest_first(self):
        for today, this_week, last_week in (
                ("2026-12-21", "2026-12-21", "2026-12-20"),  # a Monday
                ("2026-12-27", "2026-12-21", "2026-12-20"),  # a Sunday
                ("2027-01-01", "2026-12-28", "2026-12-27")):  # over New Year
            with self.subTest(today):
                self.build([pr("RS.AI", 1, "Older", at=f"{this_week}T09:00:00Z"),
                            pr("RS.AI", 2, "Newer", at=f"{this_week}T10:00:00Z"),
                            pr("RS.AI", 3, "Last week", at=f"{last_week}T09:00:00Z")],
                           now=utc(f"{today}T15:00:00Z"), write_days=False)
                self.assertTrue(self.week().startswith("2 merged\n- Newer\n- Older\n"), self.week())

    def test_on_a_monday_the_days_before_still_count_but_not_in_the_week(self):
        self.build([pr("RS.AI", 1, "Weekend work", at="2026-12-20T09:00:00Z")], now=utc("2026-12-21T15:00:00Z"),
                   write_days=False)
        self.assertIn("## Sun 20: 1 merged", self.text())
        self.assertTrue(self.week().startswith("0 merged\n"), self.week())

    def test_a_project_that_says_no_is_not_on_the_page_but_is_in_the_day_files(self):
        (self.notes / "site" / "README.md").write_text("# site\n\nProgress page: no.\n", encoding="utf-8")
        self.features("- Done · A\n", "site")
        self.build([pr("Shop", 1, "x", at="2026-12-23T08:00:00Z"), pr("site", 2, "Quiet", at="2026-12-23T09:00:00Z")])
        self.assertNotIn("site", self.text())
        self.assertIn("## Today: 1 merged", self.text())
        self.assertIn("## site: 1 merged", self.day("20261223"))


class FeatureListTests(Case):
    def test_the_count_names_only_done(self):
        self.features("# Features\nChecked: 2026-12-23\n\n- Must · Done · A\n- Must · Partly · B\n"
                      "- Should · In progress · C\n- Done · D\n- Could · Not started · E\n- designed · F\n")
        result = self.build([])
        self.assertIn("## Shop: 2 of 6 features done", self.text())
        self.assertEqual(result["unread"], [])

    def test_a_project_without_a_list_that_merged_says_so(self):
        self.build([pr("site", 1, "x")])
        self.assertIn("## site\n\nNo feature list yet.", self.text())
        self.assertNotIn("## Shop", self.text())

    def test_a_line_it_cannot_read_is_named(self):
        self.features("- Must · Done · A\n- Must · Finished · B\n* Could · Done · C\n- Shuld · Done · D\n- Must · E\n")
        result = self.build([])
        self.assertIn("Lines not read in 20261223-features.md (4):", self.text())
        self.assertIn("Must · Finished · B", self.text())
        self.assertEqual(len(result["unread"]), 4)


if __name__ == "__main__":
    unittest.main()
