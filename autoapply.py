"""Auto-apply for Job Search Assistant: LinkedIn Easy Apply and iimjobs, in a browser window you can watch.

It uses your installed Chrome (or Edge) with its own profile in browser-profile/, where you sign in once. Forms are
filled from your saved answers. When a required question has no answer yet, it stops before sending and the
question waits for you. It never tries to get past a CAPTCHA or security check: it stops that site instead.
"""
import contextlib
import os
import random
import re
import subprocess
import sys
import time

PACE = 1.0                     # scales the human-speed pauses; the tests set 0
CHALLENGE = re.compile(r"captcha|are you a robot|verify you are human|unusual activity|security check|"
                       r"too many requests|access denied", re.I)
SENT = re.compile(r"application (was )?sent|your application was submitted|successfully applied|job applied", re.I)
LI_LIMIT = re.compile(r"reached today.s easy apply limit", re.I)
EASY = re.compile(r"^\s*easy apply", re.I)
NEXT = re.compile(r"^\s*(continue to next step|next|review( your application)?|continue)\s*$", re.I)
SUBMIT = re.compile(r"^\s*submit( application)?\s*$", re.I)
APPLIED = re.compile(r"\bapplied \d+ \w+ ago\b|application submitted", re.I)
HEAR = re.compile(r"how did you (hear|find|learn|come to know)|hear about (us|this|the)|source of (your )?application", re.I)


def _pause(lo=0.6, hi=1.4):
    if PACE:
        time.sleep(random.uniform(lo, hi) * PACE)


@contextlib.contextmanager
def browser(profile_dir, headless=False):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = _launch(pw, profile_dir, headless)
        try:
            yield ctx.pages[0] if ctx.pages else ctx.new_page()
        finally:
            ctx.close()


def _launch(pw, profile_dir, headless):
    opts = {"headless": headless, "no_viewport": not headless}
    for channel in ("chrome", "msedge"):          # the browser already on this computer
        try:
            return pw.chromium.launch_persistent_context(profile_dir, channel=channel, **opts)
        except Exception:
            continue
    try:
        return pw.chromium.launch_persistent_context(profile_dir, **opts)
    except Exception:
        print("Downloading a browser for auto-apply (one time, about 150 MB)...")
        subprocess.check_call([sys.executable, "-m", "playwright", "install", "chromium"])
        return pw.chromium.launch_persistent_context(profile_dir, **opts)


def login(page):
    for site, url in (("LinkedIn", "https://www.linkedin.com/login"), ("iimjobs", "https://www.iimjobs.com/")):
        page.goto(url, wait_until="domcontentloaded")
        input(f"Sign in to {site} in the browser window (skip if you don't use it), then press Enter here... ")
    print("Done. The program's browser remembers you (folder browser-profile).")


def _text(page):
    try:
        return page.inner_text("body", timeout=5000)
    except Exception:
        return ""


def apply(page, site, url, answer, resume="", dry_run=False):
    """Apply to one job. Returns (result, note). result: applied, ready (dry run), already, manual, needs_answers,
    unconfirmed (Submit clicked, no confirmation seen), closed, signed_out, limit, blocked or error. `answer(question, options)` returns the answer text or None."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        _pause(2, 3.5)
        u, text = page.url.lower(), _text(page)
        if re.search(r"/(login|authwall|signup|uas/login)", u):
            return "signed_out", ""
        if "checkpoint" in u or (len(text) < 4000 and CHALLENGE.search(text)):
            return "blocked", ""
        return (_linkedin if site == "linkedin" else _iimjobs)(page, answer, resume, dry_run)
    except Exception as e:                        # a page that changed under us: report it, never stop the whole run
        return "error", f"{type(e).__name__}: {(str(e).splitlines() or [''])[0][:100]}"


def check(page, site, url):
    """Re-open a job whose Submit showed no confirmation. Returns applied, not_sent or unknown."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        _pause(2, 3.5)
        if site == "iimjobs":
            s = page.evaluate(IIM_PAGE_JS)
            if s["applied"]:
                return "applied"
            return "not_sent" if s["apply"] and not (s["disabled"] or s["login"]) else "unknown"
        if APPLIED.search(_text(page)):
            return "applied"
        btn = page.get_by_role("button", name=EASY).or_(page.get_by_role("link", name=EASY)).first
        btn.wait_for(state="visible", timeout=12000 if PACE else 1500)
        return "not_sent"                         # Easy Apply is still offered to this account
    except Exception:                             # signed out, closed with no status, page changed: decide later
        return "unknown"


# ---------------------------------------------------------------- LinkedIn Easy Apply

