import hashlib
import hmac
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.dispatcher import WebhookDispatcher
from app.llm_client import OllamaClient
from app.main import app, orchestrator as app_orchestrator
from app.models import (
    DispatchStatus,
    GateStatus,
    InboundInquiry,
    LlmGenerationStatus,
)
from app.orchestrator import SovereignOrchestrator


class TestSovereignPersistenceAndOllama(unittest.TestCase):
    def test_sqlite_persists_workflows_across_restarts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = os.path.join(tmpdir, "workflows.db")

            orch1 = SovereignOrchestrator(db_path=db_file)
            created = orch1.process_inbound(
                InboundInquiry(
                    inquiry_id="persist-01",
                    tenant_id="agro-national",
                    source="whatsapp",
                    sender_name="Buyer Dubai",
                    sender_contact="+971501112222",
                    raw_message="Need quote for 2,000 MT DAP 18-46-0.",
                )
            )
            orch1.store.close()

            # Simulate fresh server restart
            orch2 = SovereignOrchestrator(db_path=db_file)
            loaded = orch2.get_execution(created.execution_id)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.tenant_id, "agro-national")
            self.assertEqual(loaded.gate_status, GateStatus.PENDING_APPROVAL)

            approved = orch2.submit_operator_decision(
                created.execution_id,
                approved=True,
                reason="Verified trade license",
                edited_response="Dear Buyer Dubai, our desk has locked your DAP 18-46-0 RFQ reference.",
            )
            self.assertEqual(approved.gate_status, GateStatus.APPROVED)
            self.assertNotEqual(approved.audit_hash, created.audit_hash)
            self.assertIn("locked your DAP", approved.proposed_response)
            orch2.store.close()

    def test_ollama_real_http_generation_and_health_probe(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})
            if request.url.path == "/api/generate":
                payload = json.loads(request.content)
                self.assertEqual(payload["model"], "llama3.2:3b")
                self.assertFalse(payload["stream"])
                return httpx.Response(
                    200,
                    json={"response": "Dear Client, thank you for your RFQ. A specialist will confirm terms shortly."},
                )
            return httpx.Response(404)

        llm = OllamaClient(
            endpoint="http://ollama.local:11434",
            model="llama3.2:3b",
            transport=httpx.MockTransport(handler),
        )
        health = llm.check_health()
        self.assertTrue(health["reachable"])
        self.assertTrue(health["model_installed"])

        orch = SovereignOrchestrator(db_path=":memory:", llm_client=llm)
        result = orch.process_inbound(
            InboundInquiry(
                inquiry_id="llm-01",
                tenant_id="roshantax",
                source="web",
                sender_name="Founder",
                sender_contact="founder@example.com",
                raw_message="Need company incorporation and GST registration quote.",
            )
        )
        self.assertEqual(result.llm_status, LlmGenerationStatus.OLLAMA_GENERATED)
        self.assertEqual(result.llm_model, "llama3.2:3b")
        self.assertIsNone(result.llm_error)
        self.assertIn("specialist will confirm", result.proposed_response)

    def test_ollama_failure_explicitly_discloses_fallback(self):
        def fail_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")

        llm = OllamaClient(
            endpoint="http://unreachable.local:11434",
            model="llama3.2:3b",
            transport=httpx.MockTransport(fail_handler),
        )
        self.assertFalse(llm.check_health()["reachable"])

        orch = SovereignOrchestrator(db_path=":memory:", llm_client=llm)
        result = orch.process_inbound(
            InboundInquiry(
                inquiry_id="llm-fail-01",
                tenant_id="izn-ai",
                source="email",
                sender_name="Partner",
                sender_contact="partner@ae.example",
                raw_message="Question about UAE compliance.",
            )
        )
        self.assertEqual(result.llm_status, LlmGenerationStatus.FALLBACK_TEMPLATE_OLLAMA_UNAVAILABLE)
        self.assertIsNone(result.llm_model)
        self.assertIn("Ollama unavailable", result.llm_error or "")

    def test_signed_webhook_dispatch_success_and_failure(self):
        captured = {}

        def ok_webhook(request: httpx.Request) -> httpx.Response:
            captured["sig"] = request.headers.get("X-Sovereign-Signature")
            captured["body"] = request.content
            return httpx.Response(202, json={"accepted": True})

        secret = "whsec_test_123"
        dispatcher = WebhookDispatcher(
            webhook_url="https://hooks.internal.local/dispatch",
            signing_secret=secret,
            transport=httpx.MockTransport(ok_webhook),
        )
        orch = SovereignOrchestrator(db_path=":memory:", dispatcher=dispatcher)
        wf = orch.process_inbound(
            InboundInquiry(
                inquiry_id="wh-01",
                tenant_id="agro-national",
                source="whatsapp",
                sender_name="Importer",
                sender_contact="+971500000000",
                raw_message="Requesting Urea 46% quote",
            )
        )
        approved = orch.submit_operator_decision(wf.execution_id, approved=True, reason="OK")
        self.assertTrue(approved.is_dispatched)
        self.assertEqual(approved.dispatch_status, DispatchStatus.DISPATCHED_WEBHOOK)

        expected_sig = "sha256=" + hmac.new(secret.encode(), captured["body"], hashlib.sha256).hexdigest()
        self.assertEqual(captured["sig"], expected_sig)

        # Now verify failed webhook honestly sets is_dispatched=False
        fail_dispatcher = WebhookDispatcher(
            webhook_url="https://hooks.internal.local/fail",
            transport=httpx.MockTransport(lambda req: httpx.Response(502)),
        )
        orch_fail = SovereignOrchestrator(db_path=":memory:", dispatcher=fail_dispatcher)
        wf2 = orch_fail.process_inbound(
            InboundInquiry(
                inquiry_id="wh-02",
                sender_name="Importer",
                sender_contact="+971500000000",
                raw_message="Quote please",
            )
        )
        res2 = orch_fail.submit_operator_decision(wf2.execution_id, approved=True, reason="OK")
        self.assertFalse(res2.is_dispatched)
        self.assertEqual(res2.dispatch_status, DispatchStatus.DISPATCH_FAILED)

    def test_compliance_agent_flags_credential_pattern(self):
        orch = SovereignOrchestrator(db_path=":memory:")
        wf = orch.process_inbound(
            InboundInquiry(
                inquiry_id="sec-01",
                sender_name="User",
                sender_contact="u@example.com",
                raw_message="Here is my key sk-1234567890abcdefghijklmnop please check",
            )
        )
        comp = [e for e in wf.evaluations if e.agent_role.value == "compliance_officer"][0]
        self.assertTrue(comp.output_payload["requires_redaction"])
        self.assertIn("potential_credential_in_message", comp.output_payload["flags"])


