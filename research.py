import json
from urllib.parse import urlparse
from utils import fetch_url, html_to_text, get_links, get_title, search_web
from ai import ask_ai_json
from db import execute, now

# pages that usually have useful info about a company
USEFUL_WORDS = ["about", "service", "product", "pricing", "solution", "contact", "team", "who-we-are", "how-it-works", "faq"]


def crawl_company_site(website):
    pages = []
    if not website.startswith("http"):
        website = "https://" + website
    status, html = fetch_url(website)
    if status != 200:
        print("homepage status", status)
        return pages
    pages.append({"url": website, "title": get_title(html), "text": html_to_text(html, 5000)})

    domain = urlparse(website).netloc
    seen = set([website.rstrip("/")])
    count = 0
    for link, txt in get_links(html, website):
        if urlparse(link).netloc != domain:
            continue
        l = link.rstrip("/")
        if l in seen:
            continue
        if any(w in l.lower() for w in USEFUL_WORDS):
            seen.add(l)
            st, h = fetch_url(link)
            if st == 200:
                pages.append({"url": link, "title": get_title(h), "text": html_to_text(h, 2500)})
                count += 1
        if count >= 5:   # dont crawl too much, only few pages
            break
    return pages


def research_company(company_id, name, website):
    pages = crawl_company_site(website)
    public = search_web(name + " " + urlparse(website if website.startswith("http") else "https://" + website).netloc, 8)
    public += search_web(name + " company news", 5)

    site_text = ""
    for p in pages:
        site_text += "\n[PAGE] " + p["url"] + "\n" + p["text"] + "\n"
    pub_text = ""
    for r in public:
        pub_text += "\n[RESULT] " + str(r["url"]) + " | " + str(r["title"]) + " | " + str(r["snippet"])

    if not pages and not public:
        raise Exception("Could not fetch the website or any search results. Check internet / website url")

    prompt = f"""You are a business analyst. Research this company using ONLY the text given below.

Company name: {name}
Website: {website}

WEBSITE PAGES:
{site_text[:14000]}

PUBLIC SEARCH RESULTS:
{pub_text[:5000]}

Make a JSON with these keys:
- "summary": 3-4 line summary of what the company does
- "industry": industry name
- "products_services": list of products/services
- "customer_segments": list of customer segments
- "positioning": how company positions itself
- "geography": countries/regions they work in
- "verified_facts": list of objects {{"fact": "...", "source_url": "..."}} - only things clearly written in the pages/results above, source_url must be one of the urls above
- "assumptions": list of strings - things you are guessing / inferring, which are not clearly stated
- "possible_competitors_mentioned": list of names if any appear in the text, else empty list
- "open_questions": list of things we should ask the founder

Do not invent facts. If something is not in the text put it in assumptions."""

    data = ask_ai_json(prompt)
    # keep only urls that we actually saw, otherwise move to assumptions
    seen_urls = set([p["url"] for p in pages] + [str(r["url"]) for r in public])
    good_facts = []
    for f in data.get("verified_facts", []):
        if f.get("source_url") in seen_urls:
            good_facts.append(f)
        else:
            data.setdefault("assumptions", []).append(f.get("fact", "") + " (source not confirmed)")
    data["verified_facts"] = good_facts
    data["pages_crawled"] = [p["url"] for p in pages]
    data["search_results"] = public
    data["researched_at"] = now()

    execute("UPDATE companies SET research_json=? WHERE id=?", (json.dumps(data), company_id))
    return data
