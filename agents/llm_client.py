from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import httpx


class LLMClientError(RuntimeError):
    """Raised when all configured LLM providers fail."""


class LLMClient:
    def __init__(self, timeout_s: float = 180.0) -> None:
        self.timeout_s = timeout_s
        self.gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.groq_key = os.environ.get("GROQ_API_KEY", "").strip()
        self.openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()

    def generate_text(self, prompt: str, system_instruction: str = "", temperature: float = 0.4) -> str:
        errors: list[str] = []

        if self.gemini_key:
            try:
                return self._call_gemini(prompt, system_instruction, temperature)
            except Exception as exc:
                errors.append(f"gemini: {exc}")

        if self.groq_key:
            try:
                return self._call_openai_compat(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    api_key=self.groq_key,
                    model=os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
                    prompt=prompt,
                    system_instruction=system_instruction,
                    temperature=temperature,
                )
            except Exception as exc:
                errors.append(f"groq: {exc}")

        if self.openrouter_key:
            try:
                return self._call_openai_compat(
                    url="https://openrouter.ai/api/v1/chat/completions",
                    api_key=self.openrouter_key,
                    model=os.environ.get("OPENROUTER_MODEL", "google/gemini-2.0-flash-001").strip()
                    or "google/gemini-2.0-flash-001",
                    prompt=prompt,
                    system_instruction=system_instruction,
                    temperature=temperature,
                )
            except Exception as exc:
                errors.append(f"openrouter: {exc}")

        raise LLMClientError("All LLM providers failed: " + " | ".join(errors))

    def generate_json(self, prompt: str, system_instruction: str = "", temperature: float = 0.2) -> dict[str, Any]:
        raw = self.generate_text(
            prompt=prompt + "\n\nReturn ONLY valid JSON with no markdown fences.",
            system_instruction=system_instruction,
            temperature=temperature,
        )
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if not match:
                raise LLMClientError(f"Model did not return valid JSON: {raw[:300]}")
            data = json.loads(match.group(0))

        if not isinstance(data, dict):
            raise LLMClientError("Expected top-level JSON object.")
        return data

    def _call_gemini(self, prompt: str, system_instruction: str, temperature: float) -> str:
        configured = os.environ.get("GEMINI_MODEL", "").strip()
        candidates_cfg = [configured] if configured else []
        models: list[str] = []
        for raw_model in [*candidates_cfg, "gemini-2.5-flash", "gemini-2.5-flash-lite"]:
            cleaned = raw_model.strip()
            if cleaned.startswith("models/"):
                cleaned = cleaned[len("models/") :]
            cleaned = cleaned.split(":", 1)[0].strip()
            if cleaned and cleaned not in models:
                models.append(cleaned)

        last_exc: Exception | None = None
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload: dict[str, Any] = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature},
            }
            if system_instruction:
                payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

            data = None
            for attempt in range(3):
                try:
                    with httpx.Client(timeout=self.timeout_s) as client:
                        resp = client.post(url, params={"key": self.gemini_key}, json=payload)
                        resp.raise_for_status()
                        data = resp.json()
                    break
                except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                    last_exc = exc
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (429, 500, 502, 503, 504):
                        break
                    time.sleep(3 * (attempt + 1))

            if not data:
                continue

            candidates = data.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if text:
                return text
            last_exc = RuntimeError(f"Empty Gemini response from {model}.")

        raise last_exc or RuntimeError("Gemini request failed.")

    def _call_openai_compat(
        self,
        url: str,
        api_key: str,
        model: str,
        prompt: str,
        system_instruction: str,
        temperature: float,
    ) -> str:
        messages: list[dict[str, str]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        content = (((choices[0].get("message") or {}).get("content")) or "").strip() if choices else ""
        if not content:
            raise RuntimeError("Empty fallback LLM response.")
        return content
