# MOKU CUTX (`MOKU-CUTX-FRS-001 v1.1`) vs. ORIGIN CUTX Gap Analysis

This document maps the confirmed 15-step **MOKU CUTX Cutting Management System** handover specification (`MOKU-CUTX-FRS-001 v1.1`) against the current ORIGIN CUTX platform (`platform-core-service`, `cms-service`, `ems-service`, and `ai-orchestrator-service`).

---

## 1. Where the RMS Part Sits in the CUTX Master Process Flow

In the 15-step CUTX diagram, **RMS (Roll Management System / Roll Optimization)** owns the **fabric intelligence and roll-lifecycle backbone** across **Steps 02, 03, 04, 05, 09 (spreading variance/re-opt), and 09B (recut remnant allocation)**:

| CUTX Step | RMS Responsibility | Built Today in ORIGIN CUTX (`cms-service`) | Still Needed in RMS to Match CUTX 100% |
| :--- | :--- | :--- | :--- |
| **02 — Fabric Roll Inventory** (`FR-02`) | Roll stock master, 4-pt QC hold, shade/width/shrinkage tracking, atomic reservations (`BR-02/03`), immutable ledger. | `FabricPool`, `FabricAllocation`, `FabricRoll` (`qc_hold` -> `available`), `RollInspection`, `RollLedger`, `reserve-atomic`. | Bulk Excel roll upload (preserving posted movements) + weight-only (kg -> m) approved unit conversion. |
| **03 — Marker Details** (`FR-03`) | CAD marker library, revisions/approvals, size ratios, length + end allowance, splice `MarkerPoint`s, `MiniMarker` remnant thresholds. | `Marker` (`draft -> cad_verified -> qa_approved -> active -> superseded`), `MarkerPoint`, `MarkerRatio`, `MiniMarker`. | Add **component BOM / pieces per ply** on `Marker` and `fabric_direction` (nap / one-way constraint). |
| **04 — Roll Optimization** (`FR-04`) | Match rolls by fabric, shade, shrinkage & cuttable width; generate ranked lay/roll plans minimizing avoidable waste; cost comparison. | `RSMSRecommendView` (`rsms.py`), `sequencing_engine.py`, versioned `LaySheet` & `LaySheetRollLine`, `CostComparison`, `RSMSPlanningAgent`. | Make ranking weights & splice/remnant policies **dynamically configurable** per factory/buyer + require `manual_override_reason` on manual overrides. |
| **05 — Fabric Pick-up List (RM Stores)** (`FR-05`, `BR-04/05`) | Convert approved roll allocation into physical RM Stores pick/issue request, roll barcode scan-out, partial issue, roll substitution, remnant return. | `RollReturnView` (excess-return guard), `RollScrapView`, `reserve-atomic`. | **Missing:** `FabricPickupList` / `FabricPickupLine`, scan-to-issue receiver capture, formal **roll substitution** (release old reservation + re-opt check), `Material Pending` lay block (`BR-05`). |
| **09 — Layering Variance & Re-Optimization** (`FR-09`) | Capture actual plies + leftover balance, compute tag-vs-actual variance, re-optimize remaining unissued lays, reconcile issued vs. used vs. returns vs. scrap. | `LayExecution`, `VarianceRecord`, `ReoptimizationRun` (`draft`/`approved`/`discarded`), `audit_analytics.py` + `FabricReconciliationAgent`. | Add per-roll **ply range** (`from_ply`–`to_ply`) and splice/defect-removal breakdown during spreading capture. |
| **09B — Recut Remnant Matching** (`FR-20`) | Check compatible available remnant first (fabric, shade, shrinkage, width, direction), then approved roll stock; reserve atomically. | `find_recut_matching_rolls` analytics + `CuttingQualityAgent` remnant recommendation. | Enforce atomic remnant reservation on `RecutDocket` (`RD`) creation and block wrong-shade/insufficient-length allocation (`RC-U04`). |

---

## 2. Visual CUTX Master Process Flow — Built vs. Partial vs. Missing

Color legend:
- **Blue** = Solidly Built
- **Amber** = Partially Built (needs CUTX rule upgrades)
- **Red (Dashed)** = Missing Completely (must be built)
- **Purple** = AI Multi-Agent Advisory + HITL Layer (already wired)

