from __future__ import annotations

from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from cutx_common.auth import CutxPrincipal
from cutx_common.rbac import RLSDispatchMixin, TenantScopedQuerysetMixin, require_tenant_id, rls_scope
from cutx_common.uploads import validate_and_read_csv_upload
from apps.order_book.importers import (
    build_order_book_template_csv,
    commit_order_book_rows,
    parse_csv_bytes,
    preview_order_book_rows,
)
from apps.order_book.models import OrderBookEntry
from apps.order_book.serializers import OrderBookEntrySerializer


class OrderBookViewSet(TenantScopedQuerysetMixin, RLSDispatchMixin, viewsets.ModelViewSet):
    queryset = OrderBookEntry.objects.all()
    serializer_class = OrderBookEntrySerializer
    module_code = "core"
    required_permission = "core.order_book.view"

    def _run_scoped(self, request: Request, fn):
        principal: CutxPrincipal = request.user
        tenant_id = require_tenant_id(principal)
        if tenant_id is None:
            return fn()
        with rls_scope(tenant_id=tenant_id, branch_id=principal.active_branch_id):
            return fn()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(OrderBookViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(OrderBookViewSet, self).retrieve(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(OrderBookViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: OrderBookEntrySerializer) -> None:
        principal: CutxPrincipal = self.request.user
        tenant_id = require_tenant_id(principal)
        serializer.save(
            tenant_id=tenant_id,
            branch_id=principal.active_branch_id,
            created_by=principal.user_id,
        )

    def _extract_upload_rows(self, request: Request) -> list[dict]:
        uploaded = request.FILES.get("file")
        if uploaded is not None:
            return parse_csv_bytes(validate_and_read_csv_upload(uploaded))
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
        principal: CutxPrincipal = request.user
        tenant_id = require_tenant_id(principal)
        rows = self._extract_upload_rows(request)
        if not rows:
            return Response(
                {"detail": "Provide either a CSV 'file' or JSON 'rows' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if tenant_id is None:
            result = preview_order_book_rows(rows, tenant_id=principal.tenant_id)
        else:
            with rls_scope(tenant_id=tenant_id, branch_id=principal.active_branch_id):
                result = preview_order_book_rows(rows, tenant_id=principal.tenant_id)
        return Response(result)

    @action(detail=False, methods=["post"], url_path="upload/commit")
    def upload_commit(self, request: Request) -> Response:
        principal: CutxPrincipal = request.user
        tenant_id = require_tenant_id(principal)
        rows = self._extract_upload_rows(request)
        if not rows:
            return Response(
                {"detail": "Provide either a CSV 'file' or JSON 'rows' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if tenant_id is None:
            result = commit_order_book_rows(
                rows,
                tenant_id=principal.tenant_id,
                branch_id=principal.active_branch_id,
                user_id=principal.user_id,
            )
        else:
            with rls_scope(tenant_id=tenant_id, branch_id=principal.active_branch_id):
                result = commit_order_book_rows(
                    rows,
                    tenant_id=principal.tenant_id,
                    branch_id=principal.active_branch_id,
                    user_id=principal.user_id,
                )
        return Response(result, status=status.HTTP_200_OK)
