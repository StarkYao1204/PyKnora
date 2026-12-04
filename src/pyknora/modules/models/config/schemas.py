"""Public metadata for workspace chat model selection."""

import uuid

from pydantic import BaseModel


class ChatModelOption(BaseModel):
    model_config_id: uuid.UUID
    model_name: str
    provider: str
    active: bool
