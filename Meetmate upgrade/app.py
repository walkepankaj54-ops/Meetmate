"""MeetMate - Supabase + OpenAI meeting intelligence application."""
from __future__ import annotations
import os, re, io, json, secrets, mimetypes, ipaddress
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_session import Session
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file, abort, g
from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge, HTTPException
from supabase import create_client
from openai import OpenAI

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")
ALLOWED = {"mp3", "wav", "m4a", "ogg", "webm", "mp4", "mpeg", "mpga"}
MAX_AUDIO_BYTES = 25 * 1024 * 1024
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("MEETMATE_SECRET_KEY") or secrets.token_hex(32),
    MAX_CONTENT_LENGTH=MAX_AUDIO_BYTES + 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",
    SESSION_COOKIE_NAME="meetmate_session",
    SESSION_TYPE=os.getenv("SESSION_TYPE", "filesystem"),
    SESSION_FILE_DIR=os.getenv("SESSION_FILE_DIR", str(BASE / ".flask_session")),
    SESSION_PERMANENT=True,
    SESSION_USE_SIGNER=True,
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)
Path(app.config["SESSION_FILE_DIR"]).mkdir(parents=True, exist_ok=True)
Session(app)
limiter = Limiter(get_remote_address, app=app, default_limits=["300 per hour"], storage_uri=os.getenv("RATELIMIT_STORAGE_URI", "memory://"))

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_KEY = (os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_PUBLISHABLE_KEY") or "").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_TRANSCRIPTION_MODEL = os.getenv("OPENAI_TRANSCRIPTION_MODEL", "whisper-1")
STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "meeting-audio")
LOCAL_DEMO_MODE = os.getenv("MEETMATE_LOCAL_DEMO_MODE", "false").strip().lower() in {"1", "true", "yes"}


def supabase_client(authenticated=True):
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("Supabase is not configured. Add SUPABASE_URL and SUPABASE_ANON_KEY to .env.")
    client = create_client(SUPABASE_URL, SUPABASE_KEY)
    if authenticated and not LOCAL_DEMO_MODE:
        access = session.get("access_token")
        refresh = session.get("refresh_token")
        if not access:
            raise RuntimeError("Your session expired. Please log in again.")
        try:
            client.auth.set_session(access, refresh or "")
            refreshed = client.auth.get_session()
            if refreshed:
                session["access_token"] = refreshed.access_token
                session["refresh_token"] = refreshed.refresh_token
        except Exception as exc:
            session.clear()
            raise RuntimeError("Your session expired. Please log in again.") from exc
    return client


def openai_client():
    if not OPENAI_API_KEY:
        return None
    return OpenAI(api_key=OPENAI_API_KEY)


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.context_processor
def inject_globals():
    return {"user": session.get("user"), "today": date.today().isoformat(), "csrf_token": csrf_token, "local_demo_mode": LOCAL_DEMO_MODE}


@app.before_request
def protect_post_requests():
    if LOCAL_DEMO_MODE:
        try:
            remote_is_local = ipaddress.ip_address(request.remote_addr or "").is_loopback
        except ValueError:
            remote_is_local = False
        host = request.host.lower().split(":", 1)[0]
        if not remote_is_local or host not in {"localhost", "127.0.0.1"}:
            abort(403)
        session["user"] = {"id": "00000000-0000-4000-8000-000000000001", "email": "demo@localhost", "name": "Local demo"}
    if request.method == "POST":
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        expected = session.get("csrf_token", "")
        if not supplied or not expected or not secrets.compare_digest(supplied, expected):
            abort(400, "Invalid or missing security token. Refresh the page and try again.")


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if LOCAL_DEMO_MODE:
            return fn(*args, **kwargs)
        if not session.get("access_token") or not session.get("user"):
            flash("Please log in to continue.", "info")
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapped


def require_supabase():
    try:
        return supabase_client()
    except Exception as exc:
        flash(str(exc), "error")
        return None


