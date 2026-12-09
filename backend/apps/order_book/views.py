from __future__ import annotations

from rest_framework import viewsets
from rest_framework.request import Request
from rest_framework.response import Response

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.order_book.models import OrderBookEntry
from apps.order_book.serializers import OrderBookEntrySerializer


class OrderBookViewSet(viewsets.ModelViewSet):
    serializer_class = OrderBookEntrySerializer
    module_code = "core"
    required_permission = "core.order_book.view"

    def get_queryset(self):
        qs = OrderBookEntry.objects.all()
        p = getattr(self.request, "user", None)
        if p and not getattr(p, "is_super_admin", False) and getattr(p, "tenant_id", None):
            qs = qs.filter(tenant_id=p.tenant_id)
        return qs

    def list(self, request: Request, *args, **kwargs) -> Response:
        principal: AegisPrincipal = request.user
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            return super().list(request, *args, **kwargs)

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        principal: AegisPrincipal = request.user
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            return super().retrieve(request, *args, **kwargs)

    def create(self, request: Request, *args, **kwargs) -> Response:
        principal: AegisPrincipal = request.user
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            return super().create(request, *args, **kwargs)

    def perform_create(self, serializer: OrderBookEntrySerializer) -> None:
        principal: AegisPrincipal = self.request.user
        serializer.save(
            tenant_id=principal.tenant_id,
            branch_id=principal.active_branch_id,
            created_by=principal.user_id,
        )
