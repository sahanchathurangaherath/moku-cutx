from __future__ import annotations

from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from cutx_common.health import health_live, health_ready
from apps.ai_assistant.views import (
    AIApprovalDecideView,
    AIApprovalListView,
    AIAskView,
    AIAssessmentListView,
    AIDeliberationIngestView,
)
from apps.cutting.views import (
    CapacityAutoPlanView,
    CMSOrderBookViewSet,
    ComponentBundleViewSet,
    CostComparisonViewSet,
    CutBatchComponentOutputViewSet,
    CutBatchViewSet,
    CutBundleViewSet,
    CutDocketViewSet,
    CutOrderViewSet,
    CutPanelQCViewSet,
    CutToBundleAuditView,
    CuttingTableViewSet,
    CutViewSet,
    FabricPickupListViewSet,
    FabricReconciliationAnalyticsView,
    FabricRollViewSet,
    GarmentBundleViewSet,
    LayExecutionViewSet,
    LayQCInspectionViewSet,
    LaySheetViewSet,
    LaySpreadingRollUsageViewSet,
    MarkerComponentViewSet,
    MarkerPointViewSet,
    MarkerViewSet,
    MiniMarkerViewSet,
    OCCuttingTrackerReportView,
    PlanAchievementReportView,
    RecutDashboardReportView,
    RSMSOptimizationPolicyViewSet,
    RecutDocketViewSet,
    RecutMatchingRollsView,
    RecutRequestViewSet,
    ReoptimizationViewSet,
    RollInspectionViewSet,
    RollLedgerViewSet,
    RollReturnView,
    RollScrapView,
    RSMSRecommendView,
    ScrapAnomaliesAnalyticsView,
    SewingReadinessReportView,
    SupermarketViewSet,
    TableUtilizationReportView,
    VarianceRecordViewSet,
)
from apps.identity.console_views import (
    CompanyConsoleViewSet,
    EntitlementConsoleViewSet,
    TenantUserCreateView,
)
from apps.identity.views import (
    BranchViewSet,
    DepartmentViewSet,
    JWKSView,
    LoginView,
    LogoutView,
    MeContextView,
    RefreshTokenView,
    SwitchContextView,
)
from apps.order_book.views import OrderBookViewSet

console_router = DefaultRouter()
console_router.register("companies", CompanyConsoleViewSet, basename="console-company")
console_router.register("entitlements", EntitlementConsoleViewSet, basename="console-entitlement")

org_router = DefaultRouter()
org_router.register("branches", BranchViewSet, basename="branch")
org_router.register("departments", DepartmentViewSet, basename="department")

order_book_router = DefaultRouter()
order_book_router.register("", OrderBookViewSet, basename="order-book")

