# Job Search Assistant for LinkedIn and iimjobs

![Job Search Assistant: finds fresh LinkedIn and iimjobs jobs, ranks them against your profile and applies for you](assets/social-preview.png)

**Job Search Assistant is a free, open-source Python program that finds new LinkedIn and iimjobs job postings, scores
each one out of 100 against your profile, and applies to the best ones for you.** It fills LinkedIn Easy Apply and
iimjobs application forms with your saved answers, up to a daily limit you set, and learns from every job you apply to
or skip. It runs on Windows and Mac and keeps your data on your own computer.

[Download the latest version](https://github.com/bolopaneer/job-search-assistant/releases/latest) ·
[Quick start](#quick-start-windows-and-mac) · [Cost](#how-much-does-it-cost) · [FAQ](#faq)

## What it does

1. **Finds jobs**: fetches fresh postings from LinkedIn and iimjobs for the job titles and places you choose.
2. **Filters**: drops jobs you have already seen, titles with words you never want (for example "intern") and companies
   you have blocked.
3. **Ranks**: scores each job out of 100 on title, skills, location, experience, salary and how recently it was posted.
4. **Applies for you**: opens each top job in a browser window and completes the LinkedIn Easy Apply or iimjobs
   application with your saved answers. Jobs that apply on a company's own website stay on your shortlist, with a
   cover note ready. If a site shows no confirmation after Submit, the next run opens the job page again
   and files it as applied, or puts it back in the queue if it was not sent.
5. **Learns**: jobs you apply to, skip or hear back from change how similar jobs rank next time, and every new form
   question you answer is saved for the next application.

An auto-apply run looks like this (example data):

```
Applying to up to 5 job(s) scoring 60+. A browser window opens; leave it alone while it works.
  78/100  Product Manager - Example Foods (linkedin): applied
  74/100  Senior Product Manager - Sample Retail (iimjobs): applied
  71/100  Data Analyst - Demo Labs (linkedin): needs an answer from you (Are you open to travel?)
  66/100  Business Analyst - Test Motors (linkedin): applies on the company's site, left for you
  62/100  Product Owner - Placeholder Pay (linkedin): applied

Sent 3 application(s).
1 question(s) need your answer: choose 'Answer waiting questions'.
```

## How it works

```mermaid
flowchart TD
    setup["Setup, once: your profile, your form details, your Apify token"]

    subgraph S1["1. Find"]
        li["LinkedIn jobs"]
        iim["iimjobs jobs"]
        extra["Other job scrapers you add"]
        fetch["Fetch fresh postings through Apify"]
        li --> fetch
        iim --> fetch
        extra --> fetch
    end

    subgraph S2["2. Filter and rank"]
        filter["Drop jobs already seen, unwanted title words, blocked companies"]
        score["Score each job out of 100"]
        filter --> score
    end

    subgraph S3["3. Auto-apply, up to your daily limit"]
        open["Open the job in the program's own browser"]
        form["Fill the LinkedIn Easy Apply or iimjobs form"]
        open --> form
    end

    db[("jobhunt.db, on your computer")]
    short["Shortlist"]
    bank["Answer bank"]
    applied["Applied"]
    unsure["No confirmation after Submit"]
    ask["Unknown question: waits for your answer"]
    manual["Applies on the company's site: left for you, cover note ready"]
    stop["Sign-in wall, site limit or security check: that site stops"]
    recheck{"Next run: does the job page show the application?"}
    learn["4. Learn: jobs you apply to, skip or hear back from"]

    setup --> fetch
    fetch --> db
    db --> filter
    score --> short
    short --> open
    bank --> form
    form --> applied
    form --> unsure
    form --> ask
    form --> manual
    form --> stop
    unsure --> recheck
    recheck -->|Yes| applied
    recheck -->|"No: back in the queue once"| short
    ask -->|"You answer once, it is saved"| bank
    applied --> learn
    manual --> learn
    learn -->|"Similar jobs rank higher or lower"| score
```

## Quick start (Windows and Mac)

1. **Install Python 3.8 or newer** from [python.org](https://www.python.org/downloads/). On Windows, tick
   **"Add python.exe to PATH"** during setup. Most Macs already have Python.
2. **Create a free Apify account** at [console.apify.com](https://console.apify.com) and copy your API token from
   [Settings > API & Integrations](https://console.apify.com/settings/integrations). Job searches run on your account.
3. **Download and start**: get the zip from [Releases](https://github.com/bolopaneer/job-search-assistant/releases/latest),
   unzip it, then
   - on Windows, double-click `start.bat`;
   - on a Mac, double-click `start.command`. If macOS blocks it, right-click it and choose **Open**.
4. **Answer the setup questions**: job titles, locations, key skills, words to avoid, minimum salary, spending limit,
   auto-apply score bar, daily application limit, your Apify token, and your details for application forms (name,
   email, phone, city, LinkedIn URL, experience, notice period, salary, relocation, visa sponsorship, work permit).
   Your details stay on your computer.
5. **Choose "Auto-apply"** the first time: the program installs its browser helper (about 40 MB, once) and opens a
   browser window where you sign in to LinkedIn and iimjobs. Then it applies.

```
1 Find new jobs   2 Auto-apply (8 ready)   3 Review shortlist (14)   4 Answer waiting questions (1)   5 Record a reply
6 Export to CSV   7 What it has learned   8 Edit my profile   9 Add a job source   10 Sign in to LinkedIn and iimjobs   0 Quit
```

## How much does it cost?

The program is free. Job searches cost **about $0.80 per 1,000 LinkedIn jobs and $1.50 per 1,000 iimjobs jobs** on
Apify's Free plan, plus $0.009 per iimjobs search run (prices as of December 2026; paid Apify plans pay less). A daily
search for two job titles in one place, 25 jobs each from both sites, costs at most about $0.12 a day. Applying costs
nothing.

- Before every search it shows the estimated cost and asks to start.
- The spending limit per search (default $0.50) stops a search cleanly when it is reached.
- After the first search it asks only for jobs posted since the last one, so you rarely pay for the same job twice.

Current prices are on the Apify pages of the [LinkedIn Jobs Scraper](https://apify.com/bolopaneer/linkedin-jobs-scraper)
and the [IIMJobs Scraper](https://apify.com/bolopaneer/iimjobs-scraper). Apify's Free plan includes a monthly usage
credit ([Apify pricing](https://apify.com/pricing)).

## How are jobs ranked?

Each job gets a score out of 100. Jobs below `min_score` (default 35) are hidden, and auto-apply only takes jobs at or
above `apply_min_score` (default 60). Change both in "Edit my profile".

| What it checks | Points |
|---|---|
| Job title matches one of your titles | up to 40 |
| Your skills appear in the job | 6 each, up to 30 |
| Location matches yours | +10 (other location: -10) |
| Posted in the last 3 days / 7 days | +10 / +5 |
| Experience range fits yours (iimjobs) | +10 (far off: -15) |
| Salary below your minimum (iimjobs) | -20 |
| What it has learned from your choices | up to +15 or -15 |

## FAQ

### Does it apply to jobs automatically?

Yes. For LinkedIn jobs with **Easy Apply** and for **iimjobs** jobs, it opens the job in a browser window, fills every
step of the application from your saved answers and submits it. It sends at most `daily_apply_limit` applications a
day (default 15). If a form asks a required question it has no answer for, it closes the form without sending and saves
the question for you; the job is tried again after you answer. Run `python jobhunt.py apply --dry-run` to watch it fill
forms without sending anything.

LinkedIn caps how many Easy Apply applications an account can send in a day and may restrict accounts that apply in
bulk, so keep the daily limit modest. The program never tries to get past a CAPTCHA or security check: it stops that
site for the day instead.

### How does it answer the questions on application forms?

From a bank of answers saved on your computer. Setup asks for the details most forms need: name, email, phone, city,
LinkedIn URL, total experience, notice period, current and expected salary, relocation, visa sponsorship and work
authorisation. Common questions are recognised however they are worded, so "Notice period (in days)" and "What is your
notice period?" share one answer. Every new question you answer is saved, so each one is asked only once.

### Do I need a LinkedIn or iimjobs login?

Not for searching: searches read public job listings. For auto-apply, yes: you sign in once in the program's own browser
window. Your password goes only to LinkedIn and iimjobs; the program never sees it. The sign-in is remembered in the
`browser-profile` folder on your computer.

### What about jobs that apply on the company's own website?

They stay on your shortlist. Open "Review shortlist", press `a`, and it opens the job and writes a cover note with your
matching skills into the `applications` folder.

### Which job sites does it search?

LinkedIn (any country) and iimjobs (India, mostly mid-level and senior roles). You can add more: choose "Add a job
source" and paste the ID and input of any job scraper from the [Apify Store](https://apify.com/store), for example one
for Indeed. Added scrapers are priced by their authors.

### Is my data private?

Yes. Your profile, the job database, your personal details, your saved answers and your cover notes stay in the
program's folder. The program's code holds no one's personal details: each user types their own during setup. Only your
search settings (job titles, places and dates) go to Apify, and your applications go to the employers you apply to. Your
Apify token is saved in `.apify_token` in the same folder, readable only by you on Mac and Linux.

### How is it different from LinkedIn job alerts?

Job alerts send every match from one site. Job Search Assistant searches LinkedIn and iimjobs together, ranks the jobs
against your own skills and limits, hides jobs you have already seen, applies to the best ones for you and learns from
your choices.

### Can I run it every morning automatically?

Yes. `run --yes` finds new jobs and then applies, without asking anything. Questions it has no answer for wait for you.

- Windows: Task Scheduler > Create Basic Task > Daily > Start a program: `start.bat` in the program's folder, arguments
  `run --yes`. Keep "Run only when user is logged on", because applying needs a browser window.
- Mac: `crontab -e` and add `0 8 * * * cd "/path/to/job-search-assistant" && ./start.command find --yes` to collect
  jobs each morning, then choose "Auto-apply" when you sit down.

### Can I write the cover note myself?

Yes. Edit `cover_note_template.txt` (created the first time it is needed) using `{company}`, `{title}`, `{years}`,
`{skills}` and `{name}`. Forms that ask for a cover letter get this note too.

## How does it learn from me?

Every choice you make is saved in a local database, `jobhunt.db`:

- **Apply** to a job and the words in its title count in favour. An **interview** counts twice and an **offer** three
  times ("Record a reply").
- **Skip** a job and its title words count against.
- **Block** a company and its jobs never appear again.
- **Answer** a new form question and it is used on every later application.

Words from your own job titles are left out, so skipping one "Product Manager" job does not hide the others. "What
it has learned" shows the words it favours and avoids.

## Your files

| File | What it holds |
|---|---|
| `profile.json` | your titles, skills, filters and limits |
| `.apify_token` | your Apify token (or set the `APIFY_TOKEN` environment variable instead) |
| `jobhunt.db` | every job seen, its status, your saved answers and what the ranking has learned (SQLite) |
| `browser-profile/` | your LinkedIn and iimjobs sign-in, used only by the program's browser |
| `.venv/` | the browser helper (Playwright), installed the first time you auto-apply |
| `applications/` | one cover note per job applied to |
| `jobs.csv` | export from "Export to CSV"; opens in Excel or Google Sheets |

All of them are in `.gitignore`, so a fork of this repository never publishes your data.

## Use it fairly

Apply only to jobs you would really take: recruiters read every application. Keep recruiters' contact details private.

## License

MIT. See [LICENSE](LICENSE).
