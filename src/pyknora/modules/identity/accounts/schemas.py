"""HTTP 输入模型：口令变更、自助注册、验证码建管理员、审核。"""

from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, SecretStr, StringConstraints

from pyknora.modules.identity.accounts.repository import normalize_username

# 口令策略：15–64 个字符。自助注册、管理员建号、运维命令建号共用同一策略。
NewPassword = Annotated[SecretStr, Field(min_length=15, max_length=64)]


def _normalize_if_string(value: object) -> object:
    return normalize_username(value) if isinstance(value, str) else value


# 用户名：3–64 个字符，字母、数字、下划线、点、横线或中文；入库前规范化（去空白、转小写）。
Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=64, pattern=r"^[\w.\-\u4e00-\u9fff]+$"
    ),
    BeforeValidator(_normalize_if_string),
]

DisplayName = (
    Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)] | None
)


class ChangePasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: SecretStr
    new_password: NewPassword


class RegisterInput(BaseModel):
    """自助注册。"""

    model_config = ConfigDict(extra="forbid")

    username: Username
    password: NewPassword
    display_name: DisplayName = None


class RegisterAdminInput(BaseModel):
    """验证码建管理员：验证码来自部署配置 ADMIN_REGISTER_CODE。"""

    model_config = ConfigDict(extra="forbid")

    username: Username
    password: NewPassword
    display_name: DisplayName = None
    workspace_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    admin_code: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class RejectRegistrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
