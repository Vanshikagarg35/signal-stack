import os
import json
import threading
import markdown
from flask import Flask, render_template, request, redirect, url_for, flash, Response, abort
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

load_dotenv()

from db import init_db, query, execute, now, get_company, get_settings, start_run, finish_run
import research
import interview
import signal_stack
import analysis
import jobs

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret-123")
UPLOAD_FOLDER = "uploads"
ALLOWED = {"csv", "xlsx", "xls", "pdf", "txt"}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

init_db()


def run_bg(fn, *args):
    # crawling takes few minutes so running in thread, otherwise browser times out
    t = threading.Thread(target=fn, args=args)
    t.daemon = True
    t.start()


def is_running(company_id, job_type=None):
    if job_type:
        r = query("SELECT id FROM runs WHERE company_id=? AND status='running' AND job_type=?", (company_id, job_type), one=True)
    else:
        r = query("SELECT id FROM runs WHERE company_id=? AND status='running'", (company_id,), one=True)
    return r is not None


def company_or_404(cid):
    c = get_company(cid)
    if not c:
        abort(404)
    return c


@app.context_processor
def inject():
    return {"all_companies": query("SELECT id, name FROM companies ORDER BY id")}


@app.template_filter("fromjson")
def fromjson(s):
    try:
        return json.loads(s) if s else {}
    except:
        return {}


@app.template_filter("md")
def md_filter(s):
    return markdown.markdown(s or "", extensions=["tables"])


# ------------- company setup ----------------

@app.route("/")
def index():
    companies = query("SELECT * FROM companies ORDER BY id DESC")
    return render_template("index.html", companies=companies)


def research_task(cid, name, website):
    run_id = start_run(cid, "research", "manual")
    try:
        d = research.research_company(cid, name, website)
        finish_run(run_id, "success", f"{len(d.get('pages_crawled', []))} pages crawled, {len(d.get('verified_facts', []))} verified facts")
    except Exception as e:
        print("research failed", e)
        finish_run(run_id, "failed", str(e))


@app.route("/company/new", methods=["POST"])
def new_company():
    name = request.form.get("name", "").strip()
    website = request.form.get("website", "").strip()
    if not name or not website:
        flash("Name and website both are required", "danger")
        return redirect(url_for("index"))
    if not website.startswith("http"):
        website = "https://" + website
    cid = execute("INSERT INTO companies (name, website, created_at) VALUES (?,?,?)", (name, website, now()))
    get_settings(cid)
    jobs.schedule_company(cid)
    run_bg(research_task, cid, name, website)
    flash("Company added. Research started, refresh after a minute.", "success")
    return redirect(url_for("company_home", cid=cid))


@app.route("/company/<int:cid>")
def company_home(cid):
    c = company_or_404(cid)
    res = json.loads(c["research_json"]) if c["research_json"] else None
    stats = {
        "questions": interview.main_count(cid),
        "sources": query("SELECT COUNT(*) c FROM sources WHERE company_id=? AND status='approved'", (cid,), one=True)["c"],
        "suggested": query("SELECT COUNT(*) c FROM sources WHERE company_id=? AND status='suggested'", (cid,), one=True)["c"],
        "competitors": query("SELECT COUNT(*) c FROM competitors WHERE company_id=? AND status='active'", (cid,), one=True)["c"],
        "records": query("SELECT COUNT(*) c FROM records WHERE company_id=?", (cid,), one=True)["c"],
        "briefs": query("SELECT COUNT(*) c FROM briefs WHERE company_id=?", (cid,), one=True)["c"],
    }
    last_run = query("SELECT * FROM runs WHERE company_id=? ORDER BY id DESC LIMIT 1", (cid,), one=True)
    failed = query("SELECT * FROM runs WHERE company_id=? AND status='failed' ORDER BY id DESC LIMIT 3", (cid,))
    return render_template("company.html", c=c, res=res, stats=stats, last_run=last_run, failed=failed,
                           running=is_running(cid))


@app.route("/company/<int:cid>/research", methods=["POST"])
def rerun_research(cid):
    c = company_or_404(cid)
    if is_running(cid, "research"):
        flash("Research already running", "warning")
    else:
        run_bg(research_task, cid, c["name"], c["website"])
        flash("Research started again", "info")
    return redirect(url_for("company_home", cid=cid))


# ------------- interview ----------------

