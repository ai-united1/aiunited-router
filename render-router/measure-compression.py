#!/usr/bin/env python3
"""Measure the aiUnited router's token compression: router vs raw provider.

Two modes:

  estimate  (default, OFFLINE — no server, no token, no cost)
      Runs the fixed test conversation through compression.py and prints
      estimated tokens before/after. This is the only mode that can run
      before the Render deploy. Estimates use tiktoken when available,
      else chars/4 — they are for budgeting, NOT the reported saving.

  live      (needs the real Cloudflare token — run AFTER the deploy)
      Sends the SAME fixed test conversation twice, with the same
      temperature (0) and max_tokens (256):
        1. RAW — straight to Cloudflare Workers AI's OpenAI-compatible
           endpoint (the raw provider, no router, no compression).
        2. ROUTER — through the LiteLLM proxy, which compresses the
           messages in its pre-call hook before forwarding.
      Prints the provider's own `usage` token counts for each side
      (prompt / completion / total), the saving, and whether the two
      answers were identical. All savings reported here come from the
      provider's usage counts, never from local estimates.

Usage:
  python3 measure-compression.py estimate
  CF_ACCOUNT_ID=... CF_API_TOKEN=... LITELLM_MASTER_KEY=... \\
      python3 measure-compression.py live \\
      --router-url https://aiunited-router.onrender.com

Env vars (live mode; never put values in this file):
  CF_ACCOUNT_ID, CF_API_TOKEN   — Cloudflare account + token (Workers AI)
  (the harness also accepts CLOUDFLARE_ACCOUNT_ID, the name the router
  itself uses — either works for the raw call)
  LITELLM_MASTER_KEY            — router master key (Bearer token)
  ROUTER_URL                    — or pass --router-url (default below)

Notes / honest limits:
  * Each live run spends a few hundred Neurons on each side (well within
    the 10,000/day free allocation, but it is real usage — run it once
    per deploy, not in a loop).
  * The two answers will almost certainly DIFFER in wording (same model,
    different prompt after compression, sampling). The harness prints
    both answers truncated so you can judge whether the meaning held.
    Do NOT claim "same answers, fewer tokens" unless the printed answers
    actually match in meaning — the input saving is the measured claim.
  * Completion tokens are reported, not promised: compression does not
    shrink outputs. If completion tokens fall, that is the model writing
    a shorter reply to a shorter prompt, not compression — say so.
  * If the provider returns cached-token counts in `usage`, they are
    printed as-is (prefix caching is Cloudflare-side, per model).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from compression import compress_messages, estimate_messages_tokens  # noqa: E402

UPSTREAM_MODEL = "@cf/mistralai/mistral-small-3.1-24b-instruct"
ROUTER_MODEL = "aiunited-chat"
DEFAULT_ROUTER_URL = "http://127.0.0.1:4000"
MAX_TOKENS = 256

# ---------------------------------------------------------------------------
# Fixed test conversation — deliberately bloated, the way a real long chat
# looks: the same system instructions re-sent, whitespace bloat, and a
# 10-turn history before the final question. Same input for both sides.
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "You are a helpful assistant for aiUnited, a platform that helps "
    "people earn points by playing games, doing surveys and using AI. "
    "Answer clearly and helpfully."
)

TEST_CONVERSATION: list[dict] = [
    {"role": "system", "content": SYSTEM_PROMPT},
    {"role": "system", "content": SYSTEM_PROMPT},  # duplicate system prompt
    {"role": "system", "content": SYSTEM_PROMPT},  # duplicate system prompt
    {
        "role": "user",
        "content": "Hi!   I   want   to   earn   points.\n\n\n\nHow   do   I   start?    ",
    },
    {
        "role": "assistant",
        "content": "Welcome! You can earn points by playing games, completing surveys, and using AI tools on aiUnited.",
    },
    {"role": "user", "content": "What games are there?"},
    {
        "role": "assistant",
        "content": "There are puzzle games, arcade games and quizzes. New games are added regularly.",
    },
    {"role": "user", "content": "Tell me about the surveys."},
    {
        "role": "assistant",
        "content": "Surveys pay points for your opinions. Each survey shows its points and estimated time before you start.",
    },
    {"role": "user", "content": "   Can    I   spend   points   on   AI?   \n\n\n"},
    {
        "role": "assistant",
        "content": "Yes — points can be spent on AI chat, image tools and marketplace items.",
    },
    {"role": "user", "content": "What is the marketplace?"},
    {
        "role": "assistant",
        "content": "The marketplace is where you spend points on products, gift cards and digital items.",
    },
    {"role": "user", "content": "How many points do I start with?"},
    {
        "role": "assistant",
        "content": "New accounts start with a welcome bonus. Check the Earn page for the current amount.",
    },
    {"role": "user", "content": "Is there a daily bonus?"},
    {
        "role": "assistant",
        "content": "Yes, there is a daily check-in bonus. Come back each day to claim it.",
    },
    {"role": "user", "content": "What about referrals?"},
    {
        "role": "assistant",
        "content": "You earn bonus points when friends join with your referral link and start earning.",
    },
    {
        "role": "user",
        "content": "Okay. In one short paragraph, summarise every way to earn points on aiUnited.",
    },
]


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:1000]
        raise RuntimeError(f"HTTP {e.code} from {url}: {body}") from e


def _answer_text(resp: dict) -> str:
    try:
        return resp["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _usage(resp: dict) -> dict:
    return resp.get("usage") or {}


def run_estimate() -> int:
    print("=== estimate mode (offline — local estimates only, NOT the reported saving) ===")
    print(f"Test conversation: {len(TEST_CONVERSATION)} messages")
    before = estimate_messages_tokens(TEST_CONVERSATION)
    compressed, report = compress_messages(TEST_CONVERSATION)
    print(f"Messages:            {report['messages_before']} -> {report['messages_after']}")
    print(f"Characters:          {report['chars_before']} -> {report['chars_after']}")
    print(f"Est. input tokens:   {report['est_tokens_before']} -> {report['est_tokens_after']}")
    print(f"Est. tokens saved:   {report['est_tokens_saved']}")
    if report["est_tokens_before"]:
        pct = 100.0 * report["est_tokens_saved"] / report["est_tokens_before"]
        print(f"Est. saving:         {pct:.1f}%")
    print(f"Deduped messages:    {report['deduped']}")
    print(f"Trimmed messages:    {report['trimmed']}")
    print(f"Concise output:      {report['concise_output']}")
    print()
    print("NOTE: these are local estimates. The real saving is measured in")
    print("live mode from the provider's own `usage` counts, after deploy.")
    return 0


def run_live(router_url: str) -> int:
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID") or os.environ.get("CF_ACCOUNT_ID")
    api_token = os.environ.get("CF_API_TOKEN")
    master_key = os.environ.get("LITELLM_MASTER_KEY")
    missing = [n for n, v in
               (("CLOUDFLARE_ACCOUNT_ID (or CF_ACCOUNT_ID)", account_id),
                ("CF_API_TOKEN", api_token),
                ("LITELLM_MASTER_KEY", master_key)) if not v]
    if missing:
        print(f"ERROR: live mode needs env vars: {', '.join(missing)} (not set)")
        return 2

    payload_common = {
        "messages": TEST_CONVERSATION,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
    }
    raw_url = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        f"/ai/v1/chat/completions"
    )
    router_url = router_url.rstrip("/") + "/v1/chat/completions"

    print("=== live mode: same conversation, raw provider vs router ===")
    print(f"Raw:    POST {raw_url}  model={UPSTREAM_MODEL}")
    print(f"Router: POST {router_url}  model={ROUTER_MODEL}")
    print()

    raw = _post_json(
        raw_url,
        {**payload_common, "model": UPSTREAM_MODEL},
        {"Authorization": f"Bearer {api_token}"},
    )
    router = _post_json(
        router_url,
        {**payload_common, "model": ROUTER_MODEL},
        {"Authorization": f"Bearer {master_key}"},
    )

    raw_u, router_u = _usage(raw), _usage(router)
    raw_ans, router_ans = _answer_text(raw), _answer_text(router)

    def row(label: str, u: dict) -> str:
        return (
            f"{label:<10} prompt={u.get('prompt_tokens', '?'):>6}  "
            f"completion={u.get('completion_tokens', '?'):>6}  "
            f"total={u.get('total_tokens', '?'):>6}"
        )

    print(row("RAW", raw_u))
    print(row("ROUTER", router_u))
    extra_raw = {k: v for k, v in raw_u.items()
                 if k not in ("prompt_tokens", "completion_tokens", "total_tokens")}
    extra_router = {k: v for k, v in router_u.items()
                    if k not in ("prompt_tokens", "completion_tokens", "total_tokens")}
    if extra_raw or extra_router:
        print(f"Extra usage fields — raw: {extra_raw}  router: {extra_router}")
    print()

    try:
        rp, cp = int(raw_u["prompt_tokens"]), int(router_u["prompt_tokens"])
        rc, cc = int(raw_u["completion_tokens"]), int(router_u["completion_tokens"])
        print(f"Prompt tokens saved:     {rp - cp} ({100.0 * (rp - cp) / rp:.1f}%)")
        print(f"Completion tokens diff:  {rc - cc} (not compression — see notes)")
        print(f"Total tokens saved:      {(rp + rc) - (cp + cc)}")
    except (KeyError, TypeError, ValueError):
        print("Could not compute savings: provider usage counts missing.")
    print()
    print(f"Answers identical: {raw_ans.strip() == router_ans.strip()}")
    print(f"RAW answer:    {raw_ans.strip()[:300]}")
    print(f"ROUTER answer: {router_ans.strip()[:300]}")
    print()
    print("Read this honestly: the prompt-token saving is the compression")
    print("result. Any completion-token difference is the model writing a")
    print("different-length reply to a different prompt — not compression.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["estimate", "live"], nargs="?", default="estimate")
    parser.add_argument("--router-url", default=os.environ.get("ROUTER_URL", DEFAULT_ROUTER_URL))
    args = parser.parse_args()
    if args.mode == "estimate":
        return run_estimate()
    return run_live(args.router_url)


if __name__ == "__main__":
    raise SystemExit(main())
