from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class OrderBookEntry(TenantBranchScopedModel):
    """
    Shared Order Book (`order_book_entries`).
    CMS reads scoped columns only via OrderBookCMSSerializer (hiding unit_fob_usd).
    """

    class ApprovalStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        ON_HOLD = "on_hold", "On Hold"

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
    sewing_input_date = models.DateField(null=True, blank=True, db_index=True)
    revision_no = models.PositiveIntegerField(default=1)
    approval_status = models.CharField(
        max_length=20,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.APPROVED,
    )
    requires_replan_approval = models.BooleanField(default=False)
    unit_fob_usd = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        db_table = "order_book_entries"
        unique_together = [("tenant_id", "sales_order_no", "style_code", "color_name")]
        ordering = ["ex_factory_date", "sales_order_no"]

    def __str__(self) -> str:
        return f"{self.sales_order_no} ({self.style_code} / {self.color_name}) rev {self.revision_no}"
