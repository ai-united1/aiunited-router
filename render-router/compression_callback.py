"""aiUnited router — LiteLLM pre-call compression callback.

Loaded by the proxy from render-litellm-config.yaml:

    litellm_settings:
      callbacks: ["compression_callback.compression_callback"]

LiteLLM resolves that dotted path relative to the config file
(`get_instance_fn` loads <config-dir>/compression_callback.py), so this
file must ship next to the yaml — the Dockerfile COPYs it in.

Mechanism (verified against the installed LiteLLM 1.113.0):
CustomLogger.async_pre_call_hook(user_api_key_dict, cache, data, call_type)
runs on the proxy before the request is sent, and returning a modified
`data` dict passes the modified request into LiteLLM. This is the same
pattern as LiteLLM's own shipped example
(litellm/proxy/example_config_yaml/custom_callbacks1.py).

Behaviour:
  * Only touches chat-completion calls that carry a `messages` list.
    Everything else passes through untouched.
  * If AIUNITED_COMPRESSION=0, returns `data` unchanged (raw passthrough).
  * Otherwise runs compression.compress_messages() (normalise -> dedupe
    -> trim) and, only if AIUNITED_CONCISE_OUTPUT=1, appends the brevity
    instruction (off by default — it changes answers).
  * Fail-open: ANY exception inside the hook returns the original data
    unchanged, so a compression bug can never break a chat call. The
    failure is logged, never raised.
  * The per-request report is logged (one line) and stashed in
    data["metadata"]["compression"] so it can surface in logs.
"""

from __future__ import annotations

import importlib.util
import logging
import os

from litellm.integrations.custom_logger import CustomLogger

# Load compression.py by file path (next to this file), NOT by plain
# `import compression`: LiteLLM loads this module via
# importlib.spec_from_file_location, so the config directory is not
# necessarily on sys.path, and a bare import would fail on Render.
_COMPRESSION_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "compression.py")
_spec = importlib.util.spec_from_file_location("aiunited_compression", _COMPRESSION_PATH)
if _spec is None or _spec.loader is None:
    raise ImportError(f"Could not load {_COMPRESSION_PATH}")
_compression = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_compression)
compression_enabled = _compression.compression_enabled
compress_messages = _compression.compress_messages
maybe_add_concise_instruction = _compression.maybe_add_concise_instruction

logger = logging.getLogger("aiunited.compression")
# Make the per-request line visible regardless of LiteLLM's logging
# config: the default root level is WARNING, so a plain logger.info()
# here was silently swallowed (found in the local boot test — the hook
# ran, but its log line never appeared). Own logger, own handler, INFO.
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s: %(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False


class CompressionCallback(CustomLogger):
    """Pre-call hook: compress `messages` before LiteLLM sends them upstream."""

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        try:
            messages = data.get("messages") if isinstance(data, dict) else None
            if not isinstance(messages, list) or not messages:
                return data
            if call_type not in ("completion", "acompletion"):
                return data
            if not compression_enabled():
                return data

            compressed, report = compress_messages(messages)
            compressed = maybe_add_concise_instruction(compressed)
            data["messages"] = compressed

            metadata = data.get("metadata")
            if not isinstance(metadata, dict):
                metadata = {}
                data["metadata"] = metadata
            metadata["compression"] = report
            logger.info(
                "aiunited compression: messages %s->%s, est tokens %s->%s "
                "(saved %s, deduped %s, trimmed %s)",
                report["messages_before"],
                report["messages_after"],
                report["est_tokens_before"],
                report["est_tokens_after"],
                report["est_tokens_saved"],
                report["deduped"],
                report["trimmed"],
            )
            return data
        except Exception as exc:  # fail-open: never break the chat call
            logger.warning("aiunited compression failed, passing through: %s", exc)
            return data


# Module-level instance — this is the name the config's dotted path
# ("compression_callback.compression_callback") resolves to. LiteLLM
# requires an instance, not the class: a bare class loads silently and
# is then skipped on every request.
compression_callback = CompressionCallback()