cms_router = DefaultRouter()
cms_router.register("order-book", CMSOrderBookViewSet, basename="cms-order-book")
cms_router.register("rolls", FabricRollViewSet, basename="cms-roll")
cms_router.register("roll-inspections", RollInspectionViewSet, basename="cms-roll-inspection")
cms_router.register("roll-ledger", RollLedgerViewSet, basename="cms-roll-ledger")
cms_router.register("markers", MarkerViewSet, basename="cms-marker")
cms_router.register("marker-points", MarkerPointViewSet, basename="cms-marker-point")
cms_router.register("marker-components", MarkerComponentViewSet, basename="cms-marker-component")
cms_router.register("mini-markers", MiniMarkerViewSet, basename="cms-mini-marker")
cms_router.register("rsms-policies", RSMSOptimizationPolicyViewSet, basename="cms-rsms-policy")
cms_router.register("cutting-tables", CuttingTableViewSet, basename="cms-cutting-table")
cms_router.register("dockets", CutDocketViewSet, basename="cms-docket")
cms_router.register("cut-orders", CutOrderViewSet, basename="cms-cut-order")
cms_router.register("cuts", CutViewSet, basename="cms-cut")
cms_router.register("lay-sheets", LaySheetViewSet, basename="cms-lay-sheet")
cms_router.register("pickup-lists", FabricPickupListViewSet, basename="cms-pickup-list")
cms_router.register("cost-comparisons", CostComparisonViewSet, basename="cms-cost-comparison")
cms_router.register("lay-qc", LayQCInspectionViewSet, basename="cms-lay-qc")
cms_router.register("lay-executions", LayExecutionViewSet, basename="cms-lay-execution")
cms_router.register("spreading-roll-usages", LaySpreadingRollUsageViewSet, basename="cms-spreading-roll-usage")
cms_router.register("cut-batch-outputs", CutBatchComponentOutputViewSet, basename="cms-cut-batch-output")
cms_router.register("variances", VarianceRecordViewSet, basename="cms-variance")
cms_router.register("reoptimize", ReoptimizationViewSet, basename="cms-reoptimize")
cms_router.register("cut-batches", CutBatchViewSet, basename="cms-cut-batch")
cms_router.register("panel-qc", CutPanelQCViewSet, basename="cms-panel-qc")
cms_router.register("recuts", RecutRequestViewSet, basename="cms-recut")
cms_router.register("recut-dockets", RecutDocketViewSet, basename="cms-recut-docket")
cms_router.register("bundles", CutBundleViewSet, basename="cms-bundle")
cms_router.register("garment-bundles", GarmentBundleViewSet, basename="cms-garment-bundle")
cms_router.register("component-bundles", ComponentBundleViewSet, basename="cms-component-bundle")
cms_router.register("supermarket", SupermarketViewSet, basename="cms-supermarket")

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    *(
        [
            path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema"),
            path("api/v1/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
        ]
        if getattr(settings, "API_DOCS_ENABLED", False)
        else []
    ),
    # Core Identity & Order Book
    path("api/v1/core/.well-known/jwks.json", JWKSView.as_view(), name="jwks"),
    path("api/v1/core/auth/login/", LoginView.as_view(), name="auth-login"),
    path("api/v1/core/auth/refresh/", RefreshTokenView.as_view(), name="auth-refresh"),
    path("api/v1/core/auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("api/v1/core/auth/switch-context/", SwitchContextView.as_view(), name="auth-switch-context"),
    path("api/v1/core/me/context/", MeContextView.as_view(), name="me-context"),
    path("api/v1/core/console/", include(console_router.urls)),
    path("api/v1/core/rbac/users/", TenantUserCreateView.as_view(), name="rbac-create-user"),
    path("api/v1/core/org/", include(org_router.urls)),
    path("api/v1/core/order-book/", include(order_book_router.urls)),
    # CMS + RMS Cutting Operations
    path("api/v1/cms/rsms/recommend/", RSMSRecommendView.as_view(), name="cms-rsms-recommend"),
    path("api/v1/cms/roll-movements/return/", RollReturnView.as_view(), name="cms-roll-return"),
    path("api/v1/cms/roll-movements/scrap/", RollScrapView.as_view(), name="cms-roll-scrap"),
    path(
        "api/v1/cms/analytics/fabric-reconciliation/",
        FabricReconciliationAnalyticsView.as_view(),
        name="cms-analytics-fabric-reconciliation",
    ),
    path(
        "api/v1/cms/analytics/cut-to-bundle-audit/",
        CutToBundleAuditView.as_view(),
        name="cms-analytics-cut-to-bundle-audit",
    ),
    path(
        "api/v1/cms/analytics/recut-matching-rolls/",
        RecutMatchingRollsView.as_view(),
        name="cms-analytics-recut-matching-rolls",
    ),
    path(
        "api/v1/cms/analytics/scrap-anomalies/",
        ScrapAnomaliesAnalyticsView.as_view(),
        name="cms-analytics-scrap-anomalies",
    ),
    path("api/v1/cms/planning/auto-plan/", CapacityAutoPlanView.as_view(), name="cms-planning-auto-plan"),
    path("api/v1/cms/reports/oc-cutting-tracker/", OCCuttingTrackerReportView.as_view(), name="cms-report-oc-tracker"),
    path("api/v1/cms/reports/plan-achievement/", PlanAchievementReportView.as_view(), name="cms-report-plan-achievement"),
    path("api/v1/cms/reports/table-utilization/", TableUtilizationReportView.as_view(), name="cms-report-table-utilization"),
    path("api/v1/cms/reports/sewing-readiness/", SewingReadinessReportView.as_view(), name="cms-report-sewing-readiness"),
    path("api/v1/cms/reports/recut-dashboard/", RecutDashboardReportView.as_view(), name="cms-report-recut-dashboard"),
    path("api/v1/cms/", include(cms_router.urls)),
    # Cutting-Side Embellishment Execution (EMS)
    path("api/v1/ems/", include("apps.embellishment.urls")),
    # HITL Multi-Agent AI Assistant
    path("api/v1/ai/ask/", AIAskView.as_view(), name="ai-ask"),
    path("api/v1/ai/deliberations/", AIDeliberationIngestView.as_view(), name="ai-deliberations"),
    path("api/v1/ai/assessments/", AIAssessmentListView.as_view(), name="ai-assessments"),
    path("api/v1/ai/approvals/", AIApprovalListView.as_view(), name="ai-approvals"),
    path("api/v1/ai/approvals/<uuid:approval_id>/decide/", AIApprovalDecideView.as_view(), name="ai-approval-decide"),
]
