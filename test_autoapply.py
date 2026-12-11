"""Auto-apply tests against small fake LinkedIn and iimjobs pages, in a real headless browser.
Skipped when Playwright is not installed (python -m pip install playwright)."""
import os
import shutil
import tempfile
import unittest

import jobhunt as jh

try:
    import autoapply
    import playwright.sync_api  # noqa: F401
    HAS_PW = True
except ImportError:
    HAS_PW = False

LINKEDIN = """<html><body><h1>Product Manager</h1>
<button id="ea" aria-label="Easy Apply to Product Manager at Acme">Easy Apply</button>
<div id="modal" role="dialog" style="display:none">
 <button aria-label="Dismiss" onclick="hide()">x</button>
 <div id="s1"><label for="ph">Mobile phone number*</label><input id="ph" required value="9999999999">
  <button aria-label="Continue to next step" onclick="go(1, 2)">Next</button></div>
 <div id="s2" style="display:none">
  <label for="yrs">How many years of experience do you have with SQL?*</label><input id="yrs" type="text" required>
  <fieldset><legend>Are you willing to relocate?*</legend>
   <input type="radio" name="rel" id="r1" required><label for="r1">Yes</label>
   <input type="radio" name="rel" id="r2"><label for="r2">No</label></fieldset>
  <label for="np">Notice period*</label>
  <select id="np" required><option>Select an option</option><option>Immediate</option><option>30 days</option></select>
  <label for="fol">Follow Acme</label><input type="checkbox" id="fol" checked>
  <div id="err" role="alert" style="display:none">Please enter a valid answer</div>
  <button aria-label="Review your application" onclick="check()">Review</button></div>
 <div id="s3" style="display:none"><button aria-label="Submit application" onclick="send()">Submit application</button></div>
</div>
<div id="discard" role="alertdialog" style="display:none"><button onclick="discard()">Discard</button></div>
<div id="done" style="display:none">Your application was sent to Acme!</div>
<script>
window.SUBMITTED = false; window.DISCARDED = false;
const $ = id => document.getElementById(id);
$('ea').onclick = () => { $('modal').style.display = 'block'; };
function go(a, b) { $('s' + a).style.display = 'none'; $('s' + b).style.display = 'block'; }
function check() {
  const ok = $('yrs').value && ($('r1').checked || $('r2').checked) && $('np').selectedIndex > 0;
  if (ok) go(2, 3); else $('err').style.display = 'block';
}
function send() { window.SUBMITTED = true; window.FORM = {yrs: $('yrs').value, rel: $('r1').checked ? 'Yes' : 'No',
  np: $('np').value, fol: $('fol').checked}; $('modal').style.display = 'none'; $('done').style.display = 'block'; }
function hide() { $('discard').style.display = 'block'; }
function discard() { window.DISCARDED = true; $('modal').style.display = 'none'; $('discard').style.display = 'none'; }
</script></body></html>"""

IIMJOBS = """<html><body><h1>Product Lead</h1><button id="apply">Apply</button>
<div id="form" class="jobseeker-screening-container" style="display:none">
 <div class="screening-question-container"><span class="mandatory-question">1. Current CTC (in Lakhs)</span>
  <input type="number" id="ctc"></div>
 <div class="screening-question-container"><span class="mandatory-question">2. Are you willing to relocate?</span>
  <div class="pill-option" onclick="this.className='pill-option selected'">Yes</div>
  <div class="pill-option" onclick="this.className='pill-option selected'">No</div></div>
 <button id="sub">Submit Application</button></div>
<script>
window.SUBMITTED = false;
const $ = id => document.getElementById(id);
$('apply').onclick = () => { $('form').style.display = 'block'; };
$('sub').onclick = () => { window.SUBMITTED = true; window.FORM = {ctc: $('ctc').value,
  rel: [...document.querySelectorAll('.pill-option.selected')].map(e => e.innerText).join()};
  $('form').style.display = 'none'; $('apply').innerText = 'Applied'; };
</script></body></html>"""

NO_EASY_APPLY = "<html><body><h1>Director</h1><a href='https://example.com'>Apply on company website</a></body></html>"
CHECK = "<html><body><h1>Security check</h1><p>Please verify you are human.</p></body></html>"
GUEST = "<html><body><a href='#'>Join now</a> <a href='#'>Sign in</a><h1>Director</h1><button>Apply</button></body></html>"

APPLIED_THEN_CLOSED = ("<html><body><h1>Director</h1><p>No longer accepting applications</p>"
                       "<p>Application submitted 3 days ago</p></body></html>")
IIM_APPLIED_EXPIRED = "<html><body><h1>Lead</h1><p>This job has expired</p><button>Applied</button></body></html>"
IIM_OPEN = "<html><body><h1>Lead</h1><button>Apply</button></body></html>"
NO_CONFIRMATION = ("<html><body><button aria-label='Easy Apply to Lead'>Easy Apply</button>"
                   "<div id='m' role='dialog' style='display:none'><button aria-label='Submit application'>Submit</button>"
                   "</div><script>document.querySelector('button').onclick = () => "
                   "document.getElementById('m').style.display = 'block';</script></body></html>")
