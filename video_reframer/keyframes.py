import math
from fractions import Fraction
from typing import Sequence

from video_reframer.exceptions import CropValidationError
from video_reframer.models import KEYFRAME_INTERPOLATIONS, CropKeyframe
from video_reframer.validators import anchor_position, fit_dimensions


def _number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _axis_values(keyframes: Sequence[CropKeyframe], axis: str) -> list[float]:
    if axis == "zoom":
        return [keyframe.zoom for keyframe in keyframes]
    return [keyframe.x if axis == "x" else keyframe.y for keyframe in keyframes]


def keyframe_zoom(keyframes: Sequence[CropKeyframe], time: float) -> float:
    return _value_at(keyframes, "zoom", time, rounded=False)


def has_zoom(keyframes: Sequence[CropKeyframe]) -> bool:
    return any(keyframe.zoom != 1.0 for keyframe in keyframes)


def keyframe_output_size(
    keyframes: Sequence[CropKeyframe],
    base_width: int,
    base_height: int,
    frame_width: int,
    frame_height: int,
) -> tuple[int, int]:
    minimum_zoom = min(keyframe.zoom for keyframe in keyframes)
    return fit_dimensions(
        Fraction(base_width, base_height),
        min(math.floor(base_width / minimum_zoom), frame_width),
        min(math.floor(base_height / minimum_zoom), frame_height),
    )


def keyframe_window(
    keyframes: Sequence[CropKeyframe],
    time: float,
    base_width: int,
    base_height: int,
) -> tuple[int, int, int, int]:
    zoom = keyframe_zoom(keyframes, time)
    x, y = keyframe_position(keyframes, time)
    return x, y, round(base_width / zoom), round(base_height / zoom)


def _ratio(elapsed: float, span: float, interpolation: str) -> float:
    ratio = min(1.0, max(0.0, elapsed / span))
    if interpolation == "ease":
        return ratio * ratio * (3 - 2 * ratio)
    return ratio


def _value_at(
    keyframes: Sequence[CropKeyframe], axis: str, time: float, rounded: bool = True
) -> float:
    values = _axis_values(keyframes, axis)
    if time < keyframes[0].time:
        return values[0]
    for index in range(len(keyframes) - 1):
        start, end = keyframes[index], keyframes[index + 1]
        if time >= end.time:
            continue
        if start.interpolation == "hold":
            return values[index]
        ratio = _ratio(time - start.time, end.time - start.time, start.interpolation)
        value = values[index] + (values[index + 1] - values[index]) * ratio
        return round(value) if rounded else value
    return values[-1]


def keyframe_position(
    keyframes: Sequence[CropKeyframe], time: float
) -> tuple[int, int]:
    return (
        int(_value_at(keyframes, "x", time)),
        int(_value_at(keyframes, "y", time)),
    )


def validate_keyframe_mappings(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or len(value) < 2:
        raise CropValidationError(
            "Keyframes must be an array of at least two positions."
        )
    previous: float | None = None
    for mapping in value:
        if not isinstance(mapping, dict) or any(
            not isinstance(key, str) for key in mapping
        ):
            raise CropValidationError("Each keyframe must be a JSON object.")
        unknown = set(mapping) - {
            "time",
            "x",
            "y",
            "position",
            "interpolation",
            "zoom",
        }
        if unknown:
            raise CropValidationError(
                f"Unknown keyframe option(s): {', '.join(sorted(unknown))}."
            )
        if "time" not in mapping:
            raise CropValidationError("Each keyframe must set a time.")
        time = mapping["time"]
        if (
            isinstance(time, bool)
            or not isinstance(time, (int, float))
            or not math.isfinite(time)
            or time < 0
        ):
            raise CropValidationError(
                "Keyframe time must be a finite, non-negative number of seconds."
            )
        if previous is not None and float(time) <= previous:
            raise CropValidationError(
                f"Keyframe times must increase; {float(time):g}s does not follow "
                f"{previous:g}s."
            )
        previous = float(time)
        has_coordinates = "x" in mapping or "y" in mapping
        if has_coordinates == ("position" in mapping):
            raise CropValidationError(
                "Each keyframe must set either x and y, or position."
            )
        if has_coordinates:
            if "x" not in mapping or "y" not in mapping:
                raise CropValidationError("Keyframe x and y must both be set.")
            if any(
                isinstance(mapping[key], bool)
                or not isinstance(mapping[key], int)
                or mapping[key] < 0
                for key in ("x", "y")
            ):
                raise CropValidationError(
                    "Keyframe x and y must be non-negative integers."
                )
        if (
            "interpolation" in mapping
            and mapping["interpolation"] not in KEYFRAME_INTERPOLATIONS
        ):
            raise CropValidationError(
                f"Keyframe interpolation must be one of: "
                f"{', '.join(KEYFRAME_INTERPOLATIONS)}."
            )
        if "zoom" in mapping:
            zoom = mapping["zoom"]
            if (
                isinstance(zoom, bool)
                or not isinstance(zoom, (int, float))
                or not math.isfinite(zoom)
                or zoom <= 0
            ):
                raise CropValidationError(
                    "Keyframe zoom must be a number greater than zero."
                )
    return value


def keyframes_from_mappings(
    mappings: Sequence[dict[str, object]],
    frame_width: int,
    frame_height: int,
    crop_width: int,
    crop_height: int,
    default_interpolation: str = "linear",
) -> tuple[CropKeyframe, ...]:
    resolved: list[CropKeyframe] = []
    for mapping in mappings:
        zoom = float(mapping.get("zoom", 1.0))
        if "position" in mapping:
            x, y = anchor_position(
                frame_width,
                frame_height,
                round(crop_width / zoom),
                round(crop_height / zoom),
                str(mapping["position"]),
            )
        else:
            x, y = int(mapping["x"]), int(mapping["y"])
        resolved.append(
            CropKeyframe(
                time=float(mapping["time"]),
                x=x,
                y=y,
                interpolation=str(
                    mapping.get("interpolation") or default_interpolation
                ),
                zoom=zoom,
            )
        )
    return tuple(resolved)


def keyframe_expression(
    keyframes: Sequence[CropKeyframe],
    axis: str,
    time_offset: float = 0.0,
    clock: str = "t",
) -> str:
    values = _axis_values(keyframes, axis)
    clock = clock if not time_offset else f"({clock}+{_number(time_offset)})"
    expression = _number(values[-1])
    for index in range(len(keyframes) - 2, -1, -1):
        start, end = keyframes[index], keyframes[index + 1]
        begin, finish = values[index], values[index + 1]
        if start.interpolation == "hold" or begin == finish:
            segment = _number(begin)
        else:
            ratio = (
                f"(({clock}-{_number(start.time)})"
                f"/{_number(end.time - start.time)})"
            )
            if start.interpolation == "ease":
                ratio = f"({ratio}*{ratio}*(3-2*{ratio}))"
            segment = f"({_number(begin)}+({_number(finish - begin)})*{ratio})"
        expression = (
            f"if(lt({clock},{_number(end.time)}),{segment},{expression})"
        )
    return (
        f"if(lt({clock},{_number(keyframes[0].time)}),"
        f"{_number(values[0])},{expression})"
    )
