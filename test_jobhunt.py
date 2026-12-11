"""Tests for jobhunt.py. Run: python -m unittest   (standard library only, no installs)."""
import os
import re
import sqlite3
import unittest
from unittest import mock
from datetime import date, timedelta

import jobhunt as jh

PROFILE = dict(jh.DEFAULT_PROFILE, **{"name": "", "titles": ["Product Manager", "Senior Product Manager"], "locations": ["Chennai", "India"],
           "skills": ["SQL", "CRM", "R"], "exclude": ["intern"], "years": 10, "min_salary_lpa": 40,
           "sources": ["linkedin", "iimjobs"], "per_search": 20, "first_days": 7, "min_score": 35,
           "max_usd_per_run": 0.5})


def job(**kw):
    base = {"key": "", "source": "linkedin", "title": "Product Manager", "company": "Acme", "location": "Chennai",
            "url": "https://example.com/j/1", "posted": date.today().isoformat(), "description": "", "skills": "",
            "min_exp": None, "max_exp": None, "max_salary": None}
    base.update(kw)
    base["key"] = base["key"] or jh.job_key(base["company"], base["title"])
    return base


class Windows(unittest.TestCase):
    def test_linkedin_window_picks_smallest_period_that_covers_the_gap(self):
        self.assertEqual([jh.linkedin_window(d) for d in (0, 1, 5, 7, 20, 400)], ["1d", "1d", "7d", "7d", "30d", "30d"])

    def test_iimjobs_window_picks_smallest_period_that_covers_the_gap(self):
        self.assertEqual([jh.iimjobs_window(d) for d in (0, 3, 6, 10, 40)], ["3", "3", "7", "15", "30"])


class Inputs(unittest.TestCase):
    def test_linkedin_input_has_one_search_url_per_title_and_location(self):
        inp = jh.linkedin_input(PROFILE, 7)
        self.assertEqual(len(inp["urls"]), 4)
        self.assertIn("keywords=Product%20Manager", inp["urls"][0])
        self.assertIn("location=Chennai", inp["urls"][0])
        self.assertTrue(all("f_TPR=r604800" in u for u in inp["urls"]))
        self.assertEqual((inp["count"], inp["maxResultsPerUrl"], inp["fetchDetails"]), (80, 20, True))

    def test_linkedin_input_without_locations_searches_titles_only(self):
        inp = jh.linkedin_input(dict(PROFILE, locations=[]), 1)
        self.assertEqual(len(inp["urls"]), 2)
        self.assertNotIn("location=", inp["urls"][0])
        self.assertIn("f_TPR=r86400", inp["urls"][0])

    def test_linkedin_total_stays_within_the_actor_limit_of_2000(self):
        inp = jh.linkedin_input(dict(PROFILE, titles=["a", "b", "c", "d"], locations=["x", "y", "z"], per_search=200), 7)
        self.assertEqual(inp["count"], 2000)

    def test_iimjobs_input_puts_first_title_first_and_the_rest_in_queries(self):
        inp = jh.iimjobs_input(PROFILE, 10)
        self.assertEqual(inp, {"jobTitle": "Product Manager", "queries": ["Senior Product Manager"], "maxResults": 20,
                               "postedWithinDays": "15"})


class Normalize(unittest.TestCase):
    def test_linkedin_item(self):
        j = jh.normalize("linkedin", {"id": "42", "title": "Product Manager", "companyName": "Acme",
                                      "location": "Chennai, Tamil Nadu, India", "link": "https://in.linkedin.com/jobs/view/42?x=1",
                                      "postedAt": "2026-12-01", "descriptionText": "Own SQL."})
        self.assertEqual((j["key"], j["url"], j["posted"], j["description"]),
                         ("acme|product manager", "https://in.linkedin.com/jobs/view/42?x=1", "2026-12-01", "Own SQL."))

    def test_iimjobs_item(self):
        j = jh.normalize("iimjobs", {"jobTitle": "Product Lead", "companyName": "Beta", "location": "Kolkata",
                                     "jobUrl": "https://www.iimjobs.com/j/7", "postedAt": "2026-12-02T10:00:00+05:30",
                                     "skills": ["SQL", "Excel"], "minExperience": 8, "maxExperience": 12,
                                     "maxSalaryLpa": 60})
        self.assertEqual((j["posted"], j["skills"], j["min_exp"], j["max_exp"], j["max_salary"]),
                         ("2026-12-02", "SQL, Excel", 8, 12, 60))

    def test_item_without_title_is_dropped(self):
        self.assertIsNone(jh.normalize("linkedin", {"companyName": "Acme"}))


