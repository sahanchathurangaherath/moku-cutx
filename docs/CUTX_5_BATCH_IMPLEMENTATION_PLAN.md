# ORIGIN by MOKU — CUTX (`MOKU-CUTX-FRS-001 v1.1`) 5-Batch Implementation Plan

> **Objective:** Deliver the complete 15-step **MOKU CUTX Cutting Management System** (`MOKU-CUTX-FRS-001 v1.1`) — including embedded **RMS**, full **EMS (Embellishment Management)**, **Recut Engine**, **Cutting Supermarket**, and standalone **FastAPI Multi-Agent AI** — passing all **24 UAT scenarios** (`U01`–`U14` and `RC-U01`–`RC-U10`).  
> **Architecture:**
> - **`backend/` (Django + DRF Monolith, port `8000`):** `apps.identity`, `apps.order_book`, `apps.cutting` (CMS + RMS), **`apps.embellishment` (EMS)**, and `apps.ai_assistant` (HITL approval persistence & audit).
> - **`ai_service/` (Standalone FastAPI + LangGraph, port `8100`):** RS256 JWKS auth, concurrent async HTTP tool client calling Django CMS/EMS REST APIs with forwarded caller JWTs, tiered LLM gateway (Gemini → Ollama → deterministic fallback), and HITL-only synthesis (`POST /api/v1/ai/deliberations/`).
> - **Non-Negotiable Rules:** Tenant/branch isolation, RS256 JWT + RBAC, immutable movement ledgers (reversals only, zero deletes), strict **Maker-Checker** controls, and **HITL-only AI** (Zero LLM Math).

---

## Architecture Mapping (`aegischain-AI` → `ORIGIN moku-cutx`)

| Legacy `aegischain-AI` Service | Current `ORIGIN moku-cutx` Location | Status |
| :--- | :--- | :--- |
| `services/platform-core-service` | `backend/apps/identity/` + `backend/apps/order_book/` | **Active** (JWT/JWKS, RBAC, Company RMS defaults done) |
| `services/cms-service` (CMS + RMS) | `backend/apps/cutting/` | **Active** (Core RMS engine, variance, re-opt, costing, OC ceiling, 20 tests passing) |
| `services/ems-service` (EMS) | **`backend/apps/embellishment/`** *(to be added in Batch 3)* | **Planned (Batch 3)** — shares ACID Postgres transactions with `apps.cutting` |
| `ai-services/mcp-gateway-service` + `ai-orchestrator-service` | **`ai_service/`** (Standalone FastAPI + LangGraph) | **Active** (Scaffolded with JWKS, async CMS tools, 3 specialist agents, Dockerfiles) |
| AI Approvals & Audit DB | `backend/apps/ai_assistant/` | **Active** (`POST /api/v1/ai/deliberations/`, server-side stale-version guard done) |

---

## Master Roadmap Overview

```mermaid
flowchart LR
    B1["Batch 1\nRMS & Pre-Cutting\n(Steps 01–05)\nU01–U04"] --> B2["Batch 2\n2-Level Bundling\n(Steps 09–12)\nU06, U07, U11"]
    B2 --> B3["Batch 3\nMulti-Op EMS, Gate Pass\n& CPI / Rework (Steps 13–14)\nU08–U11"]
    B3 --> B4["Batch 4\nFull Recut Engine &\nMaker-Checker (09A–09C)\nU14, RC-U01–RC-U10"]
    B4 --> B5["Batch 5\nSupermarket, Sewing Issue,\nAuto-Plan & KPIs (06–08, 15)\nU05, U12, U13"]
```

