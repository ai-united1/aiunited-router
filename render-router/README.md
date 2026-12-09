# Render router — dev stand-in (our own proxy)

## What this is

A dev-only bridge so the aiUnited chat app can call **one** white-label
model, `aiunited-chat`, through an OpenAI-compatible endpoint while the
real own-network router (our own proxy in front of the models on our own devices)
is still being built.

```
chat app  →  https://<name>.onrender.com/v1/chat/completions   (our own proxy, free tier)
                →  Cloudflare Workers AI (OpenAI-compatible REST API)
                       model @cf/mistralai/mistral-small-3.1-24b-instruct
```

- **White-label name clients use:** `aiunited-chat`. The upstream model
  id is never exposed to clients.
- **Upstream:** Cloudflare Workers AI, free tier — 10,000 Neurons/day,
  resets 00:00 UTC, $0.011 per 1,000 Neurons above that (Workers Paid).
  Model pricing (Cloudflare pricing page, 2026-12-09):
  `@cf/mistralai/mistral-small-3.1-24b-instruct` = $0.351 / 1M input tokens,
  $0.555 / 1M output tokens.
- **NOT production.** Free-tier instances are "not intended for
  production" (the host's own docs). This stand-in exists only so dev and
  testing can proceed before the always-on host (our own free server, once
  the card step clears) is ready.
- **Nothing points at the laptop model server.** The free host cannot reach the
  100.x private-network IPs in the laptop proxy config
  (`~/workspace/team-shared/p2p-setup/litellm-config.yaml`) — that
  config is separate and untouched.
- **No third-party free-tier keys for end users.** Only
  our Cloudflare-backed proxy, whose terms were checked (see "Terms" below).

## Files

| File | What it is |
| --- | --- |
| `render-litellm-config.yaml` | Our proxy config: one model, `aiunited-chat` → `@cf/mistralai/mistral-small-3.1-24b-instruct` via the native `cloudflare/` provider, secrets from env vars only |
| `compression.py` | Deterministic token compression (normalise → dedupe → trim); no framework import, unit-testable on its own |
| `compression_callback.py` | Our proxy's `CustomLogger` pre-call hook that runs the compression on every chat call; loaded from the config's `callbacks:` |
| `measure-compression.py` | Measurement harness: `estimate` (offline) and `live` (router vs raw provider, after deploy) |
| `Dockerfile` | `python:3.12-slim` + `litellm[proxy]==1.113.0` (pinned, verified on PyPI 2026-12-09; the `[proxy]` extra is required — plain `litellm` omits proxy deps and the server fails to boot), serves on Render's `$PORT` |
| `render.yaml` | Render Blueprint: one free web service, health check `/health/liveliness`, 3 env vars (`sync: false` — set in dashboard, never in the file) |
| `README.md` | This file |
| `DEPLOY-BRIEF.md` | Short exact brief to hand to a browser task for the two dashboard jobs |

## How the browser task deploys it (exact dashboard steps)

### Step 0 — Get these files into a GitHub repo first

Render deploys from git, not from this workspace. Push this folder
(`render-router/`) to a GitHub repo first. **No repo has been chosen
yet — do not invent one.** The parent must confirm which repo (or
create one) before the browser task starts. When the Render service is
created, set its **Root Directory to `render-router/`** (the folder
holding the `Dockerfile` and `render.yaml`).

### Step 1 — Cloudflare API token (dash.cloudflare.com)

1. Sign in to Cloudflare as `aiunited786@gmail.com` (Google sign-in).
2. Go to **My Profile → API Tokens → Create Token**.
3. Create a token with the **Workers AI** permission (Read is what the
   chat-completions endpoint needs — use the narrowest template that
   includes it; do not use the global API key).
4. Copy two values from the dashboard:
   - **Account ID** — shown on the Workers & Pages overview / dashboard
     home (right-hand sidebar). This is `CLOUDFLARE_ACCOUNT_ID`
     (note the name — our proxy's native Cloudflare provider reads
     exactly this env var; see the config note).
   - **The new token** (shown once only). This is `CF_API_TOKEN`.
5. Save both in the Secure Vault. **Never paste them into chat, a file,
   or the repo.**

