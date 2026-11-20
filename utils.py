import requests
import time
import hashlib
import re
from urllib.parse import urlparse, urljoin, quote_plus
from urllib import robotparser
from bs4 import BeautifulSoup

USER_AGENT = "SignalStackBot/0.1 (student project; contact: see README)"
HEADERS = {"User-Agent": USER_AGENT}

robots_cache = {}
last_hit = {}   # domain -> time, for rate limit
MIN_GAP = 3     # seconds between requests to same domain


def can_fetch(url):
    parsed = urlparse(url)
    base = parsed.scheme + "://" + parsed.netloc
    if base not in robots_cache:
        rp = robotparser.RobotFileParser()
        try:
            r = requests.get(base + "/robots.txt", headers=HEADERS, timeout=10)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            elif r.status_code in (401, 403):
                # robots itself is blocked, so treat whole site as not allowed
                rp.parse(["User-agent: *", "Disallow: /"])
            else:
                rp.parse([])
        except Exception as e:
            print("robots fetch error", base, e)
            rp.parse([])
        robots_cache[base] = rp
    return robots_cache[base].can_fetch(USER_AGENT, url)


def wait_for_domain(url):
    d = urlparse(url).netloc
    if d in last_hit:
        gap = time.time() - last_hit[d]
        if gap < MIN_GAP:
            time.sleep(MIN_GAP - gap)
    last_hit[d] = time.time()


def fetch_url(url, check_robots=True):
    """returns (status_code, text). status -1 = blocked by robots, 0 = network error"""
    if check_robots and not can_fetch(url):
        print("robots.txt does not allow:", url)
        return -1, ""
    wait_for_domain(url)
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        return r.status_code, r.text
    except Exception as e:
        print("fetch error", url, e)
        return 0, ""


def check_alive(url):
    try:
        r = requests.head(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if r.status_code in (403, 405):
            # some sites dont like HEAD
            r = requests.get(url, headers=HEADERS, timeout=15)
        return r.status_code
    except Exception:
        return 0


def html_to_text(html, limit=6000):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        t.decompose()
    text = soup.get_text(" ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def get_title(html):
    soup = BeautifulSoup(html, "html.parser")
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    return ""


def get_links(html, base_url):
    soup = BeautifulSoup(html, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"])
        txt = a.get_text(" ").strip()
        txt = re.sub(r"\s+", " ", txt)
        if href.startswith("http"):
            links.append((href.split("#")[0], txt))
    return links


def make_hash(s):
    return hashlib.md5(s.encode("utf-8", errors="ignore")).hexdigest()


def normalize_url(url):
    u = url.strip().lower()
    u = u.replace("https://", "").replace("http://", "").replace("www.", "")
    # keep query for search feeds (google news / reddit search), otherwise all of them look same
    # and get removed as duplicate. this bug took me some time to find
    if "q=" not in u:
        u = u.split("?")[0]
    return u.rstrip("/")


def get_domain(url):
    return urlparse(url).netloc.replace("www.", "")


def search_web(q, max_results=8):
    """free search using duckduckgo (ddgs package). no api key needed"""
    results = []
    try:
        from ddgs import DDGS
        with DDGS() as ddgs:
            for r in ddgs.text(q, max_results=max_results):
                results.append({"title": r.get("title"), "url": r.get("href"), "snippet": r.get("body")})
    except Exception as e:
        print("search error for", q, e)
    time.sleep(1.5)
    return results


def google_news_rss(q):
    return "https://news.google.com/rss/search?q=" + quote_plus(q) + "&hl=en-IN&gl=IN&ceid=IN:en"


def reddit_search_rss(q):
    return "https://www.reddit.com/search.rss?q=" + quote_plus(q) + "&sort=new"


def word_set(s):
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "with", "is", "are", "by", "at", "from", "as"}
    return set(w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in stop and len(w) > 2)


def similarity(a, b):
    # simple jaccard, good enough for duplicate titles
    sa, sb = word_set(a), word_set(b)
    if not sa or not sb:
        return 0
    return len(sa & sb) / len(sa | sb)
