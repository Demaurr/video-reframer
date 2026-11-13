import json
import math
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from video_reframer._process import NO_WINDOW
from video_reframer.exceptions import FFmpegNotFoundError, ProbeError
from video_reframer.models import VideoInfo


def _fraction(value: str | None, default: Fraction) -> Fraction:
    if not value or value in {"N/A", "0:1", "0/0"}:
        return default
    try:
        result = Fraction(value.replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return default
    return result if result > 0 else default


def _rotation(stream: dict[str, Any]) -> int:
    rotation: float | None = None
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            try:
                rotation = float(side_data["rotation"])
            except (TypeError, ValueError) as error:
                raise ProbeError("Video contains invalid rotation metadata.") from error
            break
    if rotation is None:
        try:
            rotation = float(stream.get("tags", {}).get("rotate", 0))
        except (TypeError, ValueError) as error:
            raise ProbeError("Video contains invalid rotation metadata.") from error

    if not math.isfinite(rotation):
        raise ProbeError("Video contains invalid rotation metadata.")
    nearest_right_angle = round(rotation / 90) * 90
    if not math.isclose(rotation, nearest_right_angle, abs_tol=1e-3):
        raise ProbeError(
            f"Video rotation of {rotation:g} degrees is not a right angle; "
            "crop coordinates cannot be mapped reliably."
        )
    return nearest_right_angle % 360


def probe_video(input_path: str | Path, ffprobe_path: str = "ffprobe") -> VideoInfo:
    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise ProbeError(f"Input file does not exist: {path}")
    if not path.is_file():
        raise ProbeError(f"Input path is not a file: {path}")

    if shutil.which(ffprobe_path) is None:
        raise FFmpegNotFoundError(
            f"FFprobe executable {ffprobe_path!r} was not found. Install FFmpeg "
            "and ensure ffprobe is on PATH."
        )
    command = [
        ffprobe_path,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            creationflags=NO_WINDOW,
        )
    except OSError as error:
        raise ProbeError(f"Could not run FFprobe: {error}") from error
    if result.returncode:
        detail = result.stderr.strip() or "FFprobe returned an unknown error."
        raise ProbeError(f"Could not inspect {path}: {detail}")

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ProbeError(f"FFprobe returned invalid metadata for {path}.") from error

    streams = data.get("streams", [])
    video_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "video"), None
    )
    if video_stream is None:
        raise ProbeError(f"No video stream was found in {path}.")

    coded_width = int(video_stream.get("width", 0))
    coded_height = int(video_stream.get("height", 0))
    if coded_width <= 0 or coded_height <= 0:
        raise ProbeError(f"Video stream in {path} has invalid dimensions.")

    rotation = _rotation(video_stream)
    swaps_dimensions = rotation in {90, 270}
    width, height = (
        (coded_height, coded_width) if swaps_dimensions else (coded_width, coded_height)
    )
    sample_aspect_ratio = _fraction(
        video_stream.get("sample_aspect_ratio"), Fraction(1, 1)
    )
    if swaps_dimensions:
        sample_aspect_ratio = 1 / sample_aspect_ratio

    audio_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"), None
    )
    duration_value = data.get("format", {}).get("duration")
    if duration_value is None:
        duration_value = video_stream.get("duration", 0)
    try:
        duration = float(duration_value)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration < 0:
        raise ProbeError(f"Video stream in {path} has an invalid duration.")

    frame_rate = _fraction(video_stream.get("avg_frame_rate"), Fraction(0, 1))
    if frame_rate == 0:
        frame_rate = _fraction(video_stream.get("r_frame_rate"), Fraction(0, 1))

    return VideoInfo(
        path=str(path),
        width=width,
        height=height,
        coded_width=coded_width,
        coded_height=coded_height,
        duration=duration,
        frame_rate=frame_rate,
        video_codec=video_stream.get("codec_name", "unknown"),
        audio_codec=audio_stream.get("codec_name") if audio_stream else None,
        sample_aspect_ratio=sample_aspect_ratio,
        rotation=rotation,
    )
