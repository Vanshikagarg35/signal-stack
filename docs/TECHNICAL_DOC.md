# Technical Documentation - Signal Stack

## 1. Architecture

Simple monolith:

- **Flask** app (server rendered pages with Jinja + Bootstrap)
- **SQLite** database (single file). Tables: companies, interview, competitors, sources, crawl_log, records, uploads, briefs, actions, runs, audits, stack_changes, settings (see schema.sql)
- **APScheduler** BackgroundScheduler inside the flask process for weekly and monthly jobs
- Long tasks (research, stack building, crawl, brief) run in python threads so the page doesnt time out. Every task writes a row in `runs` table with status running/success/failed, so its visible in dashboard
- **LLM**: Gemini API free tier (gemini-3.8-flash by default, gemini-2.5-flash got deprecated for new keys), Groq free tier as fallback. All prompts ask for JSON output, and `ai.parse_json` cleans the response

Flow:

```
Company setup -> research.py -> interview.py -> profile
     -> signal_stack.py (competitors + sources, status=suggested) -> user approves
     -> crawler.py (approved sources) -> records
     -> analysis.py (analyse + score) -> brief.py -> Monday brief
jobs.py runs crawler+analysis+brief weekly and audit.py monthly
```

## 2. Company research

- Crawls homepage + upto 5 internal pages that look useful (about, services, pricing, faq...)
- 2 DuckDuckGo searches about the company
- LLM gets only this text and returns summary, segments etc, and splits "verified_facts" (must have source_url) and "assumptions"
- After LLM response, code checks every fact's source_url is one of the urls we actually fetched. If not, it is moved to assumptions. So the model cant invent a source

## 3. Adaptive interview

- Each question is generated one by one. Prompt contains research summary, assumptions to confirm, list of areas to cover and full Q&A history
- 10 main questions. Follow-up allowed max 3 times and never two follow-ups in a row
- Repeat check: if new question has jaccard similarity > 0.6 with any old question, model is asked again
- Skip = stored as skipped, profile marks it as confidential topic
- After 10 questions, LLM builds a structured profile (business lines, segments, problems, competitors named, priorities, keywords...). Profile and answers are editable later and profile can be rebuilt

Because questions come from research of that company, two different companies get different questions.

## 4. Source discovery (Signal Stack)

No competitor list or source list is hardcoded. For every company:

**Competitors**: searches `<name> competitors`, `<name> alternatives`, `best <industry> platforms for <segment> <geo>` + competitors founder named. LLM picks 5-10, but only from founder answers or search results (evidence field). For each competitor:
- Google News RSS query on competitor name (launches, pricing, funding, hiring news)
- their website - if it has RSS feed we use that, otherwise homepage change detection

**Customers**: searches customer problems from the interview + "reddit"/"forum", company reviews. LLM picks communities where customers discuss the problem (not company's own pages) + generates "customer queries" which are run as Reddit searches to capture real customer language.

**Market**: searches industry news, regulation/policy, industry reports for the geography + interview keywords. LLM picks regulators / news / trade sites + generates specific Google News queries.

**Internal**: one internal source per company that holds uploaded files.

Every source has `reason` and `credibility` (high/medium/low). Discovered sources are `suggested` - user approves in Source Manager (or Approve all). Rule given to the model: specific, recent (regularly updated), credible.

## 5. Crawling & monitoring

- `utils.fetch_url` checks robots.txt (urllib.robotparser, cached per domain) before every request. Disallowed -> source health = blocked, not crawled
- Min 3 seconds gap between requests to same domain
- Custom user agent `SignalStackBot/0.1`
- RSS -> feedparser, takes title, link, summary, published date
- news_search -> Google News RSS is disallowed by robots.txt, so the query is run on DuckDuckGo news (ddgs) instead. Results give title, url, source, date, snippet
- Reddit -> official OAuth API (client credentials), because reddit robots.txt disallows crawling
- Web page -> text hash compared with last hash. If changed, new article-like links (link text 25-200 chars, same domain, not seen before) are extracted and their meta published time + description fetched (max 5). If page changed but no new links, a "page content changed" record is saved (eg. pricing change)
- Dedupe: same url = skipped. Title jaccard similarity > 0.8 with a record in last 30 days = saved as duplicate (shown in source manager, hidden in feed by default)
- Every crawl writes `crawl_log` (http status, new items, error) = source history. 3 failures or 404 -> health dead

## 6. Analysis & ranking

Records are analysed in batches of 6 (to save free tier quota). LLM returns for each: significant yes/no, what happened (fact), why it matters, business area, opportunity/threat/neutral, interpretation (marked as opinion), suggested action, customer quote, relevance, impact, urgency, evidence strength (0-10).

Things the code does NOT trust from the AI:
- **verification**: AI can say "verified" but final value depends on source. Verified only if source is high credibility first-party (rss/webpage/upload). Reddit = always unverified. News = reported
- **customer quote**: kept only if the text actually exists in the crawled snippet
- **source reliability**: comes from source credibility, not from AI

Score:

```
score = 0.25*relevance + 0.25*impact + 0.15*urgency + 0.15*source_reliability + 0.10*recency + 0.10*novelty
if evidence_strength < 4: score *= 0.7
if not significant: score *= 0.5
```

- recency: 10 for <=2 days ... 1 for >90 days (published date, else discovered date)
- novelty: 10 * (1 - max similarity with previous analysed records)
- `rank_reason` is generated from which factors are high/low, so user sees why something is ranked high

Source reliability, evidence strength and relevance are kept as separate columns and shown separately in feed.

## 7. Monday brief

- Takes significant, non duplicate records discovered in last 7 days, top 8 per category by score
- LLM writes all sections in JSON and each item must cite record ids
- Code removes any item whose ids dont exist (so no invented news gets in)
- Empty category -> "No meaningful development this week in this category"
- If less than 3 opportunities are supported, brief says so instead of making up
- Source appendix is made by code (not AI) from cited records: source, link, published date, discovered date, snippet, verification
- Actions are saved in `actions` table for tracking (owner, status)
- Export: markdown, email ready html (inline styles), browser print to pdf

## 8. Scheduling & reliability

- Per company jobs: `weekly_<id>` (cron day/time/timezone from settings), `monthly_<id>` (audit day, 3am), optional `crawl_<id>` daily
- Weekly job: crawl approved sources -> analyse -> generate brief -> save
- Monthly audit: dead urls (HEAD/GET check), duplicates (normalized url), inactive (no new item in X days), low/declining relevance (avg relevance last month vs before, no significant items), re-runs discovery for new sources. Saved as source health report with recommended removals/additions
- Errors inside jobs are caught and saved as failed runs. Scheduler listener logs missed jobs (misfire) and job errors. On startup any run stuck in "running" is marked failed
- Dashboard overview shows last 3 failed runs
- Manual trigger buttons for brief, crawl and audit

Limitations: scheduler lives inside the web process, so if the app is down at scheduled time the job is missed (logged). For production I would move to a separate worker + cron.
