# ai_service.py
"""
Thin wrapper around the Gemini SDK used by every AI feature in StudyBuddy.

Why it exists:
* One place for model name, token limits, temperature and system prompts.
* Retries with back-off on rate limits / transient 5xx errors, then a fallback model.
* Complete answers: if Gemini stops because it hit the output-token limit, the
  wrapper automatically asks it to continue and stitches the parts together,
  so long, detailed answers are never cut off mid-sentence.
"""
from __future__ import annotations

import json
import logging
import os
import time

from google import genai
from google.genai import types
from google.genai.errors import APIError

log = logging.getLogger("studybuddy.ai")

# NOTE: gemini-2.5-* models are retired for new API keys (they return 404), which is
# what made the old app fall back to one-line web snippets. Override in .env if needed.
PRIMARY_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_FALLBACK_MODELS", "gemini-3-flash-preview,gemini-flash-lite-latest").split(",") if m.strip()]
MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "16384"))
THINKING_BUDGET = int(os.getenv("GEMINI_THINKING_BUDGET", "2048"))   # only used by 2.5 models
REQUEST_TIMEOUT_MS = int(os.getenv("GEMINI_TIMEOUT_SECONDS", "180")) * 1000
MAX_CONTINUATIONS = 3
RETRYABLE = {429, 500, 502, 503}      # retried on the same model; 504/timeouts move to the next model

CONTINUE_PROMPT = (
    "Your previous answer was cut off because of the length limit. Continue EXACTLY where you "
    "stopped - do not repeat anything already written, do not add a preamble, keep the same "
    "formatting, and finish the answer completely."
)


class AIUnavailable(RuntimeError):
    pass


class AIService:
    def __init__(self, api_key: str | None):
        self.client = None
        self.error = None
        if api_key and not api_key.startswith("YOUR_"):
            try:
                self.client = genai.Client(api_key=api_key,
                                           http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS))
            except Exception as e:  # pragma: no cover - depends on environment
                self.error = str(e)
                log.error("Gemini client initialization failed: %s", e)
        else:
            self.error = "GEMINI_API_KEY is not configured"

    @property
    def available(self) -> bool:
        return self.client is not None

    # ------------------------------------------------------------------ core
    def _config(self, model, system, max_tokens, temperature, json_mode, thinking):
        cfg = dict(max_output_tokens=max_tokens)
        if not model.startswith("gemini-3") and "latest" not in model:
            cfg["temperature"] = temperature   # Gemini 3 is tuned for its default temperature
        if system:
            cfg["system_instruction"] = system
        if json_mode:
            cfg["response_mime_type"] = "application/json"
        if model.startswith("gemini-2.5"):
            budget = THINKING_BUDGET if thinking else 0
            if "pro" in model:  # 2.5 Pro cannot disable thinking (min budget 128)
                budget = max(budget, 128)
            cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
        return types.GenerateContentConfig(**cfg)

    def _call(self, model, contents, config):
        delay = 2.0
        for attempt in range(2):
            try:
                return self.client.models.generate_content(model=model, contents=contents, config=config)
            except APIError as e:
                code = getattr(e, "code", None)
                if code in RETRYABLE and attempt < 1:
                    log.warning("Gemini %s on %s - retrying in %.1fs", code, model, delay)
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise

    @staticmethod
    def _text(response) -> str:
        text = ""
        try:  # join the answer's text parts (skip thought summaries / signatures)
            for part in response.candidates[0].content.parts or []:
                if getattr(part, "text", None) and not getattr(part, "thought", False):
                    text += part.text
        except Exception:
            text = ""
        if text:
            return text
        # blocked or empty response - surface a helpful reason
        try:
            fb = response.prompt_feedback
            if fb and fb.block_reason:
                return f"⚠️ The request was blocked by the AI safety filter ({fb.block_reason}). Try rephrasing."
        except Exception:
            pass
        return ""

    @staticmethod
    def _truncated(response) -> bool:
        try:
            reason = response.candidates[0].finish_reason
            return reason == types.FinishReason.MAX_TOKENS or str(reason).endswith("MAX_TOKENS")
        except Exception:
            return False

    def generate(self, contents, *, system=None, max_tokens=MAX_OUTPUT_TOKENS, temperature=0.4,
                 json_mode=False, thinking=True, complete=True) -> str:
        """Generate text. `contents` is a prompt string or a list of {role, parts} dicts."""
        if not self.available:
            raise AIUnavailable(self.error or "AI service not initialized")
        if isinstance(contents, str):
            contents = [{"role": "user", "parts": [{"text": contents}]}]

        last_error = None
        for model in [PRIMARY_MODEL] + [m for m in FALLBACK_MODELS if m != PRIMARY_MODEL]:
            try:
                config = self._config(model, system, max_tokens, temperature, json_mode, thinking)
                response = self._call(model, contents, config)
                text = self._text(response)
                parts = [text]
                convo = list(contents)
                rounds = 0
                while complete and not json_mode and self._truncated(response) and rounds < MAX_CONTINUATIONS:
                    rounds += 1
                    convo = convo + [
                        {"role": "model", "parts": [{"text": parts[-1]}]},
                        {"role": "user", "parts": [{"text": CONTINUE_PROMPT}]},
                    ]
                    response = self._call(model, convo, config)
                    more = self._text(response)
                    if not more:
                        break
                    parts.append(more)
                result = "".join(parts).strip()
                if result:
                    return result
                last_error = RuntimeError("Empty response from model")
            except APIError as e:
                last_error = e
                log.warning("Model %s failed: %s", model, e)
                code = getattr(e, "code", None)
                if code in (400, 401, 403):  # bad request / key - another model won't help
                    break
            except Exception as e:  # network errors / client-side timeouts -> try the next model
                last_error = e
                log.warning("Model %s failed: %s", model, e)
        if isinstance(last_error, APIError):
            raise last_error
        raise RuntimeError(str(last_error) if last_error else "AI request failed")

    def generate_json(self, prompt, *, system=None, max_tokens=4096, temperature=0.2):
        text = self.generate(prompt, system=system, max_tokens=max_tokens, temperature=temperature,
                             json_mode=True, thinking=False, complete=False)
        text = text.strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text[text.find("\n") + 1:] if "\n" in text else text
        return json.loads(text)


def history_to_contents(history, limit=10, max_chars=6000):
    """Convert UI chat history [{role:'user'|'ai', text}] into Gemini contents."""
    contents = []
    for msg in (history or [])[-limit:]:
        if not isinstance(msg, dict):
            continue
        text = str(msg.get("text", "")).strip()
        if not text:
            continue
        role = "user" if msg.get("role") == "user" else "model"
        if len(text) > max_chars:
            text = text[:max_chars] + " …"
        if contents and contents[-1]["role"] == role:  # Gemini needs alternating turns
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    # history must start with a user turn
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    # and must end with a model turn (the new question is appended afterwards)
    if contents and contents[-1]["role"] == "user":
        contents.pop()
    return contents
