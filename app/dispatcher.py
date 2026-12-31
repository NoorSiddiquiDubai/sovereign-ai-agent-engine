import hashlib
import hmac
import json
import os
from typing import Optional, Tuple

import httpx

from app.models import DispatchStatus, WorkflowExecution


class WebhookDispatcher:
    """
    Delivers human-approved workflow responses to an external webhook (e.g. Chatwoot, WhatsApp bridge, CRM).
    Signs payloads with HMAC-SHA256 when DISPATCH_WEBHOOK_SECRET is configured.
    """

    def __init__(
        self,
        webhook_url: Optional[str] = None,
        signing_secret: Optional[str] = None,
        timeout_seconds: float = 10.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.webhook_url = (webhook_url if webhook_url is not None else os.getenv("DISPATCH_WEBHOOK_URL", "")).strip()
        self.signing_secret = (
            signing_secret if signing_secret is not None else os.getenv("DISPATCH_WEBHOOK_SECRET", "")
        ).strip()
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self.webhook_url)

    def dispatch(self, execution: WorkflowExecution) -> Tuple[bool, DispatchStatus, str]:
        if not self.webhook_url:
            return (
                True,
                DispatchStatus.APPROVED_NO_WEBHOOK,
                "Approved in local queue; set DISPATCH_WEBHOOK_URL for outbound webhook delivery.",
            )

        payload_dict = {
            "execution_id": execution.execution_id,
            "tenant_id": execution.tenant_id,
            "inquiry_id": execution.inquiry.inquiry_id,
            "source": execution.inquiry.source,
            "sender_name": execution.inquiry.sender_name,
            "sender_contact": execution.inquiry.sender_contact,
            "approved_response": execution.proposed_response,
            "operator_decision": execution.operator_decision,
            "audit_hash": execution.audit_hash,
        }
        raw_body = json.dumps(payload_dict, sort_keys=True).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "X-Sovereign-Execution-Id": execution.execution_id,
            "X-Sovereign-Audit-Hash": execution.audit_hash or "",
        }
        if self.signing_secret:
            sig = hmac.new(self.signing_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
            headers["X-Sovereign-Signature"] = f"sha256={sig}"

        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                resp = client.post(self.webhook_url, content=raw_body, headers=headers)
            if 200 <= resp.status_code < 300:
                return (
                    True,
                    DispatchStatus.DISPATCHED_WEBHOOK,
                    f"Delivered to webhook (HTTP {resp.status_code}).",
                )
            return (
                False,
                DispatchStatus.DISPATCH_FAILED,
                f"Webhook rejected delivery with HTTP {resp.status_code}.",
            )
        except Exception as exc:
            return (
                False,
                DispatchStatus.DISPATCH_FAILED,
                f"Webhook delivery error ({type(exc).__name__}: {exc}).",
            )
