# Cost Statement

Total cost of running this project: **Rs 0**

| What | Tool used | Cost | Limitations |
|---|---|---|---|
| Backend | Flask (open source) | free | dev server, single process |
| Database | SQLite | free | single file, not for many users at once |
| Scheduler | APScheduler (open source) | free | runs inside app process, app must be running |
| LLM | Google Gemini API - free tier | free | limited requests per minute and per day (check current limits on ai.google.dev). Free tier data may be used by Google to improve products, so dont upload very sensitive internal files |
| LLM backup | Groq API - free tier (gpt-oss-120b / gpt-oss-20b) | free | 200K tokens per day per model, per minute limits too. During demo I hit the daily limit once and switched model |
| Web search | DuckDuckGo via `ddgs` python package | free, no key | unofficial, can get rate limited if many searches together |
| News monitoring | DuckDuckGo news via `ddgs` (Google News RSS is blocked by robots.txt) + publisher RSS feeds | free | unofficial search wrapper, can be rate limited |
| Reddit | Reddit official API (script app) | free for non commercial use | 100 queries/min, needs own client id/secret |
| Crawling | requests + BeautifulSoup + feedparser | free | no javascript rendering, so JS heavy sites give less content |
| PDF / Excel reading | pypdf, pandas, openpyxl | free | scanned PDFs (images) dont work, no OCR |
| Frontend | Bootstrap 5 (CDN) | free | - |

No paid APIs, paid scraping platforms or paid AI services are used.

Hosting: can be run locally. If deployed, free tiers like Render / Railway / PythonAnywhere can be used but free instances sleep when idle, and then the scheduler wont run at the scheduled time.
