"""Pydantic model for Intervals.icu event data."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class Event(BaseModel):
    """Event response with common fields and any additional API fields preserved."""

    model_config = ConfigDict(extra="allow")

    id: str | int | None = None
    start_date_local: str | None = None
    end_date_local: str | None = None
    category: str | None = None
    name: str | None = None
    description: str | None = None
    type: str | None = None
    moving_time: int | None = None
    distance: int | float | None = None
    workout_doc: dict[str, Any] | None = None
    workout: dict[str, Any] | None = None
    race: bool | None = None
    priority: int | str | None = None
    result: dict[str, Any] | None = None
    calendar: dict[str, Any] | None = None
