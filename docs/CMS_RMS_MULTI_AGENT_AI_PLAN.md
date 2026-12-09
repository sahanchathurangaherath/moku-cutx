# AegisChain CMS + RMS Multi-Agent AI Implementation Plan

> **Scope:** Production-grade, Human-in-the-Loop (HITL) Multi-Agent AI architecture for **CMS + RMS (`services/cms-service`)** first — ready for client demonstration, then extensible to EMS and future ERP modules.  
> **Constraint:** Pure **agentic + deterministic ERP tooling** (no heavy ML training, no GPU infrastructure required).

---

## 1. Executive Summary & Core Design Principles

Apparel cutting rooms suffer silent margin loss in the operational gaps between **Fabric Store -> Spreading -> Cutting -> Panel QC -> Recuts -> Bundling -> Dispatch** (shrinkage, unreturned end-bits, suspicious scrap write-offs, ghost recuts, mill short-lengths, and missing cut panels).

This plan introduces a **Multi-Agent Advisory Layer** built on top of AegisChain's existing microservices (`ai-orchestrator-service` and `mcp-gateway-service`) governed by five strict production rules:

1. **Advisory Only — Mandatory Human-in-the-Loop (HITL):** Agents **never** directly mutate ERP records. Every recommendation is saved as a structured `HITLApprovalProposal` requiring explicit approval from an authorized human role.
2. **Zero LLM Math (Deterministic Calculations Only):** LLMs never sum fabric metres, calculate variance percentages, or reconcile panel counts. All `Decimal` math runs deterministically in Python/SQL inside `cms-service` / `mcp-gateway-service`; agents reason over verified totals.
3. **No GPU / No Heavy ML Required:** Runs 100% on CPU containers + cloud LLM APIs (**Google Gemini API / Vertex AI** in production, **Ollama** for local dev).
4. **Strict Multi-Tenant & Commercial Isolation:** Every agent query forwards the caller's RS256 JWT through `mcp-gateway-service`, respecting RBAC, PostgreSQL `FORCE ROW LEVEL SECURITY`, and `OrderBookCMSView` (hiding `unit_fob_usd`).
5. **CMS + RMS First, Modular Expansion Later:** Prove measurable value in cutting & fabric reconciliation during the client demo, then plug in EMS, Sewing, and Finishing agents using the exact same supervisor pattern.

---

## 2. End-to-End CMS + RMS Workflow Analysis (9 Stages)

Below is the complete `cms-service` lifecycle showing where gaps occur, which agent intervenes, what it suggests, and who holds final approval authority.