@app.route("/company/<int:cid>/interview", methods=["GET", "POST"])
def interview_page(cid):
    c = company_or_404(cid)
    if not c["research_json"]:
        flash("Wait for initial research to finish first", "warning")
        return redirect(url_for("company_home", cid=cid))

    if request.method == "POST":
        qid = request.form.get("qid")
        if request.form.get("action") == "skip":
            interview.save_answer(qid, None, skip=True)
        else:
            ans = request.form.get("answer", "").strip()
            if not ans:
                flash("Please write an answer or click skip", "warning")
                return redirect(url_for("interview_page", cid=cid))
            interview.save_answer(qid, ans)
        return redirect(url_for("interview_page", cid=cid))

    error = None
    q = None
    try:
        q = interview.next_question(cid)
    except Exception as e:
        error = str(e)
    if q is None and not error and not c["interview_done"]:
        try:
            interview.build_profile(cid)
            flash("Interview complete! Profile created.", "success")
            return redirect(url_for("profile_page", cid=cid))
        except Exception as e:
            error = "Profile build failed: " + str(e)
    qa = interview.get_qa(cid)
    return render_template("interview.html", c=c, q=q, qa=qa, done=interview.main_count(cid),
                           total=interview.TOTAL_QUESTIONS, error=error)


@app.route("/company/<int:cid>/interview/<int:qid>/edit", methods=["POST"])
def edit_answer(cid, qid):
    ans = request.form.get("answer", "").strip()
    interview.save_answer(qid, ans, skip=(ans == ""))
    if request.form.get("rebuild"):
        try:
            interview.build_profile(cid)
            flash("Answer updated and profile rebuilt", "success")
        except Exception as e:
            flash("Answer saved but profile rebuild failed: " + str(e), "danger")
    else:
        flash("Answer updated", "success")
    return redirect(url_for("profile_page", cid=cid))


# ------------- profile ----------------

@app.route("/company/<int:cid>/profile", methods=["GET", "POST"])
def profile_page(cid):
    c = company_or_404(cid)
    profile = json.loads(c["profile_json"] or "{}")
    if request.method == "POST":
        for k in list(profile.keys()):
            if k in request.form:
                lines = [l.strip() for l in request.form[k].split("\n") if l.strip()]
                profile[k] = lines
        execute("UPDATE companies SET profile_json=? WHERE id=?", (json.dumps(profile), cid))
        flash("Profile saved", "success")
        return redirect(url_for("profile_page", cid=cid))
    qa = interview.get_qa(cid)
    changes = query("SELECT * FROM stack_changes WHERE company_id=? ORDER BY id DESC", (cid,))
    return render_template("profile.html", c=c, profile=profile, qa=qa, changes=changes,
                           running=is_running(cid, "context_change"))


def context_task(cid, text):
    run_id = start_run(cid, "context_change", "manual")
    try:
        d = signal_stack.reassess_stack(cid, text)
        try:
            interview.build_profile(cid)
        except Exception as e:
            print("profile rebuild failed", e)
        finish_run(run_id, "success", d.get("summary", "")[:500])
    except Exception as e:
        finish_run(run_id, "failed", str(e))


@app.route("/company/<int:cid>/context", methods=["POST"])
def change_context(cid):
    company_or_404(cid)
    text = request.form.get("context", "").strip()
    if len(text) < 15:
        flash("Write a bit more about what changed", "warning")
    else:
        run_bg(context_task, cid, text)
        flash("Re-assessing signal stack with new context. Check back in a minute.", "info")
    return redirect(url_for("profile_page", cid=cid))


# ------------- signal stack / sources ----------------

def build_task(cid):
    run_id = start_run(cid, "build_stack", "manual")
    try:
        n1, n2 = signal_stack.build_stack(cid)
        finish_run(run_id, "success", f"{n1} competitors and {n2} sources discovered")
    except Exception as e:
        finish_run(run_id, "failed", str(e))


@app.route("/company/<int:cid>/stack")
def stack_page(cid):
    c = company_or_404(cid)
    data = {}
    for cat in signal_stack.CATEGORIES:
        data[cat] = query("SELECT * FROM sources WHERE company_id=? AND category=? AND status IN ('approved','suggested','flagged') ORDER BY status, id", (cid, cat))
    comps = query("SELECT * FROM competitors WHERE company_id=? ORDER BY status, id", (cid,))
    return render_template("stack.html", c=c, data=data, comps=comps, running=is_running(cid, "build_stack"))


