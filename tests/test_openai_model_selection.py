import io
import json
import os
import unittest
from unittest.mock import patch

from javatestgen.generator import GenerationRequest, OpenAICompatibleGenerator


class OpenAIModelSelectionTests(unittest.TestCase):
    def test_chat_completions_keeps_provider_contract_and_override_precedence(self):
        public_endpoint = "https://api.openai.com/v1"
        custom_endpoint = "https://compatible.example/v1"
        cases = [
            ("public default", {}, None, public_endpoint, "gpt-6-luna", True),
            ("explicit public URL", {"OPENAI_BASE_URL": public_endpoint + "/"}, None,
             public_endpoint, "gpt-6-luna", True),
            ("explicit public Luna", {"OPENAI_MODEL": "gpt-6-luna"}, None,
             public_endpoint, "gpt-6-luna", True),
            ("environment override", {"OPENAI_MODEL": "gpt-4o-mini"}, None,
             public_endpoint, "gpt-4o-mini", False),
            ("CLI override wins", {"OPENAI_MODEL": "gpt-6-luna"}, "gpt-4o-mini",
             public_endpoint, "gpt-4o-mini", False),
            ("custom legacy default", {"OPENAI_BASE_URL": custom_endpoint}, None,
             custom_endpoint, "gpt-4o-mini", False),
            ("custom provider controls payload", {"OPENAI_BASE_URL": custom_endpoint},
             "gpt-6-luna", custom_endpoint, "gpt-6-luna", False),
        ]
        result = {"choices": [{"message": {"content": "class Test {}"}, "finish_reason": "stop"}]}
        for name, env, override, endpoint, expected_model, luna in cases:
            with self.subTest(name=name), patch.dict(os.environ, {"OPENAI_API_KEY": "test", **env}, clear=True):
                with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(result).encode())) as send:
                    generator = OpenAICompatibleGenerator(model_override=override)
                    self.assertEqual(generator.generate(GenerationRequest("system", "user")), "class Test {}")
                send.assert_called_once()
                request = send.call_args.args[0]
                self.assertEqual(request.full_url, f"{endpoint}/chat/completions")
                self.assertEqual(request.get_method(), "POST")
                payload = json.loads(request.data)
                self.assertEqual(payload["model"], expected_model)
                self.assertEqual(payload["messages"], [
                    {"role": "system", "content": "system"}, {"role": "user", "content": "user"},
                ])
                if luna:
                    self.assertEqual(payload["reasoning_effort"], "none")
                    self.assertNotIn("temperature", payload)
                else:
                    self.assertNotIn("reasoning_effort", payload)
                    self.assertEqual(payload["temperature"], 0.2)
