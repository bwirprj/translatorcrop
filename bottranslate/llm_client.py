from __future__ import annotations

import json
import re
from typing import Any

import requests


class LLMClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float,
        temperature: float,
        top_p: float,
        reasoning_split: bool = False,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature
        self.top_p = top_p
        self.reasoning_split = reasoning_split

    def chat_json(
        self,
        *,
        tool_name: str,
        schema: dict[str, Any],
        messages: list[dict[str, str]],
        max_tokens: int = 900,
        use_tools: bool = True,
    ) -> dict[str, Any]:
        raw = ""
        for attempt in range(2):
            tools_enabled = use_tools or attempt > 0
            data = self._post_chat(
                tool_name=tool_name,
                schema=schema,
                messages=messages,
                max_tokens=max_tokens,
                force_tool=tools_enabled,
                tools_enabled=tools_enabled,
            )
            parsed, raw = self._parse_response(data, tool_name)
            if isinstance(parsed, dict):
                return parsed
            messages = [
                {
                    "role": "system",
                    "content": "You repair model output into exactly one valid JSON object. Return JSON only.",
                },
                {
                    "role": "user",
                    "content": f"Convert this into valid JSON matching the requested schema:\n{raw[:3000]}",
                },
            ]
        raise RuntimeError(f"Model did not return valid JSON. Last response: {raw[:500]}")

    def _post_chat(
        self,
        *,
        tool_name: str,
        schema: dict[str, Any],
        messages: list[dict[str, str]],
        max_tokens: int,
        force_tool: bool,
        tools_enabled: bool,
    ) -> dict[str, Any]:
        request_body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools_enabled:
            request_body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "description": "Submit exactly one complete JSON object that satisfies the schema.",
                        "parameters": schema,
                    },
                }
            ]
            request_body["tool_choice"] = {"type": "function", "function": {"name": tool_name}} if force_tool else "auto"
        if self.reasoning_split:
            request_body["reasoning_split"] = True

        response = requests.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            json=request_body,
            timeout=self.timeout_seconds,
        )
        if response.status_code >= 400 and isinstance(request_body.get("tool_choice"), dict):
            request_body["tool_choice"] = "auto"
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=request_body,
                timeout=self.timeout_seconds,
            )
        response.raise_for_status()
        return response.json()

    def _parse_response(self, data: dict[str, Any], tool_name: str) -> tuple[dict[str, Any] | None, str]:
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            if function.get("name") and function.get("name") != tool_name:
                continue
            raw = function.get("arguments") or ""
            parsed = extract_json(raw)
            if isinstance(parsed, dict):
                return parsed, raw

        function_call = message.get("function_call") or {}
        raw = function_call.get("arguments") or ""
        parsed = extract_json(raw)
        if isinstance(parsed, dict):
            return parsed, raw

        content_parts = [
            message.get("content") or "",
            message.get("reasoning_content") or "",
            json.dumps(message.get("reasoning_details") or [], ensure_ascii=False),
        ]
        raw = "\n".join(part for part in content_parts if part)
        parsed = extract_json(raw)
        return (parsed if isinstance(parsed, dict) else None), raw


def extract_json(text: str) -> Any:
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
