import os
from typing import Dict, List, Optional, Tuple

import httpx

from app.models import AgentEvaluation, InboundInquiry, LlmGenerationStatus


class OllamaClient:
    """
    Real HTTP client for a self-hosted Ollama instance.
    Never silently pretends a template draft came from an LLM: failures are explicitly reported.
    """

    def __init__(
        self,
        endpoint: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 15.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.endpoint = (endpoint or os.getenv("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL") or "llama3.2:3b"
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def _client(self, timeout: Optional[float] = None) -> httpx.Client:
        return httpx.Client(
            timeout=timeout or self.timeout_seconds,
            transport=self._transport,
        )

    def check_health(self) -> Dict[str, object]:
        """Probe /api/tags to report actual Ollama connectivity and available models."""
        url = f"{self.endpoint}/api/tags"
        try:
            with self._client(timeout=2.0) as client:
                resp = client.get(url)
                resp.raise_for_status()
                data = resp.json()
                models: List[str] = [
                    m.get("name", "") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")
                ]
                return {
                    "reachable": True,
                    "endpoint": self.endpoint,
                    "configured_model": self.model,
                    "model_installed": self.model in models,
                    "installed_models": models,
                }
        except Exception as exc:
            return {
                "reachable": False,
                "endpoint": self.endpoint,
                "configured_model": self.model,
                "model_installed": False,
                "installed_models": [],
                "error": f"{type(exc).__name__}: {exc}",
            }

    def draft_response(
        self,
        inquiry: InboundInquiry,
        qualification: AgentEvaluation,
        compliance: AgentEvaluation,
    ) -> Tuple[str, LlmGenerationStatus, Optional[str], Optional[str]]:
        """
        Generate a reply draft via Ollama /api/generate.
        Falls back to a deterministic template ONLY with explicit status & error disclosure.
        """
        prompt = (
            "You are a concise, professional B2B executive desk assistant operating under strict "
            "human-in-the-loop review. Draft a courteous reply acknowledging the inquiry without "
            "quoting unapproved prices, making binding legal commitments, or fabricating facts.\n\n"
            f"Brand/Tenant: {inquiry.tenant_id}\n"
            f"Channel: {inquiry.source}\n"
            f"Sender: {inquiry.sender_name}\n"
            f"Detected Intent: {qualification.output_payload.get('intent')}\n"
            f"Compliance Notes: {compliance.reasoning}\n"
            f"Inbound Message:\n{inquiry.raw_message}\n\n"
            "Write only the email/message reply draft:"
        )

        try:
            with self._client() as client:
                resp = client.post(
                    f"{self.endpoint}/api/generate",
                    json={
                        "model": self.model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0.2},
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                text = (body.get("response") or "").strip()
                if not text:
                    raise ValueError("Ollama returned an empty response body.")
                return text, LlmGenerationStatus.OLLAMA_GENERATED, self.model, None
        except Exception as exc:
            fallback = (
                f"Dear {inquiry.sender_name},\n\n"
                f"Thank you for contacting our {inquiry.tenant_id} desk. We have recorded your request: "
                f"'{inquiry.raw_message}'. Our team is reviewing the commercial parameters under our "
                f"human-verified 48-hour response workflow.\n\n"
                f"Best regards,\nExecutive Office (Sovereign Operations)"
            )
            return (
                fallback,
                LlmGenerationStatus.FALLBACK_TEMPLATE_OLLAMA_UNAVAILABLE,
                None,
                f"Ollama unavailable ({type(exc).__name__}: {exc}); deterministic fallback template used.",
            )