def ai_analyze(transcript: str) -> dict:
    """Return grounded meeting analysis; fallback is deliberately labelled rule-based."""
    fallback = {
        "summary": make_summary(transcript),
        "decisions": extract_decisions(transcript),
        "action_items": [{"title": t, "owner": "", "due_date": ""} for t in extract_tasks(transcript)],
        "insights": ["This recap was generated using basic text rules. Add an OpenAI API key for deeper analysis."],
        "sentiment": "Not assessed",
        "risks": [],
        "ai_generated": False,
    }
    client = openai_client()
    if not client:
        return fallback
    prompt = """Analyze this meeting transcript. Return ONLY valid JSON with keys: summary (string, concise), decisions (array of strings), action_items (array of objects with title, owner, due_date), insights (array of strings), sentiment (short neutral label), risks (array of strings). Extract only facts supported by the transcript. Do not invent owners or dates; use empty strings when absent. Keep action items actionable. If there are no decisions/tasks/risks, return empty arrays."""
    try:
        response = client.chat.completions.create(
            model=OPENAI_MODEL,
            temperature=0.2,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": transcript[:100000]}],
        )
        data = json.loads(response.choices[0].message.content or "{}")
        return {
            "summary": str(data.get("summary") or fallback["summary"])[:6000],
            "decisions": [str(x)[:1000] for x in data.get("decisions", []) if str(x).strip()][:30],
            "action_items": [
                {"title": str(x.get("title", ""))[:500], "owner": str(x.get("owner", ""))[:160], "due_date": valid_date(x.get("due_date", ""))}
                for x in data.get("action_items", []) if isinstance(x, dict) and str(x.get("title", "")).strip()
            ][:40],
            "insights": [str(x)[:1000] for x in data.get("insights", []) if str(x).strip()][:20],
            "sentiment": str(data.get("sentiment", "Not assessed"))[:100],
            "risks": [str(x)[:1000] for x in data.get("risks", []) if str(x).strip()][:20],
            "ai_generated": True,
        }
    except Exception as exc:
        app.logger.exception("OpenAI meeting analysis failed: %s", exc)
        fallback["insights"] = ["AI analysis was unavailable, so a basic text-based recap was created."]
        return fallback


def valid_date(value):
    value = str(value or "").strip()
    try:
        return date.fromisoformat(value).isoformat() if value else ""
    except ValueError:
        return ""


def transcribe_audio(file_storage):
    client = openai_client()
    if not client:
        raise RuntimeError("Audio transcription requires OPENAI_API_KEY. Add it to your .env and restart MeetMate.")
    file_storage.stream.seek(0)
    result = client.audio.transcriptions.create(model=OPENAI_TRANSCRIPTION_MODEL, file=(secure_filename(file_storage.filename), file_storage.stream))
    return result.text


def make_summary(text):
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean: return "No meeting transcript was available."
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    keys = ("agree", "decid", "launch", "release", "review", "plan", "will ", "need to", "deadline", "follow up", "next step", "budget", "customer", "client")
    ranked = sorted(enumerate(sentences), key=lambda x: (sum(k in x[1].lower() for k in keys), -x[0]), reverse=True)
    chosen = sorted([s for _, s in ranked[:min(5, len(sentences))]], key=lambda s: sentences.index(s))
    return " ".join(chosen)[:1200]


def extract_decisions(text):
    lines = re.split(r"(?<=[.!?])\s+|\n+", text)
    terms = ("decided", "agreed", "decision", "approved", "confirmed", "postpone", "reschedule")
    return [x.strip(" -•\t") for x in lines if any(t in x.lower() for t in terms) and len(x.strip()) > 8][:10]


def extract_tasks(text):
    lines = re.split(r"(?<=[.!?])\s+|\n+", text)
    terms = ("todo", "to-do", "action item", "follow up", "follow-up", "send ", "share ", "prepare ", "review ", "book ", "confirm ", "create ", "update ", "complete ", "finish ", "check ", "schedule ")
    found = []
    for line in lines:
        s = line.strip(" -•\t")
        if len(s) > 8 and any(t in s.lower() for t in terms) and s not in found: found.append(s[:500])
    return found[:20]