### Step 2 — Render Web Service (dashboard.render.com)

1. Sign in to Render as `aiunited786@gmail.com` (Google sign-in if
   offered; the Render account was created 2026-12-09).
2. **New → Web Service → Build and deploy from a Git repository**,
   pick the repo from Step 0.
3. Settings:
   - **Name:** `aiunited-router` (URL becomes
     `https://aiunited-router.onrender.com` — if taken, pick the
     closest free name and report the actual URL).
   - **Region:** pick the closest to the UK offered (Frankfurt if
     listed; do not use a US region if an EU one is offered).
   - **Branch:** the branch the files were pushed to (usually `main`).
   - **Root Directory:** `render-router`
   - **Runtime:** Docker (the `Dockerfile` in this folder is used).
   - **Instance Type:** **Free** (512 MB RAM, 0.1 CPU).
   - **Health Check Path:** `/health/liveliness` (already in `render.yaml` — see note below).
4. **Environment variables** — add exactly these three (values from
   Step 1 and the Vault; the master key is a new random value, e.g.
   `sk-` + 32 random hex characters — generate it, do not reuse any
   other password):
   - `CLOUDFLARE_ACCOUNT_ID`
   - `CF_API_TOKEN`
   - `LITELLM_MASTER_KEY`

   Optional compression tuning (defaults are fine — leave unset unless
   there is a reason to change them):
   - `AIUNITED_COMPRESSION` — `0` disables compression entirely
     (raw passthrough). Default on.
   - `AIUNITED_MAX_HISTORY_MESSAGES` — default `20` (system messages
     always kept).
   - `AIUNITED_MAX_INPUT_TOKENS` — default `6000` (estimated tokens).
   - `AIUNITED_CONCISE_OUTPUT` — `1` appends a brevity instruction.
     **Off by default: it changes answers.** See "Token compression".
5. Click **Create Web Service** and wait for the first deploy to
   finish (first Docker build takes several minutes).
6. Open `https://<name>.onrender.com/health/liveliness` — it must return
   **HTTP 200**. Then test a chat call (see "Verify it works" below).

### Step 3 — Report back (what the browser task must return)

- The live service URL, exactly as Render shows it
  (`https://<name>.onrender.com`).
- Confirmation that `GET /health/liveliness` returns **200** (no key needed).
- Confirmation that a test chat call to `aiunited-chat` returned a real
  reply (or the exact error if it did not).
- Nothing else — **no token or key values in the report.**

### Step 4 — Wire up the keep-alive (parent, after the URL exists)

1. Write the full health URL into
   `~/workspace/team-shared/p2p-network/render-router-url.txt`
   (e.g. `https://aiunited-router.onrender.com/health/liveliness`).
2. Enable the cron `render-router-keep-alive` (every 10 minutes).
   Details: `~/workspace/team-shared/p2p-network/keep-alive-ping-plan-2026-12-09.md`.

## Verify it works (after deploy)

```bash
# Health — must be 200 (this is what the keep-alive pings):
curl -s -o /dev/null -w "%{http_code}\n" https://<name>.onrender.com/health/liveliness

# Chat — replace <MASTER_KEY> with the LITELLM_MASTER_KEY from the Vault:
curl https://<name>.onrender.com/v1/chat/completions \
  -H "Authorization: Bearer <MASTER_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"model": "aiunited-chat",
       "messages": [{"role": "user", "content": "Say hello in one short sentence."}]}'
```

Expected: a normal OpenAI-shaped JSON reply. If the reply is an
error, read the error body — a Cloudflare 401 means the token is wrong
or lacks Workers AI permission; a 429 / Neuron error means the daily
10,000-Neuron free allocation is used up (resets 00:00 UTC).

Note: plain `GET /health` returns **401 without the master key** (and
`200` with it, reporting per-endpoint health) — that is why Render's
health check and the keep-alive ping use `/health/liveliness`, which
returns 200 unauthenticated. Do not "fix" this by removing the master
key.

## Token compression — how the router beats the raw provider

Alex's requirement (2026-12-09): the router must be **better than the
raw providers** — fewer tokens in and out, without losing the context
of the prompt. This is a core requirement, not an extra.

### What it does (input side — where the real win is)