```mermaid
flowchart TD
    classDef done fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef partial fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef missing fill:#fee2e2,stroke:#dc2626,stroke-dasharray: 5 5,color:#7f1d1d
    classDef ai fill:#f3e8ff,stroke:#7c3aed,color:#4c1d95

    S01["01. Order Book Upload\n(Partial: needs Excel upload, revisions BR-01, sewing_input_date)"]:::partial
    S02["02. [RMS] Fabric Roll Inventory & 4-Pt QC\n(Partial: needs Excel upload & kg->m conversion)"]:::partial
    S03["03. [RMS] Marker Details & Approval\n(Partial: needs component BOM & fabric_direction)"]:::partial
    S04["04. [RMS] Roll Optimization & Cost Comparison\n(Built: add dynamic weights & override reason)"]:::done
    S05["05. [RMS] Fabric Pick-up List & RM Stores Issue\n(MISSING: PickupList, barcode issue, roll substitution, Material Pending)"]:::missing
    S06["06. Cut Docket Creation\n(Partial: needs multi-lay docket amendment rules BR-06)"]:::partial
    S07["07-08. Cutting Capacity & Table Planning\n(Partial: needs backward Auto-Plan, Spread/Inspect/Cut slots, lock conflict check)"]:::partial
    S09["09. [RMS+CMS] Layering / Spreading & Variance\n(Built: add per-roll ply ranges & splice log)"]:::done
    S10["10. Layering Inspection (First-Lay QC)\n(Built: Pass / Hold / Fail / Reinspect + cut block)"]:::done
    S11["11. Cutting Execution (CutBatch)\n(Built: add accepted/rejected/missing per component BR-09)"]:::done
    S12["12. Bundle Guide & Barcode System\n(MISSING: 2-level GarmentBundle -> ComponentBundle + sequence IDs + split/merge + reprint audit)"]:::missing

    D{"Component Routing Decision\n(Per-Component Approved Route)"}:::missing
    S13A["13A. Direct to Cutting Supermarket\n(Back, Right Sleeve, Collar)"]:::missing
    S13B["13B. Embellishment Ready Area & Multi-OC Gate Pass\n(Partial: needs Ready Board & Multi-OC Gate Pass)"]:::partial
    S14["14. Multi-Op EMS Processing, Receiving & CPI/Rework\n(Partial: needs 01 Print -> 02 Emb -> CPI sequence, Rework loop, BR-14 final loss)"]:::partial
    S15["15. Cutting Supermarket & Sewing Line Issue\n(MISSING: Supermarket Stock, Sequence-ID Set Matching BR-17/18, Atomic Sewing Issue BR-19/20)"]:::missing
    REC["09A-09C. Full Recut Loop (FR-20)\n(Partial: needs RecutDocket RD, ReplacementLink, RC-01/02 maker-checker, Replacement Barcode route re-entry)"]:::partial

    AI["Built AI Multi-Agent Layer (HITL Only)\nFabricReconciliationAgent | RSMSPlanningAgent | CuttingQualityAgent\nCutxSupervisor (LangGraph + Gemini) | 409 Stale-State Guard"]:::ai

    S01 --> S04
    S02 --> S04
    S03 --> S04
    S04 --> S05 --> S06 --> S07 --> S09 --> S10 --> S11 --> S12 --> D
    D -- "Direct" --> S13A --> S15
    D -- "Embellishment" --> S13B --> S14 --> S15
    S11 -. "Shortage / Defect" .-> REC
    S14 -. "Irreparable / Final Loss" .-> REC
    S15 -. "Missing / Damaged" .-> REC
    REC -. "Replacement Barcode -> Original Route" .-> D

    S04 & S09 & S10 & S11 & S12 -. "Read-Only MCP Tools & Events" .-> AI
```

---

## 3. Complete Step-by-Step Gap Matrix (CUTX Steps 01–15 + FR-20 + KPIs)

