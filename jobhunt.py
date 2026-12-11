#!/usr/bin/env python3
"""Job Search Assistant: finds fresh LinkedIn and iimjobs jobs, ranks them against your profile, and applies for you.

Searching and ranking use only standard-library Python 3.8+, on Windows, macOS and Linux. Jobs are fetched on YOUR
Apify account with your own API token. Auto-apply drives a browser window through Playwright, which the program
installs into this folder's .venv the first time you use it. Your profile, jobs and answers stay in this folder.

    python jobhunt.py              menu (asks for your profile on first start)
    python jobhunt.py find         fetch new jobs (add --yes to skip the cost question)
    python jobhunt.py apply        apply to the best new jobs (--dry-run fills forms but sends nothing)
    python jobhunt.py run --yes    find, then apply, without questions (for a daily scheduler)
    python jobhunt.py login        sign in to LinkedIn and iimjobs in the program's browser
    python jobhunt.py review       go through the shortlist yourself
    python jobhunt.py export       write jobs.csv (opens in Excel)
"""
import csv
import getpass
import json
import math
import os
import re
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_PATH = os.path.join(HERE, "profile.json")
TOKEN_PATH = os.path.join(HERE, ".apify_token")
DB_PATH = os.path.join(HERE, "jobhunt.db")
TEMPLATE_PATH = os.path.join(HERE, "cover_note_template.txt")
BROWSER_DIR = os.path.join(HERE, "browser-profile")
VENV_DIR = os.path.join(HERE, ".venv")
API = "https://api.apify.com/v2"

# Job sources that run on every search.
ACTORS = {"linkedin": "bolopaneer~linkedin-jobs-scraper", "iimjobs": "bolopaneer~iimjobs-scraper"}
# Apify Free-plan prices: (fee per run start, price per job). Paid Apify plans pay less.
PRICES = {"linkedin": (0.00005, 0.0008), "iimjobs": (0.009, 0.0015)}

DEFAULT_PROFILE = {"name": "", "titles": [], "locations": ["India"], "skills": [], "exclude": ["intern"],
                   "years": 0, "min_salary_lpa": 0, "per_search": 25, "first_days": 7, "min_score": 35,
                   "max_usd_per_run": 0.5, "resume_path": "", "apply_min_score": 60, "daily_apply_limit": 15,
                   "extra_sources": []}
DEFAULT_TEMPLATE = """Hi {company} hiring team,

I'm applying for the {title} role. I have {years} years of experience, including {skills}.

I'd welcome a short call to see whether my background fits what you need.

Best regards,
{name}
"""
STOP = {"of", "and", "the", "for", "in", "at", "to", "a", "an", "with", "on", "or", "job", "jobs"}
ALIAS = {"sr": "senior", "snr": "senior", "jr": "junior", "mgr": "manager", "dir": "director", "bangalore": "bengaluru",
         "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai", "calcutta": "kolkata"}
# Feedback weights: how much each status teaches the ranking (negative = "show me less of this").
LESSON = {"applied": 1, "interview": 2, "offer": 3, "skipped": -1}
STATUSES = ("new", "later", "manual", "unconfirmed", "applied", "skipped", "closed", "interview", "rejected", "offer")
# Common application questions, however they are worded: one saved answer serves them all. Checked in order.
RULES = [("expected_salary", r"\bexpect\w*\b.*\b(salary|ctc|compensation|pay)\b|\b(salary|ctc|compensation)\b.*\bexpect"),
         ("current_salary", r"\bcurrent\b.*\b(salary|ctc|compensation)\b|\b(salary|ctc|compensation)\b.*\bcurrent\b"),
         ("notice_days", r"\bnotice period\b"),
         ("phone", r"\b(phone|mobile) number\b|^(mobile|phone)$"),
         ("relocate", r"\brelocat"),
         ("sponsorship", r"\bsponsor"),
         ("work_authorized", r"\b(authori[sz]ed|eligible|legally allowed|right) to work\b|\bwork (permit|authori[sz]ation)\b"),
         ("total_years", r"^(how many )?(total |overall )?years of (total |overall |professional |relevant |work )*"
                         r"experience( do you have)?( in total)?$"),
         ("full_name", r"^(your )?(full |legal )?name$"),
         ("email", r"^(your |confirm |confirm your )?e ?mail( address| id)?$|\b(what is|enter|provide) your e ?mail\b"),
         ("city", r"^(current )?(city|location)( city| of residence)?$|\bcurrent (city|location)\b"),
         ("linkedin_url", r"\blinkedin\b.*\b(url|profile|link)\b|^linkedin$")]
# The private details most application forms ask for. Asked during setup and kept only in jobhunt.db on this computer.
DETAILS = ["Full name", "Email address", "Mobile phone number", "Current city", "LinkedIn profile URL",
           "Total years of experience", "Notice period in days", "Current salary (CTC) per year",
           "Expected salary (CTC) per year", "Are you willing to relocate? (Yes/No)",
           "Will you need visa sponsorship? (Yes/No)",
           "Are you legally authorized to work in the country of the job? (Yes/No)"]