| Stage | ERP Models & Endpoints (`cms-service`) | Operational Gap / Leakage Risk | AI Agent & Read-Only Suggestion | Mandatory Human Approval Gate |
| :--- | :--- | :--- | :--- | :--- |
| **1. Order & Fabric Pool Intake** | `OrderBookCMSView`, `FabricPool`, `FabricAllocation` | Fabric pool budget doesn't cover order qty + wash shrinkage; wrong `main_oc_no` link. | **RSMSPlanningAgent:** Checks `FabricPool` balance vs. `total_qty` and flags shortfalls early. Suggests an `approved_extra_qty_m` request or order split. | **Merchandiser / Cutting Planner** approves allocation ceiling. |
| **2. Roll Receipt & 4-Point Roll QC** | `FabricRoll` (`qc_hold`) -> `RollInspection` (`available`/`rejected`) | Mill sends narrow (`actual_width_mm < nominal_width_mm`) or defective rolls; chronic short-length mills go unnoticed. | **CuttingQualityAgent:** Compares inspection width against active `Marker.required_cuttable_width_mm` and mill defect history. Suggests *Pass, Downgrade to narrower marker, Hold, or Draft Mill Claim*. | **Fabric QC Supervisor** approves `RollInspection` (`PASSED`/`FAILED`) and any mill claim draft. |
| **3. CAD Marker Governance** | `Marker` (`draft` -> `cad_verified` -> `qa_approved` -> `active` -> `superseded`) | Missing `shrinkage_group` on washable orders, missing `MarkerPoint` splice points, or unusually low `efficiency_pct`. | **RSMSPlanningAgent:** Validates marker width vs. stock rolls, washable shrinkage compliance, and efficiency benchmark. Suggests approval or revision notes. | **CAD Lead / QA Approver** triggers `/markers/{id}/approve/` or `/supersede/`. |
| **4. Cut Planning & RSMS Sequencing** | `CutOrder`, `Cut`, `CuttingTable`, `CutDocket`, `LaySheet`, `CostComparison` | Sub-optimal roll pairing creates large unusable end-bits; table capacity overbooked; shade/shrinkage mixing risk. | **RSMSPlanningAgent:** Runs read-only `RSMSRecommend` + `CostComparison` scenarios, explains trade-offs in plain English (metres & cost saved), and proposes a draft `LaySheet`. | **Cutting Planner** reviews options and approves/issues the `LaySheet`. |
| **5. Spreading & First-Lay QC Gate** | `LaySheet` (`issued` -> `spreading` -> `lay_qc`) -> `LayQCInspection` | Tension/width/shade issues rushed into cutting; repeated table/fabric failures not correlated. | **CuttingQualityAgent:** Triggered on `cms.lay_qc.failed.v1`. Correlates roll inspection + prior table failures. Suggests *Relax & re-spread, Swap roll, or Request QC Exception*. | **Cutting Supervisor / QA Manager** fixes lay or logs `/qc-exception/` with reason. |
| **6. Spreading Capture, Variance & Re-Opt** | `LayExecution` -> `VarianceRecord` -> `ReoptimizationRun` (`draft`) | Short rolls cause cascading ply shortages on remaining lays; planners skip re-optimization. | **RSMSPlanningAgent:** Triggered when `variance_percent` exceeds threshold. Runs `/reoptimize/preview/`, summarizes locked/moved rolls & savings, and drafts a `ReoptimizationRun`. | **Cutting Planner** clicks `/reoptimize/{id}/approve/` or `/discard/`. |
| **7. End-Bits, Scrap & Fabric Reconciliation** | `RollReturnView`, `RollScrapView`, `RollLedger` | **Highest theft/shrinkage risk:** Unreturned end-bits, inflated scrap write-offs on healthy rolls, issued metres not matching `effective_length_m * actual_plies`. | **FabricReconciliationAgent:** Audits deterministic ledger equation (`Issued - Expected Used - Returned End-Bits - Approved Scrap = Unaccounted Gap`). Flags anomalies and drafts an **Audit Hold / Investigation Ticket**. | **Cutting Manager / Store Officer** reviews evidence, records resolution, or escalates to audit. |
| **8. Physical Cutting, Panel QC & Recuts** | `CutBatch` -> `CutPanelQC` -> `RecutRequest` | Ghost recuts (`qty_to_recut > defect_panels`), recuts cut from wrong shade/shrinkage lot, or machine defect spikes. | **CuttingQualityAgent:** Verifies recut qty vs. failed panels, identifies matching-shade/shrinkage remnant rolls, and alerts on abnormal `machine_code` defect rates. | **Cutting Supervisor** clicks `/recuts/{id}/approve/` and assigns the remnant roll. |
| **9. Global Bundling & Dispatch** | `CutBundle` (QR/Barcode) -> `/dispatch/` or `/dispatch-ems/` -> `CMSOutboxEvent` | `CutBatch.accepted_qty_by_size` does not match `CutBundle.quantity` (missing/pilfered panels); incomplete bundles starve EMS/Sewing. | **FabricReconciliationAgent:** Reconciles cut panels vs. bundled qty, verifies `required_components`, and suggests priority dispatch by `ex_factory_date`. | **Cutting Dispatch Supervisor** holds discrepancy or triggers `/dispatch/` / `/dispatch-ems/`. |

---

## 3. Target Multi-Agent Architecture

