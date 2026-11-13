import json
import os
import re
import tempfile
from pathlib import Path
from typing import TypeAlias

from video_reframer.exceptions import CropValidationError, VideoCropError
from video_reframer.keyframes import validate_keyframe_mappings
from video_reframer.models import KEYFRAME_INTERPOLATIONS
from video_reframer.profiles import ENCODING_PROFILES
from video_reframer.validators import parse_aspect_ratio

ConfigValue: TypeAlias = (
    str
    | int
    | float
    | list[int]
    | list[list[int]]
    | list[str]
    | list[dict[str, object]]
    | None
)
_CONFIG_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_POSITIONS = {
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
_SETTINGS = {
    "aspect_ratio",
    "region",
    "region_percent",
    "resize",
    "position",
    "start_time",
    "end_time",
    "duration",
    "video_codec",
    "audio_codec",
    "encoding_profile",
    "crf",
    "preset",
    "flip",
    "rotate",
    "log_file",
    "keyframes",
    "keyframe_interpolation",
}


class ConfigError(VideoCropError):
    """Raised when a saved configuration cannot be read or validated."""


def configuration_directory() -> Path:
    override = os.environ.get("VIDEO_REFRAMER_CONFIG_HOME")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "video-reframer" / "configs"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(xdg_config).expanduser() if xdg_config else Path.home() / ".config"
    return base_path / "video-reframer" / "configs"


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not _CONFIG_NAME.fullmatch(name):
        raise ConfigError(
            "Configuration names must start with a letter or number and contain "
            "only letters, numbers, '.', '_' or '-' (up to 64 characters)."
        )
    return name


def _validate_time(key: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"Configuration {key} must be a number of seconds.")
    if not 0 <= value < float("inf"):
        raise ConfigError(f"Configuration {key} must be finite and non-negative.")


def _validate_regions(key: str, value: object, *, percentages: bool) -> None:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"Configuration {key} must be a non-empty array.")
    rows = value if all(isinstance(item, list) for item in value) else [value]
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            raise ConfigError(
                f"Each configured {key} must contain x, y, width, and height."
            )
        if percentages:
            if any(
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not 0 <= item <= 100
                for item in row
            ):
                raise ConfigError(
                    "Configured percentage coordinates must be numbers from 0 to 100."
                )
            if row[0] + row[2] > 100 or row[1] + row[3] > 100:
                raise ConfigError(
                    "Configured percentage crop regions must fit within 100%."
                )
        elif any(isinstance(item, bool) or not isinstance(item, int) for item in row):
            raise ConfigError("Configured pixel crop values must be integers.")
        elif row[0] < 0 or row[1] < 0 or row[2] <= 0 or row[3] <= 0:
            raise ConfigError(
                "Configured pixel coordinates must be non-negative and dimensions "
                "must be positive."
            )


def _validate_keyframes(value: object) -> None:
    try:
        keyframes = validate_keyframe_mappings(value)
    except CropValidationError as error:
        raise ConfigError(f"Configuration keyframes: {error}") from error
    for keyframe in keyframes:
        if "position" in keyframe and keyframe["position"] not in _POSITIONS:
            raise ConfigError(
                "Configured keyframe position is not a supported crop anchor."
            )


