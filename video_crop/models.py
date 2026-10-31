from dataclasses import dataclass
from fractions import Fraction

from video_crop.exceptions import CropValidationError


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
class CropProgress:
    elapsed_seconds: float
    duration_seconds: float
    percentage: float
    speed: str | None = None