### 3.1 System & HITL Flow Diagram

```mermaid
flowchart TD
    classDef erp fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef gateway fill:#e0e7ff,stroke:#4f46e5,color:#312e81
    classDef agent fill:#f3e8ff,stroke:#7c3aed,color:#4c1d95
    classDef hitl fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef llm fill:#dcfce7,stroke:#16a34a,color:#14532d

    Client["Supervisor / Planner / Manager UI"] --> API["ai-orchestrator-service (FastAPI + LangGraph)"]
    RMQ["RabbitMQ (aegis.events)\nlay_qc.failed, variance, scrap, cut_order.close"] --> Worker["ai-worker\n(Deterministic Threshold Filter)"]
    Worker -->|"Only if threshold breached"| API

    subgraph Orchestrator["LangGraph Supervisor + PydanticAI Specialist Nodes"]
        Sup["AegisSupervisor\n(Intent / Event Router & Synthesizer)"]:::agent
        A1["FabricReconciliationAgent\n(Ledger Math, Scrap, End-Bits, Cut-vs-Bundle)"]:::agent
        A2["RSMSPlanningAgent\n(Pool Readiness, Markers, Sequencing, Re-Opt)"]:::agent
        A3["CuttingQualityAgent\n(Roll QC, Lay QC, Panel QC, Recut Matching)"]:::agent
        Sup --> A1
        Sup --> A2
        Sup --> A3
    end

    API --> Sup
    A1 & A2 & A3 -->|"Read-Only Tool Calls + Caller JWT"| MCP["mcp-gateway-service\n(RBAC Filter + Circuit Breaker + Decimal Math)"]:::gateway
    MCP --> CMS["cms-service (PostgreSQL FORCE RLS)"]:::erp

    Sup & A1 & A2 & A3 -->|"Redacted Prompts"| Proxy["LLM Gateway (LiteLLM)\nPer-Tenant Quotas + PII Pseudonymizer"]:::llm
    Proxy -->|"Routine / Summaries"| Flash["Gemini Flash"]:::llm
    Proxy -->|"Complex Audits"| Pro["Gemini Pro"]:::llm
    Proxy -. "Local Dev Fallback" .-> Ollama["Ollama (Local)"]:::llm

    Sup -->|"LangGraph interrupt() -> Save Draft"| PG[("PostgreSQL (ai schema)\nLangGraph Checkpoints + HITL Inbox")]:::hitl
    PG -->|"Pending Suggestion + Citations"| Client
    Client -->|"Approve / Reject + Re-Validate Version"| CMS
```

### 3.2 The 4 Specialist Agents (CMS + RMS Demo Set)

| Agent | Trigger Mode | Responsibilities | Example Output to Human |
| :--- | :--- | :--- | :--- |
| **`FabricReconciliationAgent`** *(Hero Demo Agent)* | Event-driven (`CutOrder` close, `RollScrap`, `LayExecution`, `CutBundle` create) + On-demand Q&A | Reconciles fabric metres (`Issued` vs. `Expected` vs. `End-Bits` vs. `Scrap`) and garment pieces (`CutBatch` accepted vs. `CutBundle` qty). Detects unreturned remnants, suspicious scrap patterns, and missing panels. | *"CO-204 has 14.2 m unaccounted fabric (3.8%) and 12 missing Size-M panels between CutBatch B-09 and CutBundle. Recommend placing CO-204 on Audit Hold."* |
| **`RSMSPlanningAgent`** | Event-driven (`VarianceRecord` > threshold) + On-demand Q&A | Checks `FabricPool` readiness, validates washable `Marker` shrinkage compliance, compares `RSMSRecommend` + `CostComparison` options, and drafts `ReoptimizationRun` proposals. | *"Roll R-44 ran 9.5 m short. Approving Re-opt Preview #4 locks 3 rolls, moves Roll R-51, and saves 12.4 m (\$62) vs. current plan."* |
| **`CuttingQualityAgent`** | Event-driven (`cms.lay_qc.failed.v1`, `CutPanelQC` failed, `RollInspection` failed) + On-demand Q&A | Triages Lay QC holds, detects repeat machine/operator/mill defects, validates `RecutRequest.qty_to_recut` against actual panel defects, and finds matching shade/shrinkage remnant rolls. | *"Panel QC logged 4 Size-M defects on Machine CM-02. Verified Recut #18 matches 4 pcs; Roll R-19 (Shade A / Shrinkage S2, 8.2 m available) is the best match."* |
| **`AegisSupervisor`** | All `/api/v1/ai/ask` and event workflows | Routes requests to 1–3 specialists in parallel, enforces LangGraph `recursion_limit`, merges verified citations, and creates a `HITLApprovalProposal` for human sign-off. | Unified executive summary + evidence citations + 1-click Approve / Reject action card. |

