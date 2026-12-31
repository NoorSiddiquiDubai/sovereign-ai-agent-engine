# Sovereign AI Agent Engine (Python / FastAPI + Ollama)

[![CI](https://github.com/NoorSiddiquiDubai/sovereign-ai-agent-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/NoorSiddiquiDubai/sovereign-ai-agent-engine/actions/workflows/ci.yml)

> **Author & Architect:** Noor Siddiqui (AI Innovation Leader · Founder, IZN AI · Director, Agro National)  
> **Production Standard:** Sovereign Enterprise AI Infrastructure for GCC & Global Enterprises  
> **Operating Doctrine:** *"No Evidence, No Done."*

---

## 🌟 Overview
The **Sovereign AI Agent Engine** is an auditable, self-hosted multi-agent workflow framework designed for enterprises that require **100% data residency and jurisdictional sovereignty** (GCC on-soil / private VPS). 

Unlike brittle OpenAI API wrappers, this engine operates on private open-weights models (Ollama / vLLM / DeepSeek / Llama 3) running behind Linux systemd daemons and Nginx reverse proxies, with mandatory **Human-in-the-Loop (HITL)** approval gates and immutable audit logging.

---

## 🏗️ Architecture

```
[Inbound Intake: WhatsApp / Webhook / REST API]
                      │
                      ▼
[FastAPI Ingestion Gateway (Token Validation & Payload Sanitization)]
                      │
                      ▼
[Sovereign Agent Orchestrator (Ollama / Local LLM)]
  ├─ Lead Qualification & Intent Classification Agent
  ├─ Regulatory Compliance & Disclaimer Agent
  └─ Commercial Proposal / Quotation Drafting Agent
                      │
                      ▼
[Human-in-the-Loop (HITL) Gate: State Locked -> Awaiting Signature]
  ├─ Approved   ──► Outbound Delivery (Webhook / WhatsApp) + Audit Log
  └─ Rejected   ──► Revision Queue + Operator Telemetry
```

---

## How to Run

### Prerequisites
- Python 3.10+
- Docker & Docker Compose
- Local Ollama instance (or a remote self-hosted Ollama host)

### Install dependencies
```bash
pip install -r requirements.txt
```

### Run tests
```bash
pytest -v --tb=short
```
Rule: *If a test fails, the build is not certified. No evidence, no done.*

### Configure & run the engine locally
```bash
# Optional environment variables
export OLLAMA_HOST="http://localhost:11434"
export OLLAMA_MODEL="llama3.2:3b"
export SOVEREIGN_DB_PATH="data/sovereign_workflows.db"
export SOVEREIGN_API_KEY="your-operator-api-key"       # enforces X-API-Key on workflow endpoints
export DISPATCH_WEBHOOK_URL="https://your-crm/hook"    # optional outbound webhook on approval
export DISPATCH_WEBHOOK_SECRET="your-hmac-secret"      # optional HMAC-SHA256 webhook signature

uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```
- **API Docs:** `http://localhost:8000/docs`
- **HITL Operator Dashboard:** `http://localhost:8000/dashboard`
- **Live Health Telemetry:** `http://localhost:8000/health` (reports real Ollama reachability, SQLite status/counts, auth mode, and webhook config)

### Run with Docker
```bash
docker compose up -d --build
```

---

## License & Provenance
Authored by Noor Siddiqui. Part of the IZN AI Sovereign Engineering Suite.  
Licensed under the MIT License.
