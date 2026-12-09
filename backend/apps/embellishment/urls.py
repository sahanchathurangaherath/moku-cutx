from __future__ import annotations

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.embellishment.views import (
    ComponentRouteStepViewSet,
    ComponentRouteViewSet,
    CPIInspectionViewSet,
    EmbellishmentReadyAreaViewSet,
    EMSCPISummaryAnalyticsView,
    EMSSupplierAgingAnalyticsView,
    GatePassViewSet,
)

ems_router = DefaultRouter()
ems_router.register("routes", ComponentRouteViewSet, basename="ems-route")
ems_router.register("route-steps", ComponentRouteStepViewSet, basename="ems-route-step")
ems_router.register("ready-area", EmbellishmentReadyAreaViewSet, basename="ems-ready-area")
ems_router.register("gate-passes", GatePassViewSet, basename="ems-gate-pass")
ems_router.register("cpi-inspections", CPIInspectionViewSet, basename="ems-cpi-inspection")

urlpatterns = [
    path("analytics/supplier-aging/", EMSSupplierAgingAnalyticsView.as_view(), name="ems-analytics-supplier-aging"),
    path("analytics/cpi-summary/", EMSCPISummaryAnalyticsView.as_view(), name="ems-analytics-cpi-summary"),
    path("", include(ems_router.urls)),
]