# ---------------------------------------------------------------- inputs for the two Actors

def linkedin_window(days):
    return "1d" if days <= 1 else "7d" if days <= 7 else "30d"


def iimjobs_window(days):
    return "3" if days <= 3 else "7" if days <= 7 else "15" if days <= 15 else "30"


def linkedin_input(p, days):
    tpr = {"1d": "r86400", "7d": "r604800", "30d": "r2592000"}[linkedin_window(days)]
    urls = []
    for title in p["titles"]:
        for loc in p["locations"] or [""]:
            q = "keywords=" + urllib.parse.quote(title) + ("&location=" + urllib.parse.quote(loc) if loc else "")
            urls.append(f"https://www.linkedin.com/jobs/search/?{q}&f_TPR={tpr}")
    return {"urls": urls, "count": min(2000, p["per_search"] * len(urls)), "maxResultsPerUrl": p["per_search"],
            "fetchDetails": True}


def iimjobs_input(p, days):
    return {"jobTitle": p["titles"][0], "queries": p["titles"][1:], "maxResults": p["per_search"],
            "postedWithinDays": iimjobs_window(days)}


def estimate_usd(source, n_jobs):
    start, per_job = PRICES[source]
    return round(start + n_jobs * per_job, 4)


# ---------------------------------------------------------------- one shape for jobs from both sources

def _words(text):
    return [ALIAS.get(w, w) for w in re.findall(r"[a-z0-9+#]+", (text or "").lower())]


def tokens(text):
    return {w for w in _words(text) if w not in STOP and len(w) > 1}


def job_key(company, title):
    # shortcut: a role reposted by the same company under the same title stays hidden; add the date if that matters
    return " ".join((company or "").lower().split()) + "|" + " ".join((title or "").lower().split())


def _first(it, *keys):
    for k in keys:
        if it.get(k):
            return it[k]
    return ""


def normalize(source, it):
    """One job shape from any job scraper's item (field names differ between scrapers)."""
    title = str(_first(it, "title", "jobTitle", "positionName", "position", "name")).strip()
    if not title:
        return None
    company = _first(it, "companyName", "company", "employer", "organization")
    company = str(company.get("name", "") if isinstance(company, dict) else company).strip()
    skills = it.get("skills") or []
    return {"key": job_key(company, title), "source": source, "title": title, "company": company,
            "location": str(_first(it, "location", "jobLocation", "place")),
            "url": str(_first(it, "link", "jobUrl", "url", "applyUrl", "externalApplyLink")),
            "posted": str(_first(it, "postedAt", "postedDate", "datePosted", "date"))[:10],
            "description": str(_first(it, "descriptionText", "description")),
            "skills": ", ".join(map(str, skills)) if isinstance(skills, list) else str(skills),
            "min_exp": it.get("minExperience"), "max_exp": it.get("maxExperience"),
            "max_salary": it.get("maxSalaryLpa")}


def job_sources(p):
    """LinkedIn and iimjobs first, then any job scrapers the user has added."""
    out = [{"name": name, "actor": actor, "input": None} for name, actor in ACTORS.items()]
    for x in p.get("extra_sources") or []:
        actor = str(x.get("actor") or "").strip().replace("/", "~") if isinstance(x, dict) else ""
        if not actor or actor in ACTORS.values() or any(s["actor"] == actor for s in out):
            continue
        name = str(x.get("name") or actor)
        out.append({"name": name + " (added)" if name in ACTORS else name, "actor": actor, "input": x.get("input") or {}})
    return out


def site_of(url):
    url = (url or "").lower()
    return "linkedin" if "linkedin.com/jobs" in url else "iimjobs" if "iimjobs.com" in url else "other"


# ---------------------------------------------------------------- ranking

def _has(term, text):
    return re.search(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])", text) is not None


