import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="StoredFile",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.UUIDField(blank=True, null=True)),
                ("tenant_id", models.UUIDField(db_index=True)),
                ("branch_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("entity_type", models.CharField(db_index=True, max_length=64)),
                ("entity_id", models.UUIDField(blank=True, db_index=True, null=True)),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("tech_pack", "Tech Pack"),
                            ("marker_file", "Marker File"),
                            ("qc_photo", "QC Photo"),
                            ("order_book_import", "Order Book Import"),
                            ("gate_pass", "Gate Pass"),
                            ("other", "Other"),
                        ],
                        default="other",
                        max_length=32,
                    ),
                ),
                ("original_filename", models.CharField(max_length=255)),
                ("sanitized_filename", models.CharField(max_length=160)),
                ("storage_key", models.CharField(max_length=512, unique=True)),
                ("content_type", models.CharField(max_length=128)),
                ("declared_size_bytes", models.PositiveBigIntegerField()),
                ("confirmed_size_bytes", models.PositiveBigIntegerField(blank=True, null=True)),
                ("etag", models.CharField(blank=True, default="", max_length=128)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending Upload"),
                            ("uploaded", "Uploaded"),
                            ("deleted", "Deleted"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "stored_files",
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(fields=["tenant_id", "entity_type", "entity_id"], name="stored_file_tenant__4a8d2c_idx"),
                    models.Index(fields=["tenant_id", "status"], name="stored_file_tenant__8b9f11_idx"),
                ],
            },
        ),
    ]