def validate_configuration(settings: object) -> dict[str, ConfigValue]:
    if not isinstance(settings, dict) or any(
        not isinstance(key, str) for key in settings
    ):
        raise ConfigError("Configuration settings must be a JSON object.")
    unknown = set(settings) - _SETTINGS
    if unknown:
        raise ConfigError(
            f"Unknown configuration setting(s): {', '.join(sorted(unknown))}."
        )
    result: dict[str, ConfigValue] = dict(settings)
    crop_keys = {"aspect_ratio", "region", "region_percent"} & set(result)
    if len(crop_keys) > 1:
        raise ConfigError(
            "A configuration can define only one of aspect_ratio, region, "
            "or region_percent."
        )
    if "aspect_ratio" in result:
        ratio = result["aspect_ratio"]
        if not isinstance(ratio, str):
            raise ConfigError("Configuration aspect_ratio must be a string.")
        try:
            parse_aspect_ratio(ratio)
        except ValueError as error:
            raise ConfigError(f"Invalid configured aspect_ratio: {error}") from error
    for key in ("region", "region_percent"):
        if key in result:
            _validate_regions(key, result[key], percentages=key == "region_percent")
    if "resize" in result:
        resize = result["resize"]
        if (
            not isinstance(resize, list)
            or len(resize) != 2
            or any(
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
                for value in resize
            )
        ):
            raise ConfigError("Configuration resize must contain positive integers.")
    if "position" in result and (
        not isinstance(result["position"], str)
        or result["position"] not in _POSITIONS
    ):
        raise ConfigError("Configuration position is not a supported crop anchor.")
    if "position" in result and "aspect_ratio" not in result:
        raise ConfigError("Configuration position requires an aspect_ratio crop.")
    for key in ("start_time", "end_time"):
        if key in result:
            _validate_time(key, result[key])
    if (
        "start_time" in result
        and "end_time" in result
        and result["start_time"] >= result["end_time"]
    ):
        raise ConfigError("Configuration end_time must be greater than start_time.")
    if "duration" in result:
        if "start_time" in result or "end_time" in result:
            raise ConfigError(
                "Configuration duration cannot be combined with start_time or end_time."
            )
        duration = result["duration"]
        if not isinstance(duration, str) or duration.count(":") != 1:
            raise ConfigError("Configuration duration must use START:END format.")
        try:
            start_text, end_text = duration.split(":")
            start, end = float(start_text), float(end_text)
        except ValueError as error:
            raise ConfigError(
                "Configuration duration must use numeric START:END values."
            ) from error
        if (
            not 0 <= start < float("inf")
            or not 0 <= end < float("inf")
            or end <= start
        ):
            raise ConfigError(
                "Configuration duration must have finite bounds with end > start."
            )
    for key in ("video_codec", "audio_codec", "preset", "log_file"):
        if key in result and (
            not isinstance(result[key], str)
            or not result[key].strip()
            or (key == "preset" and result[key].startswith("-"))
        ):
            raise ConfigError(f"Configuration {key} must be a non-empty string.")
    if "encoding_profile" in result and (
        not isinstance(result["encoding_profile"], str)
        or result["encoding_profile"] not in ENCODING_PROFILES
    ):
        raise ConfigError(
            f"Configuration encoding_profile must be one of: "
            f"{', '.join(ENCODING_PROFILES)}."
        )
    if "crf" in result and (
        isinstance(result["crf"], bool)
        or not isinstance(result["crf"], int)
        or not 0 <= result["crf"] <= 51
    ):
        raise ConfigError("Configuration CRF must be an integer from 0 to 51.")
    if "flip" in result and (
        not isinstance(result["flip"], list)
        or any(
            not isinstance(item, str) or item not in {"horizontal", "vertical"}
            for item in result["flip"]
        )
        or len(set(result["flip"])) != len(result["flip"])
    ):
        raise ConfigError(
            "Configuration flip must contain unique horizontal/vertical directions."
        )
    if "rotate" in result and (
        isinstance(result["rotate"], bool)
        or not isinstance(result["rotate"], int)
        or result["rotate"] not in {0, 90, 180, 270}
    ):
        raise ConfigError("Configuration rotate must be 0, 90, 180, or 270.")
    if "keyframes" in result:
        _validate_keyframes(result["keyframes"])
    if "keyframe_interpolation" in result and (
        not isinstance(result["keyframe_interpolation"], str)
        or result["keyframe_interpolation"] not in KEYFRAME_INTERPOLATIONS
    ):
        raise ConfigError(
            f"Configuration keyframe_interpolation must be one of: "
            f"{', '.join(KEYFRAME_INTERPOLATIONS)}."
        )
    return result


def _configuration_path(name: str) -> Path:
    return configuration_directory() / f"{_validate_name(name)}.json"


def list_configurations() -> list[str]:
    directory = configuration_directory()
    if not directory.exists():
        return []
    try:
        return sorted(
            path.stem
            for path in directory.glob("*.json")
            if path.is_file() and _CONFIG_NAME.fullmatch(path.stem)
        )
    except OSError as error:
        raise ConfigError(f"Could not list configurations: {error}") from error


def load_configuration(name: str) -> dict[str, ConfigValue]:
    path = _configuration_path(name)
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigError(f"Configuration {name!r} does not exist.") from error
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigError(f"Could not read configuration {name!r}: {error}") from error
    return validate_configuration(settings)


def save_configuration(name: str, settings: object, *, overwrite: bool = False) -> Path:
    path = _configuration_path(name)
    validated = validate_configuration(settings)
    if path.exists() and not overwrite:
        raise ConfigError(
            f"Configuration {name!r} already exists. Use --force to replace it."
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.stem}-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            json.dump(validated, temporary, indent=2)
            temporary.write("\n")
            temporary_path = Path(temporary.name)
        temporary_path.replace(path)
    except OSError as error:
        raise ConfigError(f"Could not save configuration {name!r}: {error}") from error
    return path


def delete_configuration(name: str) -> None:
    path = _configuration_path(name)
    try:
        path.unlink()
    except FileNotFoundError as error:
        raise ConfigError(f"Configuration {name!r} does not exist.") from error
    except OSError as error:
        raise ConfigError(f"Could not delete configuration {name!r}: {error}") from error
