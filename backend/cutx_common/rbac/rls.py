from __future__ import annotations

from contextlib import ExitStack, contextmanager
import sys
from typing import Any, Iterator

from django.db import connection, transaction
import structlog

from cutx_common.auth.principal import CutxPrincipal
from cutx_common.rbac.mixins import require_tenant_id

logger = structlog.get_logger("cutx.rls")


@contextmanager
def rls_scope(
    *,
    tenant_id: str | None = None,
    branch_id: str | None = None,
    bypass_rls: bool = False,
    bypass_reason: str = "",
) -> Iterator[None]:
    """
    PgBouncer-safe Row-Level Security context manager.

    Always uses `SET LOCAL` inside `transaction.atomic()` so tenant/branch/bypass GUCs
    automatically reset when the transaction ends and NEVER bleed across pooled connections.
    """
    if bypass_rls:
        logger.info(
            "rls_bypass_enabled",
            reason=bypass_reason or "unspecified",
            tenant_id=str(tenant_id) if tenant_id else None,
        )

    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('app.tenant_id', %s, true)",
                    [str(tenant_id) if tenant_id else ""],
                )
                cursor.execute(
                    "SELECT set_config('app.branch_id', %s, true)",
                    [str(branch_id) if branch_id else ""],
                )
                cursor.execute(
                    "SELECT set_config('app.bypass_rls', %s, true)",
                    ["on" if bypass_rls else "off"],
                )
        yield


@contextmanager
def rls_bypass_scope(*, reason: str) -> Iterator[None]:
    """Audited RLS bypass context manager for platform super-admins and system jobs."""
    with rls_scope(tenant_id=None, branch_id=None, bypass_rls=True, bypass_reason=reason):
        yield


class RLSDispatchMixin:
    """
    DRF mixin that opens `rls_scope()` right after authentication & permission checks
    (`initial()`) and closes it in `dispatch()`'s `finally` block — covering every CRUD
    action, APIView handler, and custom `@action` automatically.
    """

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        stack = ExitStack()
        self._rls_stack: ExitStack | None = stack
        try:
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc]
        finally:
            exc_type, exc_val, exc_tb = sys.exc_info()
            self._rls_stack = None
            stack.__exit__(exc_type, exc_val, exc_tb)

    def initial(self, request: Any, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)  # type: ignore[misc]
        principal = getattr(request, "user", None)
        stack = getattr(self, "_rls_stack", None)
        if stack is None or not isinstance(principal, CutxPrincipal) or not principal.is_authenticated:
            return

        if principal.is_super_admin:
            stack.enter_context(
                rls_scope(
                    tenant_id=principal.tenant_id,
                    branch_id=principal.active_branch_id,
                    bypass_rls=True,
                    bypass_reason=f"super_admin:{self.__class__.__name__}",
                )
            )
        else:
            tenant_id = require_tenant_id(principal)
            stack.enter_context(
                rls_scope(
                    tenant_id=tenant_id,
                    branch_id=principal.active_branch_id,
                )
            )