class Scoring(unittest.TestCase):
    def test_excluded_word_in_title_filters_job_out(self):
        self.assertIsNone(jh.score(job(title="Product Intern"), PROFILE)[0])

    def test_blocked_company_filters_job_out(self):
        self.assertIsNone(jh.score(job(), PROFILE, blocked={"acme"})[0])

    def test_matching_title_beats_unrelated_title(self):
        good, _ = jh.score(job(), PROFILE)
        bad, _ = jh.score(job(title="Plant Operator"), PROFILE)
        self.assertGreater(good, bad)
        self.assertGreaterEqual(good, PROFILE["min_score"])

    def test_skill_matches_whole_words_only(self):
        _, reasons = jh.score(job(description="Strong product and SQL background"), PROFILE)
        self.assertIn("skills: SQL", reasons)

    def test_madras_counts_as_chennai(self):
        near, _ = jh.score(job(source="iimjobs", location="Madras"), dict(PROFILE, locations=["Chennai"]))
        far, _ = jh.score(job(source="iimjobs", location="Kolkata"), dict(PROFILE, locations=["Chennai"]))
        self.assertEqual(near - far, 20)

    def test_salary_below_minimum_is_penalised(self):
        ok, _ = jh.score(job(max_salary=50), PROFILE)
        low, _ = jh.score(job(max_salary=20), PROFILE)
        self.assertEqual(ok - low, 20)

    def test_experience_far_above_range_is_penalised(self):
        fit, _ = jh.score(job(min_exp=8, max_exp=12), PROFILE)
        junior, _ = jh.score(job(min_exp=1, max_exp=3), PROFILE)
        self.assertEqual(fit - junior, 25)

    def test_old_posting_scores_lower_than_fresh_one(self):
        fresh, _ = jh.score(job(), PROFILE)
        old, _ = jh.score(job(posted=(date.today() - timedelta(days=20)).isoformat()), PROFILE)
        self.assertEqual(fresh - old, 10)


class Database(unittest.TestCase):
    def setUp(self):
        self.con = jh.open_db(":memory:")

    def test_same_company_and_title_from_both_sources_is_stored_once(self):
        new = jh.save_jobs(self.con, [job(source="linkedin"), job(source="iimjobs", company="ACME ")])
        self.assertEqual(new, 1)
        self.assertEqual(jh.save_jobs(self.con, [job()]), 0)

    def test_feedback_teaches_ranking(self):
        jh.save_jobs(self.con, [job(title="Product Manager Sales", company=c) for c in ("A", "B", "C")])
        before, _ = jh.score(job(title="Product Manager Sales", company="Z"), PROFILE, jh.learned(self.con))
        for c in ("A", "B", "C"):
            jh.set_status(self.con, jh.job_key(c, "Product Manager Sales"), "skipped")
        after, reasons = jh.score(job(title="Product Manager Sales", company="Z"), PROFILE, jh.learned(self.con))
        self.assertLess(after, before)
        self.assertTrue(any(r.startswith("learned -") for r in reasons))

    def test_changing_a_status_reverses_the_earlier_lesson(self):
        jh.save_jobs(self.con, [job()])
        jh.set_status(self.con, job()["key"], "skipped")
        jh.set_status(self.con, job()["key"], "applied")
        stats = jh.learned(self.con)
        self.assertEqual(stats["product"], (1, 0))

    def test_days_since_last_run(self):
        self.assertIsNone(jh.days_since_last_run(self.con, "linkedin"))
        jh.record_run(self.con, "linkedin", 10, 4, 0.01)
        self.assertEqual(jh.days_since_last_run(self.con, "linkedin"), 0)
        self.assertIsNone(jh.days_since_last_run(self.con, "iimjobs"))

    def test_blocked_companies_round_trip(self):
        jh.block_company(self.con, " Acme Ltd ")
        self.assertEqual(jh.blocked(self.con), {"acme ltd"})


