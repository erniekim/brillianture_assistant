import unittest
from types import SimpleNamespace

from llm_client import LLMClient


def make_client(**overrides):
    cfg = SimpleNamespace(
        mode="custom",
        url="http://localhost:8000/chat",
        model="",
        timeout_sec=5.0,
        response_path="",
        system_prompt_ko="ko system",
        system_prompt_en="en system",
    )
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return LLMClient(cfg)


class LLMClientTests(unittest.TestCase):
    def test_extract_common_shapes(self):
        client = make_client()
        self.assertEqual(client._extract_reply({"response": "hi"}), "hi")
        self.assertEqual(client._extract_reply({"message": {"content": "yo"}}), "yo")
        self.assertEqual(
            client._extract_reply({"choices": [{"message": {"content": "ok"}}]}),
            "ok",
        )

    def test_extract_response_path(self):
        client = make_client(response_path="data.reply.text")
        data = {"data": {"reply": {"text": "deep"}}}
        self.assertEqual(client._extract_reply(data), "deep")

    def test_extract_missing_raises(self):
        client = make_client()
        with self.assertRaises(ValueError):
            client._extract_reply({"unexpected": 1})

    def test_openai_endpoint(self):
        client = make_client(mode="openai", url="http://localhost:11434/v1")
        payload, url = client._build_request([], "en")
        self.assertEqual(url, "http://localhost:11434/v1/chat/completions")
        self.assertFalse(payload["stream"])

    def test_ollama_endpoint(self):
        client = make_client(mode="ollama", url="http://localhost:11434")
        _, url = client._build_request([], "ko")
        self.assertEqual(url, "http://localhost:11434/api/chat")

    def test_system_prompt_by_lang(self):
        client = make_client()
        self.assertEqual(client.system_prompt("ko"), "ko system")
        self.assertEqual(client.system_prompt("en"), "en system")

    def test_system_prompt_multilingual_fallback(self):
        client = make_client()
        self.assertIn("Japanese", client.system_prompt("ja-JP"))

    def test_system_prompt_uses_configured_map(self):
        client = make_client(system_prompts={"ja": "ja system"})
        self.assertEqual(client.system_prompt("ja"), "ja system")


if __name__ == "__main__":
    unittest.main()
