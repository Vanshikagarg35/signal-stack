import json
from datetime import datetime, timedelta
from db import query, execute, now, get_settings
from utils import check_alive, normalize_url, get_domain
import signal_stack


def monthly_audit(company_id, run_id=None, discover_new=True):
    sources = query("SELECT * FROM sources WHERE company_id=? AND status='approved' AND source_type!='upload'", (company_id,))
    report = {"dead": [], "inactive": [], "duplicates": [], "low_relevance": [], "new_suggestions": [],
              "recommend_remove": [], "recommend_add": [], "checked": len(sources), "date": now()}

    days = get_settings(company_id)["source_refresh_days"] or 30
    month_ago = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

    seen = {}
    for s in sources:
        # 1. dead urls
        if s["source_type"] in ("rss", "webpage"):
            st = check_alive(s["url"])
            if st != 200:
                report["dead"].append({"id": s["id"], "name": s["name"], "url": s["url"], "status": st})
                execute("UPDATE sources SET health='dead' WHERE id=?", (s["id"],))
                report["recommend_remove"].append({"id": s["id"], "name": s["name"], "reason": f"URL returns {st}"})
                continue

        # 2. duplicates (same url or same feed)
        n = normalize_url(s["url"])
        if n in seen:
            report["duplicates"].append({"id": s["id"], "name": s["name"], "duplicate_of": seen[n]})
            report["recommend_remove"].append({"id": s["id"], "name": s["name"], "reason": "duplicate of source #" + str(seen[n])})
        else:
            seen[n] = s["id"]

        # 3. inactive - nothing new in X days (from settings)
        if s["created_at"] and s["created_at"] < month_ago:
            if not s["last_new_item"] or s["last_new_item"] < month_ago:
                report["inactive"].append({"id": s["id"], "name": s["name"], "last_new_item": s["last_new_item"]})
                execute("UPDATE sources SET health='inactive' WHERE id=?", (s["id"],))

        # 4. declining relevance - compare avg relevance of last month vs before
        recent = query("SELECT AVG(relevance) a, COUNT(*) c, SUM(significant) sig FROM records WHERE source_id=? AND analysed=1 AND discovered_at>=?", (s["id"], month_ago), one=True)
        older = query("SELECT AVG(relevance) a, COUNT(*) c FROM records WHERE source_id=? AND analysed=1 AND discovered_at<?", (s["id"], month_ago), one=True)
        if recent["c"] and recent["c"] >= 3:
            if (recent["sig"] or 0) == 0 or (recent["a"] or 0) < 3:
                report["low_relevance"].append({"id": s["id"], "name": s["name"], "avg_relevance": round(recent["a"] or 0, 1),
                                                "significant": recent["sig"] or 0, "items": recent["c"]})
                report["recommend_remove"].append({"id": s["id"], "name": s["name"], "reason": "no significant signals / low relevance in last 30 days"})
            elif older["c"] and older["a"] and recent["a"] < older["a"] - 2:
                report["low_relevance"].append({"id": s["id"], "name": s["name"], "avg_relevance": round(recent["a"], 1),
                                                "before": round(older["a"], 1), "items": recent["c"]})

    # 5. new sources - run discovery again, new ones come as 'suggested'
    if discover_new:
        before = set(r["id"] for r in query("SELECT id FROM sources WHERE company_id=?", (company_id,)))
        try:
            signal_stack.discover_sources(company_id)
        except Exception as e:
            print("discovery in audit failed", e)
            report["discovery_error"] = str(e)
        for s in query("SELECT * FROM sources WHERE company_id=? AND status='suggested'", (company_id,)):
            if s["id"] not in before:
                report["new_suggestions"].append({"id": s["id"], "name": s["name"], "url": s["url"], "reason": s["reason"]})
                report["recommend_add"].append({"id": s["id"], "name": s["name"], "reason": s["reason"]})

    aid = execute("INSERT INTO audits (company_id, run_id, created_at, report_json) VALUES (?,?,?,?)",
                  (company_id, run_id, now(), json.dumps(report)))
    return aid, report
