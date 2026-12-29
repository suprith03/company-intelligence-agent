# Company Intelligence Agent

A scheduled Google Sheet → public-web enrichment → PostgreSQL → LLM verdict → Google Sheet pipeline, with a small FastAPI dashboard. This repository implements the LH2 Founder's Office assignment. The [live dashboard](https://company-intelligence-agent-5p7q.onrender.com/) is deployed on Render; the [health endpoint](https://company-intelligence-agent-5p7q.onrender.com/health) checks its database. Reproducing the deployment requires your own credentials.

## Fit rubric

Fit means potential suitability as a **customer or partner for B2B AI workflow automation**, not the quality or investment potential of a company. The judge considers evidence of B2B focus, operational complexity, digital maturity, product and hiring signals. **STRONG_FIT** requires clear B2B activity and multiple concrete indicators of workflow complexity and maturity; **MODERATE_FIT** means plausible need with evidence gaps; **WEAK_FIT** requires credible evidence of limited relevance; **UNKNOWN** means insufficient evidence. A sharp discovery question should address the biggest uncertainty.

Confidence is 0–1, and expresses confidence in the assessment, not a probability of conversion. The prompt asks the model to reduce confidence for missing or failed signals. The application additionally caps it at 0.65 if any signal failed, and forces UNKNOWN with a cap of 0.35 if fewer than two succeeded. If all signals fail the row fails and is retried later. Evidence must reference a successful signal's stored ID and exact source URL and contain an excerpt present in that signal; invalid citations reject the verdict. These checks verify provenance, not that the interpretation is true. Human review remains necessary. Notes are unverified context, not independently citable evidence.

## Architecture

```mermaid
flowchart LR
    S[Google Sheet] --> P[Pipeline / domain upsert]
    A[API / dashboard] --> P
    C[APScheduler or GitHub Actions] --> P
    P --> B[Playwright browser]
    P --> H[HTTP, robots and sitemap]
    H --> T[HTML / header technology fingerprint]
    B --> G[Linked GitHub public profile]
    B --> D[(PostgreSQL)]
    H --> D
    T --> D
    G --> D
    D --> J[Groq or Gemini judge]
    J --> D
    J --> S
```

Each run re-reads the Sheet. Blank, PENDING, PROCESSING and FAILED rows are eligible; COMPLETED rows are skipped. Clear a row's status or set it to PENDING to rerun after editing inputs. The first occurrence of a domain wins; subsequent duplicates are marked FAILED. Domain normalization removes `www.`, so subdomains other than `www` remain distinct. Historical signals and verdicts are retained. The service creates tables on startup; schema changes later require a migration strategy. A database advisory lock serializes runs across PostgreSQL instances, and a local lock serializes tasks within a worker. An accepted HTTP request starts an in-process task, not a durable job: process termination can interrupt a run, and the next scheduled run retries PROCESSING rows.

## Setup

1. **Google Cloud and Sheet:** Create a Google Cloud project, enable the Google Sheets API, create a service account and a JSON key, and save that key outside the repository. Create a Sheet with `company_name`, `website_url`, and optional `notes` in its first row. Share it as Editor with the service account's email address. The Sheet ID is the long ID in its URL, between `/d/` and `/edit`. The service adds output headers when absent. Use one row per domain.
2. **LLM:** Create a free-tier Groq or Gemini API key. Set `LLM_PROVIDER` and `LLM_API_KEY`, and optionally `LLM_MODEL` to a currently available model on your account. The default models are `openai/gpt-oss-20b` and `gemini-3.5-flash-lite`; provider model availability and quotas change. The model must support JSON output. Retryable rate-limit/server errors use exponential backoff.
3. **Local Docker:** Copy `.env.example` to `.env`. Set `GOOGLE_SHEET_ID`, `GOOGLE_WORKSHEET_NAME`, `LLM_API_KEY`, `LLM_PROVIDER`, and a long random `PIPELINE_API_KEY`. Put the **single-line JSON content** in `GOOGLE_SERVICE_ACCOUNT_JSON` (properly quoted for your env-file parser). Alternatively set `GOOGLE_SERVICE_ACCOUNT_FILE` to a container path and add a read-only Docker volume mount for the key; a host path by itself is not visible in the container. The example `DATABASE_URL` targets Compose's `db` service. Run `docker compose up --build` and open `http://localhost:8000`. Put the API key into the dashboard field before triggering a run. Set `ENABLE_INTERNAL_SCHEDULER=true` to run the UTC `SCHEDULE_CRON` internally. To check more often, set `SCHEDULE_INTERVAL_SECONDS=30`; a positive interval overrides the cron schedule. Docker's default Postgres credentials are for local development only.
4. **Managed Postgres:** Create a free Neon or Supabase PostgreSQL database and copy its **direct (not transaction-pooled)** connection string. The pipeline uses PostgreSQL session advisory locks, which do not work reliably through transaction-mode poolers. Set `DATABASE_URL` to the async driver form `postgresql+asyncpg://USER:PASSWORD@HOST/DATABASE?ssl=verify-full` (URL-encode special characters in the password). When adapting a provider URL for asyncpg, replace `sslmode` with `ssl` and omit unsupported parameters such as `channel_binding`. Use the provider's TLS-enabled endpoint; verify its current connection settings. The app uses `create_all`, so it needs permission to create tables on first startup. Render Postgres free databases expire after 30 days. Render internal database URLs work only when the app and database are in the same region; use the TLS-enabled external URL for cross-region connections. The Blueprint prompts for `DATABASE_URL` instead of baking a password into the repository.
5. **Render deployment:** Push this repository to your own GitHub repository. Create a Render web service from it using the Docker runtime, choose an available free plan if offered, and set the environment variables from `.env.example` in Render's environment settings. Use the managed Postgres URL, single-line service-account JSON, Sheet ID and LLM key. Set a strong `PIPELINE_API_KEY`. Render supplies `PORT`. Deploy and check `/health`, then test `/` and `POST /api/pipeline/run`. Free plans, sleep behavior, quotas, and service availability can change; a sleeping or stopped service cannot execute its internal scheduler reliably. Use an external always-on trigger and verify wake-up behavior, or use a service that stays running. The live deployment uses a free Render web service and free Render Postgres. Render free Postgres expires 30 days after creation; this instance expires January 28, 2027.
6. **GitHub scheduled trigger:** In the repository's Actions secrets, set `APP_URL` to the deployed service origin (e.g. `https://your-app.example`) and `PIPELINE_API_KEY` to the same app key. Enable Actions. `.github/workflows/run_pipeline.yml` runs every five minutes in UTC, offset from the hour, and supports manual dispatch. The GitHub Actions page shows these external triggers; the dashboard’s runs list also includes the app’s separate 30-second scheduler. It only confirms the server accepted the run; inspect `/api/runs` for completion. GitHub scheduled jobs can be delayed or disabled for inactive repositories. Render free instances sleep after inactivity, so a 30-second pickup cannot be guaranteed when the service is asleep; the scheduled workflow wakes it on a best-effort basis. The internal scheduler checks every 30 seconds while the service is awake; GitHub Actions also provides a best-effort external trigger. Render’s free web-service hours are shared across the workspace, and an awake service uses those hours. The lock avoids simultaneous processing when both triggers use the same database. Do not run independent local and hosted schedulers against the same Sheet with different databases: their locks do not coordinate.
7. **Submission:** Verify a new Sheet row completes end to end, share the Sheet with the evaluator as instructed, provide the public application URL and repository, and record the requested 3–5 minute demo. The evaluator needs Sheet edit access, and the 3–5 minute demo must be recorded by the applicant. 

