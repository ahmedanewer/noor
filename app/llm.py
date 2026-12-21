"""Model access: any OpenAI-compatible endpoint, plus a local Ollama path.

Everything here degrades: when no model is configured the app still answers,
summarises and builds exams from the book itself (extractive mode).
"""
import json
import os
import re

import httpx

from . import db

DEFAULT_BASE = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")
DEFAULT_MODEL = os.environ.get("LLM_MODEL", "")
DEFAULT_KEY = os.environ.get("LLM_API_KEY", "")
OLLAMA_BASE = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1")
TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "180"))


class LLMError(Exception):
    pass


def config_for(user_id):
    row = db.one("SELECT provider, base_url, api_key, model FROM user_settings WHERE user_id=?", (user_id,))
    cfg = {"provider": "openai", "base_url": DEFAULT_BASE, "api_key": DEFAULT_KEY, "model": DEFAULT_MODEL}
    if row:
        if row["provider"]:
            cfg["provider"] = row["provider"]
        if row["base_url"]:
            cfg["base_url"] = row["base_url"]
        if row["api_key"]:
            cfg["api_key"] = row["api_key"]
        if row["model"]:
            cfg["model"] = row["model"]
    if cfg["provider"] == "ollama":
        if not row or not row["base_url"]:
            cfg["base_url"] = OLLAMA_BASE
        cfg["api_key"] = cfg["api_key"] or "ollama"
    return cfg


class LLM:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = (cfg.get("base_url") or DEFAULT_BASE).rstrip("/")
        self.key = cfg.get("api_key") or ""
        self.model = (cfg.get("model") or "").strip()

    @property
    def available(self):
        return bool(self.model)

    def chat(self, system, user, json_mode=False, temperature=0.2, max_tokens=2200):
        if not self.available:
            raise LLMError("لا يوجد نموذج مُفعّل")
        url = f"{self.base}/chat/completions"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        try:
            with httpx.Client(timeout=TIMEOUT) as c:
                r = c.post(url, json=payload, headers=headers)
        except httpx.HTTPError as e:
            raise LLMError(f"تعذّر الوصول إلى النموذج على {self.base}: {type(e).__name__}") from e
        if r.status_code == 401:
            raise LLMError("مفتاح الـ API غير صحيح (401). راجع الإعدادات.")
        if r.status_code == 404:
            raise LLMError(f"المسار أو اسم الموديل غير موجود (404). تأكد من اسم الموديل: {self.model}")
        if r.status_code >= 400:
            raise LLMError(f"النموذج رفض الطلب ({r.status_code}): {r.text[:200]}")
        try:
            data = r.json()
            return data["choices"][0]["message"]["content"] or ""
        except Exception as e:
            raise LLMError("رد غير متوقع من النموذج") from e

    def chat_json(self, system, user, temperature=0.2, max_tokens=2200):
        raw = self.chat(system, user, json_mode=True, temperature=temperature, max_tokens=max_tokens)
        return parse_json(raw)

    def list_models(self):
        try:
            with httpx.Client(timeout=15) as c:
                r = c.get(f"{self.base}/models", headers={"Authorization": f"Bearer {self.key}"} if self.key else {})
            if r.status_code >= 400:
                return []
            return [m.get("id") for m in r.json().get("data", []) if m.get("id")][:60]
        except Exception:
            return []


def parse_json(raw):
    """Pull the first JSON object/array out of a model reply."""
    if not raw:
        raise LLMError("رد فارغ من النموذج")
    txt = raw.strip()
    txt = re.sub(r"^```(?:json)?|```$", "", txt, flags=re.M).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        start = txt.find(opener)
        if start == -1:
            continue
        depth, in_str, esc = 0, False, False
        for i in range(start, len(txt)):
            ch = txt[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(txt[start:i + 1])
                    except json.JSONDecodeError:
                        break
    raise LLMError("لم أستطع قراءة رد النموذج كـ JSON")