| CUTX Ref | Feature / Requirement | Status | Existing ORIGIN CUTX Implementation | Missing / Required Work |
| :--- | :--- | :---: | :--- | :--- |
| **Step 01 (`FR-01`)** | Order Book Upload & Revisions | 🟡 Partial | `platform-core-service` Order Book + `OrderBookCMSView` (`FORCE RLS`, hides `unit_fob_usd`). | Excel upload/preview/validate/error-export; `sewing_input_date`; `BR-01` order revision impact check & approval when cutting/reservations exist. |
| **Step 02 (`FR-02`)** | Fabric Roll Inventory (`RMS`) | 🟡 Partial | `FabricPool`, `FabricRoll`, `RollInspection` (4-pt QC), `RollLedger`, atomic reserve (`BR-02/03`). | Bulk Excel upload (no overwrite of posted movements); weight-only (kg -> m) approved conversion. |
| **Step 03 (`FR-03`)** | Marker Details (`RMS`) | 🟡 Partial | `Marker` approval lifecycle + `revision`, `MarkerPoint`, `MarkerRatio`, `MiniMarker`. | Component list & piece count per ply on `Marker`; `fabric_direction` (nap/one-way). |
| **Step 04 (`FR-04`)** | Roll Optimization (`RMS`) | ✅ Built | `RSMSRecommendView`, `sequencing_engine.py`, `LaySheet`, `CostComparison`. | Dynamic/configurable optimization ranking weights & splice/remnant rules; mandatory `manual_override_reason`. |
| **Step 05 (`FR-05`)** | Fabric Pick-up List (`RMS` -> RM Stores) | ❌ Missing | Direct `reserve-atomic`, `RollReturnView`, `RollScrapView`. | `FabricPickupList` / `FabricPickupLine`, barcode scan-to-issue, partial issue, receiver, formal **roll substitution** + release obsolete reservation, `Material Pending` block (`BR-05`). |
| **Step 06 (`FR-06`)** | Cut Docket | 🟡 Partial | `CutOrder`, `Cut`, `CutDocket`, `CutDocketSegment`. | Multi-lay docket amendment controls (`BR-06` — amend remaining lays only, never erase issued/completed work) + printable docket. |
| **Steps 07–08 (`FR-07/08`)** | Capacity & Table Planning | 🟡 Partial | `CuttingTable` (SAM `minutes_per_day`), `PlantHoliday`, `TableDayOverride`, `CutDocket`. | Backward Auto-Plan from `sewing_input_date` subtracting downstream lead times; per-lay **Spread / Inspect / Cut** minute slots; maintenance downtime; lock conflict check. |
| **Steps 09–11 (`FR-09/11`)** | Layering, Inspection & Cutting | ✅ Built | `LayExecution`, `LayQCInspection` (`BR-08`), `CutBatch`, `VarianceRecord`, `ReoptimizationRun`. | Per-roll ply ranges (`from_ply`–`to_ply`) + splice log (`FR-09`); separate `accepted`/`rejected`/`missing` per component (`BR-09`). |
| **Step 12 (`FR-12/13`)** | Bundle Guide & Barcode System | ❌ Missing | Flat single-level `CutBundle` with JSON `required_components`. | **2-level `GarmentBundle` -> `ComponentBundle`** with garment sequence IDs (`001–020`), component-level immutable barcodes, split/merge genealogy (`BR-12`), reprint audit (`BR-13`), idempotent scan movement ledger (`BR-11`). |
| **Steps 13–14 (`FR-14/17`)** | Emb. Ready, Gate Pass, Receiving & CPI | 🟡 Partial | `ems-service` (`EMSVendor`, `SendingPlan`, `SupplierWIPBundle`, `EMSMobileScan`, `ReceiveGRN`, `EMSQualityInspection`). | Component multi-operation route sequence (`01 Print -> 02 Emb -> CPI -> Supermarket`, `BR-15`); Embellishment Ready Area board; **Multi-OC Gate Pass**; CPI `pass/fail/hold` + linked rework loop; `BR-14` approved final supplier loss. |
| **09A–09C (`FR-20`)** | Full Recut Management | 🟡 Partial | `RecutRequest` + `find_recut_matching_rolls` + `CuttingQualityAgent`. | `RecutLine`, `RecutDocket` (`RD`), `ReplacementLink`; `RC-01` shortage eligibility & duplicate-position lock; `RC-02` maker-checker (no self-approval); `RC-U03` pending return vs. final loss; replacement barcode re-entering full component route without inflating OC qty. |
| **Step 15 (`FR-18/19`)** | Cutting Supermarket & Sewing Issue | ❌ Missing | None (only `CutBundle.status` and `route_destination`). | `SupermarketStock` & movement ledger; **Sequence-ID intersection** set matching (`BR-17/18`); atomic `SewingIssue` (`BR-19/20`) blocking partial/mismatched sets and negative stock + sewing return. |
| **Sec. 12–13** | KPI Reports & Maker-Checker | 🟡 Partial | 4 audit analytics endpoints + `CostComparison` + `VarianceRecord`. | OC-wise Cutting Tracker, Plan Achievement %, Table Utilization %, Supplier WIP Aging, CPI FPY %, Sewing Readiness %, and global maker-checker (`approver != requester`). |

---

## 4. Recommended Gap-Closure Build Order (Aligned with CUTX Section 15)

1. **Batch 1 — RMS & Pre-Cutting Closure (Steps 02, 03, 04, 05):**
   - `Marker` component BOM & `fabric_direction`, dynamic RSMS ranking config + override reason, `FabricPickupList` / `FabricPickupLine` + scan-to-issue + roll substitution + `Material Pending` gate.
2. **Batch 2 — Two-Level Bundling & Traceability (Step 12):**
   - `GarmentBundle` + `ComponentBundle` with garment sequence ranges, component routing, split/merge genealogy (`BR-12`), reprint audit (`BR-13`), and scan movement ledger (`BR-11`).
3. **Batch 3 — Multi-Op EMS Routing, Multi-OC Gate Pass & CPI/Rework (Steps 13–14):**
   - Component-level ordered route steps (`01 Print -> 02 Emb -> CPI`), Ready Area board, Multi-OC Gate Pass, CPI `pass/fail/hold`, rework loop, and `BR-14` final loss.
4. **Batch 4 — Full CUTX Recut Engine (09A–09C / `FR-20`):**
   - `RecutLine`, `RecutDocket` (`RD`), `ReplacementLink`, `RC-01` duplicate-position lock, `RC-02` maker-checker, and replacement barcode route re-entry.
5. **Batch 5 — Cutting Supermarket, Sewing Issue & KPIs (Step 15 + Sec. 13):**
   - `SupermarketStock`, exact sequence-ID set-matching engine (`BR-17/18`), atomic `SewingIssue` (`BR-19/20`), standard KPI endpoints, and backward Auto-Plan capacity board (`FR-07/08`).