@app.route("/company/<int:cid>/stack/build", methods=["POST"])
def build_stack(cid):
    c = company_or_404(cid)
    if not c["interview_done"]:
        flash("Complete the interview first, stack is built from interview answers", "warning")
        return redirect(url_for("stack_page", cid=cid))
    if not is_running(cid, "build_stack"):
        run_bg(build_task, cid)
        flash("Building signal stack... this takes 2-4 min (lot of searches)", "info")
    return redirect(url_for("stack_page", cid=cid))


@app.route("/company/<int:cid>/sources")
def sources_page(cid):
    c = company_or_404(cid)
    status = request.args.get("status", "")
    sql = """SELECT s.*, (SELECT COUNT(*) FROM records r WHERE r.source_id=s.id) as rec_count,
             (SELECT COUNT(*) FROM records r WHERE r.source_id=s.id AND r.is_duplicate=1) as dup_count
             FROM sources s WHERE company_id=?"""
    params = [cid]
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY category, id"
    sources = query(sql, params)
    comps = query("SELECT * FROM competitors WHERE company_id=? AND status='active'", (cid,))
    return render_template("sources.html", c=c, sources=sources, comps=comps, status=status)


@app.route("/company/<int:cid>/sources/add", methods=["POST"])
def add_source(cid):
    f = request.form
    url = f.get("url", "").strip()
    if not url.startswith("http"):
        flash("URL must start with http", "danger")
        return redirect(url_for("sources_page", cid=cid))
    comp = f.get("competitor_id") or None
    sid = signal_stack.add_source(cid, f.get("category"), f.get("name") or url, url, signal_stack.guess_type(url),
                                  f.get("reason") or "Added manually by user", f.get("credibility", "medium"),
                                  comp, added_by="user", status="approved")
    if sid:
        flash("Source added", "success")
    else:
        flash("This source already exists", "warning")
    return redirect(url_for("sources_page", cid=cid))


@app.route("/company/<int:cid>/sources/<int:sid>/<action>", methods=["POST"])
def source_action(cid, sid, action):
    if action == "approve":
        execute("UPDATE sources SET status='approved', flag_reason=NULL WHERE id=? AND company_id=?", (sid, cid))
    elif action == "remove":
        execute("UPDATE sources SET status='removed' WHERE id=? AND company_id=?", (sid, cid))
    elif action == "restore":
        execute("UPDATE sources SET status='suggested' WHERE id=? AND company_id=?", (sid, cid))
    elif action == "crawl":
        s = query("SELECT * FROM sources WHERE id=?", (sid,), one=True)
        from crawler import crawl_source
        n = crawl_source(s)
        flash(f"Crawled, {n} new items", "info")
    return redirect(request.referrer or url_for("sources_page", cid=cid))


@app.route("/company/<int:cid>/sources/approve_all", methods=["POST"])
def approve_all(cid):
    execute("UPDATE sources SET status='approved' WHERE company_id=? AND status='suggested'", (cid,))
    flash("All suggested sources approved", "success")
    return redirect(url_for("sources_page", cid=cid))


@app.route("/company/<int:cid>/sources/<int:sid>")
def source_detail(cid, sid):
    c = company_or_404(cid)
    s = query("SELECT * FROM sources WHERE id=? AND company_id=?", (sid, cid), one=True)
    if not s:
        abort(404)
    logs = query("SELECT * FROM crawl_log WHERE source_id=? ORDER BY id DESC LIMIT 50", (sid,))
    recs = query("SELECT * FROM records WHERE source_id=? ORDER BY id DESC LIMIT 100", (sid,))
    return render_template("source_detail.html", c=c, s=s, logs=logs, recs=recs)


@app.route("/company/<int:cid>/competitors/<int:compid>/toggle", methods=["POST"])
def toggle_comp(cid, compid):
    comp = query("SELECT * FROM competitors WHERE id=?", (compid,), one=True)
    new = "inactive" if comp["status"] == "active" else "active"
    execute("UPDATE competitors SET status=? WHERE id=?", (new, compid))
    return redirect(url_for("stack_page", cid=cid))


# ------------- internal uploads ----------------

def upload_task(cid, uid):
    run_id = start_run(cid, "internal_analysis", "manual")
    try:
        n = analysis.analyse_upload(cid, uid)
        finish_run(run_id, "success", f"{n} internal signals extracted")
    except Exception as e:
        finish_run(run_id, "failed", str(e))