LI_FORM_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const shown = e => vis(e) || (e.parentElement && vis(e.parentElement)) || [...(e.labels || [])].some(vis);
  const text = e => ((e && e.innerText) || '').trim();
  const name = b => (b.getAttribute('aria-label') || b.innerText || '').trim();
  const PRIMARY = /^(continue to next step|next|review( your application)?|continue|submit( application)?)$/i;
  document.querySelectorAll('[data-jsa-root]').forEach(e => e.removeAttribute('data-jsa-root'));
  const root = [...document.querySelectorAll('[role=dialog], .jobs-easy-apply-modal, .artdeco-modal')]
    .find(d => vis(d) && [...d.querySelectorAll('button')].some(b => vis(b) && PRIMARY.test(name(b))));
  if (!root) return {root: false, fields: [], buttons: [], errors: []};
  root.setAttribute('data-jsa-root', '1');
  const firstLine = el => {
    let b = el;
    for (let i = 0; i < 6 && b; i++) {
      b = b.parentElement;
      const t = text(b).split('\n')[0].trim();
      if (t.length > 3 && !/^(yes|no)$/i.test(t)) return t;
    }
    return '';
  };
  const forLabel = el => el.id ? text(document.querySelector('label[for="' + CSS.escape(el.id) + '"]')) : '';
  const legend = el => { const fs = el.closest('fieldset'); return fs ? text(fs.querySelector('legend')) : ''; };
  const labelOf = el => forLabel(el) || legend(el) || text(el.closest('label')) || (el.getAttribute('aria-label') || '').trim()
    || (el.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => text(document.getElementById(id))).join(' ').trim()
    || firstLine(el) || (el.getAttribute('placeholder') || '');
  const questionOf = el => legend(el) || ((el.closest('[role=radiogroup],[role=group]') || {getAttribute: () => ''})
    .getAttribute('aria-label') || '').trim() || firstLine(el);
  const optionOf = el => forLabel(el) || text(el.closest('label')) || firstLine(el) || el.value || '';
  document.querySelectorAll('[data-jsa]').forEach(e => e.removeAttribute('data-jsa'));
  const fields = [...root.querySelectorAll('input, select, textarea')]
    .filter(e => e.type !== 'hidden' && shown(e))
    .map((e, i) => {
      e.setAttribute('data-jsa', String(i));
      const kind = e.tagName === 'SELECT' ? 'select' : e.tagName === 'TEXTAREA' ? 'textarea' : (e.type || 'text').toLowerCase();
      const raw = ((kind === 'radio' ? questionOf(e) : '') || labelOf(e)).replace(/\s+/g, ' ');
      const opts = kind === 'select' ? [...e.options].map(o => o.text.trim()) : [];
      const placeholder = opts.length > 0 && /^select/i.test(opts[0]);
      const value = kind === 'file' ? '' : (kind === 'radio' || kind === 'checkbox') ? (e.checked ? '1' : '')
        : kind === 'select' ? ((e.selectedIndex > 0 || (e.selectedIndex === 0 && !placeholder)) ? opts[e.selectedIndex] : '')
        : (e.value || '');
      return {i, kind, question: raw.replace(/\s*\*\s*$/, '').slice(0, 300),
              option: kind === 'radio' || kind === 'checkbox' ? optionOf(e) : '', group: e.name || '',
              required: !!e.required || e.getAttribute('aria-required') === 'true' || /\*\s*$/.test(raw),
              value, options: placeholder ? opts.slice(1) : opts,
              numeric: e.type === 'number' || /numeric/i.test((e.id || '') + ' ' + (e.getAttribute('inputmode') || '')),
              typeahead: e.getAttribute('role') === 'combobox' || e.getAttribute('aria-autocomplete') === 'list',
              invalid: e.getAttribute('aria-invalid') === 'true', legend: kind === 'checkbox' ? legend(e) : ''};
    });
  const buttons = [...root.querySelectorAll('button')].filter(vis).map(name);
  const errors = [...root.querySelectorAll('[role=alert], .artdeco-inline-feedback--error')].filter(vis).map(text).filter(Boolean);
  return {root: true, fields, buttons, errors};
}"""


def _linkedin(page, answer, resume, dry_run):
    text = _text(page)
    if APPLIED.search(text):                      # read before "closed": an applied job that closed is still applied
        return "already", ""
    if re.search(r"no longer accepting applications", text, re.I):
        return "closed", ""
    btn = page.get_by_role("button", name=EASY).or_(page.get_by_role("link", name=EASY)).first
    try:
        btn.wait_for(state="visible", timeout=12000 if PACE else 1500)
    except Exception:
        text = _text(page)
        if re.search(r"\bjoin now\b", text, re.I) and re.search(r"\bsign in\b", text, re.I):
            return "signed_out", ""               # LinkedIn's guest view of a job hides Easy Apply
        return "manual", ""
    btn.click()
    _pause(2, 3)
    seen = None
    for _ in range(15):
        if LI_LIMIT.search(_text(page)):
            _discard(page)
            return "limit", ""
        form = _wait_form(page)
        if not form["root"]:
            return ("applied", "") if SENT.search(_text(page)) else ("error", "the application form did not open")
        missing = _fill(page, form["fields"], answer, resume)
        if missing:
            _discard(page)
            return "needs_answers", missing[0][:80]
        if any(SUBMIT.match(b) for b in form["buttons"]):
            if dry_run:
                _discard(page)
                return "ready", ""
            _button(page, SUBMIT).click()
            for _ in range(20):
                if SENT.search(_text(page)):
                    _close(page)
                    return "applied", ""
                _pause(0.8, 1.2)
            return "unconfirmed", ""
        state = (tuple(f["question"] for f in form["fields"]), tuple(form["errors"]))
        if state == seen:                         # Next did not move on: the form rejected something
            _discard(page)
            return "needs_answers", (form["errors"] or ["a field it could not fill"])[0][:80]
        seen = state
        nxt = _button(page, NEXT)
        if not nxt.count():
            _discard(page)
            return "error", "no Next button"
        nxt.click()
        _pause(1.5, 2.5)
    _discard(page)
    return "error", "too many steps"


def _wait_form(page):
    form = {"root": False}
    for _ in range(10):
        form = page.evaluate(LI_FORM_JS)
        if form["root"]:
            return form
        _pause(0.8, 1.0)
    return form


def _button(page, pattern):
    return page.locator("[data-jsa-root]").get_by_role("button", name=pattern).first


def _check(loc):
    try:
        loc.check(force=True, timeout=3000)
    except Exception:
        loc.evaluate("e => e.click()")           # LinkedIn hides the real radio under a styled label


def _fill(page, fields, answer, resume):
    """Fill the required, empty fields of one form step. Returns the questions it had no answer for."""
    missing, groups, hear = [], {}, []
    for f in fields:
        loc = page.locator(f'[data-jsa="{f["i"]}"]')
        kind = f["kind"]
        if kind == "radio":
            groups.setdefault(f["group"] or f["question"], []).append(f)
            continue
        if kind == "file":
            if f["required"] and resume and os.path.exists(resume):
                loc.set_input_files(resume)
            continue
        if kind == "checkbox" and HEAR.search(f["legend"]):
            hear.append(f)
            continue
        if kind == "checkbox":                    # only required boxes; "Follow company" and the like stay as they are
            if f["required"] and not f["value"]:
                a = answer(f["question"], ["Yes", "No"])
                if a is None:
                    missing.append(f["question"])
                elif a.lower().startswith("y"):
                    _check(loc)
            continue
        if (f["value"].strip() and not f["invalid"]) or not f["required"]:
            continue
        a = answer(f["question"], f["options"] if kind == "select" else None)
        if a is None:
            missing.append(f["question"])
            continue
        if kind == "select":
            loc.select_option(label=a)
        else:
            m = re.search(r"\d+(?:\.\d+)?", a) if f["numeric"] else None
            loc.fill(m.group(0) if m else a)
            if f["typeahead"]:                    # e.g. "Location (city)": pick the first suggestion
                _pause(1, 1.5)
                page.keyboard.press("ArrowDown")
                page.keyboard.press("Enter")
        _pause(0.3, 0.9)
    if hear and not any(o["value"] for o in hear):  # "How did you hear" as tick boxes: one answer, LinkedIn
        hit = next((o for o in hear if re.search(r"linkedin", o["option"], re.I)), None)
        if hit:
            _check(page.locator(f'[data-jsa="{hit["i"]}"]'))
        elif any(o["required"] for o in hear):
            missing.append(hear[0]["legend"])
    for opts in groups.values():
        if any(o["value"] for o in opts) or not any(o["required"] for o in opts):
            continue
        q = opts[0]["question"]
        a = answer(q, [o["option"] for o in opts])
        hit = next((o for o in opts if o["option"] == a), None)
        if hit:
            _check(page.locator(f'[data-jsa="{hit["i"]}"]'))
        else:
            missing.append(q)
    return missing


def _discard(page):
    for pattern in (r"^\s*dismiss", r"^\s*discard"):
        with contextlib.suppress(Exception):
            page.get_by_role("button", name=re.compile(pattern, re.I)).first.click(timeout=3000)
            _pause(0.5, 1)


def _close(page):
    for pattern in (r"^\s*done\s*$", r"^\s*dismiss"):
        with contextlib.suppress(Exception):
            page.get_by_role("button", name=re.compile(pattern, re.I)).first.click(timeout=2000)
            return


# ---------------------------------------------------------------- iimjobs

IIM_PAGE_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const txt = e => (e.innerText || '').trim().replace(/\s+/g, ' ');
  const body = document.body.innerText || '';
  const login = /Welcome Guest|Login here|Get OTP/i.test(body.slice(0, 3000)) ||
    [...document.querySelectorAll('a, button')].some(e => vis(e) && /^(login|log in|sign in|register)$/i.test(txt(e)));
  const closed = /(job (has )?expired|this job is (closed|no longer available)|no longer accepting|not accepting applications)/i.exec(body);
  const btns = [...document.querySelectorAll('button')].filter(vis);
  document.querySelectorAll('[data-jsa-apply]').forEach(e => e.removeAttribute('data-jsa-apply'));
  const applied = btns.find(e => /^(already )?applied$/i.test(txt(e)));
  const pick = btns.find(e => /^apply( now)?$/i.test(txt(e)));
  if (pick) pick.setAttribute('data-jsa-apply', '1');
  return {login, closed: closed ? closed[0] : '', applied: !!applied, apply: !!pick, disabled: !!(pick && pick.disabled)};
}"""

