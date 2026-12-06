# AIApply — Human-in-the-Loop AI Job & LinkedIn Assistant

AIApply is a local-first Python assistant inspired by `career-ops-hq/career-ops` and powered by `python-jobspy`. It discovers relevant LinkedIn jobs, audits every posting for scams/sketchy URLs/prompt injection, scores each match on a 1.0–5.0 scale, generates a tailored ATS PDF resume without fabricating experience, and sends everything to your email and a localhost dashboard so **you** stay 100% in control.

## Key Safety & Design Principles

- **Nothing is automatic:** AIApply never submits job applications or posts/comments on LinkedIn without your explicit human action.
- **Strictly send-only email:** Zero `imaplib`/`poplib` access. Outbound emails are hard-locked to `USER_EMAIL` only.
- **Anti-scam & URL security:** Blocks `http://`, URL shorteners (`bit.ly`, `tinyurl.com`, `lnkd.in`, etc.), punycode domains, non-allowlisted domains, Telegram/WhatsApp/payment scams, personal `@gmail`/`@yahoo` recruiter traps, and prompt-injection payloads. Quarantined postings are logged under `/security` and never tailored or emailed.
- **LinkedIn ToS compliant:** Never scrapes your personal feed or auto-comments with session cookies. Drafts original posts and thoughtful comment options for you to copy-paste manually (or optionally publish original posts via the official LinkedIn OAuth `w_member_social` API on explicit click).
- **Interchangeable LLM:** Defaults to **Antigravity Chat Mode** (`LLM_PROVIDER=antigravity`, zero external API key via `.agents/skills/aiapply/SKILL.md`), and switches via `.env` (`LLM_PROVIDER`) to **Gemini**, **OpenAI**, **Anthropic**, or local **Ollama**.

---

## Quick Start

### Option A: Antigravity Chat Mode (Zero API Key — Default)

1. **Create & configure `.env`:**
   `LLM_PROVIDER=antigravity` is already the default in `.env.example` and `.env`. Fill in `USER_EMAIL`, `SMTP_USERNAME`, and `SMTP_PASSWORD` (Gmail App Password) if you want approval emails sent to your inbox.
2. **Add your real resume & voice:**
   - Copy `profile/master_resume.example.md` to `profile/master_resume.md` and fill in your real experience, metrics, skills, and education (`profile/master_resume.md` and `profile/*.pdf` are gitignored).
   - Edit `profile/linkedin_voice.md` with your target roles and writing style.
   - Adjust search queries in `config.yaml`.
3. **Run in Antigravity Chat:**
   Simply ask Antigravity to **"run AIApply job scan"** or **"draft my LinkedIn posts"**. Antigravity runs:
   - `cli.py agent-fetch` → scores jobs directly in chat → `cli.py agent-apply-evals` → tailors resumes → `cli.py agent-apply-resumes` (renders Playwright PDFs + emails you)
   - `cli.py agent-fetch-topics` → drafts recruiter-visibility posts → `cli.py agent-save-linkedin`

### Option B: Standalone CLI Mode (Gemini / OpenAI / Anthropic / Ollama)

1. **Update `.env`:**
   Set `LLM_PROVIDER=gemini` (or `openai`, `anthropic`, `ollama`) and add your API key (e.g., `GEMINI_API_KEY` from Google AI Studio), plus `USER_EMAIL`, `SMTP_USERNAME`, and `SMTP_PASSWORD`.

3. **Run diagnostics:**
   ```powershell
   d:\AIApply\.venv\Scripts\python.exe cli.py doctor
   ```

4. **Verify send-only email:**
   ```powershell
   d:\AIApply\.venv\Scripts\python.exe cli.py test-email
   ```

5. **Scan jobs, tailor PDFs & email action alerts:**
   ```powershell
   d:\AIApply\.venv\Scripts\python.exe cli.py scan
   ```
   *(Use `--dry-run` to score & tailor locally without sending emails.)*

6. **Draft recruiter-visibility LinkedIn posts:**
   ```powershell
   d:\AIApply\.venv\Scripts\python.exe cli.py linkedin-draft
   ```

7. **Launch the Localhost Review Dashboard:**
   ```powershell
   d:\AIApply\.venv\Scripts\python.exe cli.py dashboard
   ```
   Open `http://127.0.0.1:8000` in your browser to review matches, download tailored PDFs, craft replies to LinkedIn posts, refresh Recruiter SEO recommendations, and inspect quarantined scams.

---

## Optional: Official LinkedIn OAuth (`w_member_social`)
If you want the "Approve & Publish" button in the dashboard to publish original posts directly:
1. Create an app in the LinkedIn Developer Portal and enable **Share on LinkedIn** (`w_member_social`) + **Sign In with LinkedIn using OpenID Connect**.
2. Add `http://127.0.0.1:8000/linkedin/oauth/callback` as an Authorized Redirect URL.
3. Put `LINKEDIN_CLIENT_ID` and `LINKEDIN_CLIENT_SECRET` in `.env`, start the dashboard, and click **Connect Official LinkedIn OAuth** in LinkedIn Studio.
