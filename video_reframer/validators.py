import math
import re
from fractions import Fraction
from pathlib import Path
from typing import Sequence

from video_reframer.exceptions import CropValidationError
from video_reframer.models import CropKeyframe, CropRegion

_ASPECT_RATIO_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*$")
_CROP_POSITIONS = {
    "center",
    "top",
    "bottom",
    "left",
    "right",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
}


def parse_aspect_ratio(value: str | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        ratio = value
    elif isinstance(value, str):
        match = _ASPECT_RATIO_PATTERN.fullmatch(value)
        try:
            if match:
                ratio = Fraction(match.group(1)) / Fraction(match.group(2))
            else:
                ratio = Fraction(value.strip())
        except (ValueError, ZeroDivisionError) as error:
            raise CropValidationError(
                f"Invalid aspect ratio {value!r}; use a value such as 16:9."
            ) from error
    else:
        raise CropValidationError("Aspect ratio must be a string or Fraction.")

    if ratio <= 0:
        raise CropValidationError("Aspect ratio must be greater than zero.")
    return ratio


def fit_dimensions(
    target_ratio: Fraction,
    max_width: int,
    max_height: int,
    alignment: int = 2,
) -> tuple[int, int]:
    numerator, denominator = target_ratio.numerator, target_ratio.denominator
    step = math.lcm(
        alignment // math.gcd(alignment, numerator),
        alignment // math.gcd(alignment, denominator),
    )
    units = min(max_width // numerator, max_height // denominator)
    units -= units % step
    if units >= step:
        return numerator * units, denominator * units

    width, height = max_width, max_height
    if Fraction(width, height) > target_ratio:
        width = math.floor(height * target_ratio)
    else:
        height = math.floor(width / target_ratio)
    return width - width % alignment, height - height % alignment


def calculate_center_crop(
    frame_width: int,
    frame_height: int,
    aspect_ratio: str | Fraction,
    sample_aspect_ratio: Fraction = Fraction(1, 1),
    alignment: int = 2,
    position: str = "center",
) -> CropRegion:
    if frame_width <= 0 or frame_height <= 0:
        raise CropValidationError("Frame dimensions must be greater than zero.")
    if sample_aspect_ratio <= 0:
        raise CropValidationError("Sample aspect ratio must be greater than zero.")
    if alignment <= 0:
        raise CropValidationError("Crop alignment must be greater than zero.")
    if position not in _CROP_POSITIONS:
        raise CropValidationError(
            f"Invalid crop position {position!r}; choose from "
            f"{', '.join(sorted(_CROP_POSITIONS))}."
        )

    target_ratio = parse_aspect_ratio(aspect_ratio)
    target_pixel_ratio = target_ratio / sample_aspect_ratio
    crop_width, crop_height = fit_dimensions(
        target_pixel_ratio, frame_width, frame_height, alignment
    )
    if crop_width <= 0 or crop_height <= 0:
        raise CropValidationError(
            "The requested aspect ratio is too small for the source frame."
        )

    x, y = anchor_position(
        frame_width, frame_height, crop_width, crop_height, position, alignment
    )
    return CropRegion(x=x, y=y, width=crop_width, height=crop_height)


def anchor_position(
    frame_width: int,
    frame_height: int,
    crop_width: int,
    crop_height: int,
    position: str = "center",
    alignment: int = 2,
) -> tuple[int, int]:
    if position not in _CROP_POSITIONS:
        raise CropValidationError(
            f"Invalid crop position {position!r}; choose from "
            f"{', '.join(sorted(_CROP_POSITIONS))}."
        )
    horizontal_space = frame_width - crop_width
    vertical_space = frame_height - crop_height
    if horizontal_space < 0 or vertical_space < 0:
        raise CropValidationError(
            f"Crop size {crop_width}x{crop_height} does not fit inside frame "
            f"{frame_width}x{frame_height}."
        )
    if position in {"left", "top-left", "bottom-left"}:
        x = 0
    elif position in {"right", "top-right", "bottom-right"}:
        x = horizontal_space
    else:
        x = (horizontal_space // 2)
        x -= x % alignment

    if position in {"top", "top-left", "top-right"}:
        y = 0
    elif position in {"bottom", "bottom-left", "bottom-right"}:
        y = vertical_space
    else:
        y = (vertical_space // 2)
        y -= y % alignment
    return x, y


def validate_keyframes(
    keyframes: Sequence[CropKeyframe],
    crop_width: int,
    crop_height: int,
    frame_width: int,
    frame_height: int,
    duration: float = 0.0,
) -> None:
    if len(keyframes) < 2:
        raise CropValidationError(
            "Provide at least two crop keyframes; a single position is a static "
            "crop that --region already covers."
        )
    maximum_x = frame_width - crop_width
    maximum_y = frame_height - crop_height
    if maximum_x < 0 or maximum_y < 0:
        raise CropValidationError(
            f"Crop size {crop_width}x{crop_height} does not fit inside frame "
            f"{frame_width}x{frame_height}."
        )
    previous: CropKeyframe | None = None
    for keyframe in keyframes:
        if previous is not None and keyframe.time <= previous.time:
            raise CropValidationError(
                f"Keyframe times must increase; {keyframe.time:g}s does not follow "
                f"{previous.time:g}s."
            )
        if duration > 0 and keyframe.time > duration:
            raise CropValidationError(
                f"Keyframe time {keyframe.time:g}s exceeds the video duration "
                f"({duration:.3f}s)."
            )
        window_width = round(crop_width / keyframe.zoom)
        window_height = round(crop_height / keyframe.zoom)
        if window_width < 2 or window_height < 2:
            raise CropValidationError(
                f"Keyframe at {keyframe.time:g}s zooms to "
                f"{window_width}x{window_height}, which is too small to encode."
            )
        if window_width > frame_width or window_height > frame_height:
            raise CropValidationError(
                f"Keyframe at {keyframe.time:g}s zooms out to "
                f"{window_width}x{window_height}, which is larger than frame "
                f"{frame_width}x{frame_height}."
            )
        keyframe_maximum_x = frame_width - window_width
        keyframe_maximum_y = frame_height - window_height
        if keyframe.x > keyframe_maximum_x:
            raise CropValidationError(
                f"Keyframe at {keyframe.time:g}s sets x={keyframe.x}, but a "
                f"{window_width}px wide crop can start at x={keyframe_maximum_x} "
                "at most."
            )
        if keyframe.y > keyframe_maximum_y:
            raise CropValidationError(
                f"Keyframe at {keyframe.time:g}s sets y={keyframe.y}, but a "
                f"{window_height}px tall crop can start at y={keyframe_maximum_y} "
                "at most."
            )
        previous = keyframe


def region_from_percentages(
    frame_width: int,
    frame_height: int,
    x_percent: float,
    y_percent: float,
    width_percent: float,
    height_percent: float,
) -> CropRegion:
    percentages = (x_percent, y_percent, width_percent, height_percent)
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
        or value > 100
        for value in percentages
    ):
        raise CropValidationError(
            "Crop percentages must be finite numbers between 0 and 100."
        )
    if width_percent == 0 or height_percent == 0:
        raise CropValidationError(
            "Crop width and height percentages must be greater than zero."
        )
    if frame_width <= 0 or frame_height <= 0:
        raise CropValidationError("Frame dimensions must be greater than zero.")

    def to_pixels(percent: float, dimension: int) -> int:
        return math.floor(dimension * percent / 100 + 0.5)

    return CropRegion(
        x=to_pixels(x_percent, frame_width),
        y=to_pixels(y_percent, frame_height),
        width=to_pixels(width_percent, frame_width),
        height=to_pixels(height_percent, frame_height),
    )


def validate_region(region: CropRegion, frame_width: int, frame_height: int) -> None:
    if region.x + region.width > frame_width:
        raise CropValidationError(
            f"Crop region x={region.x}, y={region.y}, width={region.width}, "
            f"height={region.height} exceeds frame {frame_width}x{frame_height}: "
            f"at x={region.x}, the maximum crop width is "
            f"{max(0, frame_width - region.x)} pixels."
        )
    if region.y + region.height > frame_height:
        raise CropValidationError(
            f"Crop region x={region.x}, y={region.y}, width={region.width}, "
            f"height={region.height} exceeds frame {frame_width}x{frame_height}: "
            f"at y={region.y}, the maximum crop height is "
            f"{max(0, frame_height - region.y)} pixels."
        )


def validate_paths(
    input_path: str | Path,
    output_path: str | Path,
    *,
    require_output_parent: bool = True,
) -> tuple[Path, Path]:
    source = Path(input_path).expanduser().resolve()
    destination = Path(output_path).expanduser().resolve()
    if not source.exists():
        raise CropValidationError(f"Input file does not exist: {source}")
    if not source.is_file():
        raise CropValidationError(f"Input path is not a file: {source}")
    if source == destination:
        raise CropValidationError("Input and output paths must be different.")
    if destination.parent.exists() and not destination.parent.is_dir():
        raise CropValidationError(
            f"Output directory is not a directory: {destination.parent}"
        )
    if require_output_parent and not destination.parent.exists():
        raise CropValidationError(
            f"Output directory does not exist: {destination.parent}"
        )
    if not destination.parent.exists():
        existing_parent = destination.parent
        while not existing_parent.exists() and existing_parent != existing_parent.parent:
            existing_parent = existing_parent.parent
        if not existing_parent.is_dir():
            raise CropValidationError(
                f"Output directory cannot be created because "
                f"{existing_parent} is not a directory."
            )
    return source, destination
