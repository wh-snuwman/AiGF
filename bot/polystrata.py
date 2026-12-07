"""PolyStrata의 로컬 API를 AIGF 응답 형식에 연결한다."""
from __future__ import annotations

import base64
import time

import httpx
from ollama import ChatResponse


def request_body(model, messages, options, *, json_mode=False):
    converted = []
    for msg in messages:
        content = msg["content"]
        if msg.get("images"):
            content = [{"type": "text", "text": content}]
            for image in msg["images"]:
                mime = "image/png" if image.startswith(b"\x89PNG") else "image/jpeg"
                url = f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"
                content.append({"type": "image_url", "image_url": {"url": url}})
        converted.append({"role": msg["role"], "content": content})

    body = {"model": model, "messages": converted, "reasoning_effort": "none"}
    for option in ("temperature", "top_p", "top_k", "min_p", "frequency_penalty", "presence_penalty",
                   "repeat_penalty", "repeat_last_n", "seed"):
        if option in options:
            body[option] = options[option]
    if "num_predict" in options:
        body["max_tokens"] = options["num_predict"]
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    return body


class PolyStrata:
    def __init__(self, host: str, model: str, expected_variant: str) -> None:
        self.model = model
        self.expected_variant = expected_variant
        self.client = httpx.AsyncClient(base_url=host.rstrip("/"), timeout=120, trust_env=False)

    async def check(self) -> str:
        response = await self.client.get("/health", timeout=5)
        response.raise_for_status()
        return active_model(response.json(), self.expected_variant)

    async def chat(self, messages, options, *, json_mode=False) -> ChatResponse:
        start = time.perf_counter_ns()
        response = await self.client.post("/v1/chat/completions",
                                          json=request_body(self.model, messages, options, json_mode=json_mode))
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage") or {}
        choice = data["choices"][0]
        return ChatResponse(message={"role": "assistant", "content": choice["message"].get("content") or ""},
                            total_duration=time.perf_counter_ns() - start,
                            prompt_eval_count=usage.get("prompt_tokens"), eval_count=usage.get("completion_tokens"))


def active_model(health: dict, expected_variant: str) -> str:
    active = str(health.get("model", ""))
    if health.get("status") != "ok" or not active or expected_variant.casefold() not in active.casefold():
        raise ValueError(f"PolyStrata 활성 모델 '{active}'의 QAT 모델 설정을 확인하세요.")
    return active
