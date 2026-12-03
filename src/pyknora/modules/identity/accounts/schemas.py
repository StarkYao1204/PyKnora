"""HTTP input models for password changes."""

from typing import Annotated

from pydantic import BaseModel, Field, SecretStr

NewPassword = Annotated[SecretStr, Field(min_length=15, max_length=64)]


class ChangePasswordInput(BaseModel):
    current_password: SecretStr
    new_password: NewPassword