| Batch | Focus Area | Primary Modules Touched | UAT Scenarios Closed |
| :--- | :--- | :--- | :--- |
| **Batch 1** | RMS & Pre-Cutting Closure (Order/Roll Upload, Marker BOM, Dynamic RSMS, Fabric Pick-up List) | `backend/apps/order_book`, `backend/apps/cutting` | `U01`, `U02`, `U03`, `U04` |
| **Batch 2** | Two-Level Bundling (`GarmentBundle` → `ComponentBundle`), Movement Ledger & Floor Precision | `backend/apps/cutting`, `ai_service/app/tools` | `U06`, `U07`, `U11` |
| **Batch 3** | **EMS Module** (`apps.embellishment`): Multi-Op Component Routing, Ready Area, Multi-OC Gate Pass, CPI & Rework Loop | `backend/apps/embellishment`, `backend/apps/cutting`, `ai_service/app/agents` | `U08`, `U09`, `U10`, `U11` |
| **Batch 4** | Full CUTX Recut Engine (`RecutDocket`, `ReplacementLink`, Maker-Checker, Route Re-Entry) | `backend/apps/cutting`, `backend/apps/embellishment`, `ai_service/app/agents` | `U14`, `RC-U01`–`RC-U10` |
| **Batch 5** | Cutting Supermarket, Sequence-ID Set Matching, Atomic Sewing Issue, Backward Auto-Plan & KPIs | `backend/apps/cutting`, `ai_service/app/agents` | `U05`, `U12`, `U13` + Full Sign-Off |

---

## Batch 1: RMS & Pre-Cutting Closure (Steps 01–05)

**Goal:** Complete the pre-cutting & RMS pipeline on top of the already-verified RMS sequencing engine — Order Book & Roll Excel upload, Marker Component BOM, configurable RSMS ranking policy, and physical RM Stores Fabric Pick-up List & Roll Substitution.

### Step 1.1 — Order Book Revisions, `sewing_input_date` & Excel Upload (`backend/apps/order_book`)
- **Files:**
  - `[MODIFY]` `backend/apps/order_book/models.py` & `views.py` & `serializers.py`
  - `[NEW]` `backend/apps/order_book/importers.py`
  - `[MODIFY]` `backend/apps/cutting/serializers.py` (`OrderBookCMSSerializer`)
- **Changes (`FR-01`, `BR-01`, `U01`):**
  - Add `sewing_input_date`, `revision_no`, and `approval_status` (`draft`/`approved`/`on_hold`) on `OrderBookEntry`; expose `sewing_input_date` and `revision_no` in `OrderBookCMSSerializer` (keeping `unit_fob_usd` hidden from CMS).
  - Implement Excel upload endpoints (`GET /api/v1/core/order-book/template/`, `POST /upload/preview/`, `POST /upload/commit/`, error-row export) enforcing unique source line keys and positive integer size totals.
  - Enforce **`BR-01`:** Re-uploading an existing OC increments `revision_no` instead of duplicating demand; if reservations/cutting exist, flag affected quantities and require planner approval before replanning.

### Step 1.2 — Roll Inventory Bulk Upload & Weight-to-Length Conversion (`backend/apps/cutting`)
- **Files:**
  - `[MODIFY]` `backend/apps/cutting/models/inventory.py`
  - `[NEW]` `backend/apps/cutting/services/roll_importer.py`
- **Changes (`FR-02`, `BR-02`, `BR-03`):**
  - Add optional `weight_kg`, `gsm`, and `approved_m_per_kg_factor` on `FabricRoll` so weight-only rolls convert cleanly into canonical metres.
  - Add bulk Excel upload (`preview` / `commit`) that creates/updates unposted rolls while strictly **never overwriting rolls with existing `RollLedger` movements**.

### Step 1.3 — Marker Component BOM, Fabric Direction & Dynamic RSMS Policy (`backend/apps/cutting`)
- **Files:**
  - `[MODIFY]` `backend/apps/cutting/models/markers.py`
  - `[MODIFY]` `backend/apps/cutting/models/laysheets.py`
  - `[MODIFY]` `backend/apps/cutting/services/sequencing_engine.py`