IIM_FORM_JS = r"""() => {
  const root = document.querySelector('.jobseeker-screening-container');
  if (!root || !root.getBoundingClientRect().height) return {found: false, questions: []};
  document.querySelectorAll('[data-jsa-q]').forEach(e => e.removeAttribute('data-jsa-q'));
  const questions = [...root.querySelectorAll('.screening-question-container')].map((c, i) => {
    c.setAttribute('data-jsa-q', String(i));
    const m = c.querySelector('.mandatory-question');
    const text = ((m || c.querySelector('.question-text') || c).innerText || '').replace(/^\s*\d+\.\s*/, '').trim().replace(/\s+/g, ' ');
    const box = c.querySelector('input[type=number], input[type=text], textarea');
    const radios = [...c.querySelectorAll('input[type=radio]')];
    const pills = [...c.querySelectorAll('.pill-option')];
    const lab = r => ((r.parentElement.querySelector('label') || {}).innerText || '').trim();
    return {i, text, mandatory: !!m, kind: box ? 'box' : radios.length ? 'radio' : pills.length ? 'pill' : 'other',
            numeric: !!box && box.type === 'number',
            options: radios.length ? radios.map(lab) : pills.map(p => p.innerText.trim()),
            filled: box ? !!box.value : radios.length ? radios.some(r => r.checked) : pills.some(p => /\bselected\b/.test(p.className))};
  });
  return {found: true, questions};
}"""