---

## 4. Technical Stack & Framework Architecture

### 4.1 Recommended Framework Combination

| Layer | Technology | Role in AegisChain |
| :--- | :--- | :--- |
| **Orchestration & HITL** | **LangGraph** (`langgraph`, `langgraph-checkpoint-postgres`) | Manages multi-agent state graph, conditional routing, retry limits (`recursion_limit`), and native HITL `interrupt()` / `resume` persisted in PostgreSQL (`ai` schema). |
| **Typed Agent Nodes** | **PydanticAI** (`pydantic-ai`) | Runs inside each specialist node to enforce strict Pydantic output schemas, automatic validation retries, clean async execution, and easy unit testing with mock models. |
| **ERP Tool Boundary** | **Existing `mcp-gateway-service`** | Keeps all ERP access behind RBAC-filtered, read-only MCP tools with circuit breakers and `X-Correlation-ID` propagation. |
| **LLM Gateway** | **LiteLLM Proxy** (or thin provider adapter) | Single gateway routing between **Gemini Flash**, **Gemini Pro**, **Vertex AI**, and local **Ollama**; enforces per-tenant token caps, rate limits, and PII pseudonymization. |
| **Observability** | **Langfuse + Prometheus** *(already in repo)* | Traces every LangGraph node, MCP tool call, prompt, token cost, and human approve/reject rate by `tenant_id` and `X-Correlation-ID`. |

> **Note on LangChain:** Avoid legacy LangChain `AgentExecutor` / deep chain abstractions. Use **LangGraph** directly for orchestration and **PydanticAI** for typed specialist nodes.

### 4.2 Deterministic Read-Only MCP Tools to Add (`mcp-gateway-service`)

To guarantee **Zero LLM Math**, add these read-only aggregation tools to `mcp-gateway-service` (calling dedicated read-only summary endpoints on `cms-service`):

| MCP Tool Name | What It Computes Deterministically (`Decimal`) | Used By |
| :--- | :--- | :--- |
| `cms_get_fabric_reconciliation` | For a `cut_order_id` or `sales_order_no`: sums `RollLedger` (`ISSUE`, `RETURN_END_BIT`, `SCRAP`), computes `expected_used_m = sum(effective_length_m * actual_plies)`, returns `unaccounted_m`, `unaccounted_pct`, and per-roll anomaly flags. | `FabricReconciliationAgent` |
| `cms_get_cut_to_bundle_audit` | Compares `CutBatch.accepted_qty_by_size` vs. `sum(CutBundle.quantity)` + open `RecutRequest`s; flags missing/unbundled pieces by size. | `FabricReconciliationAgent` |
| `cms_get_roll_scrap_anomalies` | Aggregates `RollScrap` & `VarianceRecord` by `roll_code`, `shift`, and `batch_no` against tenant rolling averages. | `FabricReconciliationAgent`, `CuttingQualityAgent` |
| `cms_get_recut_matching_rolls` | Finds `AVAILABLE` rolls matching a `RecutRequest`'s exact `fabric_code`, `shade_group`, and `shrinkage_group` (preferring usable end-bits first). | `CuttingQualityAgent` |
| `cms_get_reopt_preview` | Wraps `POST /api/v1/cms/reoptimize/preview/` (read-only simulation) + `CostComparison` to return exact metres & cost delta. | `RSMSPlanningAgent` |
| `cms_get_fabric_pool_readiness` | Compares `FabricPool` available metres + `FabricAllocation` ceiling against `OrderBookCMSView` requirements. | `RSMSPlanningAgent` |