def score(j, p, learned_words=None, blocked=frozenset()):
    """Fit score 0-100 and the reasons for it, or (None, [reason]) when the job is ruled out."""
    title = j["title"].lower()
    for w in p["exclude"]:
        if w.strip() and _has(w.strip(), title):
            return None, [f"title has '{w.strip()}'"]
    if " ".join(j["company"].lower().split()) in blocked:
        return None, ["blocked company"]

    reasons, s = [], 0.0
    jt = tokens(j["title"])
    best = max([len(tokens(t) & jt) / len(tokens(t)) for t in p["titles"] if tokens(t)] or [0])
    s += 40 * best
    reasons.append(f"title {round(40 * best)}/40")

    blob = " ".join((j["title"], j["description"], j["skills"])).lower()
    found = [k for k in p["skills"] if k.strip() and _has(k.strip(), blob)]
    if found:
        s += min(30, 6 * len(found))
        reasons.append("skills: " + ", ".join(found))

    if p["locations"]:
        loc = " ".join(_words(j["location"]))
        wanted = [" ".join(_words(l)) for l in p["locations"]]
        if any(w and w in loc for w in wanted) or (j["source"] == "iimjobs" and "india" in wanted):
            s += 10
        else:
            s -= 10
            reasons.append("other location")

    try:
        age = (date.today() - date.fromisoformat(j["posted"])).days
        s += 10 if age <= 3 else 5 if age <= 7 else 0
        reasons.append(f"posted {age} d ago")
    except ValueError:
        pass

    yrs, lo, hi = p.get("years") or 0, j.get("min_exp"), j.get("max_exp")
    if yrs and isinstance(lo, int) and isinstance(hi, int):
        if lo <= yrs <= hi + 2:
            s += 10
        elif yrs < lo - 2 or yrs > hi + 5:
            s -= 15
            reasons.append(f"asks {lo}-{hi} yrs")

    if p.get("min_salary_lpa") and isinstance(j.get("max_salary"), (int, float)) and j["max_salary"] < p["min_salary_lpa"]:
        s -= 20
        reasons.append(f"pays up to {j['max_salary']} LPA")

    if learned_words:
        own = set().union(*[tokens(t) for t in p["titles"]]) if p["titles"] else set()
        boost = sum(max(-2.0, min(2.0, math.log2((g + 1) / (b + 1))))
                    for w, (g, b) in learned_words.items() if w in jt and w not in own) * 2.5
        boost = round(max(-15.0, min(15.0, boost)))
        if boost:
            s += boost
            reasons.append(f"learned {boost:+d}")
    return int(max(0, min(100, round(s)))), reasons


# ---------------------------------------------------------------- local database (jobhunt.db)

