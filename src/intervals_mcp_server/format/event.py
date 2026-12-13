"""Pydantic model for Intervals.icu event data."""

from typing import Any

from pydantic import BaseModel, ConfigDict, SerializerFunctionWrapHandler, model_serializer


class Event(BaseModel):
    """Selected event response fields used by the get_event tool."""

    model_config = ConfigDict(extra="ignore")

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
    zone_times: list[int | dict[str, Any]] | None = None
    icu_training_load: int | float | None = None
    icu_atl: int | float | None = None
    icu_ctl: int | float | None = None
    ss_p_max: int | float | None = None
    ss_w_prime: int | float | None = None
    ss_cp: int | float | None = None
    calendar_id: int | None = None
    uid: str | None = None
    athlete_id: str | None = None
    updated: str | None = None
    created_by_id: str | None = None
    training_availability: str | None = None
    icu_intensity: int | float | None = None
    strain_score: int | float | None = None

    @model_serializer(mode="wrap")
    def serialize_unset_fields(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        serialized = handler(self)
        return {
            field_name: value
            for field_name, value in serialized.items()
            if field_name in self.model_fields_set
        }
