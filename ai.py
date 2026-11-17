import os
import json
import time
import re
import requests
from dotenv import load_dotenv

load_dotenv()

# using free tier only. gemini free tier is main one, groq is backup
# because gemini was giving 429 (rate limit) a lot while testing
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GROQ_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
PROVIDER = os.getenv("AI_PROVIDER", "gemini")


class AIError(Exception):
    pass


def call_gemini(prompt):
    url = "https://generativelanguage.googleapis.com/v1beta/models/" + GEMINI_MODEL + ":generateContent?key=" + GEMINI_KEY
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4}
    }
    r = requests.post(url, json=body, timeout=90)
    if r.status_code != 200:
        raise AIError("gemini error " + str(r.status_code) + ": " + r.text[:300])
    data = r.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        raise AIError("gemini returned empty response")


def call_groq(prompt):
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": "Bearer " + GROQ_KEY}
    body = {
        "model": GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.4
    }
    r = requests.post(url, json=body, headers=headers, timeout=90)
    if r.status_code != 200:
        raise AIError("groq error " + str(r.status_code) + ": " + r.text[:300])
    return r.json()["choices"][0]["message"]["content"]


def ask_ai(prompt, retries=2):
    """send prompt to whichever provider is set, fallback to other one if it fails"""
    if not GEMINI_KEY and not GROQ_KEY:
        raise AIError("No AI key found. Add GEMINI_API_KEY or GROQ_API_KEY in .env file")

    order = ["gemini", "groq"] if PROVIDER == "gemini" else ["groq", "gemini"]
    last_err = None
    for attempt in range(retries):
        for p in order:
            try:
                if p == "gemini" and GEMINI_KEY:
                    return call_gemini(prompt)
                if p == "groq" and GROQ_KEY:
                    return call_groq(prompt)
            except Exception as e:
                print("AI call failed with", p, e)
                last_err = e
        time.sleep(5 * (attempt + 1))  # wait a bit for rate limit
    raise AIError(str(last_err))


def parse_json(text):
    # model sometimes wraps json in ```json ... ``` so removing that
    text = text.strip()
    text = re.sub(r"^```(json)?", "", text)
    text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except:
        pass
    # try to find first { or [
    start = None
    for i, ch in enumerate(text):
        if ch in "{[":
            start = i
            break
    if start is None:
        raise AIError("could not parse json from ai: " + text[:200])
    end_char = "}" if text[start] == "{" else "]"
    end = text.rfind(end_char)
    try:
        return json.loads(text[start:end + 1])
    except Exception as e:
        print("JSON PARSE FAIL >>>", text[:500])
        raise AIError("could not parse json from ai")


def ask_ai_json(prompt):
    prompt = prompt + "\n\nReturn ONLY valid JSON. No markdown, no explanation."
    txt = ask_ai(prompt)
    try:
        return parse_json(txt)
    except AIError:
        # one more try, sometimes it works second time
        txt = ask_ai(prompt + "\nYour last answer was not valid JSON. Be careful.")
        return parse_json(txt)
