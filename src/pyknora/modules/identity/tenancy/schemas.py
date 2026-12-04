"""HTTP 入参模型：管理员建号、成员启停、重置口令。"""

from pydantic import BaseModel, ConfigDict, StrictBool

from pyknora.contracts.enums import Role
from pyknora.contracts.identity import MemberView
from pyknora.modules.identity.accounts.schemas import DisplayName, NewPassword, Username


class CreateWorkspaceUserInput(BaseModel):
    """管理员直接在工作区里建一个账号（无需审核，建好即可登录）。"""

    model_config = ConfigDict(extra="forbid")

    username: Username
    display_name: DisplayName = None
    password: NewPassword
    role: Role


class MemberAccessInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 严格布尔："false" 这样的字符串不能被悄悄转成 True。
    enabled: StrictBool


class ResetPasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_password: NewPassword


class WorkspaceMemberView(MemberView):
    enabled: bool
