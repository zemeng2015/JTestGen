from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class GenerationError(RuntimeError):
    pass


@dataclass(frozen=True)
class GenerationRequest:
    system_prompt: str
    user_prompt: str


class OpenAICompatibleGenerator:
    def __init__(self, model_override: str | None = None) -> None:
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.api_key = os.getenv("OPENAI_API_KEY")
        self.model = model_override or os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    def generate(self, request: GenerationRequest) -> str:
        if not self.api_key:
            raise GenerationError("OPENAI_API_KEY is required unless --dry-run is used.")

        payload = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }
        data = json.dumps(payload).encode("utf-8")
        http_request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_request, timeout=120) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise GenerationError(f"Generation request failed: HTTP {exc.code}: {detail}") from exc
        except OSError as exc:
            raise GenerationError(f"Generation request failed: {exc}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GenerationError("Generation response was not valid UTF-8 JSON.") from None

        try:
            choice = body["choices"][0]
            message = choice["message"]
            finish_reason = choice.get("finish_reason")
            if message.get("refusal") or finish_reason == "content_filter":
                raise GenerationError("Generation response was refused or filtered.")
            if finish_reason == "length":
                raise GenerationError("Generation response was truncated before completion.")
            if finish_reason in ("tool_calls", "function_call"):
                raise GenerationError("Generation response requested a tool instead of returning test source.")
            content = message["content"]
        except (AttributeError, KeyError, IndexError, TypeError):
            raise GenerationError("Generation response is missing a chat message.") from None

        if not isinstance(content, str) or not content.strip():
            raise GenerationError("Generation response did not contain non-empty text.")
        return content


class FileGenerator:
    """Deterministic generator for evals and local smoke tests."""

    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.index = 0

    @classmethod
    def from_file(cls, path: Path) -> "FileGenerator":
        body = json.loads(path.read_text(encoding="utf-8"))
        responses = body["responses"] if isinstance(body, dict) else body
        return cls([str(response) for response in responses])

    def generate(self, request: GenerationRequest) -> str:
        if self.index >= len(self.responses):
            raise GenerationError("FileGenerator has no response left.")
        response = self.responses[self.index]
        self.index += 1
        return response
