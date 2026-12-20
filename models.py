from typing import Literal

from pydantic import BaseModel, Field


class ScenarioInput(BaseModel):
    scenario: str = Field(default="Custom Scenario", max_length=80)
    fog_intensity: int = Field(default=40, ge=0, le=100)
    visibility: int = Field(default=500, ge=50, le=2000)
    train_speed: int = Field(default=55, ge=0, le=150)
    train_delay: int = Field(
        default=5,
        ge=0,
        le=180,
        description="Additional simulated delay in minutes.",
    )
    delay_train_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        description="Train to receive the additional delay; null applies it to all trains.",
    )
    priority_train_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        description=(
            "Optional high-priority train protected from incoming simulated "
            "delay propagation."
        ),
    )
    platform_available: bool = True
    weather_condition: Literal["CLEAR", "MIST", "FOGGY", "HEAVY_FOG", "RAIN"] = "MIST"
    track_condition: Literal["NORMAL", "DAMP", "RESTRICTED"] = "NORMAL"


class DigitalTwinTickInput(BaseModel):
    ticks: int = Field(default=1, ge=1, le=120)


class DigitalTwinSpeedInput(BaseModel):
    speed: Literal[0.5, 1.0, 2.0, 5.0]


class DigitalTwinEnvironmentInput(BaseModel):
    condition: Literal["NORMAL", "MODERATE_FOG", "DENSE_FOG", "EXTREME_FOG"] | None = None
    visibility_m: int | None = Field(default=None, ge=50, le=2000)


class DigitalTwinDelayInput(BaseModel):
    train_id: str = Field(min_length=1, max_length=40)
    delay_minutes: int = Field(ge=1, le=180)
