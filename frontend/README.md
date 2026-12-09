# CUTX Frontend (Skeleton)

Placeholder frontend directory for **ORIGIN by MOKU — CUTX**.

## Backend API Connection
- **Base API URL (Local):** `http://127.0.0.1:8000`
- **Unified Swagger / OpenAPI Docs:** `http://127.0.0.1:8000/api/v1/docs/`
- **Auth Login Endpoint:** `POST /api/v1/core/auth/login/` (returns RS256 Bearer `access_token`)

## Planned Screens (from `docs/CUTX_FRS_GAP_ANALYSIS.md` & Section 12)
1. **Dashboard:** OC Tracker, Alerts, Daily Plan, Supermarket Readiness
2. **Pre-Cutting:** Order Book, Roll Inventory, Marker Details, Roll Optimization, Pick-up List, Cut Docket
3. **Cutting Planning:** Capacity Board, Table Timeline
4. **Cutting Operations:** Layering, First-Lay Inspection, Cutting Execution, Bundle Guide & Barcode Print, Recut Lifecycle
5. **Embellishment (Next):** Ready Area, Gate Pass, Receiving, CPI, Rework
6. **Supermarket (Next):** Stock, Bundle Reconciliation, Ready Sets, Sewing Issue
7. **AI HITL Copilot & Inbox:** `/api/v1/ai/ask/`, `/api/v1/ai/approvals/`, `/api/v1/ai/approvals/{id}/decide/`