class Apify(unittest.TestCase):
    def fake_api(self, statuses, items):
        calls = []

        def api(method, path, token, body=None):
            calls.append((method, path))
            if method == "POST" and path.startswith("/acts/"):
                return {"data": {"id": "run1", "defaultDatasetId": "ds1", "status": "RUNNING"}}
            if path.startswith("/actor-runs/run1"):
                return {"data": {"id": "run1", "defaultDatasetId": "ds1", "status": statuses.pop(0)}}
            if path.startswith("/datasets/ds1/items"):
                return items
            raise AssertionError(path)
        return api, calls

    def test_run_actor_waits_for_the_run_and_returns_its_items(self):
        api, calls = self.fake_api(["RUNNING", "SUCCEEDED"], [{"title": "x"}])
        items = jh.run_actor("tok", jh.ACTORS["linkedin"], {"count": 1}, 0.25, api=api, sleep=lambda s: None)
        self.assertEqual(items, [{"title": "x"}])
        self.assertEqual(calls[0], ("POST", "/acts/bolopaneer~linkedin-jobs-scraper/runs?maxTotalChargeUsd=0.25"))

    def test_actors_are_the_published_scrapers(self):
        self.assertEqual(jh.ACTORS, {"linkedin": "bolopaneer~linkedin-jobs-scraper",
                                     "iimjobs": "bolopaneer~iimjobs-scraper"})

    def test_estimate_includes_start_fee_and_per_job_price(self):
        self.assertAlmostEqual(jh.estimate_usd("iimjobs", 1000), 1.509)


class Sources(unittest.TestCase):
    def test_both_job_sources_always_run_and_extras_are_added_after_them(self):
        p = dict(PROFILE, sources=["linkedin"], extra_sources=[{"name": "Indeed", "actor": "someone/indeed-scraper",
                                                                "input": {"q": "x"}}])
        self.assertEqual([s["name"] for s in jh.job_sources(p)], ["linkedin", "iimjobs", "Indeed"])
        self.assertEqual(jh.job_sources(p)[2]["actor"], "someone~indeed-scraper")

    def test_an_extra_source_cannot_replace_a_built_in_one(self):
        p = dict(PROFILE, extra_sources=[{"name": "linkedin", "actor": "other~linkedin"},
                                         {"actor": "bolopaneer/iimjobs-scraper"}])
        names = [s["name"] for s in jh.job_sources(p)]
        self.assertEqual(names[:2], ["linkedin", "iimjobs"])
        self.assertEqual(len(names), 3)
        self.assertNotEqual(names[2], "linkedin")

    def test_generic_job_fields_from_other_scrapers(self):
        j = jh.normalize("Indeed", {"positionName": "Data Analyst", "company": "Gamma", "location": "Chennai",
                                    "url": "https://example.com/1", "description": "SQL", "postedAt": "2026-12-01T09:00"})
        self.assertEqual((j["title"], j["company"], j["url"], j["posted"]),
                         ("Data Analyst", "Gamma", "https://example.com/1", "2026-12-01"))

    def test_site_of_url(self):
        self.assertEqual([jh.site_of(u) for u in ("https://in.linkedin.com/jobs/view/1", "https://www.iimjobs.com/j/2",
                                                  "https://example.com")], ["linkedin", "iimjobs", "other"])


