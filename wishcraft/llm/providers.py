"""Zero-dependency multi-vendor LLM adapter (Claude, OpenAI GPT, DeepSeek, Gemini, Qwen, GLM, Kimi, Ollama)."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

VENDOR_PRESETS: dict[str, dict[str, str]] = {
    "anthropic": {
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1/messages",
        "api_key_env": "ANTHROPIC_API_KEY",
        "base_url_env": "ANTHROPIC_BASE_URL",
        "default_model": "claude-sonnet-4-5-20250929",
        "vendor_label": "Anthropic",
    },
    "openai": {
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "api_key_env": "OPENAI_API_KEY",
        "base_url_env": "OPENAI_BASE_URL",
        "default_model": "gpt-4o",
        "vendor_label": "OpenAI",
    },
    "deepseek": {
        "protocol": "openai",
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "api_key_env": "DEEPSEEK_API_KEY",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "default_model": "deepseek-chat",
        "vendor_label": "DeepSeek",
    },
    "gemini": {
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/models",
        "api_key_env": "GEMINI_API_KEY",
        "base_url_env": "GEMINI_BASE_URL",
        "default_model": "gemini-2.5-pro",
        "vendor_label": "Google Gemini",
    },
    "qwen": {
        "protocol": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "api_key_env": "DASHSCOPE_API_KEY",
        "base_url_env": "QWEN_BASE_URL",
        "default_model": "qwen-plus",
        "vendor_label": "Alibaba Qwen",
    },
    "glm": {
        "protocol": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "api_key_env": "ZHIPUAI_API_KEY",
        "base_url_env": "GLM_BASE_URL",
        "default_model": "glm-4-plus",
        "vendor_label": "Zhipu GLM",
    },
    "kimi": {
        "protocol": "openai",
        "base_url": "https://api.moonshot.cn/v1/chat/completions",
        "api_key_env": "MOONSHOT_API_KEY",
        "base_url_env": "KIMI_BASE_URL",
        "default_model": "moonshot-v1-32k",
        "vendor_label": "Moonshot Kimi",
    },
    "ollama": {
        "protocol": "openai",
        "base_url": "http://127.0.0.1:11434/v1/chat/completions",
        "api_key_env": "OLLAMA_API_KEY",
        "base_url_env": "OLLAMA_BASE_URL",
        "default_model": "qwen2.5-coder:14b",
        "vendor_label": "Local Ollama",
    },
}


@dataclass
class LlmResponse:
    ok: bool
    vendor: str
    model: str
    content: str
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "vendor": self.vendor,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "error": self.error,
        }


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract JSON dictionary cleanly from raw LLM text or fenced ```json blocks."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, re.DOTALL)
    candidate = fenced.group(1) if fenced else raw_text.strip()
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end != -1 and end > start:
            candidate = candidate[start : end + 1]
    obj = json.loads(candidate)
    if not isinstance(obj, dict):
        raise ValueError("Expected top-level JSON object from LLM.")
    return obj


def parse_model_spec(spec: str) -> tuple[str, str]:
    """Parse `'provider:model'` (e.g. `'anthropic:claude-sonnet-4-5-20250929'` or `'deepseek'`)."""
    s = spec.strip()
    if ":" in s:
        prov, mod = s.split(":", 1)
        p = prov.lower().strip()
        return p, mod.strip() or VENDOR_PRESETS.get(p, {}).get("default_model", "")
    p = s.lower()
    if p in VENDOR_PRESETS:
        return p, VENDOR_PRESETS[p]["default_model"]
    return "rule_planner", "composable-hardware-compiler-v1"


class MultiVendorLlmClient:
    """Unified HTTP client for Anthropic, OpenAI, DeepSeek, Gemini, and OpenAI-compatible endpoints."""

    def __init__(self, provider: str, model: str = "", api_key: str = "", base_url: str = "", timeout_sec: int = 90) -> None:
        p = provider.lower().strip()
        preset = VENDOR_PRESETS.get(p, VENDOR_PRESETS["openai"])
        self.provider = p
        self.protocol = preset["protocol"]
        self.vendor_label = preset.get("vendor_label", p)
        self.model = model or preset["default_model"]
        self.api_key = api_key or os.environ.get(preset["api_key_env"], "").strip()
        env_url = os.environ.get(preset["base_url_env"], "").strip()
        if env_url:
            if self.protocol == "anthropic" and not env_url.endswith("/messages"):
                env_url = env_url.rstrip("/") + "/v1/messages" if "/v1" not in env_url else env_url.rstrip("/") + "/messages"
            elif self.protocol == "openai" and not env_url.endswith("/completions"):
                env_url = env_url.rstrip("/") + "/v1/chat/completions" if "/v1" not in env_url else env_url.rstrip("/") + "/chat/completions"
        self.base_url = base_url or env_url or preset["base_url"]
        self.timeout_sec = timeout_sec

    def has_credentials(self) -> bool:
        return bool(self.api_key) or self.provider == "ollama"

    def complete_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> LlmResponse:
        if not self.has_credentials():
            return LlmResponse(
                ok=False,
                vendor=self.vendor_label,
                model=self.model,
                content="",
                latency_ms=0.0,
                error=f"Missing API key for provider '{self.provider}' (set {VENDOR_PRESETS.get(self.provider, {}).get('api_key_env', 'API_KEY')}).",
            )

        t0 = time.perf_counter()
        try:
            if self.protocol == "anthropic":
                body = {
                    "model": self.model,
                    "max_tokens": 4096,
                    "temperature": temperature,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                }
                headers = {
                    "Content-Type": "application/json",
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                }
                url = self.base_url
            elif self.protocol == "gemini":
                url = f"{self.base_url.rstrip('/')}/{self.model}:generateContent?key={self.api_key}"
                body = {
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
                }
                headers = {"Content-Type": "application/json"}
            else:
                url = self.base_url
                body = {
                    "model": self.model,
                    "temperature": temperature,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                }

            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw_resp = json.loads(resp.read().decode("utf-8", errors="replace"))

            elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
            if self.protocol == "anthropic":
                blocks = raw_resp.get("content") or []
                text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                usage = raw_resp.get("usage") or {}
                return LlmResponse(True, self.vendor_label, self.model, text, elapsed, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)))
            if self.protocol == "gemini":
                cands = raw_resp.get("candidates") or []
                parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                text = "\n".join(p.get("text", "") for p in parts)
                usage = raw_resp.get("usageMetadata") or {}
                return LlmResponse(True, self.vendor_label, self.model, text, elapsed, int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0)))

            choices = raw_resp.get("choices") or []
            text = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
            usage = raw_resp.get("usage") or {}
            return LlmResponse(True, self.vendor_label, self.model, text, elapsed, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
            return LlmResponse(False, self.vendor_label, self.model, "", elapsed, error=f"HTTP {exc.code}: {err_body}")
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
            return LlmResponse(False, self.vendor_label, self.model, "", elapsed, error=str(exc))
