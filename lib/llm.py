"""OpenCode Go LLM client for deepseek-v4.1-flash (openai-responses)."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

from .config import load_dotenv, load_models_config


@dataclass
class LLMResponse:
    text: str
    reasoning: str
    model: str
    usage: dict
    elapsed_sec: float


class OpenCodeGoClient:
    """Calls OpenCode Go endpoints across both openai-responses and openai-completions APIs."""

    def __init__(self, api_key: str | None = None, config: dict | None = None):
        load_dotenv()
        self.config = config or load_models_config()
        env_name = self.config.get("apiKeyEnv", "OPENCODE_GO_API_KEY")
        self.api_key = api_key or os.environ.get(env_name, "").strip()
        if not self.api_key:
            raise RuntimeError(f"缺少模型密钥：请在 .env 或环境变量中设置 {env_name}")
        self.base_headers = dict(self.config.get("headers", {}))

    def model_for_role(self, role: str) -> str:
        roles = self.config.get("roles", {})
        if role not in roles:
            raise ValueError(f"未配置角色 {role} 对应的模型")
        return roles[role]

    def _build_headers(self, session_id: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": self.base_headers.get("User-Agent", "opencode/1.18.31"),
            "x-opencode-client": self.base_headers.get("x-opencode-client", "cli"),
            "x-opencode-session": session_id or f"ses_{uuid.uuid4().hex[:24]}",
            "x-opencode-request": f"req_{uuid.uuid4().hex[:24]}",
        }
        return headers

    def call(
        self,
        *,
        role: str | None = None,
        model_id: str | None = None,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        temperature: float | None = None,
        session_id: str | None = None,
        retries: int = 3,
    ) -> LLMResponse:
        resolved_model = model_id or (self.model_for_role(role) if role else None)
        if not resolved_model:
            raise ValueError("必须指定 role 或 model_id")

        spec = self.config["models"].get(resolved_model)
        if not spec:
            raise ValueError(f"models.json 中未找到模型定义: {resolved_model}")

        api_type = spec["api"]
        base_url = spec["baseUrl"].rstrip("/")
        timeout = int(spec.get("timeoutSeconds", 120))
        effective_max_tokens = max_tokens or int(spec.get("maxTokens", 8192))

        if api_type == "openai-responses":
            url = f"{base_url}/responses"
            # In openai-responses, max_output_tokens covers BOTH reasoning + visible output tokens.
            # Floor at 16384 when reasoning is enabled so thinking never starves the visible JSON output.
            eff_out = effective_max_tokens
            if spec.get("reasoning") and eff_out < 16384:
                eff_out = min(16384, int(spec.get("maxTokens", 32768)))
            payload: dict = {
                "model": spec["id"],
                "instructions": system_prompt,
                "input": [{"role": "user", "content": user_prompt}],
                "max_output_tokens": eff_out,
            }
            effort = (
                reasoning_effort
                or (self.config.get("roleReasoningEffort") or {}).get(role or "")
                or spec.get("reasoningEffort")
            )
            if effort:
                payload["reasoning"] = {"effort": effort}
        elif api_type == "openai-completions":
            url = f"{base_url}/chat/completions"
            payload = {
                "model": spec["id"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                spec.get("maxTokensField", "max_tokens"): effective_max_tokens,
            }
            if temperature is not None:
                payload["temperature"] = temperature
        else:
            raise ValueError(f"不支持的 API 类型: {api_type}")

        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_err: Exception | None = None

        for attempt in range(1, retries + 1):
            t0 = time.time()
            req = urllib.request.Request(
                url,
                data=data,
                headers=self._build_headers(session_id=session_id),
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw)
                elapsed = time.time() - t0
                if api_type == "openai-responses":
                    text, reasoning = self._parse_responses(parsed)
                    if not text.strip():
                        inc = (parsed.get("incomplete_details") or {}).get("reason") or parsed.get("status")
                        raise RuntimeError(f"模型返回空正文 (status={inc})")
                else:
                    text, reasoning = self._parse_completions(parsed)
                    if not text.strip():
                        raise RuntimeError("模型返回空正文")
                return LLMResponse(
                    text=text.strip(),
                    reasoning=reasoning.strip(),
                    model=spec["id"],
                    usage=parsed.get("usage", {}),
                    elapsed_sec=elapsed,
                )
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:500]
                last_err = RuntimeError(f"HTTP {exc.code} ({spec['id']}): {err_body}")
                if exc.code in (408, 429, 500, 502, 503, 504) and attempt < retries:
                    time.sleep(min(2**attempt, 10))
                    continue
                raise last_err from exc
            except Exception as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(min(2**attempt, 10))
                    continue
                raise

        raise RuntimeError(f"模型调用失败: {last_err}")

    @staticmethod
    def _parse_responses(parsed: dict) -> tuple[str, str]:
        texts: list[str] = []
        reasonings: list[str] = []
        for item in parsed.get("output", []):
            itype = item.get("type")
            if itype == "message":
                for part in item.get("content", []):
                    if part.get("type") in ("output_text", "text") and part.get("text"):
                        texts.append(part["text"])
            elif itype == "reasoning":
                for part in item.get("summary", []):
                    if part.get("text"):
                        reasonings.append(part["text"])
        if not texts and parsed.get("output_text"):
            texts.append(parsed["output_text"])
        return "\n".join(texts), "\n".join(reasonings)

    @staticmethod
    def _parse_completions(parsed: dict) -> tuple[str, str]:
        choices = parsed.get("choices") or []
        if not choices:
            return "", ""
        msg = choices[0].get("message") or {}
        return (msg.get("content") or ""), (msg.get("reasoning_content") or "")

    def call_json(
        self,
        *,
        role: str | None = None,
        model_id: str | None = None,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> tuple[dict | list, LLMResponse]:
        resp = self.call(
            role=role,
            model_id=model_id,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )
        parsed = extract_json_payload(resp.text)
        return parsed, resp


def extract_json_payload(text: str) -> dict | list:
    """Extract a JSON object or array from model output, tolerating markdown code fences."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fallback: locate outermost {...} or [...]
        first_obj = cleaned.find("{")
        first_arr = cleaned.find("[")
        starts = [i for i in (first_obj, first_arr) if i != -1]
        if not starts:
            raise ValueError(f"模型输出不是有效 JSON: {text[:300]}")
        start = min(starts)
        opener = cleaned[start]
        closer = "}" if opener == "{" else "]"
        end = cleaned.rfind(closer)
        if end <= start:
            raise ValueError(f"模型输出 JSON 不完整: {text[:300]}")
        return json.loads(cleaned[start : end + 1])