- **Changes (`FR-03`, `FR-04`):**
  - Add `fabric_direction` (`none`, `one_way`, `two_way`) and `is_recut_marker` (`BooleanField`) on `Marker`.
  - Add child model **`MarkerComponent`** (`marker`, `component_code` e.g. `FR`/`BK`/`LS`/`RS`/`CL`, `component_name`, `pieces_per_garment`, `requires_embellishment`).
  - Add **`RSMSOptimizationPolicy`** (tenant/buyer-configurable ranking weights: shortage weight, waste weight, reusable remnant threshold, roll-change penalty, splice rules).
  - Add `manual_override_reason` and `material_status` (`verified`, `material_pending`) on `LaySheet`.

### Step 1.4 — Fabric Pick-up List, Barcode Issue & Roll Substitution (`backend/apps/cutting`)
- **Files:**
  - `[NEW]` `backend/apps/cutting/models/pickup.py`
  - `[NEW]` `backend/apps/cutting/services/pickup_service.py`
  - `[MODIFY]` `backend/apps/cutting/views.py`, `serializers.py`, `backend/config/urls.py`
- **Models & Endpoints (`FR-05`, `BR-04`, `BR-05`, `U04`):**
  - **`FabricPickupList`** (`pickup_no`, `cut_order`, `lay_sheet`, `destination_table`, `required_time`, `status`: `open`/`partially_issued`/`issued`/`cancelled`)
  - **`FabricPickupLine`** (`pickup_list`, `roll`, `planned_length_m`, `actual_issued_m`, `issue_method`: `whole_roll`/`partial`, `scanned_barcode`, `received_by`, `issued_at`)
  - **`RollSubstitutionLog`** (`pickup_line`, `old_roll`, `new_roll`, `reason`, `approved_by`, `reopt_run`)
  - Endpoints:
    - `POST /api/v1/cms/pickup-lists/generate/`
    - `POST /api/v1/cms/pickup-lists/{id}/issue-scan/` (atomic barcode scan + `RollLedger.ISSUE`)
    - `POST /api/v1/cms/pickup-lists/{id}/substitute-roll/` (compatibility check + reservation swap + log)
  - Enforce **`BR-05` (`Material Pending`):** Spreading/cutting endpoints reject start (`422 MATERIAL_PENDING`) if pickup lines are not fully issued.

### Batch 1 Verification Gate
- Tests: `backend/tests/test_batch1_rms_pickup.py` covering `U01`, `U02`, `U03`, `U04`.

---

## Batch 2: Two-Level Bundling, Movement Ledger & Shop-Floor Precision (Steps 09–12)

**Goal:** Upgrade from flat `CutBundle` to CUTX's **two-level `GarmentBundle` → `ComponentBundle`** architecture with garment sequence IDs, immutable scan movement ledger, split/merge genealogy, and reprint audit.

### Step 2.1 — Spreading Per-Roll Ply Ranges & Component Cut Output (`backend/apps/cutting`)
- **Files:**
  - `[MODIFY]` `backend/apps/cutting/models/execution.py`
- **Changes (`FR-09`, `FR-11`, `BR-07`, `BR-09`):**
  - Add **`LaySpreadingRollUsage`** (`lay_execution`, `roll`, `from_ply`, `to_ply`, `actual_length_m`, `splices_count`, `defect_loss_m`, `remnant_length_m`, `operator_id`) enforcing `actual_length_m <= issued_balance`.
  - Add **`CutBatchComponentOutput`** (`cut_batch`, `component_code`, `size_code`, `expected_qty`, `accepted_qty`, `rejected_qty`, `missing_qty`) enforcing `expected_qty = actual_plies * marker_component_per_ply`.

### Step 2.2 — Two-Level Bundle Models & Movement Ledger (`backend/apps/cutting`)
- **Files:**
  - `[MODIFY]` `backend/apps/cutting/models/bundling.py`
  - `[NEW]` `backend/apps/cutting/services/bundle_service.py`
  - `[MODIFY]` `backend/apps/cutting/views.py`, `serializers.py`, `backend/config/urls.py`
