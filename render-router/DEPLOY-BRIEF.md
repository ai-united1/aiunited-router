# DEPLOY BRIEF — Render router dev stand-in (LiteLLM → Cloudflare Workers AI)

Hand this brief to a browser task. Two dashboard jobs, no coding.
**No secrets are in this brief or in any file in this folder — the
token and keys are set in the dashboards / Secure Vault only.**

## What is being deployed

- Folder (already built, ready to push): `~/workspace/team-shared/p2p-network/render-router/`
  - `render-litellm-config.yaml` — LiteLLM, one model `aiunited-chat` →
    Cloudflare Workers AI `@cf/mistralai/mistral-small-3.1-24b-instruct` (native
    `cloudflare/` provider — see verification note; NOT
    `openai_compatible/`, which LiteLLM 1.113.0 rejects)
  - `compression.py` + `compression_callback.py` — deterministic
    token/context compression on every chat call (normalise → dedupe
    → trim). Core requirement from Alex 2026-12-09: the router must
    beat the raw providers on tokens. Details + honest limits in README.
  - `measure-compression.py` — harness: `estimate` (offline) and
    `live` (router vs raw provider, after deploy)
  - `Dockerfile` — `python:3.12-slim`, `litellm[proxy]==1.113.0` (pinned;
    the `[proxy]` extra is required — see verification note below)
  - `render.yaml` — Render Blueprint, one free web service, `/health/liveliness`
  - `README.md` — full steps and limits (read it first)
- **Repo: NOT CHOSEN YET.** The parent must confirm/create the GitHub
  repo and push this folder to it before Job 2 can start. Do not invent
  a repo URL. When creating the Render service, set **Root Directory
  to `render-router/`**.

## Job 1 — Cloudflare API token (dash.cloudflare.com)

1. Sign in as `aiunited786@gmail.com` (Google sign-in).
2. **My Profile → API Tokens → Create Token** — a token with the
   **Workers AI** permission (Read is what chat completions need;
   narrowest template that includes it; never the global API key).
3. Copy: **Account ID** (Workers & Pages overview / dashboard home)
   and the **new token** (shown once only).
4. Save both in the Secure Vault. Do not paste them anywhere else.

Env var names for Job 2: `CLOUDFLARE_ACCOUNT_ID` = the Account ID
(note the name — LiteLLM's native Cloudflare provider reads exactly
this env var), `CF_API_TOKEN` = the token.

## Job 2 — Render Web Service (dashboard.render.com)

1. Sign in as `aiunited786@gmail.com` (Render account created 2026-12-09).
2. **New → Web Service → Build and deploy from a Git repository** —
   pick the repo from the step above.
3. Settings: Name `aiunited-router` (if taken, closest free name —
   report the actual URL); Region closest to UK / EU if offered;
   Branch `main` (or wherever the files were pushed);
   **Root Directory `render-router`**; Runtime **Docker**;
   Instance Type **Free**; Health Check Path `/health/liveliness`.
4. Environment variables (exact names, values from Job 1 + Vault):
   - `CLOUDFLARE_ACCOUNT_ID`
   - `CF_API_TOKEN`
   - `LITELLM_MASTER_KEY` — a NEW random value (`sk-` + 32 random hex
     chars). Generate it; do not reuse any other password. Save it in
     the Secure Vault.
   Optional (defaults fine, leave unset): `AIUNITED_COMPRESSION=0`
   disables compression; `AIUNITED_MAX_HISTORY_MESSAGES`,
   `AIUNITED_MAX_INPUT_TOKENS`; `AIUNITED_CONCISE_OUTPUT=1` (off by
   default — it changes answers; see README).
5. **Create Web Service**, wait for the first deploy to finish (first
   Docker build takes several minutes).

## What to report back

1. The live URL exactly as Render shows it
   (`https://<name>.onrender.com`).
2. `GET https://<name>.onrender.com/health/liveliness` returns **200** (no key needed)
   (confirm with a real request, not by assumption).
3. A test chat call result: `POST /v1/chat/completions` with model
   `aiunited-chat` and the master key as Bearer token — real reply, or
   the exact error body if it failed.
4. **No token or key values in the report.**

## After deploy (parent, not the browser task)

1. Write the health URL into
   `~/workspace/team-shared/p2p-network/render-router-url.txt`
   (e.g. `https://aiunited-router.onrender.com/health/liveliness`).
   NOTE: the keep-alive plan doc still says `/health` — update it to
   `/health/liveliness` too: plain `/health` returns 401 without the
   master key, so the ping cron would report FAIL forever.
2. Enable the cron `render-router-keep-alive` (every 10 minutes).
3. Run the live compression measurement (needs the real token):
   `CLOUDFLARE_ACCOUNT_ID=... CF_API_TOKEN=... LITELLM_MASTER_KEY=... python3 measure-compression.py live --router-url https://<name>.onrender.com`
   from the `render-router/` folder. Report the prompt-token saving
   from the provider's `usage` counts. Do NOT claim identical answers
   unless the two printed answers match in meaning.

## Local verification already done (2026-12-09, this VM)

- LiteLLM `1.113.0` installed in a venv from PyPI (released
  2026-12-08, not yanked). **Important catch found by the test:**
  plain `pip install litellm` does NOT include the proxy's
  dependencies — the first boot failed with `ModuleNotFoundError:
  No module named 'websockets'` ("Run `pip install
  'litellm[proxy]'`"). The Dockerfile now installs
  `litellm[proxy]==1.113.0`; the local test used the same.
- **Provider correction (boot-tested):** `openai_compatible/` is NOT
  a recognised provider in LiteLLM 1.113.0 (startup error: "LLM
  Provider NOT provided"), and `${CF_ACCOUNT_ID}` is NOT expanded in
  `api_base` (the literal text went to Cloudflare, 404). The config
  now uses the native `cloudflare/` provider, which builds its URL
  from the `CLOUDFLARE_ACCOUNT_ID` env var. With dummy values the
  request reached Cloudflare as
  `.../accounts/dummy-account-id/ai/v1/chat/completions` and failed
  with Cloudflare error 7003 (invalid account id) — correct URL,
  expected failure with dummy values. The live test in Job 2 is the
  real model check.
- **Health endpoint correction (boot-tested):** plain `GET /health`
  returns 401 without the master key, so Render's probe and the
  keep-alive ping must use `/health/liveliness` (200, no key).
  `GET /health/liveliness` returned **200** locally.
- **Compression hook verified in the running proxy:** the callback
  loaded (`Initialized Callbacks - [..., CompressionCallback ...]`)
  and a chat call with a duplicated system prompt + whitespace bloat
  logged `messages 3->2, est tokens 35->21 (saved 14, deduped 1,
  trimmed 0)`. The hook's own unit test also passed, and
  `AIUNITED_COMPRESSION=0` passes requests through untouched.
- **Measurement harness:** `measure-compression.py estimate` runs
  offline — fixed test conversation: 20 -> 18 messages, est. tokens
  404 -> 315 (89 saved, 22.0%). Those are LOCAL ESTIMATES, not the
  reported saving. The live router-vs-raw measurement needs the real
  token and can only run after deploy (see "After deploy" step 3).
- Model id `@cf/mistralai/mistral-small-3.1-24b-instruct` verified against
  Cloudflare's own docs. Cloudflare prefix caching exists (on by
  default for select models) but whether this model is one was NOT
  verified. Ponytail/Caveman/RTK: no reusable implementation exists
  in the workspace (harness toggles only, never built as code) —
  see README.
- No secret/token/key value appears in any file in this folder
  (checked by grep — only env-var names and placeholders).
