# MeetMate — AI Meeting Intelligence (Supabase + OpenAI)

This release upgrades the supplied Flask application while retaining its MeetMate look and main workflows. It uses Supabase Auth, Postgres and private Supabase Storage for cloud data, and OpenAI for meeting analysis and audio transcription.

## What is included

- Supabase email/password signup and login, logout, and password-reset email flow.
- Private per-user meetings and tasks, enforced by Supabase Row Level Security (RLS).
- Private audio uploads to a Supabase Storage bucket.
- OpenAI-generated summaries, decisions, action items (with owner/deadline where stated), insights, sentiment and risks.
- Audio transcription using the OpenAI transcription endpoint.
- Dashboard, meeting history/search, task board, meeting details and follow-up email export.
- Server-side session storage (auth tokens are not placed in browser cookies), HTTP-only SameSite cookies, CSRF protection, login/signup/reset rate limits, response security headers, upload size/type checks and debug mode off by default.

## Setup (Windows)

1. Install Python 3.10+.
2. Create a Supabase project at https://supabase.com.
3. In Supabase, open **SQL Editor**, paste all of `schema.sql`, and run it. This creates the tables, RLS policies, private audio bucket and profile trigger.
4. In Supabase **Authentication → Providers → Email**, choose whether to require email confirmation. For easiest local testing, you can temporarily disable confirmation; enable it for a public launch.
5. In Supabase **Authentication → URL Configuration**, add `http://127.0.0.1:5000` to Site URL / allowed redirect URLs and add `http://127.0.0.1:5000/reset-password` to the redirect allow-list.
6. Copy `.env.example` to `.env` and fill in:
   - `MEETMATE_SECRET_KEY`: long random secret (never commit it).
   - `SUPABASE_URL`: Project URL.
   - `SUPABASE_ANON_KEY`: publishable/anon key (not the service-role key).
   - `OPENAI_API_KEY`: your OpenAI API key.
7. Open PowerShell in this folder and run:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python app.py
   ```

8. Open http://127.0.0.1:5000 and create your account.

You can also double-click `run_windows.bat` after setting up `.env`.

For a temporary, local-only UI demo without signing in, set `MEETMATE_LOCAL_DEMO_MODE=true` in `.env` and restart the app. This mode is restricted to loopback requests, does not expose private cloud data, and should remain disabled for shared or deployed instances.

## Important security notes

- Never put your OpenAI key or Supabase service-role key in HTML, JavaScript, screenshots, Git, or this chat.
- The application uses only the Supabase publishable/anon key and the signed-in user's access token. RLS is the actual data-isolation boundary; do not disable it.
- Use HTTPS and set `COOKIE_SECURE=true` in production. Set a stable, random `MEETMATE_SECRET_KEY`. Local sessions use filesystem storage; for multi-instance production deployments, configure a shared Redis-backed Flask-Session store and a persistent rate-limit backend.
- Configure Supabase SMTP for reliable verification and password reset emails before public launch.
- Restrict Supabase Auth redirect URLs to your real domains. Review storage policies and backups before production.
- Audio files are sent to OpenAI for transcription when a transcript is not supplied. Obtain appropriate participant consent and review applicable privacy rules before uploading recordings.

## AI fallback

If `OPENAI_API_KEY` is not set, pasted transcripts still work with a simple rule-based fallback, clearly marked as basic analysis. Audio transcription requires the OpenAI key. OpenAI usage is billed separately by OpenAI.

## Deploy

A `Procfile` is included for platforms that support Gunicorn. Set the same environment variables in your hosting provider. Use persistent logs and configure a production domain in Supabase Auth redirects.
