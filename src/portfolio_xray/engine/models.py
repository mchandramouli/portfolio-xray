"""Request bodies for the write endpoints. Extra fields are refused."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContactBody(_Body):
    contact: str = Field(max_length=300)


class PurgeBody(_Body):
    overrides: bool = False


class KeyBody(_Body):
    key: str = Field(max_length=200)


class AccountName(_Body):
    name: str = Field(max_length=200)


class AccountType(_Body):
    account_type: str = Field(max_length=40)


class FileName(_Body):
    name: str = Field(max_length=200)


class ClassifyBody(_Body):
    symbol: str | None = Field(default=None, max_length=40)
    cusip: str | None = Field(default=None, max_length=20)
    description: str | None = Field(default=None, max_length=300)
    proxy: str | None = Field(default=None, max_length=20)
    rows: list[dict] | None = None
    status: str = "confirmed"


class CloseBody(_Body):
    on: str | None = Field(default=None, max_length=10)


class ImportBody(_Body):
    path: str = Field(max_length=1000)
    as_of: str | None = Field(default=None, max_length=10)
    account_name: str | None = Field(default=None, max_length=200)
    force: bool = False


class FilterBody(_Body):
    name: str = Field(max_length=120)
    accounts: list[str] = Field(default_factory=list, max_length=200)
    account_types: list[str] = Field(default_factory=list, max_length=20)
    institutions: list[str] = Field(default_factory=list, max_length=50)


class PersonBody(_Body):
    birth_year: int = Field(ge=1900, le=2200)
    retire_year: int = Field(ge=1900, le=2200)
    plan_to_age: int = Field(default=95, ge=1, le=130)
    ss_cents: int = Field(default=0, ge=0, le=10**12)
    ss_start_age: int = Field(default=67, ge=1, le=130)


class ScenarioBody(_Body):
    key: str = Field(max_length=40)
    age: int = Field(ge=0, le=130)


class PlanBody(_Body):
    people: list[PersonBody] = Field(min_length=1, max_length=2)
    savings_cents: int = Field(default=0, ge=0, le=10**13)
    withdrawal_cents: int | None = Field(default=None, ge=0, le=10**13)
    withdrawal_percent: float | None = Field(default=None, ge=0, le=100)
    sliders: dict[str, float] = Field(default_factory=dict, max_length=4)
    filter: str | None = Field(default=None, max_length=200)
    from_plan: str | None = Field(default=None, max_length=200)
    scenario: ScenarioBody | None = None


class PlanSaveBody(_Body):
    name: str = Field(max_length=200)
    plan: PlanBody
