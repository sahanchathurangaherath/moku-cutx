from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class OrderBookEntry(TenantBranchScopedModel):
    """
    Shared Order Book owned by platform-core-service (`core.order_book_entries`).
    Protected by PostgreSQL FORCE ROW LEVEL SECURITY (`tenant_id = core.current_tenant_id()`).
    CMS and EMS read scoped columns only via `core.v_order_book_cms_v1` and `core.v_order_book_ems_v1`.
    """

    sales_order_no = models.CharField(max_length=64, db_index=True)
    po_number = models.CharField(max_length=64, db_index=True)
    buyer_name = models.CharField(max_length=150)
    style_code = models.CharField(max_length=64, db_index=True)
    color_name = models.CharField(max_length=64)
    fabric_code = models.CharField(max_length=64, blank=True, default="")
    size_matrix = models.JSONField(default=dict)
    total_qty = models.PositiveIntegerField(default=0)
    has_graphic = models.BooleanField(default=False)
    ex_factory_date = models.DateField()
    unit_fob_usd = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        db_table = "order_book_entries"
        unique_together = [("tenant_id", "sales_order_no", "style_code", "color_name")]
        ordering = ["ex_factory_date", "sales_order_no"]

    def __str__(self) -> str:
        return f"{self.sales_order_no} ({self.style_code} / {self.color_name})"
