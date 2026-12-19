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
                    url="https://groq.com",
                    api_key=self.groq_key,
                    model=os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
                    prompt=prompt,
                    system_instruction=system_instruction,
                    temperature=temperature,
                )
            except Exception as exc:
                errors.append(f"groq: {exc}")

        if self.openrouter_key:
            try:
                return self._call_openai_compat(
                    url="https://openrouter.ai",
                    api_key=self.openrouter_key,
                    model=os.environ.get("OPENROUTER_MODEL", "google/gemini-2.0-flash-001"),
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

    def _discover_gemini_models(self, client: httpx.Client) -> list[str]:
        discovered: list[str] = []
        try:
            resp = client.get(
                "https://googleapis.com",
                 params={"key": self.gemini_key},
            )
            resp.raise_for_status()
            for m in resp.json().get("models", []):
                methods = m.get("supportedGenerationMethods", [])
                name = m.get("name", "").replace("models/", "")
                if "generateContent" in methods and "flash" in name.lower():
                    discovered.append(name)
        except Exception:
            pass
        return discovered

    def _call_gemini(self, prompt: str, system_instruction: str, temperature: float) -> str:
        configured = os.environ.get("GEMINI_MODEL", "").strip()
        models = [configured] if configured else []
        for fallback in ("gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-flash-latest"):
            if fallback not in models:
                models.append(fallback)

        last_exc: Exception | None = None
        timeout_cfg = httpx.Timeout(connect=15.0, read=self.timeout_s, write=30.0, pool=15.0)
        with httpx.Client(timeout=timeout_cfg) as client:
            for extra in self._discover_gemini_models(client):
                if extra not in models:
                    models.append(extra)

            for model in models:
                url = "https://googleapis.com" + model + ":generateContent"
                payload: dict[str, Any] = {
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": temperature},
                }
                if system_instruction:
                    payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

                data = None
                for attempt in range(2):
                    try:
                        resp = client.post(url, params={"key": self.gemini_key}, json=payload)
                        resp.raise_for_status()
                        data = resp.json()
                        break
                    except httpx.TimeoutException as exc:
                        last_exc = exc
                        time.sleep(2)
                        continue
                    except httpx.HTTPStatusError as exc:
                        last_exc = exc
                        status = exc.response.status_code
                        if status == 404:
                            break
                        if status in (429, 500, 502, 503, 504):
                            time.sleep(2 ** (attempt + 1))
                            continue
                        raise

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
