import json
import re
from bs4 import BeautifulSoup
from db import query, execute, now, get_company
from ai import ask_ai_json, as_list
from utils import search_web, google_news_rss, check_alive, normalize_url, fetch_url, get_domain

CATEGORIES = ["customers", "competitors", "market", "internal"]


def guess_type(url):
    u = url.lower()
    if "reddit.com/r/" in u:
        return "reddit"
    if "news.google.com/rss" in u:
        return "news_search"
    if u.endswith(".xml") or "/feed" in u or "rss" in u:
        return "rss"
    return "webpage"


def find_rss(url):
    # check if page has rss link in <head>, rss is much easier to monitor than html
    st, html = fetch_url(url)
    if st != 200:
        return None
    soup = BeautifulSoup(html, "html.parser")
    l = soup.find("link", attrs={"type": re.compile("rss|atom")})
    if l and l.get("href"):
        href = l["href"]
        if href.startswith("/"):
            href = url.rstrip("/") + href
        return href
    return None


def source_exists(company_id, url):
    n = normalize_url(url)
    for s in query("SELECT url FROM sources WHERE company_id=? AND status!='removed'", (company_id,)):
        if normalize_url(s["url"]) == n:
            return True
    return False


def add_source(company_id, category, name, url, source_type, reason, credibility="medium", competitor_id=None, added_by="ai", status="suggested"):
    if source_exists(company_id, url):
        return None
    return execute("""INSERT INTO sources (company_id, category, name, url, source_type, reason, credibility, competitor_id, added_by, status, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                   (company_id, category, name, url, source_type, reason, credibility, competitor_id, added_by, status, now()))


def results_to_text(results):
    t = ""
    for r in results:
        t += f"- {r['title']} | {r['url']} | {(r['snippet'] or '')[:200]}\n"
    return t


def get_profile(company):
    p = json.loads(company["profile_json"] or "{}")
    r = json.loads(company["research_json"] or "{}")
    return p, r


def discover_competitors(company_id):
    company = get_company(company_id)
    profile, research = get_profile(company)
    industry = research.get("industry", "")
    geo = ", ".join(profile.get("geography") or research.get("geography") or [])
    segs = profile.get("top_customer_segments") or research.get("customer_segments") or []

    results = []
    results += search_web(company["name"] + " competitors", 8)
    results += search_web(company["name"] + " alternatives", 8)
    if segs:
        results += search_web(f"best {industry} platforms for {segs[0]} {geo}", 8)
    for c in (profile.get("competitors_named") or [])[:5]:
        results += search_web(c + " official website", 3)

    prompt = f"""Company: {company['name']} ({company['website']})
Industry: {industry}
What they do: {research.get('summary')}
Customer segments: {segs}
Geography: {geo}
Competitors founder mentioned: {profile.get('competitors_named')}

Web search results:
{results_to_text(results)[:9000]}

Pick 5 to 10 relevant competitors or substitutes for this company.
Prefer competitors the founder mentioned. Others must appear in the search results above.
Dont include the company itself, and dont include news sites or directories as competitors.
JSON list: [{{"name": "...", "website": "https://...", "type": "direct" or "substitute", "why_relevant": "1-2 lines specific to this company", "evidence": "founder" or a url from search results}}]"""

    comps = as_list(ask_ai_json(prompt))
    added = 0
    own_domain = get_domain(company["website"] if company["website"].startswith("http") else "https://" + company["website"])
    for c in comps[:10]:
        name = (c.get("name") or "").strip()
        site = (c.get("website") or "").strip()
        if not name:
            continue
        if site and own_domain in site:
            continue
        exists = query("SELECT id FROM competitors WHERE company_id=? AND lower(name)=lower(?)", (company_id, name), one=True)
        if exists:
            continue
        why = c.get("why_relevant", "") + " (evidence: " + str(c.get("evidence", "")) + ")"
        cid = execute("INSERT INTO competitors (company_id, name, website, comp_type, why_relevant, created_at) VALUES (?,?,?,?,?,?)",
                      (company_id, name, site, c.get("type", "direct"), why, now()))
        added += 1
        # sources for this competitor: google news + their own site
        add_source(company_id, "competitors", name + " - news", google_news_rss('"' + name + '"'), "news_search",
                   f"Track launches, pricing, partnerships, funding and hiring news of {name}. {c.get('why_relevant','')}",
                   "medium", cid)
        if site and check_alive(site) == 200:
            rss = find_rss(site)
            if rss:
                add_source(company_id, "competitors", name + " - blog/feed", rss, "rss",
                           f"Official feed of {name}, first-hand source for their product and positioning changes", "high", cid)
            else:
                add_source(company_id, "competitors", name + " - website", site, "webpage",
                           f"Official website of {name}. We detect changes in homepage (new offers, pricing, messaging)", "high", cid)

    # make sure every active competitor has a news source (old ones also)
    for c in query("SELECT * FROM competitors WHERE company_id=? AND status='active'", (company_id,)):
        add_source(company_id, "competitors", c["name"] + " - news", google_news_rss('"' + c["name"] + '"'), "news_search",
                   f"Track launches, pricing, partnerships, funding and hiring news of {c['name']}. {c['why_relevant'][:150]}",
                   "medium", c["id"])
    return added


def discover_sources(company_id):
    company = get_company(company_id)
    profile, research = get_profile(company)
    industry = research.get("industry", "")
    geo = ", ".join(profile.get("geography") or research.get("geography") or [])
    problems = profile.get("customer_problems") or []
    segs = profile.get("top_customer_segments") or research.get("customer_segments") or []
    keywords = profile.get("keywords") or []

    cust_results = []
    for p in problems[:3]:
        cust_results += search_web(p + " reddit", 6)
        cust_results += search_web(p + " forum discussion", 4)
    if segs:
        cust_results += search_web(segs[0] + " " + industry + " community", 5)
    cust_results += search_web(company["name"] + " reviews", 5)

    market_results = []
    market_results += search_web(industry + " news " + geo, 8)
    market_results += search_web(industry + " regulation policy " + geo, 8)
    market_results += search_web(industry + " industry report " + geo, 5)
    for k in keywords[:3]:
        market_results += search_web(k + " latest news", 4)

    prompt = f"""We are building monitoring sources for {company['name']} ({company['website']}).
Industry: {industry}. Geography: {geo}
What they do: {research.get('summary')}
Customer segments: {segs}
Customer problems: {problems}
Growth priorities: {profile.get('growth_priorities')}
Decisions to support: {profile.get('decisions_to_support')}

CUSTOMER SEARCH RESULTS:
{results_to_text(cust_results)[:7000]}

MARKET SEARCH RESULTS:
{results_to_text(market_results)[:7000]}

Pick sources to monitor. Rules:
- only use urls from search results above (or the main homepage of a site that appears above)
- customers: places where target customers DISCUSS their problems (subreddits, forums, communities, review pages). not the company's own pages
- market: regulators, govt sites, industry news sites, trade bodies relevant to this business and geography
- each source must be specific, regularly updated and credible enough
- sources must match the company's geography and customers (eg. if customers are Indian students dont add US-only topics like FAFSA)
- for subreddits give url like https://www.reddit.com/r/NAME/
- also give 4-6 "news_queries" = google news search queries for market/regulatory changes (specific, not generic)
- also give 3-4 "customer_queries" = phrases customers would write when they have the problem (for searching reddit)

JSON: {{"customers": [{{"name": "", "url": "", "reason": "", "credibility": "high/medium/low"}}],
"market": [{{"name": "", "url": "", "reason": "", "credibility": ""}}],
"news_queries": [{{"query": "", "reason": ""}}],
"customer_queries": [{{"query": "", "reason": ""}}]}}"""

    data = ask_ai_json(prompt)
    count = 0
    for cat in ["customers", "market"]:
        for s in data.get(cat, []):
            url = (s.get("url") or "").strip()
            if not url.startswith("http"):
                continue
            stype = guess_type(url)
            if stype == "webpage":
                rss = find_rss(url)
                if rss:
                    url = rss
                    stype = "rss"
            if add_source(company_id, cat, s.get("name", url), url, stype, s.get("reason", ""), s.get("credibility", "medium")):
                count += 1

    for q in data.get("news_queries", []):
        if add_source(company_id, "market", "News: " + q["query"], google_news_rss(q["query"]), "news_search", q.get("reason", ""), "medium"):
            count += 1
    for q in data.get("customer_queries", []):
        # reddit search, needs reddit api keys (see README)
        url = "https://www.reddit.com/search/?q=" + q["query"].replace(" ", "+")
        if add_source(company_id, "customers", "Reddit search: " + q["query"], url, "reddit",
                      q.get("reason", "") + " Captures actual customer language.", "low"):
            count += 1
        # same query on google news, because reddit needs api keys and many people wont have them
        if add_source(company_id, "customers", "News: " + q["query"], google_news_rss(q["query"]), "news_search",
                      q.get("reason", "") + " News/articles about this customer problem.", "medium"):
            count += 1

    # internal source placeholder for uploads
    if not query("SELECT id FROM sources WHERE company_id=? AND category='internal'", (company_id,), one=True):
        add_source(company_id, "internal", "Internal uploads (CRM / calls / feedback)", "upload://internal", "upload",
                   "Internal files uploaded by the team. Used for objections, lost deal reasons and product requests",
                   "high", status="approved", added_by="system")
    return count


def check_new_sources_health(company_id):
    for s in query("SELECT * FROM sources WHERE company_id=? AND health='unknown' AND source_type!='upload'", (company_id,)):
        if s["source_type"] in ("news_search", "reddit"):
            continue  # these are search feeds, they will be checked while crawling
        st = check_alive(s["url"])
        h = "ok" if st == 200 else "dead"
        execute("UPDATE sources SET health=? WHERE id=?", (h, s["id"]))


def build_stack(company_id):
    n1 = discover_competitors(company_id)
    n2 = discover_sources(company_id)
    check_new_sources_health(company_id)
    return n1, n2


def reassess_stack(company_id, new_context):
    """when founder changes business context, check which sources still make sense"""
    company = get_company(company_id)
    old_context = company["context_notes"] or ""
    execute("UPDATE companies SET context_notes=? WHERE id=?", (new_context, company_id))

    sources = query("SELECT * FROM sources WHERE company_id=? AND status IN ('approved','suggested') AND category!='internal'", (company_id,))
    comps = query("SELECT * FROM competitors WHERE company_id=? AND status='active'", (company_id,))
    src_txt = "\n".join([f"[{s['id']}] ({s['category']}) {s['name']} - {s['reason'][:120]}" for s in sources])
    comp_txt = "\n".join([f"[{c['id']}] {c['name']} - {c['why_relevant'][:100]}" for c in comps])
    profile = json.loads(company["profile_json"] or "{}")

    search_res = search_web(company["name"] + " " + new_context[:80], 6)
    search_res += search_web(new_context[:100] + " news", 6)

    prompt = f"""Business context of {company['name']} has changed.
OLD context / profile: {old_context or json.dumps(profile)[:2500]}
NEW context from founder: {new_context}

Current sources:
{src_txt}

Current competitors:
{comp_txt}

New search results:
{results_to_text(search_res)[:4000]}

Decide:
1. which source ids are no longer useful (with reason)
2. which competitor ids are no longer relevant
3. new sources to add (url must come from search results, or a google news query)
4. new competitors (from search results)
5. short summary of what changed and why

JSON: {{"remove_sources": [{{"id": 0, "reason": ""}}], "remove_competitors": [{{"id": 0, "reason": ""}}],
"add_sources": [{{"category": "customers/competitors/market", "name": "", "url": "", "news_query": "", "reason": ""}}],
"add_competitors": [{{"name": "", "website": "", "why_relevant": ""}}], "summary": ""}}"""

    data = ask_ai_json(prompt)
    valid_ids = [s["id"] for s in sources]
    for r in data.get("remove_sources", []):
        if r.get("id") in valid_ids:
            execute("UPDATE sources SET status='flagged', flag_reason=? WHERE id=?", ("Context change: " + r.get("reason", ""), r["id"]))
    comp_ids = [c["id"] for c in comps]
    for r in data.get("remove_competitors", []):
        if r.get("id") in comp_ids:
            execute("UPDATE competitors SET status='inactive' WHERE id=?", (r["id"],))
            execute("UPDATE sources SET status='flagged', flag_reason=? WHERE competitor_id=?", ("Competitor not relevant after context change", r["id"]))
    for a in data.get("add_sources", []):
        cat = a.get("category", "market")
        if cat not in CATEGORIES:
            cat = "market"
        if a.get("news_query"):
            add_source(company_id, cat, "News: " + a["news_query"], google_news_rss(a["news_query"]), "news_search", a.get("reason", ""))
        elif a.get("url", "").startswith("http"):
            add_source(company_id, cat, a.get("name", ""), a["url"], guess_type(a["url"]), a.get("reason", ""))
    for c in data.get("add_competitors", []):
        if c.get("name"):
            cid = execute("INSERT INTO competitors (company_id, name, website, comp_type, why_relevant, created_at) VALUES (?,?,?,?,?,?)",
                          (company_id, c["name"], c.get("website", ""), "direct", c.get("why_relevant", "") + " (added after context change)", now()))
            add_source(company_id, "competitors", c["name"] + " - news", google_news_rss('"' + c["name"] + '"'), "news_search",
                       "New competitor after context change. " + c.get("why_relevant", ""), "medium", cid)

    execute("INSERT INTO stack_changes (company_id, created_at, old_context, new_context, summary, details_json) VALUES (?,?,?,?,?,?)",
            (company_id, now(), old_context, new_context, data.get("summary", ""), json.dumps(data)))
    return data