### 4.3 Core Pydantic Data Contracts (PydanticAI)

Every specialist agent returns a strictly typed structure — never free-form unvalidated JSON:

```python
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, Field

class EvidenceCitation(BaseModel):
    source: str                      # e.g., "cms:roll_ledger"
    reference_id: str                # e.g., "CO-204 / R-88"
    fact: str                        # Verified deterministic fact

class ProposedERPAction(BaseModel):
    action_type: Literal[
        "HOLD_CUT_ORDER_AUDIT",
        "APPROVE_REOPTIMIZATION",
        "ASSIGN_RECUT_ROLL",
        "CREATE_MILL_CLAIM_DRAFT",
        "FLAG_BUNDLE_DISCREPANCY",
        "NO_ACTION_INFO_ONLY",
    ]
    target_service: Literal["cms"] = "cms"
    target_resource_id: str
    target_resource_version: int     # Used for stale-state check on approval
    suggested_payload: dict
    required_approver_role: str      # e.g., "CUTTING_MANAGER", "CUTTING_PLANNER"

class AgentSuggestion(BaseModel):
    agent_name: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    summary: str = Field(..., max_length=600)
    metrics: dict[str, str]          # Pre-computed Decimal strings from MCP tools
    citations: list[EvidenceCitation]
    proposed_action: ProposedERPAction
```

### 4.4 HITL Approval & Stale-State Safety Flow

```mermaid
sequenceDiagram
    participant W as ai-worker / User
    participant LG as LangGraph (ai-orchestrator)
    participant DB as PostgreSQL (ai schema)
    participant U as Human Approver (UI)
    participant CMS as cms-service

    W->>LG: Trigger Reconciliation Audit (CO-204)
    LG->>CMS: Read-only MCP tool calls (caller JWT + RLS)
    CMS-->>LG: Verified Decimal totals + resource version=3
    LG->>DB: Save Checkpoint + HITLProposal (status=PENDING, expected_version=3)
    LG-->>U: Surface Suggestion Card in Approval Inbox

    U->>LG: Click "Approve" (with user's RS256 JWT)
    LG->>CMS: Re-check live version of CO-204
    alt Version still matches (version == 3)
        LG->>CMS: Execute approved ERP action with user's JWT + audit log
        LG->>DB: Mark HITLProposal = APPROVED & EXECUTED
    else State changed while waiting (version != 3)
        LG->>DB: Mark HITLProposal = STALE
        LG-->>U: Notify "Record changed since suggestion — re-running check"
    end
```

---

## 5. Production Hosting, Data Protection, Cost & API Key Strategy

### 5.1 Microservice Hosting Architecture
Keep AI as **separate FastAPI microservices** (never embedded inside Django `cms-service`) so 3–15s LLM calls never block floor scans or roll reservations.

- **Stage 1 — Client Demo & Mid-Scale Production (Recommended Start):**
  - **Compute:** **Google Cloud Run** (best native pairing with Gemini / Vertex AI) or **AWS ECS Fargate** — deploy `platform-core-service`, `cms-service`, `ems-service`, `mcp-gateway`, `ai-orchestrator`, `ai-worker`, and `litellm-proxy` as separate containers.
  - **Managed Data Services:** Cloud SQL (PostgreSQL 16 + `pgvector`), CloudAMQP / Amazon MQ (RabbitMQ), Memorystore / Upstash (Redis), GCS / S3 (replacing MinIO).
  - **Secrets:** GCP Secret Manager / AWS Secrets Manager (zero plaintext keys in `.env`).