def open_db(path=DB_PATH):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (key TEXT PRIMARY KEY, source TEXT, title TEXT, company TEXT, location TEXT,
            url TEXT, posted TEXT, description TEXT, skills TEXT, min_exp INTEGER, max_exp INTEGER, max_salary REAL,
            status TEXT DEFAULT 'new', first_seen TEXT, updated TEXT);
        CREATE TABLE IF NOT EXISTS words (word TEXT PRIMARY KEY, good INTEGER DEFAULT 0, bad INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS blocked (company TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS runs (at TEXT, source TEXT, items INTEGER, new_items INTEGER, est_usd REAL);
        CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY KEY, question TEXT, answer TEXT, updated TEXT);
        CREATE TABLE IF NOT EXISTS pending (question TEXT PRIMARY KEY, options TEXT, first_seen TEXT);
        CREATE TABLE IF NOT EXISTS applies (at TEXT, key TEXT, site TEXT, result TEXT, note TEXT);
    """)
    return con


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_jobs(con, jobs):
    new = 0
    for j in jobs:
        cur = con.execute("""INSERT OR IGNORE INTO jobs (key, source, title, company, location, url, posted, description,
                             skills, min_exp, max_exp, max_salary, first_seen, updated)
                             VALUES (:key, :source, :title, :company, :location, :url, :posted, :description, :skills,
                             :min_exp, :max_exp, :max_salary, :now, :now)""", dict(j, now=_now()))
        new += cur.rowcount
    con.commit()
    return new


def _teach(con, title, weight, sign):
    col = "good" if weight > 0 else "bad"
    for w in tokens(title):
        con.execute("INSERT OR IGNORE INTO words (word) VALUES (?)", (w,))
        con.execute(f"UPDATE words SET {col} = MAX(0, {col} + ?) WHERE word = ?", (sign * abs(weight), w))


def set_status(con, key, status):
    row = con.execute("SELECT title, status FROM jobs WHERE key = ?", (key,)).fetchone()
    if not row:
        return
    if LESSON.get(row["status"]):                 # undo what the previous status taught
        _teach(con, row["title"], LESSON[row["status"]], -1)
    if LESSON.get(status):
        _teach(con, row["title"], LESSON[status], 1)
    con.execute("UPDATE jobs SET status = ?, updated = ? WHERE key = ?", (status, _now(), key))
    con.commit()


def learned(con):
    return {r["word"]: (r["good"], r["bad"]) for r in con.execute("SELECT * FROM words WHERE good + bad > 0")}


def block_company(con, company):
    con.execute("INSERT OR IGNORE INTO blocked VALUES (?)", (" ".join(company.lower().split()),))
    con.commit()


def blocked(con):
    return {r["company"] for r in con.execute("SELECT company FROM blocked")}


def record_run(con, source, items, new_items, est_usd):
    con.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?)", (_now(), source, items, new_items, est_usd))
    con.commit()


def days_since_last_run(con, source):
    r = con.execute("SELECT MAX(at) at FROM runs WHERE source = ? AND items > 0", (source,)).fetchone()
    if not r["at"]:
        return None
    return (datetime.now(timezone.utc) - datetime.fromisoformat(r["at"])).days


# ---------------------------------------------------------------- answer bank for application forms

def qkey(question):
    return " ".join(re.findall(r"[a-z0-9+#]+", re.sub(r"\(required\)|\*", " ", (question or "").lower())))


def rule_of(question):
    k = qkey(question)
    return next(("rule:" + name for name, pat in RULES if re.search(pat, k)), None)


def pick_option(options, answer):
    """The offered option that says `answer`: exact text, a number inside a band ("3-5 years", "6+"), or a prefix."""
    a = str(answer).strip().lower()
    opts = [o for o in options or [] if o and o.strip()]
    hit = next((o for o in opts if o.strip().lower() == a), None)
    if hit or not a:
        return hit
    if re.fullmatch(r"\d+(\.\d+)?", a):
        x = float(a)
        for o in opts:
            nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", o)]
            if len(nums) >= 2 and nums[0] <= x <= nums[1]:
                return o
            if len(nums) == 1 and (nums[0] == x or (re.search(r"\+|more|above", o.lower()) and x >= nums[0])):
                return o
    hit = next((o for o in opts if o.strip().lower().startswith(a)), None)
    if not hit and a.startswith("yes") and len(opts) == 1 and re.search(r"acknowledg|confirm|agree|accept|understand", opts[0], re.I):
        hit = opts[0]                             # a dropdown whose only real choice is "Acknowledge/Confirm"
    return hit


def save_answer(con, question, answer):
    con.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)",
                (rule_of(question) or qkey(question), question.strip(), str(answer).strip(), _now()))
    con.execute("DELETE FROM pending WHERE question = ?", (question.strip(),))
    con.commit()


def answer_for(con, question, options=None):
    """Saved answer for a form question (matched to the offered options), or None."""
    ans = None
    for k in filter(None, (rule_of(question), qkey(question))):
        r = con.execute("SELECT answer FROM answers WHERE key = ?", (k,)).fetchone()
        if r:
            ans = r["answer"]
            break
    if ans is None:                               # the same question, worded slightly differently
        want, best = tokens(question), 0.0
        for r in con.execute("SELECT key, answer FROM answers WHERE key NOT LIKE 'rule:%'"):
            have = tokens(r["key"])
            j = len(want & have) / len(want | have) if want and have else 0
            if j > best:
                best, ans = j, r["answer"]
        if best < 0.8:
            ans = None
    if ans is None:
        return None
    return pick_option(options, ans) if options else ans


def queue_question(con, question, options):
    con.execute("INSERT OR IGNORE INTO pending VALUES (?, ?, ?)", (question.strip(), json.dumps(options or []), _now()))
    con.commit()


def pending_questions(con):
    return [(r["question"], json.loads(r["options"])) for r in con.execute("SELECT * FROM pending ORDER BY first_seen")]


def ask_question(con, question, options):
    print(f"\n  Question from the application form: {question}")
    for i, o in enumerate(options or [], 1):
        print(f"     {i}. {o}")
    a = input("  Your answer (saved for next time; Enter = skip): ").strip()
    if a.isdigit() and options and 1 <= int(a) <= len(options):
        a = options[int(a) - 1]
    if a:
        save_answer(con, question, a)
    return a or None


def make_answer_fn(con, interactive, cover=""):
    """What the auto-apply browser calls for each required form question."""
    def answer(question, options=None):
        if cover and not options and re.search(r"cover letter|why .*(interested|good fit)", question, re.I):
            return cover
        a = answer_for(con, question, options)
        if a is None and interactive:
            a = ask_question(con, question, options)
            a = pick_option(options, a) if a and options else a
        if a is None and not interactive:
            queue_question(con, question, options)
        return a
    return answer


def log_apply(con, key, site, result, note):
    con.execute("INSERT INTO applies VALUES (?, ?, ?, ?, ?)", (_now(), key, site, result, note))
    con.commit()


def applied_today(con):
    return con.execute("SELECT COUNT(*) FROM applies WHERE result IN ('applied', 'unconfirmed') AND at >= ?",
                       (datetime.now(timezone.utc).date().isoformat(),)).fetchone()[0]


def shortlist(con, p):
    lw, bl, out = learned(con), blocked(con), []
    for r in con.execute("SELECT * FROM jobs WHERE status IN ('new', 'later', 'manual')"):
        s, why = score(dict(r), p, lw, bl)
        if s is not None and s >= p["min_score"]:
            out.append((s, why, dict(r)))
    return sorted(out, key=lambda x: (x[2]["status"] == "later", -x[0]))


# ---------------------------------------------------------------- Apify

class ApifyError(Exception):
    pass


def api(method, path, token, body=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "User-Agent": "job-search-assistant"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        hint = " Check your API token (menu 6)." if e.code == 401 else ""
        raise ApifyError(f"Apify answered {e.code}: {msg}{hint}") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLError):
            raise ApifyError("Secure connection failed. On a Mac, open your Python folder in Applications and run "
                             "'Install Certificates.command', then try again.") from None
        raise ApifyError(f"Could not reach Apify: {e.reason}") from None


def run_actor(token, actor, payload, max_usd, api=api, sleep=time.sleep):
    """Start the Actor on the user's account, wait for it, return its dataset items."""
    run = api("POST", f"/acts/{actor}/runs?maxTotalChargeUsd={max_usd}", token, payload)["data"]
    try:
        for _ in range(240):                      # up to 20 minutes
            if run["status"] in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
                break
            sleep(5)
            print(".", end="", flush=True)
            run = api("GET", f"/actor-runs/{run['id']}", token)["data"]
    except KeyboardInterrupt:
        api("POST", f"/actor-runs/{run['id']}/abort", token)
        raise
    print()
    if run["status"] != "SUCCEEDED":
        print(f"  The run ended {run['status']}; keeping whatever it found.")
    return api("GET", f"/datasets/{run['defaultDatasetId']}/items?clean=true&format=json", token)


# ---------------------------------------------------------------- files

def safe_filename(text):
    return " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text).split())[:120]


def cover_note(template, j, p, found):
    return template.format(company=j["company"] or "the", title=j["title"], years=p.get("years") or "several",
                           skills=", ".join(found or p["skills"][:3]) or "relevant experience",
                           name=p.get("name") or "")


def load_profile():
    if not os.path.exists(PROFILE_PATH):
        return None
    with open(PROFILE_PATH, encoding="utf-8") as f:
        return dict(DEFAULT_PROFILE, **json.load(f))


def load_token():
    tok = os.environ.get("APIFY_TOKEN", "").strip()
    if not tok and os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, encoding="utf-8") as f:
            tok = f.read().strip()
    return tok


