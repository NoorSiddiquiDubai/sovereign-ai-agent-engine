import os
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.models import GateStatus, InboundInquiry, WorkflowExecution
from app.orchestrator import SovereignOrchestrator
from app.security import get_cors_origins, is_auth_enforced, verify_api_key

DASHBOARD_PATH = Path(__file__).parent / "static" / "dashboard.html"

app = FastAPI(
    title="Sovereign AI Agent Engine",
    description="Auditable, self-hosted Multi-Agent Workflow Engine (Ollama + SQLite) with Human-in-the-Loop Release Gates",
    version="2.0.0",
)

cors_origins = get_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials="*" not in cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-API-Key"],
)

orchestrator = SovereignOrchestrator(
    db_path=os.getenv("SOVEREIGN_DB_PATH", "data/sovereign_workflows.db")
)


class DecisionRequest(BaseModel):
    approved: bool
    reason: str = ""
    edited_response: Optional[str] = None


@app.get("/", tags=["System"])
@app.get("/health", tags=["System"])
def health_check():
    report = orchestrator.system_health()
    report["auth_enforced"] = is_auth_enforced()
    return report


@app.get("/dashboard", response_class=HTMLResponse, tags=["Operator UI"])
def operator_dashboard():
    if not DASHBOARD_PATH.exists():
        raise HTTPException(status_code=404, detail="Dashboard UI file not found.")
    return HTMLResponse(content=DASHBOARD_PATH.read_text(encoding="utf-8"))


@app.post(
    "/inbound/process",
    response_model=WorkflowExecution,
    tags=["Workflows"],
    dependencies=[Depends(verify_api_key)],
)
def process_inquiry(inquiry: InboundInquiry):
    return orchestrator.process_inbound(inquiry)


@app.get(
    "/workflows",
    response_model=List[WorkflowExecution],
    tags=["Workflows"],
    dependencies=[Depends(verify_api_key)],
)
def list_workflows(
    tenant_id: Optional[str] = Query(default=None),
    gate_status: Optional[GateStatus] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    return orchestrator.list_executions(tenant_id=tenant_id, gate_status=gate_status, limit=limit)


@app.get(
    "/workflows/{execution_id}",
    response_model=WorkflowExecution,
    tags=["Workflows"],
    dependencies=[Depends(verify_api_key)],
)
def get_workflow(execution_id: str):
    record = orchestrator.get_execution(execution_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    return record


@app.post(
    "/workflows/{execution_id}/decision",
    response_model=WorkflowExecution,
    tags=["Workflows"],
    dependencies=[Depends(verify_api_key)],
)
def submit_decision(execution_id: str, decision: DecisionRequest):
    try:
        return orchestrator.submit_operator_decision(
            execution_id=execution_id,
            approved=decision.approved,
            reason=decision.reason,
            edited_response=decision.edited_response,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