- **Stage 2 — Enterprise Multi-Factory Scale:**
  - **GKE / EKS** with Helm charts, horizontal pod autoscaling, VPC-private Vertex AI endpoints, and strict network policies (only `mcp-gateway` can reach ERP services).

### 5.2 Four-Layer Data Protection
1. **Paid Enterprise API Terms (Zero Training):** Always use **paid Gemini API / Google Cloud Vertex AI** (prompts/outputs are never used to train models). For strict enterprise accounts, use **Vertex AI** with regional data residency, VPC Service Controls, and a formal DPA.
2. **DB-Level Commercial Stripping (Already Built):** `OrderBookCMSView` strips `unit_fob_usd`, and `mcp-gateway` enforces RBAC + PostgreSQL `FORCE RLS` before any data reaches an agent.
3. **PII & Buyer Pseudonymization in LLM Gateway:** Before sending prompts to Gemini, replace buyer names and operator names with reversible tokens (`Acme Buyer -> BUYER_01`, `Operator John -> OP_14`), then restore them in the UI response.
4. **Read-Only Tools + HITL Governance:** Agents cannot write to ERP tables directly; every execution requires an authenticated human approval logged in Langfuse + ERP audit tables.

### 5.3 Tiered Cost Control
| Tier | Engine | Workload Share | Cost |
| :--- | :--- | :--- | :--- |
| **Tier 1 — Deterministic Gate** | Python/SQL rules in `ai-worker` & `mcp-gateway` | ~80% of events (checks if variance > 1.5%, unaccounted > 3 m, scrap > threshold) | **\$0 LLM cost** |
| **Tier 2 — Fast Synthesis** | **Gemini Flash** | ~15% (routine alerts, shift summaries, standard `/ai/ask` copilot) | **Very low** (fractions of a cent/query) |
| **Tier 3 — Deep Investigation** | **Gemini Pro** | ~5% (complex multi-order leakage audits & root-cause reasoning) | **Moderate** (used selectively) |

- Enforce **per-tenant monthly token budgets** and **rate limits** inside LiteLLM so no single tenant can cause runaway billing.

### 5.4 API Key Management Model (SaaS-Managed + Enterprise BYOK)
- **Default (90% of factories — SaaS-Managed):** Your company stores the master Gemini/Vertex AI key in Secret Manager, tracks per-tenant token usage via LiteLLM, and bundles AI into a paid SaaS tier (*e.g., "AegisChain AI Pro"*). Zero setup friction for clients.
- **Enterprise Add-On (BYOK — Bring Your Own Key):** Large apparel groups can enter their own KMS-encrypted Gemini API key or Vertex AI service account in `platform-core-service` tenant settings so usage bills directly to their cloud account.

---

## 6. Production Bottlenecks & Mitigations

| # | Bottleneck | Risk in Production | Mitigation in This Plan |
| :--- | :--- | :--- | :--- |
| 1 | **LLM Latency (8–20s)** | Blocks ERP UI or times out HTTP requests. | Run event-driven agents asynchronously via RabbitMQ `ai-worker` -> HITL Inbox; use SSE streaming for `/ai/ask`. |
| 2 | **LLM Arithmetic Hallucinations** | Wrong fabric metres/percentages destroy client trust. | **Zero LLM Math** — all `Decimal` sums, variances, and panel counts are computed in `mcp-gateway` / `cms-service`. |
| 3 | **Stale State During HITL Wait** | Roll or Cut Order changes between suggestion and human approval. | Save `target_resource_version` on proposals and re-validate with optimistic locking on Approve. |
| 4 | **Agent Loops & Token Spikes** | Supervisor bounces infinitely between specialists. | Hard LangGraph `recursion_limit=6`, per-request token cap, and deterministic routing before LLM calls. |
| 5 | **RBAC / Tenant Data Leakage** | Background agent or chat query exposes another tenant's/branch's data. | Always forward caller RS256 JWT to `mcp-gateway`; scope `ai-worker` jobs strictly to event `(tenant_id, branch_id)` + `FORCE RLS`. |
| 6 | **Alert Fatigue** | Too many minor alerts cause supervisors to ignore the inbox. | Tier-1 deterministic threshold gate in `ai-worker` filters out noise before waking any agent. |
| 7 | **Non-Deterministic Debugging** | Hard to explain why an agent made a specific suggestion. | End-to-end Langfuse tracing per `X-Correlation-ID` logging every node, tool payload, prompt, and human decision. |

