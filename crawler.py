import os
import re
import time
import feedparser
import requests
from datetime import datetime
from urllib.parse import urlparse, parse_qs
from bs4 import BeautifulSoup
from db import query, execute, now
from utils import fetch_url, html_to_text, get_links, make_hash, normalize_url, similarity, HEADERS, USER_AGENT

MAX_ITEMS_PER_SOURCE = 15
reddit_token = None


def get_reddit_token():
    # reddit blocks bots in robots.txt, so we use their official api (free "script" app)
    global reddit_token
    if reddit_token:
        return reddit_token
    cid = os.getenv("REDDIT_CLIENT_ID")
    secret = os.getenv("REDDIT_CLIENT_SECRET")
    if not cid or not secret:
        return None
    r = requests.post("https://www.reddit.com/api/v1/access_token",
                      auth=(cid, secret), data={"grant_type": "client_credentials"},
                      headers={"User-Agent": USER_AGENT}, timeout=15)
    if r.status_code == 200:
        reddit_token = r.json().get("access_token")
    return reddit_token


def parse_date(entry):
    for key in ["published_parsed", "updated_parsed"]:
        if entry.get(key):
            try:
                return time.strftime("%Y-%m-%d %H:%M:%S", entry[key])
            except Exception:
                pass
    return None


def crawl_feed(source):
    status, text = fetch_url(source["url"])
    if status != 200:
        return status, [], None
    feed = feedparser.parse(text)
    items = []
    for e in feed.entries[:MAX_ITEMS_PER_SOURCE]:
        summary = BeautifulSoup(e.get("summary", ""), "html.parser").get_text(" ")
        items.append({
            "title": e.get("title", "").strip(),
            "url": e.get("link", ""),
            "snippet": re.sub(r"\s+", " ", summary).strip()[:800],
            "published_at": parse_date(e)
        })
    return status, items, make_hash("".join(i["url"] for i in items))


def crawl_reddit(source):
    token = get_reddit_token()
    if not token:
        return -2, [], None  # -2 means no api keys
    url = source["url"]
    headers = {"Authorization": "bearer " + token, "User-Agent": USER_AGENT}
    if "/r/" in url:
        sub = url.split("/r/")[1].split("/")[0]
        api = f"https://oauth.reddit.com/r/{sub}/new?limit=25"
    else:
        q = parse_qs(urlparse(url).query).get("q", [""])[0]
        api = "https://oauth.reddit.com/search?sort=new&limit=25&q=" + requests.utils.quote(q)
    time.sleep(2)
    r = requests.get(api, headers=headers, timeout=20)
    if r.status_code != 200:
        return r.status_code, [], None
    items = []
    for c in r.json().get("data", {}).get("children", [])[:MAX_ITEMS_PER_SOURCE]:
        d = c["data"]
        items.append({
            "title": d.get("title", ""),
            "url": "https://www.reddit.com" + d.get("permalink", ""),
            "snippet": (d.get("selftext") or "")[:800],
            "published_at": datetime.fromtimestamp(d.get("created_utc", 0)).strftime("%Y-%m-%d %H:%M:%S")
        })
    return 200, items, make_hash("".join(i["url"] for i in items))


def crawl_news_search(source):
    # google news rss is blocked in robots.txt (found out after first crawl) so we dont crawl it.
    # instead use ddgs news search with the same query. its the same library we use for discovery
    q = parse_qs(urlparse(source["url"]).query).get("q", [""])[0]
    if not q:
        return 0, [], None
    try:
        from ddgs import DDGS
        with DDGS() as d:
            res = list(d.news(q, region="in-en", timelimit="m", max_results=MAX_ITEMS_PER_SOURCE))
    except Exception as e:
        print("news search error", q, e)
        return 0, [], None
    time.sleep(2)
    items = []
    for r in res:
        dt = (r.get("date") or "")[:19].replace("T", " ")
        if not re.match(r"^\d{4}-\d{2}-\d{2}", dt):
            dt = None   # some backends give "2 hours ago", skip those
        items.append({
            "title": (r.get("title") or "").strip(),
            "url": r.get("url") or r.get("link") or "",
            "snippet": ((r.get("source") or "") + ": " + (r.get("body") or ""))[:800],
            "published_at": dt
        })
    return 200, items, make_hash("".join(i["url"] for i in items))


def get_article_meta(url):
    st, html = fetch_url(url)
    if st != 200:
        return None, ""
    soup = BeautifulSoup(html, "html.parser")
    pub = None
    for attr in ["article:published_time", "og:published_time", "datePublished"]:
        m = soup.find("meta", attrs={"property": attr}) or soup.find("meta", attrs={"itemprop": attr})
        if m and m.get("content"):
            pub = m["content"][:19].replace("T", " ")
            break
    desc = ""
    m = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"property": "og:description"})
    if m and m.get("content"):
        desc = m["content"]
    if not desc:
        desc = html_to_text(html, 600)
    return pub, desc[:800]


