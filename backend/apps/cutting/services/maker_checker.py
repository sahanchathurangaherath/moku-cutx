from __future__ import annotations

from uuid import UUID


class MakerCheckerViolation(PermissionError):
    """Raised when the same user attempts to self-approve a controlled transaction (RC-02)."""


def enforce_maker_checker(
    requester_id: UUID | str | None,
    approver_id: UUID | str | None,
    *,
    action_name: str = "approval",
    allow_super_admin: bool = False,
    is_super_admin: bool = False,
) -> None:
    """Block self-approval where maker-checker governance applies (RC-02)."""
    if allow_super_admin and is_super_admin:
        return
    if requester_id and approver_id and str(requester_id) == str(approver_id):
        raise MakerCheckerViolation(
            f"Maker-checker violation: requester cannot self-approve '{action_name}' (RC-02)."
        )
