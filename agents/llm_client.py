def _call_gemini(self, prompt: str, system_instruction: str, temperature: float) -> str:
        configured = os.environ.get("GEMINI_MODEL", "").strip()
        models = [configured] if configured else []
        for fallback in ("gemini-2.0-flash", "gemini-1.5-flash"):
            if fallback not in models:
                models.append(fallback)

        last_exc: Exception | None = None
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload: dict[str, Any] = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature},
            }
            if system_instruction:
                payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

            try:
                with httpx.Client(timeout=self.timeout_s) as client:
                    resp = client.post(url, params={"key": self.gemini_key}, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code == 404:
                    continue
                raise

            candidates = data.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if text:
                return text
            last_exc = RuntimeError(f"Empty Gemini response from {model}.")

        raise last_exc or RuntimeError("Gemini request failed.")