- **Models & Endpoints (`FR-12`, `FR-13`, `BR-11`–`BR-13`, `U07`, `U11`):**
  - **`GarmentBundle`** (`garment_bundle_code` e.g. `GB-001-L01-M-001`, `cut_order`, `lay_sheet`, `cut_batch`, `color_name`, `size_code`, `shade_group`, `sequence_start`, `sequence_end`, `garment_qty`)
  - **`ComponentBundle`** (`component_bundle_code` immutable barcode e.g. `CB-001-L01-M-001-FR`, `garment_bundle`, `component_code`, `component_name`, `quantity`, `sequence_start`, `sequence_end`, `route_revision`, `current_location`, `status`, `split_from`, `label_status`)
  - **`BundleMovementLedger`** (append-only; unique `transaction_id` per `BR-11`; `delete()` raises `ValueError`)
  - **`BarcodeReprintLog`** (`component_bundle`, `reprinted_by`, `reason`, `reprinted_at` per `BR-13`)
  - Endpoints: `/api/v1/cms/bundles/generate-guide/`, `/api/v1/cms/component-bundles/{id}/split/`, `/merge/`, `/reprint/`, `/scan/`.

### Step 2.3 — Audit Analytics & `ai_service` Tool Update
- Update `compute_cut_to_bundle_audit` in `backend/apps/cutting/services/audit_analytics.py` to reconcile per `(component_code, size_code)`.
- Register `cms_list_component_bundles` in `ai_service/app/tools/catalog.py`.

### Batch 2 Verification Gate
- Tests: `backend/tests/test_batch2_component_bundles.py` covering `U06`, `U07` (50 garment / 250 component bundles / 5,000 pcs), `U11` (duplicate scan idempotency), split/merge genealogy, and reprint audit.

---

## Batch 3: EMS Module — Multi-Op Routing, Multi-OC Gate Pass & CPI / Rework (Steps 13–14)

**Goal:** Build the dedicated **`backend/apps/embellishment/` (EMS)** Django app inside `ORIGIN moku-cutx`, delivering per-component multi-step embellishment routing (`01 Printing → 02 Embroidery → CPI → Supermarket`), Multi-OC Gate Passes, partial returns, CPI `pass/fail/hold`, rework without double-counting, and atomic handoff to `apps.cutting` Supermarket / Recut.

### Step 3.1 — New Django App `backend/apps/embellishment/` & Component Route Master
- **Files:**
  - `[NEW]` `backend/apps/embellishment/` (`apps.py`, `models.py`, `serializers.py`, `views.py`, `urls.py`, `services/`)
  - `[MODIFY]` `backend/config/settings.py` (register `"apps.embellishment"` in `INSTALLED_APPS`)
  - `[MODIFY]` `backend/config/urls.py` (mount `/api/v1/ems/`)
- **Models (`FR-14`, `BR-15`):**
  - **`EmbellishmentVendor`** (`code`, `name`, `is_internal`, `is_active`)
  - **`ComponentRoute`** (`style_code`, `revision`, `color_name`, `component_code`, `is_direct_to_supermarket`, `status`: `draft`/`approved`)
  - **`ComponentRouteStep`** (`route`, `step_order` `1, 2, ...`, `operation_name` e.g. `Printing`/`Embroidery`, `vendor`, `artwork_id`, `artwork_revision`, `lead_time_hours`, `requires_cpi`)
- **Routing Rule:**
  - After Step 12 bundling, direct components (`is_direct_to_supermarket=True`) move directly into `SupermarketStock`.
  - Embellishment components enter **`EmbellishmentReadyItem`** at `current_step_order = 1`.
  - Passing an intermediate step advances `current_step_order += 1` back into Ready Area for the next supplier; **only passing the final step + CPI** unlocks transfer to `Cutting Supermarket`.

### Step 3.2 — Embellishment Ready Area & Multi-OC Gate Pass (`backend/apps/embellishment`)
- **Files:**
  - `[NEW]` `backend/apps/embellishment/services/gate_pass_service.py`
