from datetime import datetime, timezone
import hashlib
import os
import re
from typing import Dict, List, Optional
import uuid

from app.dispatcher import WebhookDispatcher
from app.llm_client import OllamaClient
from app.models import (
    AgentEvaluation,
    AgentRole,
    DispatchStatus,
    GateStatus,
    InboundInquiry,
    WorkflowExecution,
)
from app.storage import WorkflowStore

HIGH_INTENT_KEYWORDS = (
    "contract", "price", "quote", "rfq", "ai", "urea", "dap", "mop",
    "npk", "fertilizer", "service", "compliance", "incorporation", "audit",
)

SECRET_LIKE_PATTERN = re.compile(
    r"(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|bearer\s+[A-Za-z0-9._-]{20,})",
    re.IGNORECASE,
)
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_PATTERN = re.compile(r"(?:\+?\d[\d\s-]{8,16}\d)")


class SovereignOrchestrator:
    """
    Sovereign Multi-Agent Orchestrator with SQLite persistence, real Ollama LLM drafting
    (explicitly disclosing fallbacks), and a mandatory Human-in-the-Loop (HITL) release gate.
    """

    def __init__(
        self,
        ollama_endpoint: Optional[str] = None,
        ollama_model: Optional[str] = None,
        db_path: Optional[str] = None,
        llm_client: Optional[OllamaClient] = None,
        dispatcher: Optional[WebhookDispatcher] = None,
    ):
        resolved_db = db_path if db_path is not None else os.getenv("SOVEREIGN_DB_PATH", ":memory:")
        self.store = WorkflowStore(resolved_db)
        self.llm_client = llm_client or OllamaClient(endpoint=ollama_endpoint, model=ollama_model)
        self.dispatcher = dispatcher or WebhookDispatcher()
        self.ollama_endpoint = self.llm_client.endpoint

    def _compute_audit_hash(
        self,
        execution_id: str,
        tenant_id: str,
        raw_message: str,
        proposed_response: str,
        gate_status: GateStatus,
    ) -> str:
        audit_string = f"{execution_id}|{tenant_id}|{raw_message}|{proposed_response}|{gate_status.value}"
        return hashlib.sha256(audit_string.encode("utf-8")).hexdigest()

    def process_inbound(self, inquiry: InboundInquiry) -> WorkflowExecution:
        execution_id = str(uuid.uuid4())

        # 1. Lead Qualification Agent
        qualifier_eval = self._evaluate_qualification(inquiry)

        # 2. Compliance & PII / Secret Exposure Agent
        compliance_eval = self._evaluate_compliance(inquiry)

        # 3. Draft Proposed Output via real Ollama (or explicit, disclosed fallback template)
        proposed_text, llm_status, llm_model, llm_error = self.llm_client.draft_response(
            inquiry=inquiry,
            qualification=qualifier_eval,
            compliance=compliance_eval,
        )

        audit_hash = self._compute_audit_hash(
            execution_id=execution_id,
            tenant_id=inquiry.tenant_id,
            raw_message=inquiry.raw_message,
            proposed_response=proposed_text,
            gate_status=GateStatus.PENDING_APPROVAL,
        )

        execution = WorkflowExecution(
            execution_id=execution_id,
            tenant_id=inquiry.tenant_id,
            inquiry=inquiry,
            evaluations=[qualifier_eval, compliance_eval],
            proposed_response=proposed_text,
            llm_status=llm_status,
            llm_model=llm_model,
            llm_error=llm_error,
            gate_status=GateStatus.PENDING_APPROVAL,
            is_dispatched=False,
            dispatch_status=DispatchStatus.PENDING,
            audit_hash=audit_hash,
        )

        self.store.save(execution)
        return execution

    def get_execution(self, execution_id: str) -> Optional[WorkflowExecution]:
        return self.store.get(execution_id)

    def list_executions(
        self,
        tenant_id: Optional[str] = None,
        gate_status: Optional[GateStatus] = None,
        limit: int = 50,
    ) -> List[WorkflowExecution]:
        return self.store.list(tenant_id=tenant_id, gate_status=gate_status, limit=limit)

    def submit_operator_decision(
        self,
        execution_id: str,
        approved: bool,
        reason: str = "",
        edited_response: Optional[str] = None,
    ) -> WorkflowExecution:
        exec_record = self.store.get(execution_id)
        if exec_record is None:
            raise ValueError(f"Execution {execution_id} not found.")

        if exec_record.gate_status != GateStatus.PENDING_APPROVAL:
            raise RuntimeError(f"Workflow already decided: {exec_record.gate_status.value}")

        if edited_response is not None and edited_response.strip():
            exec_record.proposed_response = edited_response.strip()

        exec_record.operator_timestamp = datetime.now(timezone.utc)

        if approved:
            exec_record.gate_status = GateStatus.APPROVED
            exec_record.operator_decision = f"APPROVED by Human Operator. {reason}".strip()
            exec_record.audit_hash = self._compute_audit_hash(
                execution_id=exec_record.execution_id,
                tenant_id=exec_record.tenant_id,
                raw_message=exec_record.inquiry.raw_message,
                proposed_response=exec_record.proposed_response,
                gate_status=exec_record.gate_status,
            )
            dispatched, dispatch_status, dispatch_detail = self.dispatcher.dispatch(exec_record)
            exec_record.is_dispatched = dispatched
            exec_record.dispatch_status = dispatch_status
            exec_record.dispatch_detail = dispatch_detail
        else:
            exec_record.gate_status = GateStatus.REJECTED
            exec_record.is_dispatched = False
            exec_record.dispatch_status = DispatchStatus.HALTED_REJECTED
            exec_record.dispatch_detail = "Outbound dispatch permanently halted by human operator."
            exec_record.operator_decision = f"REJECTED by Human Operator. {reason}".strip()
            exec_record.audit_hash = self._compute_audit_hash(
                execution_id=exec_record.execution_id,
                tenant_id=exec_record.tenant_id,
                raw_message=exec_record.inquiry.raw_message,
                proposed_response=exec_record.proposed_response,
                gate_status=exec_record.gate_status,
            )

        self.store.save(exec_record)
        return exec_record

    def system_health(self) -> Dict[str, object]:
        ollama = self.llm_client.check_health()
        db = self.store.health()
        return {
            "status": "ok" if db.get("connected") else "degraded",
            "doctrine": "No evidence, no done",
            "jurisdiction": os.getenv("SOVEREIGN_JURISDICTION", "UAE_GCC"),
            "database": db,
            "ollama": ollama,
            "webhook_configured": self.dispatcher.is_configured,
        }

    def _evaluate_qualification(self, inquiry: InboundInquiry) -> AgentEvaluation:
        msg_lower = inquiry.raw_message.lower()
        matched = [kw for kw in HIGH_INTENT_KEYWORDS if kw in msg_lower]
        is_high_intent = bool(matched)
        confidence = 0.95 if is_high_intent else 0.70
        return AgentEvaluation(
            agent_role=AgentRole.LEAD_QUALIFIER,
            reasoning=(
                f"Matched commercial intent keywords: {', '.join(matched)}."
                if is_high_intent
                else "No commercial RFQ keywords matched; routed as standard general inquiry."
            ),
            confidence_score=confidence,
            output_payload={
                "intent": "commercial_inquiry" if is_high_intent else "general_info",
                "priority": "high" if is_high_intent else "standard",
                "matched_keywords": matched,
            },
        )

    def _evaluate_compliance(self, inquiry: InboundInquiry) -> AgentEvaluation:
        has_secret_pattern = bool(SECRET_LIKE_PATTERN.search(inquiry.raw_message))
        has_email = bool(EMAIL_PATTERN.search(inquiry.raw_message))
        has_phone = bool(PHONE_PATTERN.search(inquiry.raw_message))

        flags: List[str] = []
        if has_secret_pattern:
            flags.append("potential_credential_in_message")
        if has_email:
            flags.append("email_pii_detected")
        if has_phone:
            flags.append("phone_pii_detected")

        reasoning = (
            f"Manual privacy review required — detected {', '.join(flags)}. Data retained on self-hosted instance only."
            if flags
            else "No credential patterns detected; data retained on self-hosted instance with mandatory HITL gate."
        )
        return AgentEvaluation(
            agent_role=AgentRole.COMPLIANCE_OFFICER,
            reasoning=reasoning,
            confidence_score=0.90 if not has_secret_pattern else 0.99,
            output_payload={
                "jurisdiction": os.getenv("SOVEREIGN_JURISDICTION", "UAE_GCC"),
                "data_residency": "SELF_HOSTED",
                "flags": flags,
                "requires_redaction": has_secret_pattern,
            },
        )
