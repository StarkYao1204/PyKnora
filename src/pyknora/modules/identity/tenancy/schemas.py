"""HTTP request models for workspace member administration."""

from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, StrictBool, StringConstraints

from pyknora.contracts.enums import Role
from pyknora.contracts.identity import MemberView
from pyknora.modules.identity.accounts.repository import normalize_username
from pyknora.modules.identity.accounts.schemas import NewPassword


def _normalize_if_string(value: object) -> object:
    return normalize_username(value) if isinstance(value, str) else value


class CreateWorkspaceUserInput(BaseModel):
    username: Annotated[
        str, Field(min_length=1, max_length=255), BeforeValidator(_normalize_if_string)
    ]
    display_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
        | None
    ) = None
    password: NewPassword
    role: Role


class MemberAccessInput(BaseModel):
    enabled: StrictBool


class ResetPasswordInput(BaseModel):
    new_password: NewPassword


class WorkspaceMemberView(MemberView):
    enabled: bool
