import math
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Callable

from video_crop.exceptions import (
    CropValidationError,
    FFmpegNotFoundError,
    ProcessingError,
)
from video_crop.models import CropProgress, CropRegion, VideoInfo
from video_crop.probe import probe_video
from video_crop.validators import (
    calculate_center_crop,
    parse_aspect_ratio,
    validate_paths,
    validate_region,
)

_SUBSAMPLED_CODECS = {"libx264", "libx265", "h264", "hevc"}


class VideoCropper:
    def __init__(
        self, ffmpeg_path: str = "ffmpeg", ffprobe_path: str = "ffprobe"
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path

    def probe(self, input_path: str | Path) -> VideoInfo:
        return probe_video(input_path, self.ffprobe_path)

    def crop(
        self,
        input_path: str | Path,
        output_path: str | Path,
        region: CropRegion | None = None,
        *,
        aspect_ratio: str | Fraction | None = None,
        resize: tuple[int, int] | None = None,
        video_codec: str = "libx264",
        crf: int = 18,
        preset: str = "medium",
        audio_codec: str = "copy",
        overwrite: bool = False,
        progress_callback: Callable[[CropProgress], None] | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        position: str = "center",
    ) -> Path:
        if (region is None) == (aspect_ratio is None):
            raise CropValidationError(
                "Provide exactly one of a crop region or an aspect ratio."
            )
        if not video_codec.strip():
            raise CropValidationError("Video codec cannot be empty.")
        if not audio_codec.strip():
            raise CropValidationError("Audio codec cannot be empty.")
        if not preset.strip() or preset.startswith("-"):
            raise CropValidationError("Preset must be a non-empty preset name.")
        if isinstance(crf, bool) or not isinstance(crf, int) or not 0 <= crf <= 51:
            raise CropValidationError("CRF must be an integer between 0 and 51.")
        if resize is not None:
            if (
                len(resize) != 2
                or any(
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or value <= 0
                    for value in resize
                )
            ):
                raise CropValidationError(
                    "Resize dimensions must be positive integers (width, height)."
                )
        for label, value in (("Start time", start_time), ("End time", end_time)):
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise CropValidationError(
                    f"{label} must be a finite, non-negative number of seconds."
                )
        if (
            start_time is not None
            and end_time is not None
            and start_time >= end_time
        ):
            raise CropValidationError("End time must be greater than start time.")

        source, destination = validate_paths(input_path, output_path)
        if destination.exists() and not overwrite:
            raise CropValidationError(
                f"Output file already exists: {destination}. Pass overwrite=True "
                "to replace it."
            )
        if shutil.which(self.ffmpeg_path) is None:
            raise FFmpegNotFoundError(
                f"FFmpeg executable {self.ffmpeg_path!r} was not found. Install "
                "FFmpeg and ensure ffmpeg is on PATH."
            )

        info = self.probe(source)
        trim_requested = start_time is not None or end_time is not None
        effective_start = float(start_time or 0)
        effective_end = float(end_time) if end_time is not None else info.duration
        if trim_requested:
            if info.duration <= 0:
                raise CropValidationError(
                    "Cannot trim the video because its duration could not be determined."
                )
            if effective_start >= info.duration:
                raise CropValidationError(
                    f"Start time {effective_start:g}s must be before the video "
                    f"duration ({info.duration:.3f}s)."
                )
            if end_time is not None and effective_end > info.duration:
                raise CropValidationError(
                    f"End time {effective_end:g}s exceeds the video duration "
                    f"({info.duration:.3f}s)."
                )
            if effective_end <= effective_start:
                raise CropValidationError("End time must be greater than start time.")
        progress_duration = (
            effective_end - effective_start if trim_requested else info.duration
        )
        if region is None:
            if aspect_ratio is None:
                raise CropValidationError(
                    "Provide exactly one of a crop region or an aspect ratio."
                )
            region = calculate_center_crop(
                info.width,
                info.height,
                parse_aspect_ratio(aspect_ratio),
                info.sample_aspect_ratio,
                position=position,
            )
        elif position != "center":
            raise CropValidationError(
                "Crop position anchors can only be used with an aspect ratio."
            )
        validate_region(region, info.width, info.height)

        output_width, output_height = resize or (region.width, region.height)
        if video_codec in _SUBSAMPLED_CODECS and (
            output_width % 2 or output_height % 2
        ):
            raise CropValidationError(
                f"{video_codec} with yuv420p requires even output dimensions; "
                f"got {output_width}x{output_height}. Choose an even-sized crop "
                "or resize target."
            )

        filters = [
            f"crop={region.width}:{region.height}:{region.x}:{region.y}:exact=1"
        ]
        if resize is not None:
            filters.append(f"scale={resize[0]}:{resize[1]}:flags=lanczos")
            filters.append("setsar=1")

        command = [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-progress",
            "pipe:1",
            "-nostats",
            "-y" if overwrite else "-n",
        ]
        if effective_start > 0:
            command.extend(["-ss", f"{effective_start:.9f}"])
        command.extend(["-i", str(source)])
        if trim_requested:
            command.extend(["-t", f"{progress_duration:.9f}"])
        command.extend(
            [
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-vf",
                ",".join(filters),
                "-c:v",
                video_codec,
                "-crf",
                str(crf),
                "-preset",
                preset,
                "-c:a",
                audio_codec,
                "-map_metadata",
                "0",
                "-map_chapters",
                "0",
                str(destination),
            ]
        )
        if progress_callback is None:
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, check=False
                )
            except OSError as error:
                raise ProcessingError(f"Could not run FFmpeg: {error}") from error
            if result.returncode:
                detail = result.stderr.strip() or "FFmpeg returned an unknown error."
                raise ProcessingError(
                    f"FFmpeg could not create {destination}: {detail}"
                )
            return destination

        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as error_file:
            try:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=error_file,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
            except OSError as error:
                raise ProcessingError(f"Could not run FFmpeg: {error}") from error

            elapsed_seconds = 0.0
            speed: str | None = None
            progress_values: dict[str, str] = {}
            try:
                progress_callback(
                    CropProgress(
                        elapsed_seconds=0.0,
                        duration_seconds=progress_duration,
                        percentage=0.0,
                    )
                )
                if process.stdout is None:
                    raise ProcessingError("Could not read FFmpeg progress output.")
                for line in process.stdout:
                    key, separator, value = line.strip().partition("=")
                    if not separator:
                        continue
                    progress_values[key] = value
                    if key == "speed":
                        speed = value if value != "N/A" else None
                    if key != "progress":
                        continue

                    timestamp = progress_values.get("out_time_us")
                    if timestamp is None:
                        timestamp = progress_values.get("out_time_ms")
                    if timestamp is not None:
                        try:
                            elapsed_seconds = max(0.0, int(timestamp) / 1_000_000)
                        except ValueError:
                            pass
                    if progress_duration > 0:
                        percentage = min(
                            99.9, elapsed_seconds / progress_duration * 100
                        )
                    else:
                        percentage = 0.0
                    progress_callback(
                        CropProgress(
                            elapsed_seconds=elapsed_seconds,
                            duration_seconds=progress_duration,
                            percentage=percentage,
                            speed=speed,
                        )
                    )
                    progress_values.clear()
                return_code = process.wait()
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait()
                if process.stdout is not None:
                    process.stdout.close()

            if return_code:
                error_file.seek(0)
                detail = error_file.read().strip() or "FFmpeg returned an unknown error."
                raise ProcessingError(
                    f"FFmpeg could not create {destination}: {detail}"
                )
            progress_callback(
                CropProgress(
                    elapsed_seconds=progress_duration,
                    duration_seconds=progress_duration,
                    percentage=100.0,
                    speed=speed,
                )
            )
        return destination
