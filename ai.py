"""Optional AI for the explanations and the short summary. Off unless you set it up.

Two ways, both free:
  * Groq (cloud): paste your own free key from https://console.groq.com/keys into the app's
    Settings (kept only in %APPDATA%\\DailyBrief\\state.json on your PC), or set the GROQ_API_KEY
    environment variable (used by the Telegram bot as a GitHub secret). Never put a key in this repo:
    it is public, and bots scan GitHub for keys within minutes.
  * Ollama (on your PC): install it and a model; nothing leaves your PC.

With a Groq key, Groq is used; otherwise Ollama if it is running. Headlines are never rewritten:
AI only writes the summary or explanation you ask for, and it is always labelled.
"""
from __future__ import annotations

import os
import re

import requests

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"  # alternatives: openai/gpt-oss-20b (faster), qwen/qwen3.8-27b
RETIRED = {"llama-3.3-70b-versatile"}  # Groq switched these off
OLLAMA = "http://127.0.0.1:11434"
# For addresses on this PC only. Python would otherwise send even these through a Windows proxy when one is on.
LOCAL = requests.Session()
LOCAL.trust_env = False
THINK_RE = re.compile(r"<think>.*?</think>", re.S)  # some models show their reasoning


class AIError(Exception):
    """A message that can be shown to the user as it is."""


def groq_key(settings: dict | None = None) -> str:
    return ((settings or {}).get("groq_api_key") or os.environ.get("GROQ_API_KEY") or "").strip()


def ollama_models() -> list[str]:
    try:
        r = LOCAL.get(f"{OLLAMA}/api/tags", timeout=2)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
    except Exception:
        return []


def status(settings: dict) -> dict:
    """Which AI is available: Groq when a key is set, else Ollama if it runs with a model."""
    models = ollama_models()
    if groq_key(settings):
        model = settings.get("groq_model") or GROQ_MODEL
        model = GROQ_MODEL if model in RETIRED else model
        return {"available": True, "provider": "groq", "model": model, "label": f"Groq ({model})",
                "where": "cloud", "models": models, "groq": True}
    if models:
        model = settings.get("ai_model") if settings.get("ai_model") in models else models[0]
        return {"available": True, "provider": "ollama", "model": model, "label": f"{model} on your PC",
                "where": "pc", "models": models}
    return {"available": False, "provider": "", "model": "", "label": "", "where": "", "models": []}


def generate(prompt: str, settings: dict) -> tuple[str, str]:
    """Write text for the prompt. Returns (text, label of the model used)."""
    st = status(settings)
    if not st["available"]:
        raise AIError("No AI is set up. Paste a free Groq key in Settings, or install Ollama.")
    if st["provider"] == "groq":
        text = groq_chat(groq_key(settings), st["model"], prompt)
    else:
        r = LOCAL.post(f"{OLLAMA}/api/generate", json={"model": st["model"], "prompt": prompt, "stream": False,
                                                        "options": {"temperature": 0.2}}, timeout=300)
        r.raise_for_status()
        text = r.json().get("response", "")
    return THINK_RE.sub("", text).strip(), st["label"]


def groq_chat(key: str, model: str, prompt: str, timeout: int = 90) -> str:
    body = {"model": model, "temperature": 0.2, "max_completion_tokens": 1500,
            "messages": [{"role": "user", "content": prompt}]}
    if model.startswith("openai/gpt-oss"):
        body.update(reasoning_effort="low", include_reasoning=False)
    return groq_post(key, body, timeout)


def groq_post(key: str, body: dict, timeout: int = 90) -> str:
    try:
        r = requests.post(GROQ_URL, json=body, timeout=timeout,
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    except requests.RequestException as exc:
        raise AIError(f"Could not reach Groq ({type(exc).__name__}).") from exc
    if r.status_code == 401:
        raise AIError("Groq did not accept the key. Check it in Settings, or make a new one at console.groq.com/keys.")
    if r.status_code == 429:
        raise AIError("Groq's free limit is used up for now. Try again in a minute.")
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        raise AIError(f"Groq error {r.status_code}. {msg[:160]}".strip())
    return r.json()["choices"][0]["message"].get("content") or ""


def summary_prompt(stories: list[dict]) -> str:
    lines = [f"[{n}] {s['title']} ({s['source']}, {s.get('outlets', 1)} outlets). {s.get('summary') or ''}"
             for n, s in enumerate(stories, 1)]
    return (
        "You are writing a morning briefing for a busy reader interested in finance, markets, business, "
        "startups, economics and technology. Using ONLY the news items below, write 5 to 7 short bullet points "
        "in plain, simple English. Each bullet: what happened and why it matters, in at most 2 sentences. "
        "Do not add facts, numbers or names that are not in the items. End each bullet with the item numbers "
        "it uses, like [3] or [2][5]. Start each bullet with '- '.\n\nItems:\n" + "\n".join(lines)
    )