# ---------------------------------------------------------------- commands

MESSAGES = {"applied": "applied", "ready": "ready, not sent (dry run)", "already": "already applied",
            "unconfirmed": "Submit clicked but no confirmation shown; the job page is checked again next run",
            "manual": "applies on the company's site, left for you", "needs_answers": "needs an answer from you",
            "closed": "no longer open", "signed_out": "signed out, stopping this site for now",
            "limit": "the site's daily limit is reached, stopping this site for today",
            "blocked": "the site showed a security check, stopping this site for now", "error": "could not finish"}


def ask(question, current):
    shown = ", ".join(current) if isinstance(current, list) else current
    ans = input(f"{question} [{shown}]: ").strip()
    if not ans:
        return current
    if isinstance(current, list):
        return [x.strip() for x in ans.split(",") if x.strip()]
    if isinstance(current, (int, float)):
        try:
            return type(current)(ans)
        except ValueError:
            print("  Not a number; keeping", current)
            return current
    return ans


def save_profile(p):
    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(p, f, indent=2, ensure_ascii=False)


def my_details(con, p):
    """Ask the private details application forms need. They are saved only in jobhunt.db, in this folder."""
    print("\nYour details for application forms. They stay on this computer (jobhunt.db) and are typed only into the\n"
          "applications you send. Press Enter to keep the value in [brackets] or to skip a question.\n")
    known = {"Full name": p.get("name"), "Total years of experience": p.get("years") or None}
    for q in DETAILS:
        cur = answer_for(con, q) or known.get(q) or ""
        a = input(f"{q} [{cur}]: ").strip() or str(cur)
        if a:
            save_answer(con, q, a)
    p["name"] = answer_for(con, "Full name") or ""
    years = re.match(r"\d+", answer_for(con, "Total years of experience") or "")
    p["years"] = int(years.group()) if years else 0


def setup(con):
    p = load_profile() or dict(DEFAULT_PROFILE)
    print("\nYour job profile. Press Enter to keep the value in [brackets]. Separate lists with commas.\n")
    p["titles"] = ask("Job titles to search", p["titles"] or ["Product Manager"])
    p["locations"] = ask("Locations (city or country; empty = anywhere)", p["locations"])
    p["skills"] = ask("Your key skills (used to rank jobs)", p["skills"])
    p["exclude"] = ask("Words that rule a job title out", p["exclude"])
    p["min_salary_lpa"] = ask("Minimum salary in lakhs a year, iimjobs only (0 = skip)", p["min_salary_lpa"])
    p["per_search"] = max(1, min(200, ask("Jobs per search", p["per_search"])))
    p["max_usd_per_run"] = ask("Spending limit per search, in US dollars", p["max_usd_per_run"])
    p["apply_min_score"] = ask("Auto-apply only to jobs scoring at least (out of 100)", p["apply_min_score"])
    p["daily_apply_limit"] = max(0, ask("Most applications to send in a day", p["daily_apply_limit"]))
    p["resume_path"] = ask("Path to your resume PDF, for forms that ask to upload one (optional)", p["resume_path"])
    my_details(con, p)
    save_profile(p)

    if os.environ.get("APIFY_TOKEN"):
        print("\nUsing the APIFY_TOKEN environment variable.")
    else:
        print("\nApify API token: sign up free at https://console.apify.com, then copy it from\n"
              "https://console.apify.com/settings/integrations . It stays in this folder (.apify_token).", flush=True)
        tok = getpass.getpass("Paste token (hidden; Enter keeps the saved one): ").strip()
        if tok:
            with open(TOKEN_PATH, "w", encoding="utf-8") as f:
                f.write(tok)
            os.chmod(TOKEN_PATH, 0o600)               # only you can read it (no effect on Windows)
    print("Saved. Edit profile.json any time, or choose 'Edit my profile' in the menu.")
    return p


