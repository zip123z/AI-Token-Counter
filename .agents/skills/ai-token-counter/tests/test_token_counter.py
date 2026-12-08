#!/usr/bin/env python3
"""Unit tests for the Unified Authoritative AI Token Counter."""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import token_counter as tc  # noqa: E402


class TestTier0Normalization(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        samples_path = SKILL_ROOT / "examples" / "postflight_usage_samples.json"
        with samples_path.open("r", encoding="utf-8") as fh:
            cls.samples = json.load(fh)

    def test_openai_responses_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["openai_responses"], provider="auto")
        self.assertEqual(rep["provider"], "openai")
        self.assertEqual(rep["tier"], "tier0_usage")
        self.assertTrue(rep["authoritative"])
        self.assertEqual(rep["confidence"], "exact")
        self.assertEqual(rep["tokens"]["input_tokens"], 1200)
        self.assertEqual(rep["tokens"]["output_tokens"], 350)
        self.assertEqual(rep["tokens"]["cached_input_tokens"], 500)
        self.assertEqual(rep["tokens"]["reasoning_tokens"], 80)
        self.assertEqual(rep["tokens"]["total_tokens"], 1550)

    def test_anthropic_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["anthropic_messages"], provider="auto")
        self.assertEqual(rep["provider"], "anthropic")
        self.assertEqual(rep["tokens"]["input_tokens"], 400)
        self.assertEqual(rep["tokens"]["cache_creation_tokens"], 200)
        self.assertEqual(rep["tokens"]["cached_input_tokens"], 600)
        self.assertEqual(rep["tokens"]["output_tokens"], 300)
        self.assertEqual(rep["tokens"]["total_tokens"], 1500)

    def test_google_gemini_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["google_gemini"], provider="auto")
        self.assertEqual(rep["provider"], "google")
        self.assertEqual(rep["tokens"]["input_tokens"], 900)
        self.assertEqual(rep["tokens"]["output_tokens"], 250)
        self.assertEqual(rep["tokens"]["reasoning_tokens"], 120)
        self.assertEqual(rep["tokens"]["cached_input_tokens"], 300)
        self.assertEqual(rep["tokens"]["total_tokens"], 1270)

    def test_aws_bedrock_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["aws_bedrock"], provider="auto", model="anthropic.claude-3-5-sonnet")
        self.assertEqual(rep["provider"], "bedrock")
        self.assertEqual(rep["tokens"]["input_tokens"], 750)
        self.assertEqual(rep["tokens"]["output_tokens"], 180)
        self.assertEqual(rep["tokens"]["cached_input_tokens"], 200)
        self.assertEqual(rep["tokens"]["cache_creation_tokens"], 100)
        self.assertEqual(rep["tokens"]["total_tokens"], 1230)

    def test_deepseek_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["deepseek_chat"], provider="auto")
        self.assertEqual(rep["provider"], "deepseek")
        self.assertEqual(rep["tokens"]["input_tokens"], 640)
        self.assertEqual(rep["tokens"]["output_tokens"], 410)
        self.assertEqual(rep["tokens"]["cached_input_tokens"], 256)
        self.assertEqual(rep["tokens"]["reasoning_tokens"], 200)

    def test_cohere_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["cohere_chat"], provider="auto", model="command-a")
        self.assertEqual(rep["provider"], "cohere")
        self.assertEqual(rep["tokens"]["input_tokens"], 512)
        self.assertEqual(rep["tokens"]["output_tokens"], 128)
        self.assertEqual(rep["tokens"]["total_tokens"], 640)

    def test_ollama_usage(self) -> None:
        rep = tc.normalize_usage(self.samples["ollama_local"], provider="auto")
        self.assertEqual(rep["provider"], "ollama")
        self.assertEqual(rep["tokens"]["input_tokens"], 320)
        self.assertEqual(rep["tokens"]["output_tokens"], 140)
        self.assertEqual(rep["tokens"]["total_tokens"], 460)