- **Models & Endpoints (`FR-15`, `U08`):**
  - **`EmbellishmentReadyItem`**: Filterable by `vendor`, `operation_name`, `due_date`, `cut_order` (OC), `artwork_revision`; strictly excludes direct-to-supermarket components.
  - **`GatePass`** (`gate_pass_no` e.g. `GP-001`, `vendor`, `operation_name`, `vehicle_no`, `driver_name`, `due_return_date`, `status`: `draft`/`approved`/`dispatched`/`partially_returned`/`closed`) + **`GatePassLine`** (supports **multiple OCs** on a single gate pass while preserving line-level `ComponentBundle` traceability).
  - Dispatch endpoint atomically transitions `Ready → In Transit / Supplier WIP`, writes `BundleMovementLedger`, and blocks duplicate dispatch.

### Step 3.3 — Partial Receiving, CPI Inspection, Rework & Final Loss (`backend/apps/embellishment`)
- **Files:**
  - `[NEW]` `backend/apps/embellishment/services/cpi_service.py`
- **Models & Business Rules (`FR-16`, `FR-17`, `BR-14`–`BR-16`, `U09`, `U10`, `U11`):**
  - **`GatePassReceipt`** & **`GatePassReceiptLine`**: Supports partial returns (e.g., 800 of 1,000 returned; 200 remain open). Enforces **`BR-14`**: `open_qty = dispatched_qty - received_qty - approved_final_loss_qty`; over-return blocked (`422`).
  - **`CPIInspection`**: Enforces `inspected_qty == passed_qty + failed_qty + held_qty`; dispositions: `next_operation`, `supermarket`, `rework`, `irreparable_recut`.
  - **`ReworkDispatch`**: Linked rework dispatch → receipt → reinspection; accepted pieces counted **only once** (`BR-16`).
  - **Approved Final Loss / Irreparable Reject:** Requires maker-checker approval, closes open supplier balance, and creates a linked shortage record for Recut (`FR-20`) in the same DB transaction.

### Step 3.4 — Add `EMSReconciliationAgent` to FastAPI `ai_service/`
- **Files:**
  - `[MODIFY]` `ai_service/app/tools/catalog.py` (register `ems_get_open_gate_passes`, `ems_get_cpi_summary`, `ems_get_supplier_aging`)
  - `[NEW]` `ai_service/app/agents/ems_reconciliation.py`
  - `[MODIFY]` `ai_service/app/agents/supervisor.py` (route `embellishment`/`gate pass`/`cpi`/`supplier`/`rework` intents concurrently to `EMSReconciliationAgent`)

### Batch 3 Verification Gate
- Tests: `backend/tests/test_batch3_ems_gatepass_cpi.py` covering `U08`, `U09`, `U10`, `U11`, plus `ai_service/tests/test_ai_service.py` updated for `EMSReconciliationAgent`.

---

## Batch 4: Full CUTX Recut Engine & Maker-Checker Governance (Sections 09A–09C / `FR-20`)

**Goal:** Upgrade `RecutRequest` into the full replacement lifecycle (`RecutLine`, `RecutDocket`, `ReplacementLink`, Maker-Checker, remnant-first atomic reservation, and replacement barcode route re-entry) with zero double-counting and zero OC quantity inflation.

### Step 4.1 — Recut Models, Maker-Checker & Route Re-Entry (`backend/apps/cutting`)
- **Files:**
  - `[NEW]` `backend/apps/cutting/models/recut.py`
  - `[NEW]` `backend/apps/cutting/services/maker_checker.py`
  - `[NEW]` `backend/apps/cutting/services/recut_service.py`
  - `[MODIFY]` `backend/apps/cutting/views.py`, `serializers.py`, `backend/config/urls.py`
