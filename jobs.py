import traceback
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
from db import query, start_run, finish_run, get_settings
import crawler
import analysis
import brief
import audit

# gave tzlocal error on my machine without timezone, so setting it here
scheduler = BackgroundScheduler(timezone="Asia/Kolkata")


def weekly_brief_job(company_id, trigger="scheduled"):
    run_id = start_run(company_id, "weekly_brief", trigger)
    try:
        new, n_src, failed = crawler.crawl_company(company_id, run_id)
        analysed = analysis.analyse_new_records(company_id)
        bid = brief.generate_brief(company_id, run_id)
        msg = f"checked {n_src} sources ({failed} failed), {new} new records, {analysed} analysed, brief #{bid} created"
        finish_run(run_id, "success", msg)
        return bid
    except Exception as e:
        traceback.print_exc()
        finish_run(run_id, "failed", str(e))
        return None


def crawl_only_job(company_id, trigger="scheduled"):
    run_id = start_run(company_id, "crawl", trigger)
    try:
        new, n_src, failed = crawler.crawl_company(company_id, run_id)
        analysed = analysis.analyse_new_records(company_id)
        finish_run(run_id, "success", f"checked {n_src} sources ({failed} failed), {new} new, {analysed} analysed")
    except Exception as e:
        traceback.print_exc()
        finish_run(run_id, "failed", str(e))


def monthly_audit_job(company_id, trigger="scheduled"):
    run_id = start_run(company_id, "monthly_audit", trigger)
    try:
        aid, rep = audit.monthly_audit(company_id, run_id)
        msg = f"audit #{aid}: {len(rep['dead'])} dead, {len(rep['inactive'])} inactive, {len(rep['duplicates'])} duplicates, {len(rep['new_suggestions'])} new suggestions"
        finish_run(run_id, "success", msg)
        return aid
    except Exception as e:
        traceback.print_exc()
        finish_run(run_id, "failed", str(e))
        return None


def job_listener(event):
    # if scheduler itself misses a job (eg laptop was sleeping) log it so dashboard shows it
    try:
        jid = event.job_id  # like weekly_3
        cid = int(jid.split("_")[-1])
        rid = start_run(cid, jid.rsplit("_", 1)[0], "scheduled")
        if event.code == EVENT_JOB_MISSED:
            finish_run(rid, "failed", "Scheduled run was missed (app was not running at that time)")
        else:
            finish_run(rid, "failed", "Scheduler error: " + str(event.exception))
    except Exception as e:
        print("listener error", e)


DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def schedule_company(company_id):
    s = get_settings(company_id)
    hh, mm = (s["brief_time"] or "07:00").split(":")
    tz = s["timezone"] or "Asia/Kolkata"
    day = s["brief_day"] if s["brief_day"] in DAYS else "mon"

    scheduler.add_job(weekly_brief_job, CronTrigger(day_of_week=day, hour=int(hh), minute=int(mm), timezone=tz),
                      args=[company_id], id=f"weekly_{company_id}", replace_existing=True, misfire_grace_time=3600)
    scheduler.add_job(monthly_audit_job, CronTrigger(day=int(s["audit_day"] or 1), hour=3, minute=0, timezone=tz),
                      args=[company_id], id=f"monthly_{company_id}", replace_existing=True, misfire_grace_time=3600 * 6)

    # extra crawling between briefs, if user wants daily monitoring
    if s["monitor_freq"] == "daily":
        scheduler.add_job(crawl_only_job, CronTrigger(hour=6, minute=0, timezone=tz), args=[company_id],
                          id=f"crawl_{company_id}", replace_existing=True)
    else:
        try:
            scheduler.remove_job(f"crawl_{company_id}")
        except Exception:
            pass


def start_scheduler():
    # if app was stopped in middle of a run, that run stays "running" forever. mark them failed
    from db import execute
    execute("UPDATE runs SET status='failed', message='App was restarted while this was running', finished_at=started_at WHERE status='running'")
    scheduler.add_listener(job_listener, EVENT_JOB_ERROR | EVENT_JOB_MISSED)
    for c in query("SELECT id FROM companies"):
        schedule_company(c["id"])
    scheduler.start()
    print("scheduler started with", len(scheduler.get_jobs()), "jobs")


def get_jobs_info(company_id):
    out = []
    for j in scheduler.get_jobs():
        if j.id.endswith("_" + str(company_id)):
            nr = getattr(j, "next_run_time", None)  # not there if scheduler not started yet
            out.append({"id": j.id, "next_run": str(nr) if nr else "scheduler not running"})
    return out
