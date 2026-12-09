"""aiUnited router — deterministic token/context compression (pure functions).

No LiteLLM import here, so this module is unit-testable on its own and the
measurement harness can import it without a server.

What it does (input side only — that is where the real, honest win is):
  1. NORMALISE — collapse runs of 3+ newlines to one blank line, strip
     trailing whitespace, collapse runs of spaces (outside fenced code
     blocks and markdown-table rows, which are left byte-identical).
  2. DEDUPE — drop exact-duplicate consecutive messages and repeated
     identical system prompts (apps often re-send the same instructions
     every turn). Keeps the FIRST copy.
  3. TRIM — keep every system message plus the most recent turns, within
     a message-count cap and an estimated-input-token budget. Oldest
     non-system turns are dropped first. Dropped turns are GONE (no fake
     summary is invented), and NO marker is inserted — inserting one
     would change the prompt prefix on every request and defeat
     Cloudflare's prefix caching (see README).

What it does NOT do:
  * No model-call summarisation. Summarising old turns with the model
    costs tokens itself and can distort context; v1 is deterministic
    only. A summary step can be added later if measurement shows the
    history is where the tokens go.
  * No output "compression". Output tokens cannot be reduced without
    changing the answer. The only output-side lever is
    AIUNITED_CONCISE_OUTPUT=1, which appends a "answer concisely"
    instruction to the system prompt. It is OFF by default, it DOES
    change answers, and the harness measures it separately if enabled.
  * No prompt-caching claim of its own. Cloudflare Workers AI does
    prefix caching (on by default for select models; cached input
    tokens billed at a discounted rate). This module HELPS it by keeping
    the system prompt first, byte-stable, with no timestamps in it —
    but whether @cf/mistralai/mistral-small-3.1-24b-instruct specifically is a
    prefix-caching model was NOT verified (Cloudflare lists that per
    model page). The harness reports cached-token counts from `usage`
    when the provider returns them.

Token counting: tiktoken cl100k_base when importable (it ships with
LiteLLM, so it is present in the Docker image), else a conservative
len(text)//4 estimate. Estimates are used ONLY for the trim budget;
all reported savings in the harness come from the provider's own
`usage` token counts, never from these estimates.
"""

from __future__ import annotations

import os
import re

# ---------------------------------------------------------------------------
# Configuration (env vars; read fresh on every call so a restart is not
# needed to flip them in tests — in production they are set once in Render)
# ---------------------------------------------------------------------------

DEFAULT_MAX_HISTORY_MESSAGES = 20
DEFAULT_MAX_INPUT_TOKENS = 6000


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def compression_enabled() -> bool:
    """AIUNITED_COMPRESSION=0 disables all compression (raw passthrough)."""
    return os.environ.get("AIUNITED_COMPRESSION", "1") != "0"


def concise_output_enabled() -> bool:
    """AIUNITED_CONCISE_OUTPUT=1 appends a brevity instruction. Off by default."""
    return os.environ.get("AIUNITED_CONCISE_OUTPUT", "0") == "1"


CONCISE_INSTRUCTION = (
    "Answer concisely: give the shortest correct answer, "
    "no extra explanation unless asked."
)


# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------

_ENCODER = None
_ENCODER_TRIED = False


def _get_encoder():
    global _ENCODER, _ENCODER_TRIED
    if not _ENCODER_TRIED:
        _ENCODER_TRIED = True
        try:
            import tiktoken  # type: ignore

            _ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _ENCODER = None
    return _ENCODER


def estimate_tokens(text: str) -> int:
    """Rough token count for budgeting only. Never used for reported savings."""
    if not text:
        return 0
    enc = _get_encoder()
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            pass
    return max(1, len(text) // 4)


def estimate_messages_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, str):
            total += estimate_tokens(content) + 4  # ~4 tokens of role overhead
        elif isinstance(content, list):  # content parts
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    total += estimate_tokens(part["text"]) + 4
    return total