class TestTier1RequestBuildersAndParsers(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = {
            "system": "You are a concise assistant.",
            "messages": [{"role": "user", "content": "Hello world"}],
            "tools": [{"name": "ping"}],
        }

    def test_openai_builder_and_parser(self) -> None:
        url, headers, body = tc.build_tier1_request("openai", "gpt-4o", self.payload, "sk-test")
        self.assertEqual(url, "https://api.openai.com/v1/responses/input_tokens")
        self.assertEqual(headers["Authorization"], "Bearer sk-test")
        self.assertEqual(body["instructions"], "You are a concise assistant.")
        self.assertEqual(tc.parse_tier1_response("openai", {"input_tokens": 42}), (42, "openai.responses.input_tokens"))

    def test_anthropic_builder_and_parser(self) -> None:
        url, headers, body = tc.build_tier1_request("anthropic", "claude-3-5-sonnet-20241022", self.payload, "ant-key")
        self.assertEqual(url, "https://api.anthropic.com/v1/messages/count_tokens")
        self.assertEqual(headers["x-api-key"], "ant-key")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(body["system"], "You are a concise assistant.")
        self.assertEqual(
            tc.parse_tier1_response("anthropic", {"input_tokens": 77}),
            (77, "anthropic.messages.count_tokens"),
        )

    def test_google_builder_and_parser(self) -> None:
        url, _, body = tc.build_tier1_request("google", "gemini-2.5-flash", self.payload, "gem-key")
        self.assertIn("/v1beta/models/gemini-2.5-flash:countTokens?key=gem-key", url)
        self.assertIn("generateContentRequest", body)
        self.assertEqual(
            tc.parse_tier1_response("google", {"totalTokens": 99}),
            (99, "google.models.countTokens"),
        )

    def test_xai_cohere_vllm_parsers(self) -> None:
        self.assertEqual(tc.parse_tier1_response("xai", {"token_ids": [1, 2, 3]}), (3, "xai.tokenize-text"))
        self.assertEqual(tc.parse_tier1_response("cohere", {"tokens": [10, 20, 30, 40]}), (4, "cohere.tokenize"))
        self.assertEqual(tc.parse_tier1_response("vllm", {"count": 15}), (15, "vllm.tokenize"))


class TestTier3HeuristicAndCLI(unittest.TestCase):
    def test_cjk_vs_latin_calibration(self) -> None:
        cjk_payload = tc.normalize_payload(text="繁體中文測試句子")
        latin_payload = tc.normalize_payload(text="English test sentence")
        cjk_rep = tc.count_tier3_heuristic("anthropic", "claude-3-5-sonnet", cjk_payload)
        latin_rep = tc.count_tier3_heuristic("anthropic", "claude-3-5-sonnet", latin_payload)

        self.assertEqual(cjk_rep["tier"], "tier3_heuristic")
        self.assertFalse(cjk_rep["authoritative"])
        self.assertEqual(cjk_rep["confidence"], "estimated")
        # 8 CJK chars * 1.5 = 12 + 4 msg overhead = 16
        self.assertEqual(cjk_rep["tokens"]["input_tokens"], 16)
        self.assertGreater(cjk_rep["tokens"]["input_tokens"], latin_rep["tokens"]["input_tokens"])

    def test_strict_api_fails_without_key(self) -> None:
        with self.assertRaises(RuntimeError):
            tc.count_tokens(provider="anthropic", model="claude-3-5-sonnet", text="hi", mode="strict-api")

    def test_cli_offline_count_and_check_env(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = tc.main([
                "count",
                "--provider", "openai",
                "--model", "gpt-4o",
                "--payload", str(SKILL_ROOT / "examples" / "preflight_request.json"),
                "--mode", "offline",
            ])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["schema_version"], "2.0.0")
        self.assertGreater(parsed["tokens"]["input_tokens"], 0)
        self.assertIn("cost", parsed)

        env_buf = io.StringIO()
        with redirect_stdout(env_buf):
            rc2 = tc.main(["check-env"])
        self.assertEqual(rc2, 0)
        env_data = json.loads(env_buf.getvalue())
        self.assertIn("tier1_api_keys_configured", env_data)
        self.assertIn("tier2_libraries_installed", env_data)

        pricing_buf = io.StringIO()
        with redirect_stdout(pricing_buf):
            rc3 = tc.main(["pricing"])
        self.assertEqual(rc3, 0)
        self.assertIn("gpt-4.1-mini", json.loads(pricing_buf.getvalue())["models"])

        tts_buf = io.StringIO()
        with redirect_stdout(tts_buf):
            rc4 = tc.main(["estimate-tts", "--text", "歡迎來到構想研究所"])
        self.assertEqual(rc4, 0)
        tts_rep = json.loads(tts_buf.getvalue())
        self.assertEqual(tts_rep["tier"], "tier3_heuristic")
        self.assertFalse(tts_rep["authoritative"])
        self.assertTrue(tts_rep["cost"]["priced"])


class TestCrossLanguageParityVectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        vectors_path = SKILL_ROOT / "examples" / "parity_vectors.json"
        with vectors_path.open("r", encoding="utf-8") as fh:
            cls.vectors = json.load(fh)

    def test_postflight_cost_vectors(self) -> None:
        for case in self.vectors["postflight_cases"]:
            with self.subTest(case=case["name"]):
                rep = tc.normalize_usage(
                    case["raw"],
                    provider=case["provider"],
                    model=case["model"],
                    image_count=case.get("image_count", 0),
                )
                exp = case["expected"]
                self.assertEqual(rep["provider"], exp["provider"])
                self.assertEqual(rep["cost"]["matched_model"], exp["matched_model"])
                self.assertEqual(rep["tokens"]["input_tokens"], exp["input_tokens"])
                self.assertEqual(rep["tokens"]["cached_input_tokens"], exp["cached_input_tokens"])
                self.assertEqual(rep["tokens"]["output_tokens"], exp["output_tokens"])
                self.assertEqual(rep["tokens"]["total_tokens"], exp["total_tokens"])
                if "cache_creation_tokens" in exp:
                    self.assertEqual(rep["tokens"]["cache_creation_tokens"], exp["cache_creation_tokens"])
                if "reasoning_tokens" in exp:
                    self.assertEqual(rep["tokens"]["reasoning_tokens"], exp["reasoning_tokens"])
                self.assertEqual(rep["cost"]["estimated_usd"], exp["estimated_usd"])
                self.assertEqual(rep["cost"]["estimated_twd"], exp["estimated_twd"])

    def test_heuristic_vectors(self) -> None:
        for case in self.vectors["heuristic_cases"]:
            with self.subTest(case=case["name"]):
                payload = tc.normalize_payload(text=case["text"])
                rep = tc.count_tier3_heuristic(case["provider"], case["model"], payload)
                self.assertEqual(rep["tokens"]["input_tokens"], case["expected_input_tokens"])

    def test_tts_vectors(self) -> None:
        for case in self.vectors["tts_cases"]:
            with self.subTest(case=case["name"]):
                rep = tc.estimate_tts_usage(case["text"], speed=case["speed"], model=case["model"])
                self.assertEqual(rep["tokens"]["input_tokens"], case["expected_input_tokens"])
                self.assertEqual(rep["tokens"]["output_tokens"], case["expected_output_tokens"])
                self.assertFalse(rep["authoritative"])
                self.assertTrue(rep["cost"]["priced"])


if __name__ == "__main__":
    unittest.main()
