import json
from datetime import datetime
from db import query, execute, get_company
from ai import ask_ai_json, as_list
from utils import similarity

BATCH = 6

# weights for final score (total 1). decided after trying few combinations on meetuniversity data
W_RELEVANCE = 0.25
W_IMPACT = 0.25
W_URGENCY = 0.15
W_CREDIBILITY = 0.15
W_RECENCY = 0.10
W_NOVELTY = 0.10

CRED_MAP = {"high": 9, "medium": 6, "low": 3}


def recency_score(published_at, discovered_at):
    d = published_at or discovered_at
    try:
        dt = datetime.strptime(d[:19], "%Y-%m-%d %H:%M:%S")
    except:
        try:
            dt = datetime.strptime(d[:10], "%Y-%m-%d")
        except:
            return 5
    days = (datetime.now() - dt).days
    if days <= 2:
        return 10
    elif days <= 7:
        return 8
    elif days <= 14:
        return 6
    elif days <= 30:
        return 4
    elif days <= 90:
        return 2
    return 1


def novelty_score(company_id, rec):
    old = query("SELECT title FROM records WHERE company_id=? AND id<? AND analysed=1 ORDER BY id DESC LIMIT 200",
                (company_id, rec["id"]))
    mx = 0
    for o in old:
        s = similarity(o["title"], rec["title"])
        if s > mx:
            mx = s
    return round(10 * (1 - mx), 1)


def fix_verification(ai_value, source):
    # AI cant decide alone that something is "verified". depends on source type
    stype = source["source_type"] if source else ""
    cred = source["credibility"] if source else "low"
    if ai_value == "verified" and cred == "high" and stype in ("rss", "webpage", "upload"):
        return "verified"     # official / first party source
    if stype == "reddit":
        return "unverified"   # social post, just customer opinion
    if ai_value in ("verified", "reported"):
        return "reported"     # news reports it, but we didnt confirm from primary source
    return "unverified"


def profile_text(company):
    p = json.loads(company["profile_json"] or "{}")
    keep = ["business_lines", "top_customer_segments", "customer_problems", "why_customers_choose_us", "competitors_named",
            "material_risks", "growth_priorities", "decisions_to_support", "geography"]
    out = {k: p.get(k) for k in keep}
    if company["context_notes"]:
        out["latest_context"] = company["context_notes"]
    return json.dumps(out)


def analyse_batch(company, recs):
    items = ""
    for r in recs:
        items += f"\n[ID {r['id']}] category={r['category']} competitor={r['competitor_name'] or '-'} date={r['published_at'] or 'unknown'}\nTITLE: {r['title']}\nTEXT: {(r['snippet'] or '')[:600]}\nURL: {r['url']}\n"

    prompt = f"""You are an intelligence analyst for {company['name']}.
Company profile: {profile_text(company)}

Analyse each collected item below. Many items will be general news that does NOT matter, mark them significant=false. Be strict.

ITEMS:
{items}

For each item return:
- id
- significant: true/false (does it materially matter for THIS company?)
- what_happened: 1 line, only facts from the text
- why_matters: why it matters for {company['name']} specifically (empty if not significant)
- business_area: which area is affected (eg. student acquisition, pricing, partnerships, compliance, product)
- signal_type: opportunity / threat / neutral
- verification: verified (official/primary source) / reported (news) / unverified (social, rumours)
- interpretation: your strategic interpretation, clearly an opinion
- suggested_action: what company should consider doing (specific, not generic)
- customer_quote: exact words of customer copied from TEXT if it is a customer post, else ""
- relevance: 0-10, impact: 0-10, urgency: 0-10
- evidence_strength: 0-10 (how much the TEXT actually supports what_happened)

JSON list of objects."""

    out = ask_ai_json(prompt)
    return as_list(out)