A pre-call hook in our own proxy (`compression_callback.py`, a `CustomLogger`
subclass loaded from the config's `callbacks:`) rewrites `messages`
before every chat call, in three deterministic steps
(`compression.py`, no model call, no extra cost):

1. **Normalise** — collapse runs of 3+ newlines to one blank line,
   strip trailing whitespace, collapse repeated spaces. Fenced code
   blocks and markdown-table rows are left byte-identical.
2. **Dedupe** — drop exact-duplicate consecutive messages and repeated
   identical system prompts (apps commonly re-send the same
   instructions every turn). The first copy is kept.
3. **Trim** — keep every system message plus the most recent turns,
   within a message cap (default 20) and an estimated-input-token
   budget (default 6,000). Oldest non-system turns are dropped first.
   Dropped turns are gone — no fake summary is invented — and **no
   marker is inserted**, because a marker would change the prompt
   prefix on every request and defeat Cloudflare's prefix caching.

The hook is **fail-open**: any error inside it returns the original
request untouched, so a compression bug can never break a chat call.
Every request logs one line, e.g.
`messages 3->2, est tokens 35->21 (saved 14, deduped 1, trimmed 0)`.

### What it does NOT do — honest limits

- **Output tokens cannot be "compressed" without changing the answer.**
  There is no free output-side saving. The only output lever is
  `AIUNITED_CONCISE_OUTPUT=1`, which appends "answer concisely" to
  the system prompt. It is **off by default**, it **does change
  answers** (shorter replies), and it changes the system prompt, which
  can defeat prefix caching. Do not claim "same answers, fewer output
  tokens" — the harness reports completion tokens as measured, and any
  difference there is the model writing a shorter reply to a shorter
  prompt, not compression.
- **No model-call summarisation in v1.** Summarising old turns with
  the model costs tokens itself and can distort context. If
  measurement shows history is where the tokens go, a summary step
  can be added later — with its own cost counted.
- **No prompt-caching claim of its own.** Cloudflare Workers AI does
  prefix caching (on by default for select models; cached input tokens
  billed at a discounted rate; exact prefix match required; static
  content first, no timestamps in the system prompt). This router
  helps it by keeping the system prompt first and byte-stable — but
  whether `@cf/mistralai/mistral-small-3.1-24b-instruct` specifically is a
  prefix-caching model was **not verified** (Cloudflare lists that per
  model page). The harness prints cached-token counts from `usage`
  when the provider returns them.
- **The proxy framework's own built-in compression does not apply here.**
  Version 1.113.0 ships a `compression_interception` callback, but it
  is Anthropic `/v1/messages` only, with a 200,000-token trigger —
  wrong API, wrong scale for this router. Our hook is the mechanism.
- **Ponytail / Caveman / RTK are not reusable here.** Checked the
  workspace 2026-12-09 (`skills-and-basic-data.md`,
  `skills-consolidation-plan.md`, `fullstack-it-lists.md`): Ponytail
  and Caveman were **harness UI toggles** (reply-shortening modes),
  not code; RTK compression is named but never defined or implemented
  anywhere; the proposed portable `token-saver-team` skill was **never
  created** (needs Alex's approval). There is no existing
  Ponytail/Caveman/RTK implementation to plug into the router — the
  principle (shorten, summarise, don't repeat) is what this hook
  implements, fresh, in the router itself. Nothing was invented about
  what those toggles do.

### Measuring it

`measure-compression.py` — two modes, same fixed test conversation
(duplicated system prompts, whitespace bloat, 10-turn history):

```bash
# Offline estimate — runs NOW, no server, no token, no cost:
python3 measure-compression.py estimate
# Local result 2026-12-09: 20 -> 18 messages, est. tokens 404 -> 315
# (89 saved, 22.0%). Estimates only — NOT the reported saving.

# Live measurement — AFTER the Render deploy, with the real token:
CLOUDFLARE_ACCOUNT_ID=... CF_API_TOKEN=... LITELLM_MASTER_KEY=... \
  python3 measure-compression.py live \
  --router-url https://<name>.onrender.com
```

Live mode sends the same conversation twice (temperature 0,
max_tokens 256): once straight to Cloudflare (raw provider) and once
through the router, then prints the provider's own `usage` counts for
each side (prompt / completion / total), the prompt-token saving, and
whether the two answers were identical. **All reported savings come
from the provider's usage counts, never from local estimates.** Each
live run spends a few hundred Neurons on each side — run it once per
deploy, not in a loop.

## Run it locally (dev only, for testing the config)

```bash
python3 -m venv .venv && .venv/bin/pip install "litellm[proxy]==1.113.0"
CLOUDFLARE_ACCOUNT_ID=dummy CF_API_TOKEN=dummy \
LITELLM_MASTER_KEY=dummy-master-key \
  .venv/bin/litellm --config render-litellm-config.yaml --port 4000
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:4000/health/liveliness  # expect 200
```

With dummy values the server boots and `/health/liveliness` returns 200; a model
call is **expected to fail** — with dummy values Cloudflare returns
error 7003 ("Could not route ... perhaps your object identifier is
invalid?"), which proves the request reached Cloudflare with a
well-formed URL. That is not a config failure. Verified locally
2026-12-09 — see the verification note in `DEPLOY-BRIEF.md`.

Local quirk (this VM only, not Render): the VM sets `NO_PROXY` with
bracketed IPv6 entries (`[::1]`, `[fd8b:...]`), which makes the proxy's
startup crash in httpx (`InvalidURL: Invalid port: ':1]'`). Boot
local tests with `env -u NO_PROXY -u no_proxy ...` in front of the
proxy command. The free host does not set those variables, so the deploy
is unaffected.

## Honest limits

- **Render free: 750 instance-hours/month per workspace.** One service
  kept warm 24/7 uses 720h (30-day month) / 744h (31-day month) — only
  6h headroom in a 31-day month. **One always-warm free service per
  workspace, and no other free service in that workspace**, or Render
  suspends all free services until next month. Check dashboard usage
  weekly.
- **Sleeps without pings.** A free service spins down after 15 minutes
  idle; first request after that takes ~1 minute to wake. The
  10-minute keep-alive cron exists for exactly this reason.
- **Workers AI free: 10,000 Neurons/day, shared across all models.**
  At this model's rates that is roughly 390k input tokens or 133k
  output tokens a day if used one way only — in practice far less once
  a reply mixes both. When it runs out, calls fail until 00:00 UTC.
  Some newer frontier models (Kimi K2.6, GLM-5.3, DeepSeek V4) need a
  paid billing method — this stand-in deliberately uses the small
  Llama 3.1 8B model, which does not.
- **No SLA, no support on free tiers.** Either side can change limits
  or suspend the service. This is a dev bridge, not the product's home.
- **Keep-alive pinging is a grey area:** Render's docs describe
  inbound traffic resetting the idle window and do not ban it, but
  some providers treat keep-alive pinging as free-tier abuse. The
  interval is kept modest (10 minutes, not every minute).

## Terms — what was checked 2026-12-09

- Cloudflare's **Self-Serve Subscription Agreement §2.2.1
  (Restrictions)** — the list of forbidden uses — contains **no ban on
  commercial use and no ban on using Workers AI as the backend of your
  own app**. The one selling-related rule is: do not "process or
  collect personal or business credit card information on any web
  property that is receiving Free Services" — so card details must
  never be collected on a site/service on the free tier; use a hosted
  checkout (e.g. Stripe Checkout) if payments ever touch this stack.
  Cloudflare's own community staff have said the same ("There are no
  'non-commercial' restrictions on any Cloudflare free services").
- **Not a clean bill for every future use.** The "Free plan" is still
  pitched as "for personal or hobby projects that aren't business-
  critical", Cloudflare can end a free service at its sole discretion,
  and there is no SLA. Nothing found forbids this dev stand-in, but
  this is a terms reading, not legal advice — re-check the live
  agreement before this backend serves real paying users, and move to
  Workers Paid ($0.011/1,000 Neurons above the free allocation) once
  the product earns.
- **Render free** is documented as not for production; the keep-alive
  note above applies.

Sources: Cloudflare Workers AI pricing page
(`developers.cloudflare.com/workers-ai/platform/pricing/`) and
OpenAI-compatibility docs
(`developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility`).