def add_source(p):
    print("\nAdd another job scraper from the Apify Store (https://apify.com/store), for example one for Indeed.")
    actor = input("Its Actor ID (looks like username/actor-name): ").strip()
    if not re.fullmatch(r"[\w.-]+[/~][\w.-]+", actor):
        print("That does not look like an Actor ID; nothing added.")
        return p
    name = input(f"A short name for it [{actor.split('/')[-1]}]: ").strip() or actor.split("/")[-1]
    print("Paste its input as JSON on one line (on the Actor's page: Input > JSON):")
    try:
        inp = json.loads(input("> ").strip() or "{}")
    except ValueError:
        print("That is not valid JSON; nothing added.")
        return p
    p["extra_sources"] = (p.get("extra_sources") or []) + [{"name": name, "actor": actor, "input": inp}]
    save_profile(p)
    print(f"Added. {name} now runs on every search too.")
    return p


def find(p, con, yes=False):
    token = load_token()
    if not token:
        print("No Apify token yet. Choose 'Edit my profile' to add it.")
        return
    if not p["titles"]:
        print("Add at least one job title first ('Edit my profile').")
        return
    plans = []
    for src in job_sources(p):
        gap = days_since_last_run(con, src["name"])
        days = p["first_days"] if gap is None else max(1, gap)
        if src["name"] == "linkedin":
            inp = linkedin_input(p, days)
            n = inp["count"]
        elif src["name"] == "iimjobs":
            inp = iimjobs_input(p, days)
            n = inp["maxResults"] * len(p["titles"])
        else:
            inp, n = src["input"], None
        plans.append((src, inp))
        if n is None:
            print(f"{src['name']}: your saved search, price set by that scraper (capped at ${p['max_usd_per_run']:.2f})")
        else:
            est = estimate_usd(src["name"], n)
            print(f"{src['name']}: up to {n} jobs from the last {days} day(s), about "
                  f"{'under $0.01' if est < 0.01 else f'${est:.2f}'} (Free plan prices; capped at ${p['max_usd_per_run']:.2f})")
    if not yes and input("Start? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
        return
    lw, bl = learned(con), blocked(con)
    for src, inp in plans:
        print(f"Searching {src['name']} on your Apify account", end="", flush=True)
        try:
            items = run_actor(token, src["actor"], inp, p["max_usd_per_run"])
        except ApifyError as e:
            print(f"\n  {e}")
            continue
        jobs = [j for j in (normalize(src["name"], it) for it in items if isinstance(it, dict)) if j]
        new = save_jobs(con, jobs)
        good = sum(1 for j in jobs if (score(j, p, lw, bl)[0] or 0) >= p["min_score"])
        record_run(con, src["name"], len(items), new,
                   estimate_usd(src["name"], len(items)) if src["name"] in PRICES else 0)
        print(f"  {len(items)} jobs, {new} new, {good} above your score bar of {p['min_score']}.")


def load_template():
    if not os.path.exists(TEMPLATE_PATH):
        with open(TEMPLATE_PATH, "w", encoding="utf-8") as f:
            f.write(DEFAULT_TEMPLATE)
    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        return f.read()


def note_for(p, j, template):
    blob = " ".join((j["title"], j["description"], j["skills"])).lower()
    return cover_note(template, j, p, [k for k in p["skills"] if k.strip() and _has(k.strip(), blob)])


def save_note(j, note):
    folder = os.path.join(HERE, "applications")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, safe_filename(f"{date.today()} {j['company']} {j['title']}") + ".txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"{j['url']}\n\n{note}")
    return path


def ensure_playwright(yes=False):
    """Auto-apply needs Playwright. Install it once into ./.venv and restart the program with that Python."""
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        pass
    py = os.path.join(VENV_DIR, "Scripts", "python.exe") if os.name == "nt" else os.path.join(VENV_DIR, "bin", "python")
    print("Auto-apply needs Playwright, a browser-control library (about 40 MB). It installs once, into this folder.")
    if not yes and input("Install it now? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
        return False
    try:
        if not os.path.exists(py):                # a separate process: venv.create() fails on some Python builds
            subprocess.check_call([sys.executable, "-m", "venv", VENV_DIR])
        subprocess.check_call([py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "playwright"])
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"Install failed ({e}). Try this, then start again:  \"{py}\" -m pip install playwright")
        return False
    print("Installed. Restarting with it...\n", flush=True)
    sys.exit(subprocess.call([py, os.path.abspath(__file__)] + sys.argv[1:]))


def login():
    if not ensure_playwright():
        return
    import autoapply
    with autoapply.browser(BROWSER_DIR) as page:
        autoapply.login(page)


def quick_answers(con):
    missing = [q for q in DETAILS if answer_for(con, q) is None]
    if not missing:
        return
    print("\nA few details application forms ask for, skipped during setup. Saved on this computer (Enter = skip).")
    for q in missing:
        a = input(f"  {q}: ").strip()
        if a:
            save_answer(con, q, a)


def answer_pending(con):
    qs = pending_questions(con)
    if not qs:
        print("No questions waiting.")
        return
    print(f"{len(qs)} question(s) from application forms. The jobs that asked them are tried again on the next apply.")
    for q, opts in qs:
        ask_question(con, q, opts)


def auto_apply(p, con, dry_run=False, yes=False):
    todo = [(s, j) for s, why, j in shortlist(con, p)
            if s >= p["apply_min_score"] and j["status"] != "manual" and site_of(j["url"]) != "other"]
    left = max(0, int(p["daily_apply_limit"]) - applied_today(con))
    unsure = [] if dry_run else [dict(r) for r in con.execute("SELECT * FROM jobs WHERE status = 'unconfirmed'")]
    if not todo and not unsure:
        print(f"No new LinkedIn or iimjobs jobs score {p['apply_min_score']} or more. "
              "Find new jobs, or lower apply_min_score in 'Edit my profile'.")
        return
    if not left and not dry_run and not unsure:
        print(f"Today's limit of {p['daily_apply_limit']} applications is reached. More tomorrow.")
        return
    if not ensure_playwright(yes):
        return
    import autoapply
    if not os.path.isdir(BROWSER_DIR):
        if yes:
            print("Sign in to LinkedIn and iimjobs once first: python jobhunt.py login")
            return
        print("First, sign in to LinkedIn and iimjobs in the program's own browser window.")
        login()
    if not yes:
        quick_answers(con)
    template = load_template()
    n = len(todo) if dry_run else min(left, len(todo))
    print(f"\n{'Trying' if dry_run else 'Applying to'} up to {n} job(s) scoring {p['apply_min_score']}+. "
          + ("Dry run: nothing is sent." if dry_run else "A browser window opens; leave it alone while it works."))
    stopped, sent, manual = {}, 0, 0
    with autoapply.browser(BROWSER_DIR) as page:
        for j in unsure:
            confirm_submit(con, autoapply.check(page, site_of(j["url"]), j["url"]), j)
        for s, j in todo:
            if not dry_run and sent >= left:
                break
            site = site_of(j["url"])
            if site in stopped:
                continue
            note = note_for(p, j, template)
            print(f"  {s}/100  {j['title']} - {j['company'] or '?'} ({site}): ", end="", flush=True)
            res, why = autoapply.apply(page, site, j["url"], make_answer_fn(con, not yes, cover=note),
                                       p.get("resume_path") or "", dry_run)
            print(MESSAGES.get(res, res) + (f" ({why})" if why else ""))
            log_apply(con, j["key"], site, res, why)
            if res in ("signed_out", "limit", "blocked"):
                stopped[site] = res
            elif dry_run:
                continue                          # a rehearsal changes no job's status
            elif res in ("applied", "unconfirmed"):
                set_status(con, j["key"], res)
                save_note(j, note)
                sent += 1
            elif res == "already":
                set_status(con, j["key"], "applied")
            elif res in ("manual", "closed"):
                set_status(con, j["key"], res)
                manual += res == "manual"
    print(f"\nSent {sent} application(s).")
    if "signed_out" in stopped.values():
        print("Sign in again from the menu ('Sign in to LinkedIn and iimjobs'), then apply again.")
    if pending_questions(con):
        print(f"{len(pending_questions(con))} question(s) need your answer: choose 'Answer waiting questions'.")
    if manual:
        print(f"{manual} job(s) apply on the company's own site: open them from 'Review shortlist'.")


def confirm_submit(con, verdict, j):
    """File what the job page shows for an unconfirmed Submit. Not sent goes back in the queue once; a second
    unconfirmed try, or a page that cannot be read on three runs, is left for the user."""
    log_apply(con, j["key"], site_of(j["url"]), "check:" + verdict, "")
    n = lambda pattern: con.execute("SELECT COUNT(*) FROM applies WHERE key = ? AND result LIKE ?",
                                    (j["key"], pattern)).fetchone()[0]
    if verdict == "applied":
        set_status(con, j["key"], "applied")
    elif verdict == "not_sent":
        set_status(con, j["key"], "new" if n("unconfirmed") < 2 else "manual")
    elif n("check:%") - n("check:not_sent") >= 3:
        set_status(con, j["key"], "manual")
    print(f"  checked {j['title']} - {j['company'] or '?'}: " + {"applied": "application confirmed",
          "not_sent": "not sent"}.get(verdict, "page did not say"))


def review(p, con):
    items = shortlist(con, p)
    if not items:
        print("Nothing on the shortlist. Run 'Find new jobs', or lower min_score in profile.json.")
        return
    template = load_template()
    print(f"\n{len(items)} jobs on the shortlist, best first.")
    print("a = open and mark applied (writes a cover note)  o = just open  s = skip  l = later  "
          "b = block company  q = stop\n")
    for i, (s, why, j) in enumerate(items, 1):
        print(f"[{i}/{len(items)}] {s}/100  {j['title']} - {j['company'] or '?'} - {j['location']} ({j['source']})")
        print("        " + "; ".join(why))
        while True:
            c = input("  > ").strip().lower()
            if c == "o":
                webbrowser.open(j["url"])
                continue
            break
        if c == "q":
            break
        if c == "a":
            webbrowser.open(j["url"])
            note = note_for(p, j, template)
            path = save_note(j, note)
            print(f"\n{note}\n  (saved to applications/{os.path.basename(path)})")
            set_status(con, j["key"], "applied")
        elif c == "s":
            set_status(con, j["key"], "skipped")
        elif c == "l":
            set_status(con, j["key"], "later")
        elif c == "b":
            block_company(con, j["company"])
            set_status(con, j["key"], "skipped")
            print(f"  {j['company']} will not be shown again.")


def record_reply(con):
    rows = con.execute("""SELECT key, title, company, status FROM jobs WHERE status IN ('applied', 'interview')
                          ORDER BY updated DESC LIMIT 20""").fetchall()
    if not rows:
        print("No applications yet.")
        return
    for i, r in enumerate(rows, 1):
        print(f"{i:>2}. {r['title']} - {r['company']} ({r['status']})")
    pick = input("Which one heard back? (number, Enter = none): ").strip()
    if not pick.isdigit() or not 1 <= int(pick) <= len(rows):
        return
    what = input("i = interview, r = rejected, o = offer: ").strip().lower()
    status = {"i": "interview", "r": "rejected", "o": "offer"}.get(what)
    if status:
        set_status(con, rows[int(pick) - 1]["key"], status)
        print("Saved. Roles like this one now rank " + ("higher." if LESSON.get(status) else "the same."))


def export(con):
    path = os.path.join(HERE, "jobs.csv")
    rows = con.execute("SELECT status, title, company, location, source, posted, url, first_seen FROM jobs "
                       "ORDER BY first_seen DESC").fetchall()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["status", "title", "company", "location", "source", "posted", "url", "first_seen"])
        w.writerows([tuple(r) for r in rows])
    print(f"Wrote {len(rows)} jobs to {path}")


