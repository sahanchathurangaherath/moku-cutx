from __future__ import annotations

import uuid

from django.db import models


class OutboxEventBase(models.Model):
    """
    Abstract Transactional Outbox model inherited by each microservice inside its own schema.
    Written inside the same `@transaction.atomic` block as business state changes, then
    relayed to RabbitMQ (`aegis.events` topic exchange).
    """

    event_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    event_type = models.CharField(max_length=128, db_index=True)
    tenant_id = models.UUIDField(db_index=True)
    branch_id = models.UUIDField(null=True, blank=True, db_index=True)
    correlation_id = models.CharField(max_length=64, blank=True, default="")
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True, db_index=True)
    dead_letter = models.BooleanField(default=False, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")

    class Meta:
        abstract = True
        ordering = ["created_at"]
