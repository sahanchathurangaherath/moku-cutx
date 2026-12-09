from __future__ import annotations

from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.order_book.importers import (
    build_order_book_template_csv,
    commit_order_book_rows,
    parse_csv_bytes,
    preview_order_book_rows,
)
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

    def _extract_upload_rows(self, request: Request) -> list[dict]:
        uploaded = request.FILES.get("file")
        if uploaded is not None:
            return parse_csv_bytes(uploaded.read())
        rows = request.data.get("rows") if isinstance(request.data, dict) else None
        if isinstance(rows, list):
            return rows
        return []

    @action(detail=False, methods=["get"], url_path="template")
    def download_template(self, request: Request) -> HttpResponse:
        csv_content = build_order_book_template_csv()
        resp = HttpResponse(csv_content, content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="order_book_template.csv"'
        return resp

    @action(detail=False, methods=["post"], url_path="upload/preview")
    def upload_preview(self, request: Request) -> Response:
        principal: AegisPrincipal = request.user
        rows = self._extract_upload_rows(request)
        if not rows:
            return Response(
                {"detail": "Provide either a CSV 'file' or JSON 'rows' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            result = preview_order_book_rows(rows, tenant_id=principal.tenant_id)
        return Response(result)

    @action(detail=False, methods=["post"], url_path="upload/commit")
    def upload_commit(self, request: Request) -> Response:
        principal: AegisPrincipal = request.user
        rows = self._extract_upload_rows(request)
        if not rows:
            return Response(
                {"detail": "Provide either a CSV 'file' or JSON 'rows' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            result = commit_order_book_rows(
                rows,
                tenant_id=principal.tenant_id,
                branch_id=principal.active_branch_id,
                user_id=principal.user_id,
            )
        return Response(result, status=status.HTTP_200_OK)
