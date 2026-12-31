import os
import sqlite3
from typing import Dict, List, Optional

from app.models import GateStatus, WorkflowExecution


class WorkflowStore:
    """SQLite-backed persistent store for HITL workflow executions."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workflows (
                execution_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                gate_status TEXT NOT NULL,
                audit_hash TEXT,
                created_at TEXT NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_workflows_tenant_status ON workflows(tenant_id, gate_status)"
        )
        self._conn.commit()

    def save(self, execution: WorkflowExecution) -> None:
        self._conn.execute(
            """
            INSERT INTO workflows (execution_id, tenant_id, gate_status, audit_hash, created_at, payload_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(execution_id) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                gate_status = excluded.gate_status,
                audit_hash = excluded.audit_hash,
                payload_json = excluded.payload_json
            """,
            (
                execution.execution_id,
                execution.tenant_id,
                execution.gate_status.value,
                execution.audit_hash,
                execution.created_at.isoformat(),
                execution.model_dump_json(),
            ),
        )
        self._conn.commit()

    def get(self, execution_id: str) -> Optional[WorkflowExecution]:
        row = self._conn.execute(
            "SELECT payload_json FROM workflows WHERE execution_id = ?",
            (execution_id,),
        ).fetchone()
        if not row:
            return None
        return WorkflowExecution.model_validate_json(row["payload_json"])

    def list(
        self,
        tenant_id: Optional[str] = None,
        gate_status: Optional[GateStatus] = None,
        limit: int = 50,
    ) -> List[WorkflowExecution]:
        clauses: List[str] = []
        params: List[object] = []

        if tenant_id:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if gate_status:
            clauses.append("gate_status = ?")
            params.append(gate_status.value)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 200)))

        rows = self._conn.execute(
            f"SELECT payload_json FROM workflows {where} ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [WorkflowExecution.model_validate_json(r["payload_json"]) for r in rows]

    def count_by_status(self) -> Dict[str, int]:
        counts = {status.value: 0 for status in GateStatus}
        rows = self._conn.execute(
            "SELECT gate_status, COUNT(*) AS cnt FROM workflows GROUP BY gate_status"
        ).fetchall()
        for row in rows:
            counts[row["gate_status"]] = int(row["cnt"])
        return counts

    def health(self) -> Dict[str, object]:
        try:
            self._conn.execute("SELECT 1").fetchone()
            return {
                "connected": True,
                "backend": "sqlite",
                "persistent": self.db_path != ":memory:",
                "counts": self.count_by_status(),
            }
        except Exception as exc:
            return {
                "connected": False,
                "backend": "sqlite",
                "error": str(exc),
            }

    def close(self) -> None:
        self._conn.close()
