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
                return self._call_groq(prompt, system_instruction, temperature)
            except Exception as exc:
                errors.append(f"groq: {exc}")

        if self.openrouter_key:
            try:
                base_or = "https://openrouter.ai"
                return self._call_openai_compat(
                    url=f"{base_or}/chat/completions",
                    api_key=self.openrouter_key,
                    model=os.environ.get("OPENROUTER_MODEL", "google/gemini-2.5-flash").strip()
                    or "google/gemini-2.5-flash",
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
        base_gem = "https://generativelanguage.googleapis.com"
        configured = os.environ.get("GEMINI_MODEL", "").strip()
        models: list[str] = [configured] if configured else []

        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.get(f"{base_gem}/v1beta/models", params={"key": self.gemini_key})
                r.raise_for_status()
                for m in r.json().get("models", []):
                    if "generateContent" in m.get("supportedGenerationMethods", []):
                        name = m.get("name", "").replace("models/", "")
                        if "flash" in name.lower() and name not in models:
                            models.append(name)
        except Exception:
            pass

        for fallback in ("gemini-2.5-flash", "gemini-flash-latest"):
            if fallback not in models:
                models.append(fallback)

        last_exc: Exception | None = None
        for model in models:
            url = f"{base_gem}/v1beta/models/{model}:generateContent"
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

    def _call_groq(self, prompt: str, system_instruction: str, temperature: float) -> str:
        base_groq = "https://api.groq.com/openai/v1"
        configured = os.environ.get("GROQ_MODEL", "").strip()
        models: list[str] = [configured] if configured else []

        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.get(f"{base_groq}/models", headers={"Authorization": f"Bearer {self.groq_key}"})
                r.raise_for_status()
                for m in r.json().get("data", []):
                    mid = m.get("id", "")
                    if mid and "whisper" not in mid and "guard" not in mid and mid not in models:
                        models.append(mid)
        except Exception:
            pass

        for fallback in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            if fallback not in models:
                models.append(fallback)

        last_exc: Exception | None = None
        for model in models:
            try:
                return self._call_openai_compat(
                    url=f"{base_groq}/chat/completions",
                    api_key=self.groq_key,
                    model=model,
                    prompt=prompt,
                    system_instruction=system_instruction,
                    temperature=temperature,
                )
            except Exception as exc:
                last_exc = exc
                continue
        raise last_exc or RuntimeError("Groq request failed.")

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
