from __future__ import annotations

from rest_framework import serializers

from apps.order_book.models import OrderBookEntry


class OrderBookEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderBookEntry
        fields = [
            "id",
            "tenant_id",
            "branch_id",
            "sales_order_no",
            "po_number",
            "buyer_name",
            "style_code",
            "color_name",
            "fabric_code",
            "size_matrix",
            "total_qty",
            "has_graphic",
            "ex_factory_date",
            "unit_fob_usd",
            "created_at",
        ]
        read_only_fields = ["id", "tenant_id", "branch_id", "created_at"]