class Answers(unittest.TestCase):
    def setUp(self):
        self.con = jh.open_db(":memory:")

    def test_reworded_common_question_reuses_the_saved_answer(self):
        jh.save_answer(self.con, "Notice period in days", "30")
        self.assertEqual(jh.answer_for(self.con, "What is your notice period (in days)?*"), "30")

    def test_same_question_with_asterisk_matches(self):
        jh.save_answer(self.con, "Do you have experience with Jira?", "Yes")
        self.assertEqual(jh.answer_for(self.con, "Do you have experience with Jira?*"), "Yes")

    def test_nearly_identical_question_matches(self):
        jh.save_answer(self.con, "Are you comfortable working from our Kochi office?", "Yes")
        self.assertEqual(jh.answer_for(self.con, "Are you comfortable working from the Kochi office?"), "Yes")

    def test_unrelated_question_has_no_answer(self):
        jh.save_answer(self.con, "Notice period in days", "30")
        self.assertIsNone(jh.answer_for(self.con, "Do you have a driving licence?"))

    def test_total_years_rule_does_not_answer_a_skill_question(self):
        jh.save_answer(self.con, "Total years of experience", "12")
        self.assertEqual(jh.answer_for(self.con, "How many years of experience do you have?"), "12")
        self.assertIsNone(jh.answer_for(self.con, "How many years of experience do you have with Python?"))

    def test_mobile_apps_question_is_not_the_phone_number(self):
        jh.save_answer(self.con, "Mobile phone number", "9876543210")
        self.assertIsNone(jh.answer_for(self.con, "Have you built mobile apps?"))

    def test_answer_is_matched_to_the_offered_options(self):
        jh.save_answer(self.con, "Notice period in days", "30")
        self.assertEqual(jh.answer_for(self.con, "Notice period", ["Immediate", "15 days", "30 days"]), "30 days")
        self.assertIsNone(jh.answer_for(self.con, "Notice period", ["Immediate", "1 week"]))

    def test_pick_option(self):
        bands = ["0-2 years", "3-5 years", "6+ years"]
        self.assertEqual([jh.pick_option(bands, a) for a in ("4", "7", "1")], ["3-5 years", "6+ years", "0-2 years"])
        self.assertEqual(jh.pick_option(["Yes", "No"], "yes"), "Yes")
        self.assertIsNone(jh.pick_option(["A", "B"], "zzz"))

    def test_yes_picks_the_only_acknowledgement_option(self):
        self.assertEqual(jh.pick_option(["Acknowledge/Confirm"], "Yes"), "Acknowledge/Confirm")
        self.assertEqual(jh.pick_option(["I agree"], "yes"), "I agree")
        self.assertIsNone(jh.pick_option(["Acknowledge/Confirm"], "No"))
        self.assertIsNone(jh.pick_option(["Maybe later"], "Yes"))
        self.assertIsNone(jh.pick_option(["I agree", "I do not agree"], "Yes"))

    def test_unknown_question_waits_in_the_queue_until_answered(self):
        ask = jh.make_answer_fn(self.con, interactive=False)
        self.assertIsNone(ask("Are you open to travel?", ["Yes", "No"]))
        self.assertEqual(jh.pending_questions(self.con), [("Are you open to travel?", ["Yes", "No"])])
        jh.save_answer(self.con, "Are you open to travel?", "Yes")
        self.assertEqual(jh.pending_questions(self.con), [])
        self.assertEqual(ask("Are you open to travel?", ["Yes", "No"]), "Yes")

    def test_cover_letter_question_gets_the_cover_note(self):
        ask = jh.make_answer_fn(self.con, interactive=False, cover="Dear team")
        self.assertEqual(ask("Cover letter"), "Dear team")

    def test_applied_today_counts_only_sent_applications(self):
        jh.log_apply(self.con, "a|b", "linkedin", "applied", "")
        jh.log_apply(self.con, "c|d", "linkedin", "manual", "")
        self.assertEqual(jh.applied_today(self.con), 1)

    def test_applied_today_counts_unconfirmed_submits(self):
        jh.log_apply(self.con, "a|b", "linkedin", "unconfirmed", "")
        self.assertEqual(jh.applied_today(self.con), 1)


