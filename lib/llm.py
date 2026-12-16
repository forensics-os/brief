"""OpenCode Go LLM client for deepseek-v4.1-flash (openai-responses)."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .config import load_dotenv, load_models_config
from .harness.json_boundary import JsonBoundary
from .harness.prompt_composer import Role, compose_prompt

if TYPE_CHECKING:
    from .harness.loop import TraceRecorder


@dataclass
class LLMResponse:
    text: str
    reasoning: str
    model: str
    usage: dict
    elapsed_sec: float


class OpenCodeGoClient:
    """Calls OpenCode Go endpoints across both openai-responses and openai-completions APIs."""

    def __init__(
        self,
        api_key: str | None = None,
        config: dict | None = None,
        recorder: TraceRecorder | None = None,
    ):
        load_dotenv()
        self.config = config or load_models_config()
        env_name = self.config.get("apiKeyEnv", "OPENCODE_GO_API_KEY")
        self.api_key = api_key or os.environ.get(env_name, "").strip()
        if not self.api_key:
            raise RuntimeError(f"缺少模型密钥：请在 .env 或环境变量中设置 {env_name}")
        self.base_headers = dict(self.config.get("headers", {}))
        self.recorder = recorder

    @staticmethod
    def _extract_usage_tokens(usage: dict) -> tuple[int, int, int]:
        if not isinstance(usage, dict):
            return 0, 0, 0
        inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
        cached = int(usage.get("cached_input_tokens") or (details.get("cached_tokens") if isinstance(details, dict) else 0) or 0)
        return inp, cached, out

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

    @staticmethod
    def _encode_image_parts(
        images: list[Path],
        *,
        api_type: str,
        max_bytes: int = 6_000_000,
    ) -> list[dict]:
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        valid = [(p, p.stat().st_size) for p in images if p.is_file() and p.suffix.lower() in mime_map]
        if not valid:
            return []
        total = sum(sz for _, sz in valid)
        if total > max_bytes:
            # Evenly sample from start to end so tail screenshots are retained alongside lead diagrams
            picked: list[tuple[Path, int]] = []
            acc = 0
            step = max(1, len(valid) / max(1, int(max_bytes / max(total // len(valid), 1))))
            idx_f = 0.0
            used: set[int] = set()
            while int(idx_f) < len(valid):
                idx = int(idx_f)
                if idx not in used and acc + valid[idx][1] <= max_bytes:
                    picked.append(valid[idx])
                    used.add(idx)
                    acc += valid[idx][1]
                idx_f += step
            last_idx = len(valid) - 1
            if last_idx not in used and acc + valid[last_idx][1] <= max_bytes:
                picked.append(valid[last_idx])
            valid = picked

        parts: list[dict] = []
        for p, _ in valid:
            mime = mime_map[p.suffix.lower()]
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            data_uri = f"data:{mime};base64,{b64}"
            if api_type == "openai-responses":
                parts.append({"type": "input_image", "image_url": data_uri})
            else:
                parts.append({"type": "image_url", "image_url": {"url": data_uri}})
        return parts

    def call(
        self,
        *,
        role: str | None = None,
        model_id: str | None = None,
        system_prompt: str,
        user_prompt: str,
        images: list[Path] | None = None,
        max_image_bytes: int = 6_000_000,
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

        img_parts = self._encode_image_parts(images or [], api_type=api_type, max_bytes=max_image_bytes)

        if api_type == "openai-responses":
            url = f"{base_url}/responses"
            # In openai-responses, max_output_tokens covers BOTH reasoning + visible output tokens.
            # Floor at 16384 when reasoning is enabled so thinking never starves the visible JSON output.
            eff_out = effective_max_tokens
            if spec.get("reasoning") and eff_out < 16384:
                eff_out = min(16384, int(spec.get("maxTokens", 32768)))
            user_content: str | list[dict] = (
                [{"type": "input_text", "text": user_prompt}, *img_parts] if img_parts else user_prompt
            )
            payload: dict = {
                "model": spec["id"],
                "instructions": system_prompt,
                "input": [{"role": "user", "content": user_content}],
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
            comp_content: str | list[dict] = (
                [{"type": "text", "text": user_prompt}, *img_parts] if img_parts else user_prompt
            )
            payload = {
                "model": spec["id"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": comp_content},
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
                usage = parsed.get("usage", {})
                if self.recorder is not None:
                    inp, cached, out_tok = self._extract_usage_tokens(usage)
                    self.recorder.record_model_call(
                        latency_ms=int(elapsed * 1000),
                        input_tokens=inp,
                        cached_input_tokens=cached,
                        output_tokens=out_tok,
                    )
                return LLMResponse(
                    text=text.strip(),
                    reasoning=reasoning.strip(),
                    model=spec["id"],
                    usage=usage,
                    elapsed_sec=elapsed,
                )
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:500]
                last_err = RuntimeError(f"HTTP {exc.code} ({spec['id']}): {err_body}")
                if self.recorder is not None:
                    self.recorder.record_model_call(
                        latency_ms=int((time.time() - t0) * 1000),
                        error_code=f"http_{exc.code}",
                    )
                if exc.code in (408, 429, 500, 502, 503, 504) and attempt < retries:
                    time.sleep(min(2**attempt, 10))
                    continue
                raise last_err from exc
            except Exception as exc:
                last_err = exc
                if self.recorder is not None:
                    self.recorder.record_model_call(
                        latency_ms=int((time.time() - t0) * 1000),
                        error_code=type(exc).__name__,
                    )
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
        images: list[Path] | None = None,
        max_image_bytes: int = 6_000_000,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> tuple[dict | list, LLMResponse]:
        resp = self.call(
            role=role,
            model_id=model_id,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            images=images,
            max_image_bytes=max_image_bytes,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )
        parsed = extract_json_payload(resp.text)
        return parsed, resp

    def describe_images_batched(
        self,
        images: list[Path],
        *,
        role: str,
        batch_size: int = 8,
    ) -> str:
        """Read >10 images in parallel low-reasoning batches so large galleries never hit request timeouts."""
        if not images:
            return ""
        import concurrent.futures

        indexed = [(idx, p) for idx, p in enumerate(images, 1)]
        chunks = [indexed[i : i + batch_size] for i in range(0, len(indexed), batch_size)]

        vision_system = compose_prompt(
            role=Role(
                identity="你是多模态原图内容读取器，按图编号如实输出图中可见的所有文字与数值。",
                directives=(
                    "按图片编号（图1、图2...）逐张读出全部文字、数字、百分比、配置参数、命令行、路径清单与表头数据。",
                    "纯装饰分割线或无信息图标简短标注“无实质文字”，禁止编造图外信息。",
                ),
            )
        )

        def _one_chunk(chunk: list[tuple[int, Path]]) -> tuple[int, str]:
            start_i, end_i = chunk[0][0], chunk[-1][0]
            prompt = (
                f"以下附带原文第 {start_i} 至 {end_i} 张原始图片。"
                f"请按图片编号（图{start_i}、图{start_i+1}...）忠实读出每张图中的全部文字、数字、百分比、配置参数、命令行、路径清单与表头数据。"
                f"纯装饰分割线或无信息图标简短标注“无实质文字”即可，禁止编造图外信息。"
            )
            resp = self.call(
                role=role,
                system_prompt=vision_system,
                user_prompt=prompt,
                images=[p for _, p in chunk],
                reasoning_effort="low",
                max_tokens=8192,
            )
            return start_i, resp.text.strip()

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
            parts = sorted(pool.map(_one_chunk, chunks), key=lambda x: x[0])
        return "\n\n".join(txt for _, txt in parts if txt).strip()


def extract_json_payload(text: str) -> dict | list:
    """Extract a JSON object or array using deterministic JsonBoundary parsing."""
    return JsonBoundary.extract(text)
