# ORIGIN by MOKU — CUTX

Unified **Cutting Management System (CMS + RMS + Auth/RBAC + HITL Multi-Agent AI)** monolith backend with frontend skeleton and CUTX implementation plans.

## Project Structure

```text
ORIGIN moku-cutx/
├── backend/                  # Unified Django + DRF monolith
│   ├── aegis_common/         # RS256 JWT auth, RBAC permissions, RLS helper, base models
│   ├── apps/
│   │   ├── identity/         # Multi-tenant Company, Branch, Dept, RBAC, Login & JWT
│   │   ├── order_book/       # Shared Order Book
│   │   ├── cutting/          # Unified CMS + RMS (Rolls, 4-pt QC, Markers, RSMS, CutOrders, LaySheets, QC, Recuts, Bundles, Analytics)
│   │   └── ai_assistant/     # HITL Multi-Agent AI (FabricReconciliationAgent, RSMSPlanningAgent, CuttingQualityAgent, AegisSupervisor)
│   ├── config/               # Unified Django settings, test_settings, URLs
│   └── tests/                # Full CMS, RMS, AI & End-to-End tests
├── frontend/                 # Frontend skeleton (to be expanded by frontend team)
└── docs/                     # CUTX 5-Batch Plan, FRS Gap Analysis & AI Plan
```

## Quick Start (Backend — Local SQLite)

```bash
cd backend
uv sync --extra dev
uv run python manage.py migrate
uv run python manage.py seed_rbac
uv run python manage.py runserver 0.0.0.0:8000
```

- **Swagger UI:** `http://127.0.0.1:8000/api/v1/docs/`
- **Demo Login (`Test@1234`):** `cutting.sup@acme.local` or `admin@acme.local`

## Run Tests

```bash
cd backend
uv run --extra dev pytest -v
```

## Documentation (`docs/`)
- [CUTX_FRS_GAP_ANALYSIS.md](docs/CUTX_FRS_GAP_ANALYSIS.md) — MOKU-CUTX-FRS-001 v1.1 gap mapping & RMS role
- [CUTX_5_BATCH_IMPLEMENTATION_PLAN.md](docs/CUTX_5_BATCH_IMPLEMENTATION_PLAN.md) — 5-Batch plan to complete all 24 UAT scenarios
- [CMS_RMS_MULTI_AGENT_AI_PLAN.md](docs/CMS_RMS_MULTI_AGENT_AI_PLAN.md) — HITL Multi-Agent AI architecture