---

## 7. Phased Implementation Roadmap (CMS + RMS Client Demo -> Expansion)

### Phase 1: Foundation & LLM Gateway (Week 1)
- [ ] Replace direct Ollama calls in `ai-orchestrator-service/agents.py` with a **LiteLLM / Gemini API adapter** (supporting `gemini-flash`, `gemini-pro`, and local `ollama` fallback).
- [ ] Add PII/buyer pseudonymization middleware and per-tenant token budget tracking.
- [ ] Set up **LangGraph** with `langgraph-checkpoint-postgres` writing to the existing `ai` schema in PostgreSQL.
- [ ] Create the `HITLApprovalProposal` table and REST endpoints (`/api/v1/ai/proposals/`, `/approve/`, `/reject/`) with stale-state version checks.

### Phase 2: Deterministic CMS + RMS MCP Tools (Week 2)
- [ ] Add read-only summary endpoints in `services/cms-service` for:
  - Fabric Reconciliation (`RollLedger` + `LayExecution` + `RollReturn` + `RollScrap`)
  - Cut-to-Bundle Piece Audit (`CutBatch` vs. `CutBundle` vs. `RecutRequest`)
  - Matching Shade/Shrinkage Remnant Lookup
- [ ] Expose all 6 read-only tools in `ai-services/mcp-gateway-service/server.py` with RBAC permission mapping.
- [ ] Write unit tests verifying 100% deterministic `Decimal` accuracy and tenant RLS isolation.

### Phase 3: The 4 CMS + RMS Agents & Client Demo Flow (Weeks 3–4)
- [ ] Implement PydanticAI typed nodes for:
  1. `FabricReconciliationAgent`
  2. `RSMSPlanningAgent`
  3. `CuttingQualityAgent`
  4. `AegisSupervisor` (LangGraph router + synthesizer)
- [ ] Wire RabbitMQ `ai-worker` Tier-1 threshold triggers (`cms.lay_qc.failed.v1`, high variance, suspicious scrap, cut order reconciliation).
- [ ] Run golden-set & prompt-injection/RBAC red-team evals (`make test-evals`) and verify Langfuse traces.
- [ ] **Prepare End-to-End Client Demo Scenario:**
  1. Roll short-length variance triggers `RSMSPlanningAgent` -> Planner approves draft `ReoptimizationRun`.
  2. `LayQCInspection` fails -> `CuttingQualityAgent` suggests resolution -> Supervisor approves.
  3. `CutPanelQC` logs 4 defective panels -> `CuttingQualityAgent` validates `RecutRequest` and suggests exact shade/shrinkage remnant roll -> Supervisor approves.
  4. Unreturned end-bit + missing bundled panels trigger `FabricReconciliationAgent` -> Cutting Manager reviews cited evidence in HITL Inbox and puts `CutOrder` on Audit Hold.
  5. Factory GM asks `/api/v1/ai/ask`: *"What is today's fabric leakage and which orders are at risk?"* -> Cited 30-second executive brief.

### Phase 4: Post-Demo Expansion (Future Modules)
- [ ] Plug `EMSVendorRiskAgent` & `EMSGRNReconciliationAgent` (bundle sent vs. GRN received from embellishment vendors) into the same LangGraph supervisor.
- [ ] Extend to Sewing & Finishing WIP reconciliation agents as those ERP microservices are added.
- [ ] Enable Enterprise BYOK / private Vertex AI tenant configuration in `platform-core-service`.