@app.route("/company/<int:cid>/upload", methods=["GET", "POST"])
def upload_page(cid):
    c = company_or_404(cid)
    if request.method == "POST":
        f = request.files.get("file")
        if not f or f.filename == "":
            flash("No file selected", "danger")
            return redirect(url_for("upload_page", cid=cid))
        ext = f.filename.rsplit(".", 1)[-1].lower()
        if ext not in ALLOWED:
            flash("Only csv, xlsx, pdf, txt allowed", "danger")
            return redirect(url_for("upload_page", cid=cid))
        fname = str(cid) + "_" + secure_filename(f.filename)
        path = os.path.join(UPLOAD_FOLDER, fname)
        f.save(path)
        try:
            text = analysis.read_upload(path, ext)
        except Exception as e:
            flash("Could not read file: " + str(e), "danger")
            return redirect(url_for("upload_page", cid=cid))
        uid = execute("INSERT INTO uploads (company_id, filename, filetype, doc_kind, text_content, uploaded_at) VALUES (?,?,?,?,?,?)",
                      (cid, f.filename, ext, request.form.get("doc_kind", "other"), text, now()))
        run_bg(upload_task, cid, uid)
        flash("File uploaded, analysing in background", "success")
        return redirect(url_for("upload_page", cid=cid))
    ups = query("SELECT id, filename, filetype, doc_kind, analysed, uploaded_at, length(text_content) as size FROM uploads WHERE company_id=? ORDER BY id DESC", (cid,))
    return render_template("upload.html", c=c, ups=ups)


# ------------- feed ----------------

@app.route("/company/<int:cid>/feed")
def feed_page(cid):
    c = company_or_404(cid)
    a = request.args
    sql = "SELECT r.*, s.name as source_name FROM records r LEFT JOIN sources s ON r.source_id=s.id WHERE r.company_id=?"
    params = [cid]
    if a.get("category"):
        sql += " AND r.category=?"; params.append(a["category"])
    if a.get("competitor"):
        sql += " AND r.competitor_name=?"; params.append(a["competitor"])
    if a.get("date_from"):
        sql += " AND COALESCE(r.published_at, r.discovered_at)>=?"; params.append(a["date_from"])
    if a.get("date_to"):
        sql += " AND COALESCE(r.published_at, r.discovered_at)<=?"; params.append(a["date_to"] + " 23:59:59")
    if a.get("min_relevance"):
        sql += " AND r.relevance>=?"; params.append(float(a["min_relevance"]))
    if a.get("min_impact"):
        sql += " AND r.impact>=?"; params.append(float(a["min_impact"]))
    if a.get("verification"):
        sql += " AND r.verification=?"; params.append(a["verification"])
    if a.get("significant"):
        sql += " AND r.significant=1"
    if not a.get("show_dups"):
        sql += " AND r.is_duplicate=0"
    order = "r.score DESC" if a.get("sort") == "score" else "COALESCE(r.published_at, r.discovered_at) DESC"
    sql += " ORDER BY " + order + " LIMIT 300"
    recs = query(sql, params)
    comps = query("SELECT DISTINCT competitor_name FROM records WHERE company_id=? AND competitor_name IS NOT NULL", (cid,))
    pending = query("SELECT COUNT(*) c FROM records WHERE company_id=? AND analysed=0 AND is_duplicate=0", (cid,), one=True)["c"]
    return render_template("feed.html", c=c, recs=recs, comps=comps, args=a, pending=pending)


@app.route("/company/<int:cid>/analyse", methods=["POST"])
def analyse_now(cid):
    def t(cid):
        rid = start_run(cid, "analysis", "manual")
        try:
            n = analysis.analyse_new_records(cid)
            finish_run(rid, "success", f"{n} records analysed")
        except Exception as e:
            finish_run(rid, "failed", str(e))
    run_bg(t, cid)
    flash("Analysis started", "info")
    return redirect(url_for("feed_page", cid=cid))


# ------------- runs (manual triggers) ----------------

@app.route("/company/<int:cid>/run/<what>", methods=["POST"])
def manual_run(cid, what):
    company_or_404(cid)
    if is_running(cid, "weekly_brief") or is_running(cid, "crawl"):
        flash("A crawl / brief is already running. Wait for it to finish.", "warning")
        return redirect(request.referrer or url_for("company_home", cid=cid))
    if what == "brief":
        run_bg(jobs.weekly_brief_job, cid, "manual")
        flash("Brief generation started (crawl + analyse + brief). Takes few minutes.", "info")
    elif what == "crawl":
        run_bg(jobs.crawl_only_job, cid, "manual")
        flash("Crawl started", "info")
    elif what == "audit":
        run_bg(jobs.monthly_audit_job, cid, "manual")
        flash("Source audit started", "info")
    return redirect(url_for("runs_page", cid=cid))


