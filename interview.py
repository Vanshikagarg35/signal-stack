import json
from db import query, execute, now, get_company
from ai import ask_ai_json
from utils import similarity

TOTAL_QUESTIONS = 10
MAX_FOLLOWUPS = 3

AREAS = """- primary business lines and revenue streams
- highest value customer segments
- current customer problems / unmet needs
- why customers choose them over alternatives
- important competitors or substitutes
- major industry / market changes
- developments that could materially affect the business
- growth priorities for next 6-12 months
- internal business info (crm, sales calls, support) that should influence decisions
- decisions the intelligence system should help the founder make"""


def get_qa(company_id):
    return query("SELECT * FROM interview WHERE company_id=? ORDER BY id", (company_id,))


def main_count(company_id):
    r = query("SELECT COUNT(*) c FROM interview WHERE company_id=? AND is_followup=0 AND (answer IS NOT NULL OR skipped=1)", (company_id,), one=True)
    return r["c"]


def pending_question(company_id):
    return query("SELECT * FROM interview WHERE company_id=? AND answer IS NULL AND skipped=0 ORDER BY id DESC LIMIT 1", (company_id,), one=True)


def next_question(company_id):
    # if a question is already waiting for answer just return that
    p = pending_question(company_id)
    if p:
        return p
    if main_count(company_id) >= TOTAL_QUESTIONS:
        return None

    company = get_company(company_id)
    research = json.loads(company["research_json"] or "{}")
    qa = get_qa(company_id)
    history = ""
    followups = 0
    last_was_followup = False
    for row in qa:
        ans = "(skipped - confidential)" if row["skipped"] else row["answer"]
        history += f"Q{row['q_no']}: {row['question']}\nA: {ans}\n"
        if row["is_followup"]:
            followups += 1
        last_was_followup = bool(row["is_followup"])

    allow_followup = followups < MAX_FOLLOWUPS and not last_was_followup and len(qa) > 0
    done = main_count(company_id)

    prompt = f"""You are interviewing the founder of {company['name']} ({company['website']}) to set up a business intelligence system.

What we know from research:
Summary: {research.get('summary')}
Industry: {research.get('industry')}
Products: {research.get('products_services')}
Segments: {research.get('customer_segments')}
Assumptions to confirm: {research.get('assumptions')}
Open questions: {research.get('open_questions')}

Areas to cover (examples, not fixed list):
{AREAS}

Interview so far:
{history if history else '(nothing yet, this is first question)'}

Main questions done: {done} of {TOTAL_QUESTIONS}.
{"You MAY ask a short follow-up on the last answer if it was vague or interesting. Otherwise ask the next main question." if allow_followup else "Ask the next MAIN question (no follow-up)."}

Rules:
- ask ONE question only
- make it specific to this company and its industry, use names / facts from research
- do not repeat or rephrase a question already asked
- dont ask things already answered
- keep it short (max 2 sentences)

JSON format: {{"question": "...", "area": "short area name", "is_followup": true/false}}"""

    data = ask_ai_json(prompt)
    q = data.get("question", "").strip()
    # check repeat
    for row in qa:
        if similarity(q, row["question"]) > 0.6:
            print("repeated question, asking again")
            data = ask_ai_json(prompt + "\nIMPORTANT: your question '" + q + "' is too similar to an old one. Ask something different.")
            q = data.get("question", "").strip()
            break

    is_fu = 1 if (data.get("is_followup") and allow_followup) else 0
    q_no = len(qa) + 1
    execute("INSERT INTO interview (company_id, q_no, question, area, is_followup, created_at) VALUES (?,?,?,?,?,?)",
            (company_id, q_no, q, data.get("area", ""), is_fu, now()))
    return pending_question(company_id)


def save_answer(qid, answer, skip=False):
    if skip:
        execute("UPDATE interview SET skipped=1, answer=NULL, updated_at=? WHERE id=?", (now(), qid))
    else:
        execute("UPDATE interview SET answer=?, skipped=0, updated_at=? WHERE id=?", (answer, now(), qid))


def build_profile(company_id):
    company = get_company(company_id)
    research = json.loads(company["research_json"] or "{}")
    qa = get_qa(company_id)
    text = ""
    for row in qa:
        if row["skipped"]:
            text += f"Q: {row['question']}\nA: [founder skipped - confidential]\n"
        elif row["answer"]:
            text += f"Q: {row['question']}\nA: {row['answer']}\n"

    prompt = f"""Build a structured company intelligence profile for {company['name']}.

Research summary: {json.dumps({k: research.get(k) for k in ['summary','industry','products_services','customer_segments','positioning','geography']})}

Founder interview:
{text}

Extra context from founder (latest, overrides old info if conflict): {company['context_notes'] or 'none'}

JSON keys:
"business_lines" (list), "revenue_streams" (list), "top_customer_segments" (list), "customer_problems" (list),
"why_customers_choose_us" (list), "competitors_named" (list of names founder or research mentioned),
"market_changes" (list), "material_risks" (list), "growth_priorities" (list), "internal_data_sources" (list),
"decisions_to_support" (list), "geography" (list), "keywords" (list of 10-15 search keywords for monitoring this business),
"confidential_topics" (list of areas founder skipped)
Use the founder answers first, research second. Dont make things up, leave list empty if unknown."""

    profile = ask_ai_json(prompt)
    execute("UPDATE companies SET profile_json=?, interview_done=1 WHERE id=?", (json.dumps(profile), company_id))
    return profile
