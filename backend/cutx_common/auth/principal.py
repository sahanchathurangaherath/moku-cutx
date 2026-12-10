from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CutxPrincipal:
    """
    Immutable authenticated identity reconstructed from a verified RS256 JWT.
    Compatible with DRF's `request.user` interface without querying `core.users` on every request.
    """

    user_id: str
    email: str
    tenant_id: str | None = None
    active_branch_id: str | None = None
    active_department_id: str | None = None
    active_department_code: str | None = None
    entitled_modules: frozenset[str] = field(default_factory=frozenset)
    roles: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[str] = field(default_factory=frozenset)
    is_super_admin: bool = False

    @property
    def pk(self) -> str:
        return self.user_id

    @property
    def id(self) -> str:
        return self.user_id

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def has_module(self, module_code: str) -> bool:
        if self.is_super_admin:
            return True
        return module_code in self.entitled_modules

    def has_perm_code(self, perm_code: str) -> bool:
        if self.is_super_admin:
            return True
        return perm_code in self.permissions
