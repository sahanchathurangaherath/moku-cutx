from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from aegis_common.rbac import rls_scope
from apps.identity.models import (
    Branch,
    Company,
    CoreUser,
    Department,
    Permission,
    Role,
    TenantEntitlement,
    UserBranchDepartmentRole,
)
from apps.order_book.models import OrderBookEntry

DEMO_PASSWORD = "Test@1234"

PERMISSIONS: list[tuple[str, str, str]] = [
    ("core.org.manage", "core", "Create and manage branches, departments, and users"),
    ("core.order_book.view", "core", "Read scoped Order Book entries"),
    ("cms.cut_order.view", "cms", "View cut orders"),
    ("cms.cut_order.create", "cms", "Create cut orders"),
    ("cms.cut_order.approve", "cms", "Approve cut orders"),
    ("cms.roll.view", "cms", "View fabric rolls"),
    ("cms.roll.reserve", "cms", "Reserve and issue fabric rolls"),
    ("cms.bundle.create", "cms", "Generate cutting bundles"),
    ("cms.qc.view", "cms", "View lay and panel QC results"),
    ("ems.wip.view", "ems", "View embellishment supplier WIP"),
    ("ems.autoplan.manage", "ems", "Create and confirm EMS auto-plans"),
    ("ems.bundle.receive", "ems", "Scan and receive bundles into EMS"),
    ("ems.qc.view", "ems", "View EMS QC inspections"),
    ("pms.sewing.scan", "pms", "Scan bundles on sewing line"),
    ("pcms.finishing.view", "pcms", "View ironing and finishing status"),
    ("ai.assistant.ask", "ai", "Query the AegisChain AI assistant"),
    ("ai.approval.decide", "ai", "Approve or reject AI-drafted actions"),
]

ROLE_TEMPLATES: dict[str, tuple[str, list[str]]] = {
    "tenant_admin": (
        "Tenant Administrator",
        [code for code, _, _ in PERMISSIONS],
    ),
    "cutting_supervisor": (
        "Cutting Supervisor",
        [
            "core.order_book.view",
            "cms.cut_order.view",
            "cms.cut_order.create",
            "cms.cut_order.approve",
            "cms.roll.view",
            "cms.roll.reserve",
            "cms.bundle.create",
            "cms.qc.view",
            "ai.assistant.ask",
            "ai.approval.decide",
        ],
    ),
    "ems_planner": (
        "Embellishment Planner",
        [
            "core.order_book.view",
            "ems.wip.view",
            "ems.autoplan.manage",
            "ems.bundle.receive",
            "ems.qc.view",
            "ai.assistant.ask",
        ],
    ),
    "sewing_operator": (
        "Sewing Line Operator",
        [
            "core.order_book.view",
            "cms.cut_order.view",
            "pms.sewing.scan",
        ],
    ),
    "finishing_viewer": (
        "Ironing & Finishing Viewer",
        [
            "core.order_book.view",
            "pcms.finishing.view",
            "ai.assistant.ask",
        ],
    ),
}


