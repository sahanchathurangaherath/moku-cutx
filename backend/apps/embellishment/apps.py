from __future__ import annotations

from django.apps import AppConfig


class EmbellishmentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.embellishment"
    verbose_name = "CUTX Embellishment Execution (EMS)"