@app.route("/company/<int:cid>/runs")
def runs_page(cid):
    c = company_or_404(cid)
    runs = query("SELECT * FROM runs WHERE company_id=? ORDER BY id DESC LIMIT 100", (cid,))
    audits = query("SELECT id, created_at, run_id FROM audits WHERE company_id=? ORDER BY id DESC", (cid,))
    return render_template("runs.html", c=c, runs=runs, audits=audits, jobs_info=jobs.get_jobs_info(cid))


@app.route("/company/<int:cid>/audit/<int:aid>")
def audit_page(cid, aid):
    c = company_or_404(cid)
    a = query("SELECT * FROM audits WHERE id=? AND company_id=?", (aid, cid), one=True)
    if not a:
        abort(404)
    return render_template("audit.html", c=c, a=a, rep=json.loads(a["report_json"]))


# ------------- briefs ----------------

@app.route("/company/<int:cid>/briefs")
def briefs_page(cid):
    c = company_or_404(cid)
    briefs = query("SELECT id, created_at, period_start, period_end FROM briefs WHERE company_id=? ORDER BY id DESC", (cid,))
    return render_template("briefs.html", c=c, briefs=briefs, running=is_running(cid, "weekly_brief"))


@app.route("/company/<int:cid>/brief/<int:bid>")
def brief_page(cid, bid):
    c = company_or_404(cid)
    b = query("SELECT * FROM briefs WHERE id=? AND company_id=?", (bid, cid), one=True)
    if not b:
        abort(404)
    acts = query("SELECT * FROM actions WHERE brief_id=?", (bid,))
    return render_template("brief.html", c=c, b=b, acts=acts)


@app.route("/company/<int:cid>/action/<int:aid>", methods=["POST"])
def update_action(cid, aid):
    execute("UPDATE actions SET status=?, owner=? WHERE id=? AND company_id=?",
            (request.form.get("status", "open"), request.form.get("owner", ""), aid, cid))
    return redirect(request.referrer)


@app.route("/company/<int:cid>/brief/<int:bid>/export/<fmt>")
def export_brief(cid, bid, fmt):
    c = company_or_404(cid)
    b = query("SELECT * FROM briefs WHERE id=? AND company_id=?", (bid, cid), one=True)
    if not b:
        abort(404)
    fname = c["name"].replace(" ", "_") + "_brief_" + b["created_at"][:10]
    if fmt == "md":
        return Response(b["brief_md"], mimetype="text/markdown",
                        headers={"Content-Disposition": f"attachment; filename={fname}.md"})
    # email ready html (inline css because email clients dont support <style> properly)
    body = markdown.markdown(b["brief_md"], extensions=["tables"])
    body = body.replace("<table>", '<table border="1" cellpadding="5" style="border-collapse:collapse;font-size:12px">')
    html = f'<html><body style="font-family:Arial,sans-serif;max-width:800px;margin:auto;color:#222">{body}</body></html>'
    return Response(html, mimetype="text/html", headers={"Content-Disposition": f"attachment; filename={fname}.html"})


# ------------- settings ----------------

@app.route("/company/<int:cid>/settings", methods=["GET", "POST"])
def settings_page(cid):
    c = company_or_404(cid)
    s = get_settings(cid)
    if request.method == "POST":
        f = request.form
        execute("""UPDATE settings SET brief_day=?, brief_time=?, timezone=?, monitor_freq=?, source_refresh_days=?, audit_day=?, email_to=?
                   WHERE company_id=?""",
                (f.get("brief_day"), f.get("brief_time"), f.get("timezone"), f.get("monitor_freq"),
                 int(f.get("source_refresh_days") or 30), int(f.get("audit_day") or 1), f.get("email_to"), cid))
        if f.get("name") and f.get("website"):
            execute("UPDATE companies SET name=?, website=? WHERE id=?", (f["name"], f["website"], cid))
        try:
            jobs.schedule_company(cid)
            flash("Settings saved and schedule updated", "success")
        except Exception as e:
            flash("Saved but schedule error: " + str(e), "danger")
        return redirect(url_for("settings_page", cid=cid))
    return render_template("settings.html", c=c, s=s, jobs_info=jobs.get_jobs_info(cid))


if __name__ == "__main__":
    # use_reloader=False otherwise scheduler starts 2 times in debug mode (took me long to figure this out)
    jobs.start_scheduler()
    app.run(debug=os.getenv("FLASK_DEBUG") == "1", use_reloader=False, port=int(os.getenv("PORT", 5000)), host="0.0.0.0")