class Command(BaseCommand):
    help = "Seed multi-tenant companies, branches, factory departments, entitlements, roles, and test users."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--reset-demo",
            action="store_true",
            help="Delete existing demo companies (ACME, BETA) before re-seeding.",
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        if options.get("reset_demo"):
            Company.objects.filter(code__in=["ACME", "BETA"]).delete()
            CoreUser.objects.filter(email="superadmin@aegis.local").delete()

        # 1. Permissions & Global Role Templates
        perm_map: dict[str, Permission] = {}
        for code, mod, desc in PERMISSIONS:
            perm, _ = Permission.objects.update_or_create(
                code=code,
                defaults={"module_code": mod, "description": desc},
            )
            perm_map[code] = perm

        role_map: dict[str, Role] = {}
        for role_code, (role_name, perm_codes) in ROLE_TEMPLATES.items():
            role, _ = Role.objects.update_or_create(
                company=None,
                code=role_code,
                defaults={"name": role_name},
            )
            role.permissions.set([perm_map[c] for c in perm_codes])
            role_map[role_code] = role

        # 2. Platform Super Admin
        superadmin, created = CoreUser.objects.get_or_create(
            email="superadmin@aegis.local",
            defaults={"full_name": "Aegis Super Admin", "is_super_admin": True, "is_active": True},
        )
        if created:
            superadmin.set_password(DEMO_PASSWORD)
            superadmin.save()

        # 3. Company A: Acme Apparel Ltd (entitled to core, cms, ems, ai)
        acme, _ = Company.objects.update_or_create(
            code="ACME",
            defaults={"name": "Acme Apparel Ltd", "is_active": True},
        )
        for mod in ["core", "cms", "ems", "ai"]:
            TenantEntitlement.objects.update_or_create(
                company=acme,
                module_code=mod,
                defaults={
                    "status": TenantEntitlement.Status.ACTIVE,
                    "starts_on": date.today(),
                    "ends_on": date.today() + timedelta(days=365),
                },
            )

        kat, _ = Branch.objects.update_or_create(
            company=acme, code="KAT-01", defaults={"name": "Katunayake Plant"}
        )
        kandy, _ = Branch.objects.update_or_create(
            company=acme, code="KDY-01", defaults={"name": "Kandy Plant"}
        )

        dept_defs = [
            ("CUTTING", "Cutting"),
            ("EMBELLISHMENT", "Embellishment"),
            ("SEWING", "Sewing (Machine)"),
            ("FINISHING", "Ironing/Finishing"),
        ]
        kat_depts = {
            code: Department.objects.update_or_create(branch=kat, code=code, defaults={"name": name})[0]
            for code, name in dept_defs
        }
        kandy_cut, _ = Department.objects.update_or_create(
            branch=kandy, code="CUTTING", defaults={"name": "Cutting"}
        )

        acme_users = [
            ("admin@acme.local", "Acme Tenant Admin", kat, kat_depts["CUTTING"], "tenant_admin"),
            ("cutting.sup@acme.local", "Nimal (Cutting Sup)", kat, kat_depts["CUTTING"], "cutting_supervisor"),
            ("ems.plan@acme.local", "Kavindi (EMS Planner)", kat, kat_depts["EMBELLISHMENT"], "ems_planner"),
            ("sewing.op@acme.local", "Sunil (Sewing Op)", kat, kat_depts["SEWING"], "sewing_operator"),
            ("finishing.view@acme.local", "Dilani (Finishing)", kat, kat_depts["FINISHING"], "finishing_viewer"),
            ("kandy.cut@acme.local", "Ruwan (Kandy Cutting)", kandy, kandy_cut, "cutting_supervisor"),
        ]
        for email, full_name, branch, dept, role_code in acme_users:
            user, u_created = CoreUser.objects.get_or_create(
                email=email,
                defaults={"full_name": full_name, "company": acme, "is_active": True},
            )
            if u_created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            UserBranchDepartmentRole.objects.get_or_create(
                user=user,
                company=acme,
                branch=branch,
                department=dept,
                role=role_map[role_code],
            )

        # 4. Company B: Beta Garments Ltd (entitled to core, cms ONLY — NO ems, NO ai)
        beta, _ = Company.objects.update_or_create(
            code="BETA",
            defaults={"name": "Beta Garments Ltd", "is_active": True},
        )
        for mod in ["core", "cms"]:
            TenantEntitlement.objects.update_or_create(
                company=beta,
                module_code=mod,
                defaults={
                    "status": TenantEntitlement.Status.ACTIVE,
                    "starts_on": date.today(),
                    "ends_on": date.today() + timedelta(days=365),
                },
            )
        colombo, _ = Branch.objects.update_or_create(
            company=beta, code="CMB-01", defaults={"name": "Colombo Plant"}
        )
        beta_cut, _ = Department.objects.update_or_create(
            branch=colombo, code="CUTTING", defaults={"name": "Cutting"}
        )
        beta_user, b_created = CoreUser.objects.get_or_create(
            email="cutting.sup@beta.local",
            defaults={"full_name": "Saman (Beta Cutting)", "company": beta, "is_active": True},
        )
        if b_created:
            beta_user.set_password(DEMO_PASSWORD)
            beta_user.save()
        UserBranchDepartmentRole.objects.get_or_create(
            user=beta_user,
            company=beta,
            branch=colombo,
            department=beta_cut,
            role=role_map["cutting_supervisor"],
        )

        # 5. Seed Sample Order Book Entries (proves FORCE ROW LEVEL SECURITY works per tenant!)
        with rls_scope(tenant_id=str(acme.id), branch_id=str(kat.id)):
            OrderBookEntry.objects.update_or_create(
                tenant_id=acme.id,
                sales_order_no="SO-2026-221",
                style_code="ST-POLO-88",
                color_name="Navy Blue",
                defaults={
                    "branch_id": kat.id,
                    "po_number": "PO-ACME-4401",
                    "buyer_name": "Nordic Apparel Group",
                    "fabric_code": "FAB-PIQUE-220GSM",
                    "size_matrix": {"S": 120, "M": 240, "L": 180, "XL": 60},
                    "total_qty": 600,
                    "has_graphic": True,
                    "ex_factory_date": date.today() + timedelta(days=21),
                    "unit_fob_usd": Decimal("11.50"),
                },
            )

        with rls_scope(tenant_id=str(beta.id), branch_id=str(colombo.id)):
            OrderBookEntry.objects.update_or_create(
                tenant_id=beta.id,
                sales_order_no="SO-2026-999",
                style_code="ST-TEE-12",
                color_name="Optic White",
                defaults={
                    "branch_id": colombo.id,
                    "po_number": "PO-BETA-7701",
                    "buyer_name": "EuroBasics Ltd",
                    "fabric_code": "FAB-JERSEY-180GSM",
                    "size_matrix": {"S": 200, "M": 300, "L": 200},
                    "total_qty": 700,
                    "has_graphic": False,
                    "ex_factory_date": date.today() + timedelta(days=14),
                    "unit_fob_usd": Decimal("6.25"),
                },
            )

        self.stdout.write(
            self.style.SUCCESS("Seeded RBAC hierarchy + Order Book cleanly! Password for all users: Test@1234")
        )