class Onboarding(unittest.TestCase):
    def setUp(self):
        self.con = jh.open_db(":memory:")

    def test_identity_questions_share_one_saved_answer_however_worded(self):
        for saved, asked in [("Email address", "What is your email?*"), ("Email address", "E-mail"),
                             ("Full name", "Full Name"), ("Current city", "Current location"),
                             ("LinkedIn profile URL", "LinkedIn Profile")]:
            jh.save_answer(self.con, saved, "answer for " + saved)
            self.assertEqual(jh.answer_for(self.con, asked), "answer for " + saved, asked)

    def test_lookalike_questions_do_not_get_identity_answers(self):
        self.assertIsNone(jh.rule_of("Do you agree to receive emails from us?"))
        self.assertIsNone(jh.rule_of("Preferred work location"))
        self.assertIsNone(jh.rule_of("Company name"))
        self.assertIsNone(jh.rule_of("Are you active on LinkedIn?"))

    def test_onboarding_asks_every_private_detail_and_saves_it_in_the_local_database(self):
        typed = iter(["Asha Rao", "asha@example.com", "+91 90000 00000", "Kochi", "https://www.linkedin.com/in/example",
                      "7", "30", "20", "26", "Yes", "No", "Yes"])
        p = dict(jh.DEFAULT_PROFILE)
        with mock.patch("builtins.input", lambda prompt: next(typed)):
            jh.my_details(self.con, p)
        self.assertEqual((p["name"], p["years"]), ("Asha Rao", 7))
        self.assertTrue(all(jh.answer_for(self.con, q) for q in jh.DETAILS))
        self.assertEqual(jh.answer_for(self.con, "Email*"), "asha@example.com")
        self.assertEqual(jh.answer_for(self.con, "Expected CTC (in Lakhs)"), "26")
        self.assertEqual(jh.answer_for(self.con, "Will you require visa sponsorship?", ["Yes", "No"]), "No")

    def test_enter_keeps_saved_details_and_moves_profile_name_and_years_into_the_answers(self):
        jh.save_answer(self.con, "Notice period in days", "60")
        p = dict(jh.DEFAULT_PROFILE, name="Asha", years=5)
        with mock.patch("builtins.input", lambda prompt: ""):
            jh.my_details(self.con, p)
        self.assertEqual(jh.answer_for(self.con, "Notice period"), "60")
        self.assertEqual(jh.answer_for(self.con, "Full name"), "Asha")
        self.assertEqual((p["name"], p["years"]), ("Asha", 5))