def _iim_applied(page):
    return page.evaluate(IIM_PAGE_JS)["applied"] or bool(SENT.search(_text(page)))


def _iimjobs(page, answer, resume, dry_run):
    s = page.evaluate(IIM_PAGE_JS)
    if s["login"]:
        return "signed_out", ""
    if s["applied"] and not s["apply"]:           # before "closed": an applied job that expired is still applied
        return "already", ""
    if s["closed"] or s["disabled"]:
        return "closed", ""
    if not s["apply"]:
        return "manual", "no Apply button"
    if dry_run:
        return "ready", "on iimjobs the Apply click itself sends the application"
    page.locator("[data-jsa-apply]").first.click()
    form = {"found": False}
    for _ in range(8):
        _pause(0.8, 1.2)
        form = page.evaluate(IIM_FORM_JS)
        if form["found"] or _iim_applied(page):
            break
    if form["found"]:                             # the recruiter's screening questions; nothing is sent until Submit
        missing = []
        for q in form["questions"]:
            if q["filled"]:
                continue
            a = answer(q["text"], q["options"] or None)
            if a is None:
                if q["mandatory"]:
                    missing.append(q["text"])
                continue
            box = page.locator(f'[data-jsa-q="{q["i"]}"]')
            if q["kind"] == "box":
                m = re.search(r"\d+(?:\.\d+)?", a) if q["numeric"] else None
                box.locator("input, textarea").first.fill(m.group(0) if m else a)
            elif q["kind"] in ("radio", "pill"):
                box.locator("label" if q["kind"] == "radio" else ".pill-option").filter(
                    has_text=re.compile(rf"^\s*{re.escape(a)}\s*$")).first.click()
            _pause(0.3, 0.8)
        if missing:
            return "needs_answers", missing[0][:80]
        page.get_by_role("button", name=re.compile(r"^\s*submit application\s*$", re.I)).first.click()
    for _ in range(12):
        if _iim_applied(page):
            return "applied", ""
        _pause(0.8, 1.2)
    return "unconfirmed", ""
