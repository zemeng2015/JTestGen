import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

from javatestgen.config import RunConfig
from javatestgen.generator import GenerationError, GenerationRequest, OpenAICompatibleGenerator
from javatestgen.runner import MavenRunner
from javatestgen.workflow import TestGenerationWorkflow


def chat_response(content, finish_reason=None, **message_fields):
    return json.dumps({
        "choices": [{
            "message": {"content": content, **message_fields},
            "finish_reason": finish_reason,
        }],
    }).encode("utf-8")


class OpenAIResponseTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-token"}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.generator = OpenAICompatibleGenerator("fixture-model")
        self.request = GenerationRequest("system text", "user text")

    def test_returns_complete_text_from_standard_and_compatible_endpoints(self):
        source = "class ExampleTest {}\n"
        payloads = (
            chat_response(source, "stop"),
            json.dumps({"choices": [{"message": {"content": source}}]}).encode(),
        )
        for payload in payloads:
            with self.subTest(payload=payload), patch(
                "urllib.request.urlopen", mock_open(read_data=payload)
            ):
                self.assertEqual(self.generator.generate(self.request), source)

    def test_non_json_and_missing_chat_message_have_readable_errors(self):
        for payload, expected in (
            (b"<!doctype html>", "not valid UTF-8 JSON"),
            (b"\xff", "not valid UTF-8 JSON"),
            (b'{"choices":[],"metadata":"fixture-not-for-logs"}', "missing a chat message"),
            (b'{"choices":[{"message":null}]}', "missing a chat message"),
        ):
            with self.subTest(payload=payload), patch(
                "urllib.request.urlopen", mock_open(read_data=payload)
            ):
                with self.assertRaisesRegex(GenerationError, expected) as raised:
                    self.generator.generate(self.request)
                self.assertNotIn("fixture-not-for-logs", str(raised.exception))

    def test_rejects_refusal_truncation_tool_calls_and_empty_or_nontext_output(self):
        for payload, expected in (
            (chat_response(None, "stop"), "non-empty text"),
            (chat_response(" \n "), "non-empty text"),
            (chat_response([{"text": "not a string"}]), "non-empty text"),
            (chat_response("partial java", "length"), "truncated"),
            (chat_response("partial java", "content_filter"), "refused or filtered"),
            (chat_response(None, "tool_calls"), "requested a tool"),
            (chat_response(None, "stop", refusal="synthetic-private-value"), "refused or filtered"),
        ):
            with self.subTest(payload=payload), patch(
                "urllib.request.urlopen", mock_open(read_data=payload)
            ):
                with self.assertRaisesRegex(GenerationError, expected) as raised:
                    self.generator.generate(self.request)
                self.assertNotIn("synthetic-private-value", str(raised.exception))

    def test_workflow_reports_generation_failure_without_writing_tests_or_running_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(project=Path(tmp))
            (config.project / "pom.xml").write_text("<project/>", encoding="utf-8")
            source = config.main_source_root / "sample" / "Example.java"
            source.parent.mkdir(parents=True)
            source.write_text("package sample;\npublic class Example {}\n", encoding="utf-8")
            config.jacoco_xml.parent.mkdir(parents=True)
            config.jacoco_xml.write_text(
                '<report><package name="sample"><class name="sample/Example" '
                'sourcefilename="Example.java"><counter type="LINE" missed="1" covered="1"/>'
                '</class></package><counter type="LINE" missed="1" covered="1"/></report>',
                encoding="utf-8",
            )
            runner = Mock(spec=MavenRunner)
            runner.verify.return_value.ok = True
            runner.verify.return_value.output = "fixture baseline"
            runner.verify_command.return_value = "mvn verify"
            runner.test_generated_class_command.return_value = "mvn test"
            workflow = TestGenerationWorkflow(config, self.generator, runner)
            with patch("urllib.request.urlopen", mock_open(read_data=chat_response(None, "stop"))):
                self.assertEqual(workflow.run(), 1)
            report = json.loads((workflow.artifacts.root / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "generation_failed")
            self.assertTrue(any("non-empty text" in error for error in report["errors"]))
            self.assertFalse(config.test_source_root.exists())
            runner.test_generated_class.assert_not_called()
            runner.verify.assert_called_once()