class ApplyLoop(unittest.TestCase):
    """auto_apply() with the browser replaced by a fake that answers per job URL."""
    def setUp(self):
        import contextlib
        import sys
        import tempfile
        import types
        self.con = jh.open_db(":memory:")
        self.results = {}
        self.calls = []
        fake = types.ModuleType("autoapply")
        fake.browser = contextlib.contextmanager(lambda d, headless=False: (yield "page"))

        def apply(page, site, url, answer, resume, dry_run):
            self.calls.append(url)
            return self.results.get(url, ("applied", ""))
        fake.apply = apply
        self.checks, self.looked = {}, []

        def check(page, site, url):
            self.looked.append(url)
            return self.checks.get(url, "unknown")
        fake.check = check
        self.saved = {k: getattr(jh, k) for k in ("ensure_playwright", "BROWSER_DIR", "HERE", "TEMPLATE_PATH")}
        self.tmp = tempfile.mkdtemp()
        jh.ensure_playwright, jh.BROWSER_DIR, jh.HERE = (lambda yes=False: True), self.tmp, self.tmp
        jh.TEMPLATE_PATH = os.path.join(self.tmp, "t.txt")
        self.addCleanup(lambda: [setattr(jh, k, v) for k, v in self.saved.items()])
        sys.modules["autoapply"] = fake
        self.addCleanup(lambda: sys.modules.pop("autoapply", None))

    def add(self, company, url):
        jh.save_jobs(self.con, [job(company=company, url=url)])

    def test_applies_best_jobs_up_to_the_daily_limit_and_leaves_others(self):
        for c, u in (("A", "https://www.linkedin.com/jobs/view/1"), ("B", "https://www.linkedin.com/jobs/view/2"),
                     ("C", "https://www.iimjobs.com/j/3"), ("D", "https://example.com/4")):
            self.add(c, u)
        self.results["https://www.linkedin.com/jobs/view/2"] = ("manual", "")
        jh.auto_apply(dict(PROFILE, apply_min_score=35, daily_apply_limit=1), self.con, yes=True)
        status = dict(self.con.execute("SELECT company, status FROM jobs").fetchall())
        self.assertEqual(sorted(status.values()).count("applied"), 1)
        self.assertNotIn("https://example.com/4", self.calls)
        self.assertEqual(jh.applied_today(self.con), 1)

    def test_signed_out_stops_that_site_only(self):
        for c, u in (("A", "https://www.linkedin.com/jobs/view/1"), ("B", "https://www.linkedin.com/jobs/view/2"),
                     ("C", "https://www.iimjobs.com/j/3")):
            self.add(c, u)
        for u in ("https://www.linkedin.com/jobs/view/1", "https://www.linkedin.com/jobs/view/2"):
            self.results[u] = ("signed_out", "")
        jh.auto_apply(dict(PROFILE, apply_min_score=35, daily_apply_limit=10), self.con, yes=True)
        self.assertEqual(len([u for u in self.calls if "linkedin" in u]), 1)
        self.assertIn("https://www.iimjobs.com/j/3", self.calls)

    def test_dry_run_changes_nothing(self):
        self.add("A", "https://www.linkedin.com/jobs/view/1")
        self.results["https://www.linkedin.com/jobs/view/1"] = ("ready", "")
        jh.auto_apply(dict(PROFILE, apply_min_score=35), self.con, dry_run=True, yes=True)
        self.assertEqual(self.con.execute("SELECT status FROM jobs").fetchone()[0], "new")

    def status(self):
        return self.con.execute("SELECT status FROM jobs").fetchone()[0]

    def run_once(self):
        jh.auto_apply(dict(PROFILE, apply_min_score=35, daily_apply_limit=10), self.con, yes=True)

    def test_submit_without_confirmation_is_not_retried_and_counts_toward_the_limit(self):
        u = "https://www.linkedin.com/jobs/view/1"
        self.add("A", u)
        self.results[u] = ("unconfirmed", "")
        self.run_once()
        self.assertEqual(self.status(), "unconfirmed")
        self.assertEqual(jh.applied_today(self.con), 1)
        self.calls.clear()
        self.run_once()
        self.assertNotIn(u, self.calls)
        self.assertEqual(self.looked, [u])

    def test_job_page_showing_the_application_files_it_as_applied(self):
        u = "https://www.iimjobs.com/j/3"
        self.add("A", u)
        self.results[u] = ("unconfirmed", "")
        self.run_once()
        self.checks[u] = "applied"
        self.run_once()
        self.assertEqual(self.status(), "applied")

    def test_not_sent_goes_back_in_the_queue_once_then_is_left_for_the_user(self):
        u = "https://www.linkedin.com/jobs/view/1"
        self.add("A", u)
        self.results[u] = ("unconfirmed", "")
        self.checks[u] = "not_sent"
        self.run_once()
        self.run_once()
        self.assertEqual(self.status(), "new")
        self.run_once()                           # applied again, still unconfirmed
        self.run_once()
        self.assertEqual(self.status(), "manual")

    def test_page_that_cannot_be_read_three_times_is_left_for_the_user(self):
        u = "https://www.linkedin.com/jobs/view/1"
        self.add("A", u)
        self.results[u] = ("unconfirmed", "")
        self.run_once()
        for _ in range(3):
            self.assertEqual(self.status(), "unconfirmed")
            self.run_once()
        self.assertEqual(self.status(), "manual")

    def test_dry_run_does_not_look_at_unconfirmed_jobs(self):
        u = "https://www.linkedin.com/jobs/view/1"
        self.add("A", u)
        self.results[u] = ("unconfirmed", "")
        self.run_once()
        jh.auto_apply(dict(PROFILE, apply_min_score=35), self.con, dry_run=True, yes=True)
        self.assertEqual(self.looked, [])


class Files(unittest.TestCase):
    def test_safe_filename_removes_characters_windows_rejects(self):
        self.assertEqual(jh.safe_filename('A/B: "C"? <D>|E*'), "A B C D E")

    def test_cover_note_fills_placeholders(self):
        note = jh.cover_note("Hi {company}, {title}. {years} years: {skills}. {name}",
                             job(), dict(PROFILE, name="Asha"), ["SQL"])
        self.assertEqual(note, "Hi Acme, Product Manager. 10 years: SQL. Asha")

    def test_no_api_token_in_the_package(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for name in os.listdir(here):
            if name.endswith((".py", ".md", ".txt", ".bat", ".command", ".json")):
                with open(os.path.join(here, name), encoding="utf-8", errors="ignore") as f:
                    self.assertIsNone(re.search(r"apify_api_[A-Za-z0-9]{20,}", f.read()), name)


if __name__ == "__main__":
    unittest.main()