def crawl_webpage(source, company_id):
    status, html = fetch_url(source["url"])
    if status != 200:
        return status, [], None
    text = html_to_text(html, 20000)
    new_hash = make_hash(text)
    domain = urlparse(source["url"]).netloc
    items = []
    if new_hash != source["last_hash"]:
        # page changed. find article-like links which we havent seen before
        known = set(normalize_url(r["url"]) for r in query("SELECT url FROM records WHERE source_id=?", (source["id"],)))
        cnt = 0
        for link, txt in get_links(html, source["url"]):
            if urlparse(link).netloc != domain:
                continue
            if len(txt) < 25 or len(txt) > 200:  # short texts are menu items mostly
                continue
            if normalize_url(link) in known or normalize_url(link) == normalize_url(source["url"]):
                continue
            known.add(normalize_url(link))
            pub, desc = get_article_meta(link)
            items.append({"title": txt, "url": link, "snippet": desc, "published_at": pub})
            cnt += 1
            if cnt >= 5:
                break
        if not items and source["last_hash"]:
            # page changed but no new links -> record the change itself (eg pricing / homepage message)
            items.append({"title": "Page content changed: " + source["name"], "url": source["url"],
                          "snippet": text[:800], "published_at": None})
    return status, items, new_hash


def is_duplicate(company_id, item):
    if query("SELECT id FROM records WHERE company_id=? AND url=?", (company_id, item["url"]), one=True):
        return "same_url"
    recent = query("SELECT title FROM records WHERE company_id=? AND discovered_at >= date('now','-30 day')", (company_id,))
    for r in recent:
        if similarity(r["title"], item["title"]) > 0.8:
            return "similar_title"
    return None


def crawl_source(source, run_id=None):
    company_id = source["company_id"]
    stype = source["source_type"]
    err = None
    try:
        if stype == "rss":
            status, items, h = crawl_feed(source)
        elif stype == "news_search":
            status, items, h = crawl_news_search(source)
        elif stype == "reddit":
            status, items, h = crawl_reddit(source)
        elif stype == "webpage":
            status, items, h = crawl_webpage(source, company_id)
        else:
            return 0
    except Exception as e:
        print("crawl error", source["url"], e)
        status, items, h, err = 0, [], None, str(e)

    new_count = 0
    dup_count = 0
    comp_name = None
    if source["competitor_id"]:
        c = query("SELECT name FROM competitors WHERE id=?", (source["competitor_id"],), one=True)
        comp_name = c["name"] if c else None

    for it in items:
        if not it["title"] or not it["url"]:
            continue
        d = is_duplicate(company_id, it)
        if it["title"].startswith("Page content changed"):
            d = None   # its a page change record, same url / title is ok here
        if d == "same_url":
            continue
        execute("""INSERT INTO records (company_id, source_id, category, title, url, snippet, published_at, discovered_at, content_hash, competitor_name, is_duplicate)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (company_id, source["id"], source["category"], it["title"][:300], it["url"], it["snippet"], it["published_at"],
                 now(), make_hash(it["title"] + it["url"]), comp_name, 1 if d else 0))
        if d:
            dup_count += 1
        else:
            new_count += 1

    if status == 200:
        execute("UPDATE sources SET last_checked=?, health='ok', fail_count=0, last_hash=COALESCE(?, last_hash) WHERE id=?",
                (now(), h, source["id"]))
        if new_count > 0:
            execute("UPDATE sources SET last_new_item=? WHERE id=?", (now(), source["id"]))
    else:
        fc = (source["fail_count"] or 0) + 1
        health = "dead" if fc >= 3 or status == 404 else source["health"]
        if status == -1:
            err = "blocked by robots.txt, not crawling"
            health = "blocked"
        if status == -2:
            err = "reddit api keys not set (REDDIT_CLIENT_ID / SECRET)"
        execute("UPDATE sources SET last_checked=?, fail_count=?, health=? WHERE id=?", (now(), fc, health, source["id"]))

    execute("INSERT INTO crawl_log (source_id, run_id, checked_at, http_status, new_items, changed, error) VALUES (?,?,?,?,?,?,?)",
            (source["id"], run_id, now(), status, new_count, 1 if items else 0, err or (f"{dup_count} duplicates" if dup_count else None)))
    return new_count


def crawl_company(company_id, run_id=None):
    sources = query("SELECT * FROM sources WHERE company_id=? AND status='approved' AND source_type!='upload'", (company_id,))
    total = 0
    failed = 0
    for s in sources:
        n = crawl_source(s, run_id)
        total += n
        print(f"crawled {s['name']} -> {n} new")
    for row in query("SELECT COUNT(*) c FROM crawl_log WHERE run_id=? AND http_status!=200", (run_id,)):
        failed = row["c"]
    return total, len(sources), failed
