"""Request and response bodies of the App API (they also shape the OpenAPI schema)."""

from __future__ import annotations

from ninja import Field, Schema


class ErrorOut(Schema):
    code: str
    message: str
    fields: dict = Field(default_factory=dict)


class TelegramLoginIn(Schema):
    bot_id: int = Field(gt=0, description="Telegram id of the partner bot the Mini App runs in.")
    init_data: str = Field(min_length=1, max_length=4096, description="Telegram.WebApp.initData")


class PartnerOut(Schema):
    name: str
    timezone: str
    language: str
    currency: str


class ClientOut(Schema):
    display_name: str
    language: str
    has_phone: bool
    missing_booking_fields: list[str]


class MeOut(Schema):
    roles: list[str]
    language: str
    partner: PartnerOut
    client: ClientOut | None = None


class TelegramLoginOut(MeOut):
    token: str
    expires_in: int = Field(description="Seconds until the token expires.")