HEAR = """<html><body><button id="ea" aria-label="Easy Apply to Lead">Easy Apply</button>
<div id="m" role="dialog" style="display:none">
 <fieldset><legend>How did you hear about this job?*</legend>
  <input type="checkbox" id="h1" required><label for="h1">Referral</label>
  <input type="checkbox" id="h2" required><label for="h2">LinkedIn</label>
  <input type="checkbox" id="h3" required><label for="h3">Company website</label></fieldset>
 <button aria-label="Submit application" onclick="send()">Submit application</button></div>
<div id="done" style="display:none">Your application was sent!</div>
<script>
const $ = id => document.getElementById(id);
$('ea').onclick = () => { $('m').style.display = 'block'; };
function send() { window.SUBMITTED = true; window.FORM = ['h1', 'h2', 'h3'].filter(i => $(i).checked);
  $('m').style.display = 'none'; $('done').style.display = 'block'; }
</script></body></html>"""


@unittest.skipUnless(HAS_PW, "Playwright is not installed")
class AutoApply(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        autoapply.PACE = 0
        cls.dir = tempfile.mkdtemp()
        cls.ctx = autoapply.browser(os.path.join(cls.dir, "profile"), headless=True)
        cls.page = cls.ctx.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self):
        self.con = jh.open_db(":memory:")

    def url(self, name, html):
        path = os.path.join(self.dir, name + ".html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        return "file://" + path

    def apply(self, site, html, dry_run=False):
        res = autoapply.apply(self.page, site, self.url(site, html), jh.make_answer_fn(self.con, False), "", dry_run)
        return res, self.page.evaluate("window.SUBMITTED === true"), self.page.evaluate("window.FORM || null")

    def save_linkedin_answers(self):
        jh.save_answer(self.con, "How many years of experience do you have with SQL?", "6")
        jh.save_answer(self.con, "Are you willing to relocate?", "Yes")
        jh.save_answer(self.con, "Notice period in days", "30")

    def test_linkedin_easy_apply_fills_every_step_and_submits(self):
        self.save_linkedin_answers()
        (res, why), sent, form = self.apply("linkedin", LINKEDIN)
        self.assertEqual(res, "applied", why)
        self.assertTrue(sent)
        self.assertEqual(form, {"yrs": "6", "rel": "Yes", "np": "30 days", "fol": True})

    def test_linkedin_unknown_question_stops_before_submit_and_waits_for_an_answer(self):
        jh.save_answer(self.con, "How many years of experience do you have with SQL?", "6")
        jh.save_answer(self.con, "Notice period in days", "30")
        (res, why), sent, _ = self.apply("linkedin", LINKEDIN)
        self.assertEqual(res, "needs_answers")
        self.assertFalse(sent)
        self.assertTrue(self.page.evaluate("window.DISCARDED"))
        self.assertEqual([q for q, _ in jh.pending_questions(self.con)], ["Are you willing to relocate?"])

    def test_linkedin_dry_run_never_submits(self):
        self.save_linkedin_answers()
        (res, _), sent, _ = self.apply("linkedin", LINKEDIN, dry_run=True)
        self.assertEqual((res, sent), ("ready", False))

    def test_job_without_easy_apply_is_left_for_the_user(self):
        (res, _), _, _ = self.apply("linkedin", NO_EASY_APPLY)
        self.assertEqual(res, "manual")

    def test_linkedin_guest_view_means_signed_out(self):
        (res, _), _, _ = self.apply("linkedin", GUEST)
        self.assertEqual(res, "signed_out")

    def test_security_check_stops_the_site(self):
        (res, _), _, _ = self.apply("linkedin", CHECK)
        self.assertEqual(res, "blocked")

    def test_iimjobs_apply_answers_the_screening_form(self):
        jh.save_answer(self.con, "Current salary (CTC) per year", "45")
        jh.save_answer(self.con, "Are you willing to relocate?", "No")
        (res, why), sent, form = self.apply("iimjobs", IIMJOBS)
        self.assertEqual(res, "applied", why)
        self.assertEqual(form, {"ctc": "45", "rel": "No"})

    def test_iimjobs_unknown_question_is_not_submitted(self):
        jh.save_answer(self.con, "Are you willing to relocate?", "No")
        (res, _), sent, _ = self.apply("iimjobs", IIMJOBS)
        self.assertEqual((res, sent), ("needs_answers", False))

    def test_linkedin_job_applied_before_it_closed_counts_as_already_applied(self):
        (res, _), _, _ = self.apply("linkedin", APPLIED_THEN_CLOSED)
        self.assertEqual(res, "already")

    def test_iimjobs_job_applied_before_it_expired_counts_as_already_applied(self):
        (res, _), _, _ = self.apply("iimjobs", IIM_APPLIED_EXPIRED)
        self.assertEqual(res, "already")

    def test_how_did_you_hear_tick_boxes_get_one_answer_linkedin(self):
        (res, why), sent, form = self.apply("linkedin", HEAR)
        self.assertEqual(res, "applied", why)
        self.assertEqual(form, ["h2"])
        self.assertEqual(jh.pending_questions(self.con), [])

    def test_submit_without_confirmation_is_unconfirmed_not_an_error(self):
        (res, _), _, _ = self.apply("linkedin", NO_CONFIRMATION)
        self.assertEqual(res, "unconfirmed")

    def check(self, site, html):
        return autoapply.check(self.page, site, self.url(site + "-check", html))

    def test_check_reads_the_job_page(self):
        self.assertEqual(self.check("linkedin", APPLIED_THEN_CLOSED), "applied")
        self.assertEqual(self.check("linkedin", NO_CONFIRMATION), "not_sent")
        self.assertEqual(self.check("linkedin", GUEST), "unknown")
        self.assertEqual(self.check("iimjobs", IIM_APPLIED_EXPIRED), "applied")
        self.assertEqual(self.check("iimjobs", IIM_OPEN), "not_sent")


if __name__ == "__main__":
    unittest.main()
