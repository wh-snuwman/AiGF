"""실험 백엔드의 요청 형식과 Ollama 옵션 회귀 검사."""
import unittest
from unittest.mock import AsyncMock, patch

try:
    import httpx
    from bot.llm import LLM
    from bot.polystrata import PolyStrata, active_model, request_body
    from scripts.bench import benchmark_client, stream_once
except ImportError as exc:
    raise unittest.SkipTest(f"의존성 없음: {exc}") from exc


class PolyStrataTests(unittest.IsolatedAsyncioTestCase):
    def test_request_options_and_image(self):
        messages = [{"role": "user", "content": "사진 봐요", "images": [b"\x89PNGabc"]}]
        body = request_body("strata", messages, {"num_ctx": 6144, "num_predict": 80}, json_mode=True)
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertEqual(body["max_tokens"], 80)
        self.assertNotIn("num_ctx", body)
        self.assertEqual(body["response_format"]["type"], "json_object")
        self.assertTrue(body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(messages[0]["content"], "사진 봐요")

    def test_rejects_other_variants(self):
        with self.assertRaises(ValueError):
            active_model({"status": "ok", "model": "UD-Q3_K_M"}, "qat-ud-q4_k_xl")

    def test_benchmark_stream_keeps_only_answer(self):
        def handle(request):
            if request.url.path == "/health":
                return httpx.Response(200, json={"status": "ok", "model": "QAT-UD-Q4_K_XL"})
            events = (
                'data: {"choices":[{"delta":{"reasoning_content":"생각"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"좋아요"}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":3}}\n\n'
                'data: [DONE]\n\n'
            )
            return httpx.Response(200, text=events)

        client = httpx.Client(base_url="http://localhost:8080", transport=httpx.MockTransport(handle))
        cfg = {"polystrata": {"host": "http://localhost:8080", "expected_variant": "qat-ud-q4_k_xl"}}
        with patch("httpx.Client", return_value=client), benchmark_client(cfg, "polystrata") as (adapter, _):
            row = stream_once(adapter, "strata", [], {"num_predict": 80}, "5m")
        self.assertEqual((row["answer"], row["prompt_tokens"], row["completion_tokens"]), ("좋아요", 12, 3))
        self.assertIsNotNone(row["ttft"])
        self.assertIsNone(row["tps"])

    async def test_poly_chat_returns_content_and_usage(self):
        def handle(request):
            if request.url.path == "/health":
                return httpx.Response(200, json={"status": "ok", "model": "QAT-UD-Q4_K_XL"})
            self.assertEqual(request.url.path, "/v1/chat/completions")
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "됐어요", "reasoning_content": "숨은 추론"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            })

        poly = PolyStrata("http://localhost:8080", "strata", "qat-ud-q4_k_xl")
        await poly.client.aclose()
        async with httpx.AsyncClient(base_url="http://localhost:8080", transport=httpx.MockTransport(handle)) as client:
            poly.client = client
            self.assertEqual(await poly.check(), "QAT-UD-Q4_K_XL")
            result = await poly.chat([{"role": "user", "content": "고마워요"}], {"num_predict": 80})
        self.assertEqual((result.message.content, result.prompt_eval_count, result.eval_count), ("됐어요", 12, 3))

    async def test_ollama_thinking_option_applies_to_all_requests(self):
        with patch("bot.llm.AsyncClient") as factory:
            chat = factory.return_value.chat = AsyncMock()
            llm = LLM({"model": "gemma4", "think": False})
            await llm._request([], {}, json_mode=True)
            self.assertIs(chat.call_args.kwargs["think"], False)
            self.assertEqual(chat.call_args.kwargs["format"], "json")
            await LLM({"model": "gemma3"})._request([], {})
            self.assertNotIn("think", chat.call_args.kwargs)