def analyse_new_records(company_id):
    company = get_company(company_id)
    recs = query("SELECT * FROM records WHERE company_id=? AND analysed=0 AND is_duplicate=0 AND category!='internal' ORDER BY id", (company_id,))
    done = 0
    last_error = None
    for i in range(0, len(recs), BATCH):
        batch = recs[i:i + BATCH]
        try:
            results = analyse_batch(company, batch)
        except Exception as e:
            print("analysis failed for batch", e)
            last_error = str(e)
            continue
        by_id = {}
        for r in results:
            try:
                by_id[int(r.get("id"))] = r
            except:
                pass
        for rec in batch:
            r = by_id.get(rec["id"])
            if not r:
                continue
            save_analysis(company_id, rec, r)
            done += 1
    if recs and done == 0 and last_error:
        raise Exception("analysis failed: " + last_error[:400])
    return done


def num(x):
    try:
        v = float(x)
        return max(0, min(10, v))
    except:
        return 0


def txt(x):
    # sometimes model sends a list instead of string (eg suggested_action), sqlite cant save list
    if isinstance(x, list):
        return "; ".join(str(i) for i in x)
    if x is None:
        return None
    return str(x)


def save_analysis(company_id, rec, r):
    for k in ["what_happened", "why_matters", "business_area", "signal_type", "verification", "interpretation", "suggested_action", "customer_quote"]:
        r[k] = txt(r.get(k))
    source = query("SELECT * FROM sources WHERE id=?", (rec["source_id"],), one=True)
    verification = fix_verification(r.get("verification", ""), source)
    rel = num(r.get("relevance"))
    imp = num(r.get("impact"))
    urg = num(r.get("urgency"))
    ev = num(r.get("evidence_strength"))
    cred = CRED_MAP.get(source["credibility"] if source else "low", 3)
    rec_s = recency_score(rec["published_at"], rec["discovered_at"])
    nov = novelty_score(company_id, rec)

    # quote must be really in the text, otherwise its made up
    quote = r.get("customer_quote") or ""
    if quote and quote.lower()[:60] not in (rec["snippet"] or "").lower() + " " + rec["title"].lower():
        quote = ""

    score = W_RELEVANCE * rel + W_IMPACT * imp + W_URGENCY * urg + W_CREDIBILITY * cred + W_RECENCY * rec_s + W_NOVELTY * nov
    if ev < 4:
        score = score * 0.7   # weak evidence, push it down
    if not r.get("significant"):
        score = score * 0.5

    reasons = []
    if rel >= 7: reasons.append("highly relevant to the business")
    if imp >= 7: reasons.append("high business impact")
    if urg >= 7: reasons.append("needs attention soon")
    if cred >= 9: reasons.append("credible / official source")
    if cred <= 3: reasons.append("low credibility source (social/community)")
    if rec_s >= 8: reasons.append("published recently")
    if nov >= 8: reasons.append("new topic, not seen before")
    if nov < 4: reasons.append("similar to earlier signals")
    if ev < 4: reasons.append("weak evidence in text")
    rank_reason = ", ".join(reasons) if reasons else "average on all factors"

    execute("""UPDATE records SET analysed=1, significant=?, what_happened=?, why_matters=?, business_area=?, signal_type=?,
               verification=?, interpretation=?, suggested_action=?, customer_quote=?, relevance=?, impact=?, urgency=?,
               source_reliability=?, evidence_strength=?, recency=?, novelty=?, score=?, rank_reason=? WHERE id=?""",
            (1 if r.get("significant") else 0, r.get("what_happened"), r.get("why_matters"), r.get("business_area"),
             r.get("signal_type", "neutral"), verification, r.get("interpretation"), r.get("suggested_action"), quote,
             rel, imp, urg, cred, ev, rec_s, nov, round(score, 2), rank_reason, rec["id"]))


# ---------------- internal uploads -----------------

