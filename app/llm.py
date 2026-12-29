"""Model adapter. The model only writes a plain-language summary; the rules decide the outcome.

OfflineModel is deterministic and used for tests and the local demo.
BedrockModel calls Amazon Bedrock through the Converse API when OVERSIGHT_MODEL_PROVIDER=bedrock.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.config import Settings


class ChatModel(Protocol):
    name: str

    def summarise(self, case: dict[str, Any], draft: dict[str, Any]) -> str: ...


class OfflineModel:
    name = "offline-summary-v1"

    def summarise(self, case: dict[str, Any], draft: dict[str, Any]) -> str:
        return (
            f"Draft outcome {draft['outcome']} for {case['id']}: "
            f"{len(draft['rules_fired'])} rule(s) failed, risk score {draft['risk']}."
        )


class BedrockModel:  # pragma: no cover (needs AWS credentials; not used in tests)
    """Drafts the summary with a Bedrock model. The reasons still come from the rules."""

    name = "bedrock"

    def __init__(self, settings: Settings) -> None:
        import boto3

        self._client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        self._model_id = settings.bedrock_model_id

    def summarise(self, case: dict[str, Any], draft: dict[str, Any]) -> str:
        prompt = (
            "Summarise this draft benefit decision for a caseworker in two sentences. "
            "Keep every rule ID in square brackets unchanged. Do not add personal data.\n"
            f"Outcome: {draft['outcome']}\nReasons:\n" + "\n".join(draft["reasons"])
        )
        resp = self._client.converse(
            modelId=self._model_id,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 120, "temperature": 0},
        )
        return resp["output"]["message"]["content"][0]["text"].strip()


def build_model(settings: Settings) -> ChatModel:
    if settings.model_provider == "bedrock":
        return BedrockModel(settings)
    return OfflineModel()
