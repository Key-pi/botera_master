"""Schemas of the owner's Salon tab in the Mini App (`/api/app/v1/salon/...`)."""

from __future__ import annotations

from ninja import Field, Schema


class SalonMemberOut(Schema):
    name: str
    role_name: str
    joined: bool = Field(description="The member linked their Telegram through the invitation")


class SalonMasterOut(Schema):
    id: str
    name: str
    description: str
    sort_order: int
    is_active: bool
    is_default: bool = Field(description="The salon's first calendar; it stays active")
    upcoming_count: int = Field(description="Requested or confirmed bookings ahead")
    member: SalonMemberOut | None = None


class SalonMasterIn(Schema):
    name: str = Field(max_length=255)
    description: str = Field(default="", max_length=500)


class SalonMasterUpdateIn(Schema):
    name: str = Field(max_length=255)
    description: str = Field(default="", max_length=500)
    sort_order: int = Field(ge=0)
    is_active: bool


class MasterServiceTermOut(Schema):
    service_id: str
    name: str
    category_name: str
    service_active: bool
    catalog_price_amount: int
    catalog_duration_minutes: int
    currency: str
    is_offered: bool
    price_amount: int | None = Field(default=None, description="Own price; null: the catalog's")
    duration_minutes: int | None = Field(default=None, description="Own duration; null: catalog")


class MasterServiceTermIn(Schema):
    service_id: str
    is_offered: bool
    price_amount: int | None = Field(default=None, ge=0)
    duration_minutes: int | None = Field(default=None, gt=0)


class MasterServicesIn(Schema):
    terms: list[MasterServiceTermIn] = Field(max_length=500)


class SalonInviteOut(Schema):
    url: str
    expires_at: str
    member_name: str


class SalonCategoryOut(Schema):
    id: str
    name: str
    sort_order: int
    is_active: bool


class SalonCategoryIn(Schema):
    name: str = Field(max_length=255)
    sort_order: int = Field(default=0, ge=0)
    is_active: bool = True


class SalonServiceOut(Schema):
    id: str
    category_id: str
    category_name: str
    name: str
    description: str
    price_amount: int
    currency: str
    duration_minutes: int
    sort_order: int
    is_active: bool


class SalonServiceIn(Schema):
    category_id: str
    name: str = Field(max_length=255)
    description: str = Field(default="", max_length=2000)
    price_amount: int = Field(ge=0)
    duration_minutes: int = Field(gt=0)
    sort_order: int = Field(default=0, ge=0)
    is_active: bool = True


class SalonCatalogOut(Schema):
    categories: list[SalonCategoryOut]
    services: list[SalonServiceOut]