- **Models & Controls (`RC-01`–`RC-04`, `RC-U01`–`RC-U10`):**
  - Enhance **`RecutRequest`** with `source_type` (`cutting_bundling`, `embellishment_cpi`, `supermarket_sewing`), `source_doc_id`, `requested_by`, `qc_confirmed_by`, `approved_by`, and full `RC-04` lifecycle (`draft → submitted → approved → material_pending → planned → in_progress → qc_pending → routing_pending → closed` / `rejected` / `cancelled`).
  - **`RecutLine`**: `recut_request`, `original_component_bundle`, `component_code`, `size_code`, `affected_sequence_ids`, `confirmed_shortage_qty`, `approved_qty`, `accepted_replacement_qty`.
  - **`RecutDocket`** (`RD-001`): `planned_plies = ceil(approved_qty / output_per_ply)`, `planned_length_m`, `allocated_roll`, `due_date`. **Never modifies `CutOrder.planned_qty` (`RC-U10`).**
  - **`ReplacementLink`**: Links `original_component_bundle` → `replacement_component_bundle` + `replaced_sequence_ids`.
  - **`RC-01`:** `select_for_update()` shortage eligibility & duplicate-position lock (`RC-U02`).
  - **`RC-02`:** Reusable `enforce_maker_checker(requester_id, approver_id)` blocking self-approval (`403 MAKER_CHECKER_VIOLATION`).
  - **`RC-U03`:** Block recut against open supplier returns unless linked to an approved final-loss record.
  - **`RC-U04`:** Remnant-first atomic reservation (`20 m - 9 m = 11 m`).
  - **`RC-U07`–`RC-U09`:** Replacement `ComponentBundle` re-enters `apps.embellishment` for every required operation + CPI before closing only accepted positions (e.g., 18 of 20 closes 18, leaves 2 open).

### Step 4.2 — Upgrade `CuttingQualityAgent` in `ai_service/`
- Update `ai_service/app/agents/cutting_quality.py` to surface `eligible_shortage_qty`, warn on open supplier returns (`RC-U03`), and propose a draft `RecutDocket` with the best matched remnant roll for human approval.

### Batch 4 Verification Gate
- Tests: `backend/tests/test_batch4_recut_uat.py` covering `U14` and **`RC-U01` through `RC-U10`**.

---

## Batch 5: Cutting Supermarket, Sequence-ID Matching, Backward Auto-Plan & KPIs (Steps 06–08, 15 & Sec. 13)

**Goal:** Deliver the **Cutting Supermarket**, exact **garment-sequence intersection** readiness engine, atomic **Sewing Line Issue**, backward **Auto-Plan Capacity Board**, and Section 13 KPI reporting.

### Step 5.1 — Cutting Supermarket & Sequence-ID Matching (`backend/apps/cutting`)
- **Files:**
  - `[NEW]` `backend/apps/cutting/models/supermarket.py`
  - `[NEW]` `backend/apps/cutting/services/supermarket_service.py`
  - `[MODIFY]` `backend/apps/cutting/views.py`, `serializers.py`, `backend/config/urls.py`
- **Models & Rules (`BR-17`–`BR-20`, `U12`, `U13`):**
  - **`SupermarketStock`** (`available_sequence_ids`, `reserved_sequence_ids`, `issued_sequence_ids`, `bin_location`, `status`)
  - **`SewingIssue`** & **`SewingIssueLine`** + immutable **`SupermarketMovementLedger`**
  - **`compute_supermarket_readiness(cut_order_id)`:** Intersects exact `available_sequence_ids` across all required `MarkerComponent`s per `(size_code, shade_group)` (`U12`).
  - **`issue_complete_sets_to_sewing(...)`:** Atomic `select_for_update()` verification of every scanned component bundle for matching garment sequences & shade, blocking duplicate issue and negative stock (`U13`).

### Step 5.2 — Multi-Lay Cut Docket Amendments & Backward Capacity Auto-Plan (`backend/apps/cutting`)
- **Files:**
  - `[NEW]` `backend/apps/cutting/services/capacity_planner.py`
  - `[MODIFY]` `backend/apps/cutting/models/planning.py`, `views.py`
- **Changes (`FR-06`–`FR-08`, `BR-06`, `U05`):**
  - Add `spread_minutes`, `inspect_minutes`, `cut_minutes`, `maintenance_blocked` on `CutDocketSegment` / `CuttingTable`.
  - Implement `POST /api/v1/cms/planning/auto-plan/` scheduling backward from `sewing_input_date` minus EMS + CPI lead times, respecting shifts/holidays/downtime and **preserving all `locked` jobs (`U05`)**.
  - Enforce **`BR-06`:** Amending an approved Cut Docket only updates unissued/unstarted lays.