def read_upload(path, ext):
    ext = ext.lower()
    if ext == "csv":
        import pandas as pd
        df = pd.read_csv(path)
        return df.to_csv(index=False)
    if ext in ("xlsx", "xls"):
        import pandas as pd
        sheets = pd.read_excel(path, sheet_name=None)
        t = ""
        for name, df in sheets.items():
            t += "Sheet: " + name + "\n" + df.to_csv(index=False) + "\n"
        return t
    if ext == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        return "\n".join([(p.extract_text() or "") for p in reader.pages])
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def analyse_upload(company_id, upload_id):
    company = get_company(company_id)
    up = query("SELECT * FROM uploads WHERE id=?", (upload_id,), one=True)
    src = query("SELECT * FROM sources WHERE company_id=? AND category='internal'", (company_id,), one=True)
    text = up["text_content"] or ""
    chunks = [text[i:i + 12000] for i in range(0, min(len(text), 48000), 12000)]  # max 4 chunks for free tier
    total = 0
    errors = []
    for ch in chunks:
        prompt = f"""You are analysing an internal document of {company['name']} (type: {up['doc_kind']}, file: {up['filename']}).
Company profile: {profile_text(company)}

DOCUMENT:
{ch}

Find recurring customer objections, lost-deal reasons, product requests, sales patterns, operational issues and emerging risks.
Only use what is in the document. Count how often something appears if you can.

JSON list: [{{"type": "objection/lost_deal/product_request/sales_pattern/operational_issue/risk", "title": "short title",
"what_happened": "what the document shows", "evidence": "exact short quote from document", "frequency": "eg 4 of 20 rows or unknown",
"why_matters": "", "signal_type": "opportunity/threat/neutral", "suggested_action": "", "relevance": 0-10, "impact": 0-10, "urgency": 0-10}}]"""
        try:
            items = as_list(ask_ai_json(prompt))
        except Exception as e:
            print("upload analysis error", e)
            errors.append(str(e)[:300])
            continue
        print("upload chunk gave", len(items), "items")
        for it in items:
            ev = it.get("evidence", "")
            ev_ok = ev and ev.lower()[:40] in ch.lower()
            rid = execute("""INSERT INTO records (company_id, source_id, category, title, url, snippet, published_at, discovered_at,
                    competitor_name, analysed, significant, what_happened, why_matters, business_area, signal_type, verification,
                    interpretation, suggested_action, customer_quote, relevance, impact, urgency, source_reliability, evidence_strength,
                    recency, novelty, score, rank_reason)
                    VALUES (?,?,?,?,?,?,?,datetime('now','localtime'),NULL,1,1,?,?,?,?,?,?,?,?,?,?,?,?,?,10,8,0,?)""",
                    (company_id, src["id"] if src else None, "internal", "[" + it.get("type", "") + "] " + it.get("title", ""),
                     "upload://" + up["filename"], ev + " | frequency: " + str(it.get("frequency", "")), up["uploaded_at"],
                     it.get("what_happened"), it.get("why_matters"), it.get("type"), it.get("signal_type", "neutral"),
                     "verified" if ev_ok else "unverified", "Based on internal file " + up["filename"], it.get("suggested_action"),
                     ev if ev_ok else "", num(it.get("relevance")), num(it.get("impact")), num(it.get("urgency")), 9,
                     8 if ev_ok else 3, "internal data, " + ("quote found in file" if ev_ok else "quote not found in file")))
            rel, imp, urg = num(it.get("relevance")), num(it.get("impact")), num(it.get("urgency"))
            sc = W_RELEVANCE * rel + W_IMPACT * imp + W_URGENCY * urg + W_CREDIBILITY * 9 + W_RECENCY * 10 + W_NOVELTY * 8
            if not ev_ok:
                sc = sc * 0.7
            execute("UPDATE records SET score=? WHERE id=?", (round(sc, 2), rid))
            total += 1
    if errors and total == 0:
        raise Exception("upload analysis failed: " + " | ".join(errors))
    execute("UPDATE uploads SET analysed=1 WHERE id=?", (upload_id,))
    return total
