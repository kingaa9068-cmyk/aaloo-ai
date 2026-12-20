"""Aaloo AI backend: chat, vision, maths, image generation and Sarvam voice.
Run locally: python app.py   |   Production: gunicorn -w 2 app:app
API keys stay on the server and are never sent to the browser."""
import hashlib
import hmac
import os
import re
import time
from collections import defaultdict, deque

import requests
from werkzeug.middleware.proxy_fix import ProxyFix
from flask import Flask, jsonify, request, send_from_directory, session

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def env(name, default=""):
    return os.environ.get(name, default).strip()


ACCESS_CODE = env("ACCESS_CODE")
if len(ACCESS_CODE) < 6:
    raise SystemExit("Set ACCESS_CODE (6+ characters) in .env before starting.")

GROQ_KEY, CF_ACCOUNT, CF_TOKEN, SARVAM_KEY = (
    env("GROQ_API_KEY"), env("CF_ACCOUNT_ID"), env("CF_API_TOKEN"), env("SARVAM_API_KEY"))
GEMINI_KEY = env("GEMINI_API_KEY")  # optional alternative to Groq (Google AI Studio)
GEMINI_MODELS = [m.strip() for m in env("GEMINI_MODEL", "gemini-flash-latest,gemini-3.8-flash,gemini-3.6-flash,gemini-2.5-flash").split(",") if m.strip()]
CHAT_MODELS = [m.strip() for m in env("CHAT_MODEL", "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b").split(",") if m.strip()]
VISION_MODELS = [m.strip() for m in env("VISION_MODEL", "qwen/qwen3.8-27b").split(",") if m.strip()]
IMAGE_MODEL = env("IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
TTS_MODEL = env("SARVAM_TTS_MODEL", "bulbul:v3")
TTS_SPEAKER = env("SARVAM_SPEAKER", "shubh")
LANGS = {"en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "pa-IN"}

SYSTEM = (
    "You are Aaloo AI, a friendly, accurate assistant with a light potato-themed personality. Your owner and creator is SFS; "
    "say this only when someone asks who owns, made or created you. "
    "Reply in the language the user writes in (English, Hindi, Hinglish, etc.). "
    "If the user wants to call, text or open an app, reply in one short line and add exactly one "
    "action tag on its own line: "
    '[[ACTION:{"type":"call","to":"+911234567890"}]] or '
    '[[ACTION:{"type":"sms","to":"+911234567890","body":"message"}]] or '
    '[[ACTION:{"type":"open","app":"whatsapp"}]]. '
    "Apps allowed: whatsapp, youtube, instagram, maps, gmail, telegram, spotify, facebook. "
    "Never invent phone numbers; if the user gave none, ask for it. Never claim you already "
    "called or sent anything: the user taps the button to do it.")
MATH = (" For maths: solve step by step, double-check the arithmetic, and put the final answer "
        "on its own last line starting with 'Answer:'. If a photo shows a problem, read it carefully first.")

BASE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)
app.config.update(
    SECRET_KEY=env("SECRET_KEY") or hashlib.sha256(("aaloo|" + ACCESS_CODE).encode()).hexdigest(),
    MAX_CONTENT_LENGTH=6 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=env("HTTPS") == "1",
    PERMANENT_SESSION_LIFETIME=12 * 3600,
)

if env("TRUST_PROXY", "1") == "1":  # hosts like Render sit behind a proxy
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

hits = defaultdict(deque)


def limited(bucket, limit, window=60):
    q, now = hits[(request.remote_addr, bucket)], time.time()
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False


def fail(msg, code=400):
    return jsonify(error=msg), code


@app.before_request
def guard():
    if not request.path.startswith("/api/"):
        return None
    if request.method == "POST" and not request.is_json:
        return fail("Send JSON.", 415)
    if request.path == "/api/login":
        return fail("Too many attempts. Wait a minute.", 429) if limited("login", 5) else None
    if request.path == "/api/status":
        return None
    if not session.get("ok"):
        return fail("Please sign in.", 401)
    if limited("api", 30):
        return fail("Slow down a little and try again.", 429)
    return None


@app.after_request
def headers(resp):
    resp.headers.update({
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; media-src 'self' data: blob:; "
                                   "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
                                   "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
        "Permissions-Policy": "camera=(self), microphone=(self), geolocation=()"})
    return resp


def post_json(url, headers_, payload, timeout=60):
    """POST with one retry on rate-limit or server errors."""
    for attempt in range(2):
        try:
            r = requests.post(url, headers=headers_, json=payload, timeout=timeout)
            if r.status_code in (429, 500, 502, 503) and attempt == 0:
                time.sleep(1.5)
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if attempt == 1:
                raise
            time.sleep(1)


BUSY = "The AI is busy or its free limit is used up. Please try again in a minute."


@app.get("/")
def index():
    return send_from_directory(BASE, "index.html")


@app.get("/app.js")
def script():
    return send_from_directory(BASE, "app.js")


@app.get("/api/status")
def status():
    return jsonify(authed=bool(session.get("ok")))


@app.post("/api/login")
def login():
    code = str((request.get_json(silent=True) or {}).get("code", ""))
    if not hmac.compare_digest(code.encode(), ACCESS_CODE.encode()):
        return fail("Wrong access code.", 401)
    session.clear()
    session.permanent = True
    session["ok"] = True
    return jsonify(ok=True)


@app.post("/api/chat")
def chat():
    if not (GROQ_KEY or GEMINI_KEY):
        return fail("Chat is not set up on this server.", 503)
    d = request.get_json(silent=True) or {}
    msgs = d.get("messages")
    if not isinstance(msgs, list) or not 0 < len(msgs) <= 30:
        return fail("Invalid messages.")
    clean = []
    for m in msgs:
        if not (isinstance(m, dict) and m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)):
            return fail("Invalid messages.")
        clean.append({"role": m["role"], "content": m["content"][:4000]})
    while clean and clean[0]["role"] == "assistant":
        clean.pop(0)
    if not clean or clean[-1]["role"] != "user":
        return fail("Invalid messages.")
    is_math = d.get("mode") == "math"
    img = d.get("image")
    if img:
        if not (isinstance(img, str) and len(img) < 4_500_000
                and re.fullmatch(r"data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+", img)):
            return fail("Unsupported image. Use a JPG, PNG or WebP photo.")
        clean[-1]["content"] = [{"type": "text", "text": clean[-1]["content"]},
                                {"type": "image_url", "image_url": {"url": img}}]
    providers = []  # Groq first if its key is set, Gemini as the alternative or backup
    if GROQ_KEY:
        providers.append(("https://api.groq.com/openai/v1/chat/completions", GROQ_KEY, VISION_MODELS if img else CHAT_MODELS))
    if GEMINI_KEY:
        providers.append(("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", GEMINI_KEY, GEMINI_MODELS))
    last_err = ""
    for url, key, models in providers:
        name = "Groq" if "groq" in url else "Gemini"
        for model in models:  # if one model is retired or busy, try the next one
            try:
                out = post_json(url, {"Authorization": f"Bearer {key}"},
                                {"model": model, "temperature": 0.2 if is_math else 0.6, "max_tokens": 3000,
                                 "messages": [{"role": "system", "content": SYSTEM + (MATH if is_math else "")}] + clean})
                return jsonify(reply=out["choices"][0]["message"]["content"] or "I could not come up with an answer. Please try again.")
            except (requests.RequestException, KeyError, IndexError, ValueError) as e:
                resp = getattr(e, "response", None)
                if resp is not None:
                    try:
                        j = resp.json()
                        err = j.get("error") if isinstance(j, dict) else None
                        msg = err.get("message", "") if isinstance(err, dict) else (err or "")
                    except (ValueError, AttributeError):
                        msg = resp.text
                    last_err = f"{name} {resp.status_code} on {model}: {str(msg)[:160]}"
                else:
                    last_err = f"{name} on {model}: {type(e).__name__}"
                app.logger.warning("chat failed: %s", last_err)
    return fail(BUSY + (f" Reason: {last_err}" if last_err else ""), 502)