class TestSovereignApiAuthAndDashboard(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_health_and_dashboard_endpoints(self):
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertIn("ollama", body)
        self.assertIn("database", body)
        self.assertTrue(body["database"]["connected"])

        dash = self.client.get("/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn("Sovereign AI — HITL Approval Console", dash.text)
        self.assertNotIn("localStorage.setItem", dash.text)

    def test_api_key_enforcement_and_multi_tenant_listing(self):
        with patch.dict(os.environ, {"SOVEREIGN_API_KEY": "sov-secret-999"}):
            # Health reports auth enforced
            self.assertTrue(self.client.get("/health").json()["auth_enforced"])

            # Missing or wrong key -> 401
            self.assertEqual(self.client.get("/workflows").status_code, 401)
            self.assertEqual(
                self.client.get("/workflows", headers={"X-API-Key": "bad"}).status_code,
                401,
            )
            self.assertEqual(
                self.client.post(
                    "/inbound/process",
                    json={
                        "inquiry_id": "auth-1",
                        "tenant_id": "tripvizer",
                        "sender_name": "Traveler",
                        "sender_contact": "t@example.com",
                        "raw_message": "Quote for Bhutan tour package",
                    },
                ).status_code,
                401,
            )

            # Valid key -> 200
            headers = {"X-API-Key": "sov-secret-999"}
            r_create = self.client.post(
                "/inbound/process",
                headers=headers,
                json={
                    "inquiry_id": "auth-2",
                    "tenant_id": "tripvizer",
                    "sender_name": "Traveler",
                    "sender_contact": "t@example.com",
                    "raw_message": "Quote for Bhutan tour package",
                },
            )
            self.assertEqual(r_create.status_code, 200)
            exec_id = r_create.json()["execution_id"]

            r_list = self.client.get(
                "/workflows?tenant_id=tripvizer&gate_status=pending_approval",
                headers=headers,
            )
            self.assertEqual(r_list.status_code, 200)
            ids = [item["execution_id"] for item in r_list.json()]
            self.assertIn(exec_id, ids)


if __name__ == "__main__":
    unittest.main()
