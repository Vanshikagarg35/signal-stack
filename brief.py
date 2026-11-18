import json
from datetime import datetime, timedelta
from db import query, execute, now, get_company
from ai import ask_ai_json

CAT_NAMES = {
    "customers": "Customer Signals",
    "competitors": "Competitor Intelligence",
    "market": "Market Intelligence",
    "internal": "Internal Business Intelligence",
}


def get_period_records(company_id, days=7):
    start = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    recs = query("""SELECT r.*, s.name as source_name FROM records r LEFT JOIN sources s ON r.source_id=s.id
                    WHERE r.company_id=? AND r.analysed=1 AND r.significant=1 AND r.is_duplicate=0 AND r.discovered_at>=?
                    ORDER BY r.score DESC""", (company_id, start))
    return recs, start


def rec_line(r):
    return (f"[R{r['id']}] ({r['category']}{', ' + r['competitor_name'] if r['competitor_name'] else ''}) score={r['score']} "
            f"type={r['signal_type']} verification={r['verification']} date={r['published_at'] or r['discovered_at']}\n"
            f"  what: {r['what_happened']}\n  why: {r['why_matters']}\n  interpretation: {r['interpretation']}\n"
            f"  action idea: {r['suggested_action']}\n" + (f"  customer said: \"{r['customer_quote']}\"\n" if r['customer_quote'] else ""))


def clean_ids(ids, valid):
    out = []
    for i in ids or []:
        s = str(i).replace("R", "").strip()
        if s.isdigit() and int(s) in valid:
            out.append(int(s))
    return out


def generate_brief(company_id, run_id=None, days=7):
    company = get_company(company_id)
    recs, start = get_period_records(company_id, days)

    by_cat = {c: [] for c in CAT_NAMES}
    for r in recs:
        if r["category"] in by_cat and len(by_cat[r["category"]]) < 8:
            by_cat[r["category"]].append(r)

    used = []
    txt = ""
    for c, lst in by_cat.items():
        txt += f"\n=== {c.upper()} ({len(lst)} signals) ===\n"
        if not lst:
            txt += "(no significant signals this week)\n"
        for r in lst:
            txt += rec_line(r)
            used.append(r)
    valid = set(r["id"] for r in used)
    rec_map = {r["id"]: r for r in used}

    if not used:
        data = {"executive_summary": [], "note": "No significant developments found in this period."}
    else:
        prompt = f"""Write the Monday Morning Intelligence Brief for the founder/CEO of {company['name']}.
Use ONLY the signals below. Every point must cite signal ids like ["R12"]. Do NOT add any news that is not in the signals.
Separate facts (what happened) from your interpretation. Be specific to {company['name']}, no generic advice like "monitor the market" or "improve marketing".

SIGNALS:
{txt}

JSON format:
{{
 "executive_summary": [{{"point": "", "ids": []}}],   (top 5 most important, fewer if less signals)
 "customers": [{{"headline": "", "evidence": "", "why_matters": "", "ids": []}}],
 "competitors": [{{"competitor": "", "what_changed": "", "evidence": "", "why_matters": "", "implication": "", "ids": []}}],
 "market": [{{"headline": "", "evidence": "", "why_matters": "", "opportunity_or_threat": "", "ids": []}}],
 "internal": [{{"headline": "", "evidence": "", "why_matters": "", "ids": []}}],
 "opportunities": [{{"title": "", "evidence": "", "impact": "", "next_step": "", "priority": "high/medium/low", "ids": []}}],
 "risks": [{{"title": "", "impact": "", "urgency": "high/medium/low", "ids": []}}],
 "actions": [{{"action": "", "reason": "", "owner": "eg Founder / Marketing / Sales / Product", "priority": "P1/P2/P3", "ids": []}}],
 "watch": [{{"item": "", "why": "", "ids": []}}]
}}
Give at least 3 opportunities ONLY if the signals support it. If not, give less. Leave a section empty [] if no signal."""
        data = ask_ai_json(prompt)

    # remove anything that does not point to a real record
    for key in ["executive_summary", "customers", "competitors", "market", "internal", "opportunities", "risks", "actions", "watch"]:
        good = []
        for item in data.get(key, []) or []:
            item["ids"] = clean_ids(item.get("ids"), valid)
            if item["ids"]:
                good.append(item)
            else:
                print("dropped item without evidence:", item)
        data[key] = good

    cited = []
    for key in data:
        if isinstance(data[key], list):
            for item in data[key]:
                for i in item.get("ids", []):
                    if i not in cited:
                        cited.append(i)

    appendix = []
    for i in cited:
        r = rec_map[i]
        appendix.append({
            "id": i, "source": r["source_name"] or "internal", "url": r["url"], "title": r["title"],
            "published": r["published_at"] or "unknown", "discovered": r["discovered_at"],
            "snippet": (r["customer_quote"] or r["snippet"] or "")[:250], "verification": r["verification"],
            "evidence_strength": r["evidence_strength"], "source_reliability": r["source_reliability"]
        })
    data["appendix"] = appendix
    data["counts"] = {c: len(v) for c, v in by_cat.items()}
    data["total_records_checked"] = query("SELECT COUNT(*) c FROM records WHERE company_id=? AND discovered_at>=?", (company_id, start), one=True)["c"]

    md = to_markdown(company, data, start)
    bid = execute("INSERT INTO briefs (company_id, run_id, created_at, period_start, period_end, brief_json, brief_md) VALUES (?,?,?,?,?,?,?)",
                  (company_id, run_id, now(), start, now(), json.dumps(data), md))
    for a in data.get("actions", []):
        execute("INSERT INTO actions (brief_id, company_id, action, reason, owner, priority) VALUES (?,?,?,?,?,?)",
                (bid, company_id, a.get("action"), a.get("reason"), a.get("owner"), a.get("priority")))
    return bid