@app.post("/api/image")
def image():
    if not (CF_ACCOUNT and CF_TOKEN):
        return fail("Image generation is not set up on this server.", 503)
    prompt = str((request.get_json(silent=True) or {}).get("prompt", "")).strip()[:500]
    if not prompt:
        return fail("Describe the image you want.")
    try:
        out = post_json(f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/{IMAGE_MODEL}",
                        {"Authorization": f"Bearer {CF_TOKEN}"}, {"prompt": prompt}, timeout=120)
        b64 = out["result"]["image"]
        return jsonify(image=b64, mime="image/png" if b64.startswith("iVBOR") else "image/jpeg")
    except (requests.RequestException, KeyError, TypeError, ValueError) as e:
        app.logger.warning("image failed: %s", type(e).__name__)
        return fail("Image failed. Your free daily image allowance may be used up.", 502)


@app.post("/api/tts")
def tts():
    if not SARVAM_KEY:
        return fail("Voice is not set up on this server.", 503)
    d = request.get_json(silent=True) or {}
    text, lang = str(d.get("text", "")).strip()[:2400], d.get("lang", "en-IN")
    if not text or lang not in LANGS:
        return fail("Invalid voice request.")
    try:
        out = post_json("https://api.sarvam.ai/text-to-speech", {"api-subscription-key": SARVAM_KEY},
                        {"text": text, "language_code": lang, "model": TTS_MODEL, "speaker": TTS_SPEAKER})
        return jsonify(audio="".join(out["audios"]), mime="audio/wav")
    except (requests.RequestException, KeyError, TypeError, ValueError) as e:
        app.logger.warning("tts failed: %s", type(e).__name__)
        return fail("Voice failed. Try again in a minute.", 502)


if __name__ == "__main__":
    app.run(host=env("HOST", "127.0.0.1"), port=int(env("PORT", "5000")), debug=False)
