# Signal Stack - AI Business Intelligence for Founders

This is my submission for the Signal Stack assignment. It is a Flask web app where you enter a company name + website, it researches the company, does a 10 question interview with the founder, builds a "signal stack" (customers, competitors, market, internal sources), crawls those sources every week and generates a Monday Morning Brief.

Everything uses free stuff only - Gemini free tier (or Groq free tier), DuckDuckGo search, Google News RSS, SQLite. No paid API.

## Features

- Company setup + initial research (website crawl + web search). Facts with source link are shown seperately from assumptions
- Adaptive interview - 10 main questions + max 3 follow ups, questions are generated from research and previous answers. Skip option for confidential questions. Answers can be edited later
- Company intelligence profile (editable)
- Signal stack builder - finds 5-10 competitors and customer / market sources from web search, each source has a reason. Sources come as "suggested" and you approve them
- Source manager - add/remove/approve sources, health (ok/dead/inactive/blocked), crawl history, duplicates count
- Crawler - RSS, Google News RSS, normal web pages (change detection with hash), Reddit (official API). Respects robots.txt and waits 3 sec between requests to same site
- Internal uploads - CSV, Excel, PDF, TXT. Extracts objections, lost deal reasons, product requests etc
- Analysis + ranking - each record gets relevance, impact, urgency, source reliability, evidence strength, recency, novelty and a final score with reason
- Monday brief with all 10 sections + source appendix, action tracking, export as .md / email ready html / print to pdf
- Scheduler (APScheduler) - weekly brief job + monthly source audit job per company. Failed and missed runs are shown in dashboard
- Business context change -> re-assess sources and competitors

## Setup

Python 3.10+ needed (I used 3.11 and 3.13)

```
git clone <repo url>
cd signal-stack
python -m venv venv
venv\Scripts\activate        (windows)
source venv/bin/activate     (mac/linux)
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add keys:

- `GEMINI_API_KEY` - free key from https://aistudio.google.com/apikey
- `GROQ_API_KEY` - free key from https://console.groq.com (recommended, gemini free quota finishes fast)
- `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` - (optional) create a "script" app at https://www.reddit.com/prefs/apps . Without this reddit sources are skipped because reddit.com robots.txt blocks crawlers

Run:

```
python app.py
```

Open http://localhost:5000

**Note:** run with `python app.py` and not `flask run`, otherwise the scheduler wont start. Database (database.db) is created automatically on first run.

## How to reproduce the demo (MeetUniversity)

1. Home page -> enter `MeetUniversity` and `https://www.meetuniversity.com` -> Add
2. Wait ~1 min, refresh. Initial research shows verified facts and assumptions
3. Go to AI Interview, answer the 10 questions (skip whatever you want)
4. Signal Stack -> Build Signal Stack (takes 2-4 minutes because of many searches + rate limits)
5. Source Manager -> review and approve sources (or "Approve all suggested")
6. Monday Brief -> Generate brief now. This crawls all approved sources, analyses new records and makes the brief
7. Check Intelligence Feed for all records with filters
8. Runs & Audits -> run source audit

For other companies just add them on home page and do same steps. Nothing is hardcoded per company.

For context change test: Profile page -> "Business context changed?" box -> write the change -> it flags sources that are not useful anymore and suggests new ones. History is shown on same page.

## Project structure

```
app.py            - flask routes
db.py             - sqlite helpers
schema.sql        - database tables
ai.py             - gemini / groq calls + json parsing
utils.py          - fetch, robots.txt check, search, helpers
research.py       - initial company research
interview.py      - adaptive interview + profile building
signal_stack.py   - competitor + source discovery, context reassessment
crawler.py        - crawling rss / webpages / reddit, dedupe
analysis.py       - AI analysis of records, ranking score, internal file analysis
brief.py          - monday brief generation
audit.py          - monthly source health audit
jobs.py           - scheduler jobs
templates/        - html pages (bootstrap)
docs/             - technical documentation + cost statement
```

## Demo data

- Companies configured: MeetUniversity (main demo), Zepto (quick commerce), Mamaearth (D2C beauty)
- Founder interview answers were written by me role-playing as the founder (based on public info), since I dont have access to the real founders
- `sample_data/sample_crm_export_DEMO.csv` is **synthetic sample data** made only to demo the internal upload feature. Its not real MeetUniversity data. Everything else in the briefs (news, competitor, market items) is crawled from real public sources with links

## Known issues / limitations

- Google News RSS is blocked in its robots.txt, so the app doesnt crawl it. Sources of type `news_search` use the same query with DuckDuckGo news search (`ddgs` package) instead
- Free tier daily limits: Gemini free quota got over during testing, and Groq gives 200K tokens per day per model. If you hit it change `GROQ_MODEL` in .env (eg `openai/gpt-oss-20b`) or wait for next day
- gemini-2.5-flash and llama-3.3-70b-versatile stopped working for free keys, thats why defaults are gemini-3.8-flash and openai/gpt-oss-120b now
- Reddit sources need REDDIT_CLIENT_ID / SECRET, without them they show error in crawl history (I left them as suggested, not approved)

- Free tier of Gemini has rate limits (requests per minute + per day). If you build stack for 3 companies back to back you might hit 429. App retries and then falls back to Groq if key is there
- DuckDuckGo search sometimes gives rate limit error if too many searches quickly. Just retry after few min
- Some sites block bots in robots.txt (shown as "blocked" in source health), we dont crawl those
- Google News RSS links are google redirect links, they open the real article in browser
- Published date is not available for some web pages, then discovered date is used
- Email is not sent automatically, you can download the email ready html and send it. (SMTP was not in scope of free tools I wanted to use)
- Scheduler runs inside the flask process, so app has to be running at schedule time. If it was off the run is logged as missed/failed in Runs page
- Background jobs use threads, not celery. Ok for demo but not for production

## TODO

- login / multi user
- send brief by email
- better duplicate detection (embeddings maybe)