def refs(ids):
    return " " + " ".join(f"[R{i}]" for i in ids)


def to_markdown(company, d, start):
    m = f"# Monday Morning Brief - {company['name']}\n"
    m += f"Period: {start[:10]} to {now()[:10]} | Records checked: {d.get('total_records_checked', 0)}\n\n"

    m += "## 1. Executive Summary\n"
    if d.get("executive_summary"):
        for i, p in enumerate(d["executive_summary"][:5], 1):
            m += f"{i}. {p.get('point')}{refs(p['ids'])}\n"
    else:
        m += "No significant developments this week.\n"

    sections = [
        ("customers", "2. Customer Signals"),
        ("competitors", "3. Competitor Intelligence"),
        ("market", "4. Market Intelligence"),
        ("internal", "5. Internal Business Intelligence"),
    ]
    for key, title in sections:
        m += f"\n## {title}\n"
        items = d.get(key, [])
        if not items:
            m += f"No meaningful development this week in this category.\n"
            continue
        for it in items:
            head = it.get("headline") or ((it.get("competitor") or "") + ": " + (it.get("what_changed") or ""))
            m += f"- **{head}**{refs(it['ids'])}\n"
            if it.get("evidence"):
                m += f"  - Evidence: {it['evidence']}\n"
            if it.get("why_matters"):
                m += f"  - Why it matters: {it['why_matters']}\n"
            if it.get("implication"):
                m += f"  - Implication: {it['implication']}\n"
            if it.get("opportunity_or_threat"):
                m += f"  - Type: {it['opportunity_or_threat']}\n"

    m += "\n## 6. Opportunities Identified\n"
    if not d.get("opportunities"):
        m += "No evidence-backed opportunities this week.\n"
    elif len(d["opportunities"]) < 3:
        m += f"_Only {len(d['opportunities'])} opportunity(s) are supported by evidence this week._\n"
    for o in d.get("opportunities", []):
        m += f"- **{o.get('title')}** (priority: {o.get('priority')}){refs(o['ids'])}\n  - Evidence: {o.get('evidence')}\n  - Impact: {o.get('impact')}\n  - Next step: {o.get('next_step')}\n"

    m += "\n## 7. Risks & Threats\n"
    if not d.get("risks"):
        m += "No significant risks identified this week.\n"
    for r in d.get("risks", []):
        m += f"- **{r.get('title')}** (urgency: {r.get('urgency')}){refs(r['ids'])}\n  - Possible impact: {r.get('impact')}\n"

    m += "\n## 8. Recommended Actions for This Week\n"
    if not d.get("actions"):
        m += "No actions recommended.\n"
    for a in d.get("actions", []):
        m += f"- [{a.get('priority')}] {a.get('action')} - owner: {a.get('owner')}{refs(a['ids'])}\n  - Reason: {a.get('reason')}\n"

    m += "\n## 9. What We Should Watch\n"
    if not d.get("watch"):
        m += "Nothing specific.\n"
    for w in d.get("watch", []):
        m += f"- {w.get('item')} - {w.get('why')}{refs(w['ids'])}\n"

    m += "\n## 10. Source Appendix\n"
    m += "| Ref | Source | Link | Published | Discovered | Evidence | Verification |\n|---|---|---|---|---|---|---|\n"
    for a in d.get("appendix", []):
        snip = (a["snippet"] or "").replace("|", " ").replace("\n", " ")
        m += f"| R{a['id']} | {a['source']} | {a['url']} | {a['published']} | {a['discovered']} | {snip} | {a['verification']} |\n"
    m += "\n_Verification: verified = primary/official source, reported = news report, unverified = social/community post. AI scores are not proof that an event is true._\n"
    return m
