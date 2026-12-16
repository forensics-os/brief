"""Deterministic JSON boundary extractor and lightweight repairer."""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_OPEN_RE = re.compile(r"```[a-zA-Z0-9_-]*\s*\n?")


class JsonBoundaryError(ValueError):
    """Raised when raw LLM or external text cannot be parsed into valid JSON."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class JsonBoundary:
    """Extracts and validates a deterministic JSON value from noisy text."""

    @classmethod
    def extract(cls, raw: str) -> Any:
        if not isinstance(raw, str):
            raise JsonBoundaryError("invalid_type", "input must be a string")

        cleaned = raw.lstrip("\ufeff").strip()
        if not cleaned:
            raise JsonBoundaryError("empty_input", "input is empty")

        candidates: list[str] = []
        candidates.extend(cls._extract_fenced_blocks(cleaned))
        candidates.append(cleaned)

        last_error: JsonBoundaryError | None = None
        for candidate in candidates:
            try:
                return cls._parse_candidate(candidate)
            except JsonBoundaryError as exc:
                last_error = exc

        if last_error is not None:
            raise last_error
        raise JsonBoundaryError("no_json_object", "no JSON value found")

    @classmethod
    def extract_object(cls, raw: str) -> dict[str, Any]:
        parsed = cls.extract(raw)
        if not isinstance(parsed, dict):
            raise JsonBoundaryError("expected_object", "parsed JSON value is not an object")
        return parsed

    @classmethod
    def extract_array(cls, raw: str) -> list[Any]:
        parsed = cls.extract(raw)
        if not isinstance(parsed, list):
            raise JsonBoundaryError("expected_array", "parsed JSON value is not an array")
        return parsed

    @classmethod
    def _extract_fenced_blocks(cls, text: str) -> list[str]:
        blocks: list[str] = []
        pos = 0
        while True:
            match = _FENCE_OPEN_RE.search(text, pos)
            if not match:
                break
            start = match.end()
            end = text.find("```", start)
            if end == -1:
                blocks.append(text[start:].strip())
                break
            blocks.append(text[start:end].strip())
            pos = end + 3
        return [b for b in blocks if b]

    @classmethod
    def _parse_candidate(cls, text: str) -> Any:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        last_err: JsonBoundaryError | None = None
        search_pos = 0
        while True:
            start_idx = -1
            for i in range(search_pos, len(text)):
                if text[i] in "{[":
                    start_idx = i
                    break
            if start_idx == -1:
                break
            try:
                sliced = cls._extract_balanced_slice(text[start_idx:])
            except JsonBoundaryError as exc:
                last_err = exc
                search_pos = start_idx + 1
                continue

            for attempt in (sliced, cls._strip_trailing_commas(cls._strip_line_comments(sliced))):
                try:
                    return json.loads(attempt)
                except json.JSONDecodeError as exc:
                    last_err = JsonBoundaryError("invalid_json", f"failed to parse JSON: {exc}")
            search_pos = start_idx + len(sliced)

        if last_err is not None:
            raise last_err
        raise JsonBoundaryError("no_json_object", "no opening brace or bracket found")

    @classmethod
    def _extract_balanced_slice(cls, text: str) -> str:
        start_idx = -1
        for i, ch in enumerate(text):
            if ch in "{[":
                start_idx = i
                break
        if start_idx == -1:
            raise JsonBoundaryError("no_json_object", "no opening brace or bracket found")

        stack: list[str] = []
        in_string = False
        escaped = False
        pairs = {"{": "}", "[": "]"}

        for i in range(start_idx, len(text)):
            ch = text[i]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue

            if ch == '"':
                in_string = True
            elif ch in pairs:
                stack.append(pairs[ch])
            elif ch in "}]":
                if not stack or stack[-1] != ch:
                    raise JsonBoundaryError(
                        "unbalanced_delimiters",
                        f"mismatched delimiter {ch!r} at offset {i}",
                    )
                stack.pop()
                if not stack:
                    return text[start_idx : i + 1]

        raise JsonBoundaryError("unbalanced_delimiters", "unterminated JSON structure")

    @classmethod
    def _strip_line_comments(cls, text: str) -> str:
        out: list[str] = []
        in_string = False
        escaped = False
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if in_string:
                out.append(ch)
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                i += 1
                continue

            if ch == '"':
                in_string = True
                out.append(ch)
                i += 1
            elif ch == "/" and i + 1 < n and text[i + 1] == "/":
                i += 2
                while i < n and text[i] != "\n":
                    i += 1
            else:
                out.append(ch)
                i += 1
        return "".join(out)

    @classmethod
    def _strip_trailing_commas(cls, text: str) -> str:
        out: list[str] = []
        in_string = False
        escaped = False
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if in_string:
                out.append(ch)
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                i += 1
                continue

            if ch == '"':
                in_string = True
                out.append(ch)
                i += 1
                continue

            if ch == ",":
                j = i + 1
                while j < n and text[j] in " \t\r\n":
                    j += 1
                if j < n and text[j] in "}]":
                    i += 1
                    continue

            out.append(ch)
            i += 1
        return "".join(out)