def list_rows(client, table, **filters):
    query = client.table(table).select("*")
    for key, value in filters.items(): query = query.eq(key, value)
    return query.execute().data or []


def get_meeting(client, meeting_id):
    rows = client.table("meetings").select("*").eq("id", meeting_id).eq("user_id", session["user"]["id"]).limit(1).execute().data
    return rows[0] if rows else None


@app.route("/")
def landing():
    return redirect(url_for("dashboard")) if session.get("user") else render_template("landing.html")


@app.route("/signup", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def signup():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or len(name) > 120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(password) < 8:
            flash("Enter your name, a valid email and a password with at least 8 characters.", "error")
        else:
            try:
                client = supabase_client(authenticated=False)
                result = client.auth.sign_up({"email": email, "password": password, "options": {"data": {"full_name": name}}})
                auth_user = result.user
                if result.session:
                    session.clear(); session["user"] = {"id": auth_user.id, "email": auth_user.email, "name": name}
                    session["access_token"] = result.session.access_token
                    session["refresh_token"] = result.session.refresh_token
                    session.permanent = True
                    flash("Your account is ready. Welcome to MeetMate!", "success")
                    return redirect(url_for("dashboard"))
                flash("Account created. Check your email to verify your address, then log in.", "success")
                return redirect(url_for("login"))
            except Exception as exc:
                app.logger.exception("Signup failed")
                flash(f"Could not create account: {str(exc)[:220]}", "error")
    return render_template("auth.html", mode="signup")


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower(); password = request.form.get("password", "")
        try:
            client = supabase_client(authenticated=False)
            result = client.auth.sign_in_with_password({"email": email, "password": password})
            auth_user = result.user
            metadata = auth_user.user_metadata or {}
            session.clear()
            session["user"] = {"id": auth_user.id, "email": auth_user.email, "name": metadata.get("full_name") or email.split("@")[0]}
            session["access_token"] = result.session.access_token
            session["refresh_token"] = result.session.refresh_token
            session.permanent = True
            flash("Welcome back!", "success")
            target = request.args.get("next", "")
            return redirect(target if target.startswith("/") and not target.startswith("//") else url_for("dashboard"))
        except Exception:
            flash("Email or password is incorrect, or your email has not been verified.", "error")
    return render_template("auth.html", mode="login")


@app.route("/logout", methods=["POST"])
def logout():
    try:
        if session.get("access_token"):
            supabase_client().auth.sign_out()
    except Exception: pass
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("landing"))