### Step 5.3 — Section 13 KPI Reports & `SupermarketReadinessAgent` (`backend/` + `ai_service/`)
- **Files:**
  - `[NEW]` `backend/apps/cutting/services/kpi_reports.py` (endpoints under `/api/v1/cms/reports/`: `oc-cutting-tracker/`, `plan-achievement/`, `table-utilization/`, `sewing-readiness/`, `recut-dashboard/`)
  - `[MODIFY]` `ai_service/app/tools/catalog.py` (register `cms_get_supermarket_readiness`, `cms_get_oc_cutting_tracker`)
  - `[NEW]` `ai_service/app/agents/supermarket_readiness.py`
  - `[MODIFY]` `ai_service/app/agents/supervisor.py`

### Batch 5 Verification Gate (Full CUTX Sign-Off)
- Tests: `backend/tests/test_batch5_supermarket_autoplan.py` covering `U05`, `U12`, `U13`.
- Full verification commands:
  ```powershell
  cd backend
  uv run python manage.py check
  uv run pytest -v

  cd ..\ai_service
  uv run pytest -v
  ```

---

## Complete UAT Traceability Checklist (`MOKU-CUTX-FRS-001` Sections 14 & 14A)

| UAT ID | Scenario | Verified In |
| :--- | :--- | :--- |
| `U01` | Upload OC-001 (M600/L400); duplicate re-upload increments revision, does not duplicate demand | Batch 1 (`test_batch1_rms_pickup.py`) |
| `U02` | Allocate 4 × 400 m rolls → 1,520 m planned, 80 m remnant; competing reserve blocked | Batch 1 + existing `test_rms_engine.py` |
| `U03` | Roll width/shade mismatch excluded; no unauthorized override | Batch 1 + existing `test_rms_engine.py` |
| `U04` | Partial material issue → `Material Pending`; lay blocked from starting | Batch 1 (`test_batch1_rms_pickup.py`) |
| `U05` | Table overlap/breakdown → conflict flagged, locked jobs preserved | Batch 5 (`test_batch5_supermarket_autoplan.py`) |
| `U06` | Failed layering inspection blocks cutting; reinspect pass unlocks | Batch 2 + existing `test_unified_cms_rms.py` |
| `U07` | Cut & bundle 1,000 garments → 50 garment / 250 component bundles + unique barcodes | Batch 2 (`test_batch2_component_bundles.py`) |
| `U08` | Multi-OC same supplier dispatch on one Gate Pass with line traceability | Batch 3 (`test_batch3_ems_gatepass_cpi.py`) |
| `U09` | Multi-op front panel (Printing → Embroidery → CPI → Supermarket) | Batch 3 (`test_batch3_ems_gatepass_cpi.py`) |
| `U10` | Partial return 800/1,000 → 200 open; 20 CPI fail → 780 available | Batch 3 (`test_batch3_ems_gatepass_cpi.py`) |
| `U11` | Duplicate barcode scan or over-return blocked | Batch 2 & Batch 3 |
| `U12` | 800 front / 900 sleeve → exact sequence-ID intersection readiness | Batch 5 (`test_batch5_supermarket_autoplan.py`) |
| `U13` | Issue 600 complete sets → 200 remain; duplicate issue & negative stock blocked | Batch 5 (`test_batch5_supermarket_autoplan.py`) |
| `U14` | Recut replacement traceable to shortage + 80 m remnant return | Batch 4 (`test_batch4_recut_uat.py`) |
| `RC-U01`–`RC-U10` | Full FR-20 recut lifecycle (duplicate lock, maker-checker, supplier loss vs. pending, remnant reserve, route re-entry, separate reporting) | Batch 4 (`test_batch4_recut_uat.py`) |
