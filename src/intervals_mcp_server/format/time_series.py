"""Pydantic model for Intervals.icu activity series data."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


MetricName = Literal["watts", "cadence", "heartrate"]


class MetricStats(BaseModel):
    avg: float | None = None
    max: float | None = None
    min: float | None = None
    null_count: int = 0


class TimeSeries(BaseModel):
    activity_id: str
    sample_rate_hz: float = Field(
        default=1.0, description="Number of returned blocks per second"
    )
    sample_count: int = Field(description="Number of samples in each returned list")
    included_metrics: list[MetricName] = Field(
        description="Metrics included in this response"
    )
    summary: dict[MetricName, MetricStats] = Field(
        default_factory=dict,
        description="Pre-computed summary stats keyed by metric name",
    )

    # Always present as the shared x-axis
    time_s: list[int] = Field(
        description=(
            "Elapsed seconds from activity start at the start of each block; "
            "index i aligns across all returned lists"
        )
    )
    block_durations_s: list[int] = Field(
        description=(
            "Timeline duration covered by each block in seconds; the final block "
            "may be shorter than the requested block size"
        )
    )

    # Optional metric lists (only populated when requested)
    watts: list[float | None] | None = Field(
        default=None,
        description="Average power in watts per block; null when no values are available",
    )
    cadence: list[float | None] | None = Field(
        default=None, description="Average pedaling cadence in RPM per block"
    )
    heartrate: list[float | None] | None = Field(
        default=None, description="Average heart rate in BPM per block"
    )

    @model_validator(mode="after")
    def check_lengths(self) -> "TimeSeries":
        n = len(self.time_s)
        if len(self.block_durations_s) != n:
            raise ValueError(
                f"block_durations_s length ({len(self.block_durations_s)}) != time_s ({n})"
            )
        for name in ("watts", "cadence", "heartrate"):
            series = getattr(self, name)
            if series is not None and len(series) != n:
                raise ValueError(f"{name} length ({len(series)}) != time_s ({n})")
        return self