@app.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("3 per minute", methods=["POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        try:
            supabase_client(authenticated=False).auth.reset_password_for_email(email, {"redirect_to": os.getenv("PASSWORD_RESET_REDIRECT", "http://127.0.0.1:5000/reset-password")})
        except Exception: pass
        flash("If an account exists for that email, Supabase will send a password-reset link.", "success")
        return redirect(url_for("login"))
    return render_template("auth.html", mode="forgot")


@app.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    if request.method == "POST":
        access = request.form.get("access_token", "")
        refresh = request.form.get("refresh_token", "")
        password = request.form.get("password", "")
        if len(password) < 8 or not access:
            flash("The reset link is invalid or the password is too short.", "error")
            return redirect(url_for("forgot_password"))
        try:
            client = supabase_client(authenticated=False)
            client.auth.set_session(access, refresh)
            client.auth.update_user({"password": password})
            flash("Your password has been updated. Please log in.", "success")
            return redirect(url_for("login"))
        except Exception:
            flash("This password reset link is invalid or expired. Request a new one.", "error")
            return redirect(url_for("forgot_password"))
    return render_template("reset_password.html")


@app.route("/dashboard")
@login_required
def dashboard():
    client = require_supabase()
    if not client: return redirect(url_for("login"))
    try:
        uid = session["user"]["id"]
        meetings = client.table("meetings").select("*").eq("user_id", uid).order("created_at", desc=True).limit(5).execute().data or []
        tasks = client.table("tasks").select("*, meetings(title)").eq("user_id", uid).neq("status", "Done").order("due_date").limit(8).execute().data or []
        for task in tasks: task["meeting_title"] = (task.get("meetings") or {}).get("title", "Meeting")
        all_meetings = client.table("meetings").select("id", count="exact").eq("user_id", uid).gte("created_at", (datetime.now(timezone.utc)-timedelta(days=7)).isoformat()).execute()
        all_tasks = client.table("tasks").select("id", count="exact").eq("user_id", uid).neq("status", "Done").execute()
        due = client.table("tasks").select("id", count="exact").eq("user_id", uid).neq("status", "Done").eq("due_date", date.today().isoformat()).execute()
        return render_template("dashboard.html", meetings=meetings, tasks=tasks, total=all_meetings.count or 0, open_tasks=all_tasks.count or 0, due=due.count or 0)
    except Exception as exc:
        app.logger.exception("Dashboard load failed"); flash(f"Could not load dashboard: {str(exc)[:180]}", "error")
        return render_template("dashboard.html", meetings=[], tasks=[], total=0, open_tasks=0, due=0)


@app.route("/new-meeting", methods=["GET", "POST"])
@login_required
def new_meeting():
    if request.method == "POST":
        client = require_supabase()
        if not client: return redirect(url_for("login"))
        title = request.form.get("title", "").strip()[:200] or "Untitled meeting"
        transcript = request.form.get("transcript", "").strip()
        participants = request.form.get("participants", "").strip()[:1000]
        audio = request.files.get("audio")
        audio_path = None
        try:
            if audio and audio.filename:
                ext = audio.filename.rsplit(".", 1)[-1].lower() if "." in audio.filename else ""
                if ext not in ALLOWED: raise ValueError("Upload MP3, WAV, M4A, OGG, WEBM or MP4 audio only.")
                audio.stream.seek(0, 2); size = audio.stream.tell(); audio.stream.seek(0)
                if size > MAX_AUDIO_BYTES: raise ValueError("Audio file must be 25 MB or smaller.")
                safe_name = secure_filename(audio.filename) or "recording"
                audio_path = f"{session['user']['id']}/{secrets.token_hex(12)}-{safe_name}"
                raw = audio.read()
                client.storage.from_(STORAGE_BUCKET).upload(audio_path, raw, {"content-type": audio.mimetype or mimetypes.guess_type(safe_name)[0] or "application/octet-stream", "upsert": "false"})
                if not transcript:
                    audio.stream = io.BytesIO(raw)
                    transcript = transcribe_audio(audio)
            if not transcript:
                raise ValueError("Paste a transcript or upload an audio recording.")
            analysis = ai_analyze(transcript)
            payload = {"user_id": session["user"]["id"], "title": title, "participants": participants, "source": "Audio + transcript" if audio_path else "Transcript", "transcript": transcript, "summary": analysis["summary"], "decisions": analysis["decisions"], "insights": analysis["insights"], "risks": analysis["risks"], "sentiment": analysis["sentiment"], "ai_generated": analysis["ai_generated"], "audio_path": audio_path, "created_at": datetime.now(timezone.utc).isoformat(), "status": "Ready"}
            created = client.table("meetings").insert(payload).execute().data[0]
            for item in analysis["action_items"]:
                client.table("tasks").insert({"user_id": session["user"]["id"], "meeting_id": created["id"], "title": item["title"], "assignee": item["owner"], "due_date": item["due_date"] or None, "status": "To do"}).execute()
            flash("Meeting analyzed and saved to your cloud workspace.", "success")
            return redirect(url_for("meeting_detail", meeting_id=created["id"]))
        except Exception as exc:
            app.logger.exception("Meeting creation failed")
            flash(str(exc)[:260], "error")
    return render_template("new_meeting.html")


@app.route("/history")
@login_required
def history():
    client = require_supabase()
    if not client: return redirect(url_for("login"))
    try:
        meetings = client.table("meetings").select("*").eq("user_id", session["user"]["id"]).order("created_at", desc=True).execute().data or []
        for m in meetings:
            m["task_count"] = len(client.table("tasks").select("id").eq("meeting_id", m["id"]).execute().data or [])
        return render_template("history.html", meetings=meetings)
    except Exception as exc:
        flash(f"Could not load meeting history: {str(exc)[:180]}", "error")
        return render_template("history.html", meetings=[])


@app.route("/meeting/<meeting_id>")
@login_required
def meeting_detail(meeting_id):
    client = require_supabase()
    if not client: return redirect(url_for("login"))
    try:
        meeting = get_meeting(client, meeting_id)
        if not meeting: abort(404)
        tasks = client.table("tasks").select("*").eq("meeting_id", meeting_id).eq("user_id", session["user"]["id"]).order("created_at").execute().data or []
        return render_template("meeting.html", meeting=meeting, tasks=tasks)
    except HTTPException:
        raise
    except Exception as exc:
        app.logger.exception("Meeting detail failed"); flash("Could not open this meeting.", "error"); return redirect(url_for("history"))


@app.route("/tasks")
@login_required
def tasks():
    client = require_supabase()
    if not client: return redirect(url_for("login"))
    try:
        rows = client.table("tasks").select("*, meetings(title)").eq("user_id", session["user"]["id"]).order("created_at", desc=True).execute().data or []
        for row in rows: row["meeting_title"] = (row.get("meetings") or {}).get("title", "Meeting")
        return render_template("tasks.html", tasks=rows)
    except Exception as exc:
        flash(f"Could not load tasks: {str(exc)[:180]}", "error"); return render_template("tasks.html", tasks=[])


@app.post("/task/<task_id>/status")
@login_required
def update_task(task_id):
    status = request.form.get("status")
    if status not in ("To do", "In progress", "Done"): abort(400)
    client = require_supabase()
    if client: client.table("tasks").update({"status": status}).eq("id", task_id).eq("user_id", session["user"]["id"]).execute()
    return redirect(request.referrer or url_for("tasks"))


@app.post("/task/<task_id>/delete")
@login_required
def delete_task(task_id):
    client = require_supabase()
    if client: client.table("tasks").delete().eq("id", task_id).eq("user_id", session["user"]["id"]).execute()
    return redirect(request.referrer or url_for("tasks"))


@app.post("/meeting/<meeting_id>/task")
@login_required
def add_task(meeting_id):
    client = require_supabase()
    title = request.form.get("title", "").strip()[:500]
    if client and title and get_meeting(client, meeting_id):
        client.table("tasks").insert({"user_id": session["user"]["id"], "meeting_id": meeting_id, "title": title, "assignee": request.form.get("assignee", "").strip()[:160], "due_date": valid_date(request.form.get("due_date")) or None, "status": "To do"}).execute()
    return redirect(url_for("meeting_detail", meeting_id=meeting_id) + "#tasks")


@app.route("/meeting/<meeting_id>/email.txt")
@login_required
def email_download(meeting_id):
    client = require_supabase()
    if not client: return redirect(url_for("login"))
    meeting = get_meeting(client, meeting_id)
    if not meeting: abort(404)
    tasks = client.table("tasks").select("*").eq("meeting_id", meeting_id).eq("user_id", session["user"]["id"]).execute().data or []
    body = f"Subject: Follow-up: {meeting['title']}\n\nHi all,\n\nThanks for joining {meeting['title']}. Here is a quick recap.\n\nSummary\n{meeting.get('summary','')}\n\nKey decisions\n" + "\n".join(f"- {d}" for d in (meeting.get("decisions") or [])) + "\n\nAction items\n" + ("\n".join(f"- {t['title']} — {t.get('assignee') or 'Owner TBD'} ({t['status']})" for t in tasks) or "- No action items recorded") + "\n\nBest,\n"
    return send_file(io.BytesIO(body.encode()), as_attachment=True, download_name="meeting-follow-up.txt", mimetype="text/plain")


@app.errorhandler(400)
def bad_request(error):
    return render_template("error.html", code=400, message=getattr(error, "description", "Bad request")), 400


@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", code=404, message="The page or meeting you requested could not be found."), 404


@app.errorhandler(RequestEntityTooLarge)
def too_large(error):
    flash("Upload is too large. Maximum audio size is 25 MB.", "error")
    return redirect(url_for("new_meeting"))


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