# ---------------------------------------------------------------------------
# Step 1 — normalise (code fences and table rows untouched)
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^(\s*)(```|~~~)")


def _normalise_plain(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        stripped = line.rstrip()
        # Markdown table rows: leave spacing alone (alignment matters).
        if stripped.lstrip().startswith("|"):
            lines.append(stripped)
        else:
            lines.append(re.sub(r" {2,}", " ", stripped))
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)  # 3+ newlines -> one blank line
    return out.strip()


def normalize_text(text: str) -> str:
    """Collapse blank-line/space bloat, preserving fenced code blocks verbatim."""
    if "```" not in text and "~~~" not in text:
        return _normalise_plain(text)
    parts: list[str] = []
    in_fence = False
    buf: list[str] = []

    def flush_plain() -> None:
        if buf:
            parts.append(_normalise_plain("\n".join(buf)))
            buf.clear()

    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            if in_fence:
                buf.append(line)
                parts.append("\n".join(buf))
                buf.clear()
                in_fence = False
            else:
                flush_plain()
                buf.append(line)
                in_fence = True
        elif in_fence:
            buf.append(line)
        else:
            buf.append(line)
    if buf:
        if in_fence:
            parts.append("\n".join(buf))
        else:
            flush_plain()
    return "\n\n".join(p for p in parts if p != "")


# ---------------------------------------------------------------------------
# Step 2 — dedupe
# ---------------------------------------------------------------------------

def _content_str(message: dict) -> str:
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


def dedupe_messages(messages: list[dict]) -> tuple[list[dict], int]:
    """Drop exact-duplicate consecutive messages and repeated system prompts."""
    kept: list[dict] = []
    seen_system: set[str] = set()
    dropped = 0
    prev_key = None
    for m in messages:
        role = m.get("role", "")
        content = _content_str(m)
        if role == "system":
            if content in seen_system:
                dropped += 1
                continue
            seen_system.add(content)
        key = (role, content)
        if key == prev_key:
            dropped += 1
            continue
        prev_key = key
        kept.append(m)
    return kept, dropped


# ---------------------------------------------------------------------------
# Step 3 — trim history to a budget (system messages always kept)
# ---------------------------------------------------------------------------

def trim_history(
    messages: list[dict],
    max_messages: int,
    max_input_tokens: int,
) -> tuple[list[dict], int]:
    """Keep system messages + most recent turns within both budgets."""
    if not messages:
        return messages, 0
    system = [m for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    dropped = 0
    # Message-count cap: drop oldest non-system turns first.
    while len(system) + len(rest) > max_messages and rest:
        rest.pop(0)
        dropped += 1
    # Token budget: keep dropping oldest non-system turns. Always keep
    # at least the final user message so the request still asks something.
    while rest and estimate_messages_tokens(system + rest) > max_input_tokens:
        if len(rest) <= 1:
            break
        rest.pop(0)
        dropped += 1
    return system + rest, dropped


# ---------------------------------------------------------------------------
# Whole pipeline
# ---------------------------------------------------------------------------

def compress_messages(
    messages: list[dict],
    max_messages: int | None = None,
    max_input_tokens: int | None = None,
) -> tuple[list[dict], dict]:
    """Run normalise -> dedupe -> trim. Returns (new_messages, report)."""
    if max_messages is None:
        max_messages = _env_int("AIUNITED_MAX_HISTORY_MESSAGES", DEFAULT_MAX_HISTORY_MESSAGES)
    if max_input_tokens is None:
        max_input_tokens = _env_int("AIUNITED_MAX_INPUT_TOKENS", DEFAULT_MAX_INPUT_TOKENS)

    before_msgs = len(messages)
    before_chars = sum(len(_content_str(m)) for m in messages)
    before_tokens = estimate_messages_tokens(messages)

    # 1. normalise (in place on shallow copies; never mutate caller data)
    normalised = [
        {**m, "content": normalize_text(_content_str(m))} if isinstance(m.get("content"), str) else {**m}
        for m in messages
    ]
    # 2. dedupe
    deduped, deduped_n = dedupe_messages(normalised)
    # 3. trim
    trimmed, trimmed_n = trim_history(deduped, max_messages, max_input_tokens)

    after_chars = sum(len(_content_str(m)) for m in trimmed)
    after_tokens = estimate_messages_tokens(trimmed)
    report = {
        "messages_before": before_msgs,
        "messages_after": len(trimmed),
        "chars_before": before_chars,
        "chars_after": after_chars,
        "est_tokens_before": before_tokens,
        "est_tokens_after": after_tokens,
        "est_tokens_saved": before_tokens - after_tokens,
        "deduped": deduped_n,
        "trimmed": trimmed_n,
        "concise_output": concise_output_enabled(),
    }
    return trimmed, report


def maybe_add_concise_instruction(messages: list[dict]) -> list[dict]:
    """Append the brevity instruction to the first system message, if enabled.

    OFF by default. This CHANGES answers (shorter replies) — it is not
    free compression, and it changes the system prompt, which can defeat
    prefix caching for that session. Only enable it deliberately.
    """
    if not concise_output_enabled():
        return messages
    out = [dict(m) for m in messages]
    for m in out:
        if m.get("role") == "system" and isinstance(m.get("content"), str):
            if CONCISE_INSTRUCTION not in m["content"]:
                m["content"] = m["content"].rstrip() + "\n" + CONCISE_INSTRUCTION
            return out
    out.insert(0, {"role": "system", "content": CONCISE_INSTRUCTION})
    return out
