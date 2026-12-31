from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AgentRole(str, Enum):
    LEAD_QUALIFIER = "lead_qualifier"
    COMPLIANCE_OFFICER = "compliance_officer"
    QUOTE_DRAFTER = "quote_drafter"


class GateStatus(str, Enum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"


class LlmGenerationStatus(str, Enum):
    OLLAMA_GENERATED = "ollama_generated"
    FALLBACK_TEMPLATE_OLLAMA_UNAVAILABLE = "fallback_template_ollama_unavailable"


class DispatchStatus(str, Enum):
    PENDING = "pending"
    DISPATCHED_WEBHOOK = "dispatched_webhook"
    DISPATCH_FAILED = "dispatch_failed"
    APPROVED_NO_WEBHOOK = "approved_no_webhook"
    HALTED_REJECTED = "halted_rejected"


class InboundInquiry(BaseModel):
    inquiry_id: str = Field(..., description="Unique inquiry tracking UUID")
    tenant_id: str = Field(default="default", description="Workspace / brand identifier (e.g. agro-national, izn-ai)")
    source: str = Field(default="whatsapp", description="Intake source (whatsapp/web/email)")
    sender_name: str
    sender_contact: str
    raw_message: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class AgentEvaluation(BaseModel):
    agent_role: AgentRole
    reasoning: str
    confidence_score: float
    output_payload: Dict[str, Any]
    timestamp: datetime = Field(default_factory=_utc_now)


class WorkflowExecution(BaseModel):
    execution_id: str
    tenant_id: str = "default"
    inquiry: InboundInquiry
    evaluations: List[AgentEvaluation] = Field(default_factory=list)
    proposed_response: str
    llm_status: LlmGenerationStatus = LlmGenerationStatus.FALLBACK_TEMPLATE_OLLAMA_UNAVAILABLE
    llm_model: Optional[str] = None
    llm_error: Optional[str] = None
    gate_status: GateStatus = GateStatus.PENDING_APPROVAL
    operator_decision: Optional[str] = None
    operator_timestamp: Optional[datetime] = None
    is_dispatched: bool = False
    dispatch_status: DispatchStatus = DispatchStatus.PENDING
    dispatch_detail: Optional[str] = None
    audit_hash: Optional[str] = None
    created_at: datetime = Field(default_factory=_utc_now)
