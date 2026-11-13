import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from video_reframer.exceptions import CropValidationError

KEYFRAME_INTERPOLATIONS = ("linear", "hold", "ease")


@dataclass(frozen=True)
class CropRegion:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        values = (self.x, self.y, self.width, self.height)
        if any(isinstance(value, bool) or not isinstance(value, int) for value in values):
            raise CropValidationError("Crop coordinates and dimensions must be integers.")
        if self.x < 0 or self.y < 0:
            raise CropValidationError("Crop coordinates cannot be negative.")
        if self.width <= 0 or self.height <= 0:
            raise CropValidationError("Crop width and height must be greater than zero.")


@dataclass(frozen=True)
class CropKeyframe:
    time: float
    x: int
    y: int
    interpolation: str = "linear"
    zoom: float = 1.0

    def __post_init__(self) -> None:
        if (
            isinstance(self.time, bool)
            or not isinstance(self.time, (int, float))
            or not math.isfinite(self.time)
            or self.time < 0
        ):
            raise CropValidationError(
                "Keyframe time must be a finite, non-negative number of seconds."
            )
        if (
            isinstance(self.zoom, bool)
            or not isinstance(self.zoom, (int, float))
            or not math.isfinite(self.zoom)
            or self.zoom <= 0
        ):
            raise CropValidationError(
                "Keyframe zoom must be a finite number greater than zero; "
                "1 is the base window and 2 is twice as close."
            )
        if any(isinstance(value, bool) or not isinstance(value, int) for value in (self.x, self.y)):
            raise CropValidationError("Keyframe coordinates must be integers.")
        if self.x < 0 or self.y < 0:
            raise CropValidationError("Keyframe coordinates cannot be negative.")
        if self.interpolation not in KEYFRAME_INTERPOLATIONS:
            raise CropValidationError(
                f"Invalid keyframe interpolation {self.interpolation!r}; choose from "
                f"{', '.join(KEYFRAME_INTERPOLATIONS)}."
            )


@dataclass(frozen=True)
class CropRequest:
    region: CropRegion | None = None
    aspect_ratio: str | Fraction | None = None
    resize: tuple[int, int] | None = None
    video_codec: str = "libx264"
    crf: int | None = None
    preset: str | None = None
    encoding_profile: str = "balanced"
    audio_codec: str = "copy"
    start_time: float | None = None
    end_time: float | None = None
    position: str = "center"
    flip: tuple[str, ...] = ()
    rotate: int = 0
    keyframes: tuple[CropKeyframe, ...] = ()

    def __post_init__(self) -> None:
        if (self.region is None) == (self.aspect_ratio is None):
            raise CropValidationError(
                "Provide exactly one of a crop region or an aspect ratio."
            )
        if not isinstance(self.keyframes, tuple) or any(
            not isinstance(keyframe, CropKeyframe) for keyframe in self.keyframes
        ):
            raise CropValidationError("Keyframes must be a tuple of CropKeyframe values.")


@dataclass(frozen=True)
class VideoInfo:
    path: str
    width: int
    height: int
    coded_width: int
    coded_height: int
    duration: float
    frame_rate: Fraction
    video_codec: str
    audio_codec: str | None
    sample_aspect_ratio: Fraction
    rotation: int

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None

    @property
    def display_aspect_ratio(self) -> Fraction:
        return Fraction(self.width, self.height) * self.sample_aspect_ratio


@dataclass(frozen=True)
class CropPlan:
    input_path: Path
    output_path: Path
    source_info: VideoInfo
    region: CropRegion
    output_width: int
    output_height: int
    start_time: float
    end_time: float
    duration_seconds: float
    video_codec: str
    audio_codec: str
    crf: int
    preset: str
    encoding_profile: str
    flip: tuple[str, ...]
    rotate: int
    keyframes: tuple[CropKeyframe, ...] = ()
    base_region: CropRegion | None = None


@dataclass(frozen=True)
class CropProgress:
    elapsed_seconds: float
    duration_seconds: float
    percentage: float
    speed: str | None = None