For local Python development, create a virtual environment, `pip install -r requirements-dev.txt`, install Chromium with `playwright install chromium`, set a localhost PostgreSQL `DATABASE_URL` and other environment variables, then run `uvicorn app.main:app --reload`. Verify with `ruff check .` and `pytest -q`. The CI workflow runs both and builds the Docker image. Tests mock external providers and use SQLite; they do not replace a real PostgreSQL, browser, Google, and LLM integration test. The live deployment has also been tested by adding a new HubSpot row, watching a scheduled run process it, and checking its verdict in the Sheet.

## API and operations

- `GET /health`: verifies database connectivity; 503 on failure.
- `POST /api/pipeline/run?trigger_type=manual` returns 202 when queued. Set `X-API-Key` if configured; `trigger_type=github_action` records a GitHub trigger. An empty API key disables authentication: always configure one on a deployed app.
- `GET /api/runs`: latest 50 runs, including counts and failure summaries.
- `GET /api/companies?status=FAILED&fit_verdict=UNKNOWN`: filter by either or both; each includes latest verdict and recent signals.
- `GET /api/companies/{id}`: full signal and verdict history.

Run and company read endpoints and the dashboard are public by default; protect the entire service with a gateway or authentication before storing sensitive data. Do not put confidential information in notes: they and fetched public content are sent to the LLM provider. URL and redirect checks reject local, private and non-public DNS results, and browser requests are checked too, but DNS resolution and actual network connections are separate, so DNS rebinding remains possible. Enforce network-level egress restrictions and isolate the browser before exposing this to untrusted Sheet editors. Public sites may block automated access; no login or CAPTCHA bypass is attempted. Robots and sitemap are hints, not a permission grant; review each site's access terms. A changed Sheet row is checked before writing, but Google Sheets does not provide an atomic compare-and-write, so avoid sorting or editing rows while a run is active.

Sheet write failures after DB commit mark the company FAILED and retain the stored verdict; the next run retries the whole row. An interrupted process can leave a run labeled `Running`. Manual retries can create new signal and verdict history but do not create another company. Counts measure successful and failed row attempts, including duplicates, not unique companies.

## Choices and scaling

FastAPI provides async endpoints and typed validation; SQLAlchemy and PostgreSQL provide durable relational history and a cross-instance advisory lock; Playwright renders JavaScript sites; HTTPX collects a separate metadata view; fingerprints offer another heuristic (derived from the same HTML response, so not statistically independent); a GitHub profile explicitly linked from the company website supplies an independent public signal when available; gspread and service-account auth provide Sheet access; Pydantic validates judge output; APScheduler and GitHub Actions provide two simple free scheduling options. At scale, replace in-process jobs with a durable queue and worker pool, store immutable run IDs on signal/verdict records, add migrations, pagination, per-host rate limits, centralized tracing and alerts, controlled egress, service authentication, provider-specific retries, and stronger evidence/claim review.

No real credentials are included in this repository. `.env` and common service-account key filenames are ignored; keep secrets out of Git history, image build contexts, logs, and public Sheets.