def stats(p, con):
    counts = dict(con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
    print("Jobs: " + ", ".join(f"{s} {counts.get(s, 0)}" for s in STATUSES))
    own = set().union(*[tokens(t) for t in p["titles"]]) if p["titles"] else set()   # ignored when ranking
    ranked = sorted(((w, gb) for w, gb in learned(con).items() if w not in own), key=lambda kv: kv[1][0] - kv[1][1])
    if ranked:
        print("Title words you skip:  " + ", ".join(w for w, (g, b) in ranked[:8] if b > g))
        print("Title words you apply: " + ", ".join(w for w, (g, b) in ranked[::-1][:8] if g > b))
    print(f"Saved answers for application forms: {con.execute('SELECT COUNT(*) FROM answers').fetchone()[0]}")
    spent = con.execute("SELECT COUNT(*), COALESCE(SUM(est_usd), 0) FROM runs").fetchone()
    print(f"Searches: {spent[0]}, estimated spend ${spent[1]:.2f} (Free plan prices)")
    print("Blocked companies: " + (", ".join(sorted(blocked(con))) or "none"))


def menu(p, con):
    while True:
        short = shortlist(con, p)
        ready = sum(1 for s, _, j in short if s >= p["apply_min_score"] and j["status"] != "manual"
                    and site_of(j["url"]) != "other")
        waiting = len(pending_questions(con))
        print(f"\n1 Find new jobs   2 Auto-apply ({ready} ready)   3 Review shortlist ({len(short)})   "
              f"4 Answer waiting questions ({waiting})   5 Record a reply\n6 Export to CSV   7 What it has learned   "
              "8 Edit my profile   9 Add a job source   10 Sign in to LinkedIn and iimjobs   0 Quit")
        c = input("> ").strip()
        if c == "1":
            find(p, con)
        elif c == "2":
            auto_apply(p, con)
        elif c == "3":
            review(p, con)
        elif c == "4":
            answer_pending(con)
        elif c == "5":
            record_reply(con)
        elif c == "6":
            export(con)
        elif c == "7":
            stats(p, con)
        elif c == "8":
            p = setup(con)
        elif c == "9":
            p = add_source(p)
        elif c == "10":
            login()
        elif c in ("0", "q"):
            return


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")          # Windows consoles cannot print every job title
    p = load_profile()
    cmd = argv[0] if argv else ""
    yes = "--yes" in argv
    if p is None and cmd and cmd != "setup":
        print("No profile yet. Run: python jobhunt.py")
        return 1
    con = open_db()
    try:
        if p is None:
            p = setup(con)
            if cmd == "setup":
                return 0
        if cmd == "find":
            find(p, con, yes)
        elif cmd == "apply":
            auto_apply(p, con, dry_run="--dry-run" in argv, yes=yes)
        elif cmd == "run":
            find(p, con, yes)
            auto_apply(p, con, yes=yes)
        elif cmd == "login":
            login()
        elif cmd == "review":
            review(p, con)
        elif cmd == "export":
            export(con)
        elif cmd == "setup":
            setup(con)
        else:
            menu(p, con)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
