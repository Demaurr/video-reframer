import math
import shutil
import subprocess
import os
import tempfile
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Callable, Sequence

from video_reframer._process import NO_WINDOW
from video_reframer.cancellation import CancelToken
from video_reframer.exceptions import (
    CropValidationError,
    FFmpegNotFoundError,
    OperationCancelledError,
    ProcessingError,
)
from video_reframer.keyframes import (
    has_zoom,
    keyframe_expression,
    keyframe_output_size,
    keyframe_window,
)
from video_reframer.models import (
    CropKeyframe,
    CropPlan,
    CropProgress,
    CropRegion,
    CropRequest,
    VideoInfo,
)
from video_reframer.probe import probe_video
from video_reframer.profiles import encoding_profile_settings
from video_reframer.validators import (
    calculate_center_crop,
    parse_aspect_ratio,
    validate_keyframes,
    validate_paths,
    validate_region,
)

_SUBSAMPLED_CODECS = {"libx264", "libx265", "h264", "hevc"}


def _validate_time_values(start_time: float | None, end_time: float | None) -> None:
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
    if start_time is not None and end_time is not None and start_time >= end_time:
        raise CropValidationError("End time must be greater than start time.")


def _time_interval(
    info: VideoInfo, start_time: float | None, end_time: float | None
) -> tuple[float, float, bool, float]:
    _validate_time_values(start_time, end_time)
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
    duration = effective_end - effective_start if trim_requested else info.duration
    return effective_start, effective_end, trim_requested, duration


def _flip_directions(flip: str | Sequence[str]) -> tuple[str, ...]:
    return (flip,) if isinstance(flip, str) else tuple(flip)


def _zooming_filters(plan: CropPlan, time_offset: float) -> list[str]:
    info = plan.source_info
    base = plan.base_region
    if base is None:
        raise CropValidationError("Zooming keyframes need a base crop window.")
    window_width, window_height = keyframe_output_size(
        plan.keyframes, base.width, base.height, info.width, info.height
    )

    frame_x = keyframe_expression(plan.keyframes, "x", time_offset, "t")
    frame_y = keyframe_expression(plan.keyframes, "y", time_offset, "t")
    anchor_x = f"min({info.width - window_width},max(0,{frame_x}))"
    anchor_y = f"min({info.height - window_height},max(0,{frame_y}))"

    inner_x = keyframe_expression(plan.keyframes, "x", time_offset, "it")
    inner_y = keyframe_expression(plan.keyframes, "y", time_offset, "it")
    inner_zoom = keyframe_expression(plan.keyframes, "zoom", time_offset, "it")
    inner_anchor_x = f"min({info.width - window_width},max(0,{inner_x}))"
    inner_anchor_y = f"min({info.height - window_height},max(0,{inner_y}))"
    zoom = f"max(1,({inner_zoom})*{window_width}/{base.width})"
    rate = f"{info.frame_rate.numerator}/{info.frame_rate.denominator}"

    return [
        f"crop=w={window_width}:h={window_height}"
        f":x='{anchor_x}':y='{anchor_y}':exact=1",
        f"zoompan=z='{zoom}'"
        f":x='({inner_x})-({inner_anchor_x})'"
        f":y='({inner_y})-({inner_anchor_y})'"
        f":d=1:s={window_width}x{window_height}:fps={rate}",
    ]


class VideoCropper:
    def __init__(
        self, ffmpeg_path: str = "ffmpeg", ffprobe_path: str = "ffprobe"
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path

    def probe(self, input_path: str | Path) -> VideoInfo:
        return probe_video(input_path, self.ffprobe_path)

    def plan(
        self,
        input_path: str | Path,
        output_path: str | Path,
        request: CropRequest,
        *,
        overwrite: bool = False,
        allow_missing_output_directory: bool = False,
    ) -> CropPlan:
        source, destination = validate_paths(
            input_path,
            output_path,
            require_output_parent=not allow_missing_output_directory,
        )
        if destination.exists() and not overwrite:
            raise CropValidationError(
                f"Output file already exists: {destination}. Pass overwrite=True "
                "to replace it."
            )
        if not request.video_codec.strip():
            raise CropValidationError("Video codec cannot be empty.")
        if not request.audio_codec.strip():
            raise CropValidationError("Audio codec cannot be empty.")
        profile_crf, profile_preset = encoding_profile_settings(
            request.encoding_profile
        )
        crf = request.crf if request.crf is not None else profile_crf
        preset = request.preset if request.preset is not None else profile_preset
        if not isinstance(preset, str) or not preset.strip() or preset.startswith("-"):
            raise CropValidationError("Preset must be a non-empty preset name.")
        if (
            isinstance(crf, bool)
            or not isinstance(crf, int)
            or not 0 <= crf <= 51
        ):
            raise CropValidationError("CRF must be an integer between 0 and 51.")
        if request.resize is not None and (
            len(request.resize) != 2
            or any(
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
                for value in request.resize
            )
        ):
            raise CropValidationError(
                "Resize dimensions must be positive integers (width, height)."
            )
        if not isinstance(request.flip, tuple) or any(
            not isinstance(direction, str)
            or direction not in {"horizontal", "vertical"}
            for direction in request.flip
        ):
            raise CropValidationError(
                "Flip must contain 'horizontal' and/or 'vertical'."
            )
        if len(set(request.flip)) != len(request.flip):
            raise CropValidationError("Flip directions cannot be repeated.")
        if (
            isinstance(request.rotate, bool)
            or not isinstance(request.rotate, int)
            or request.rotate not in {0, 90, 180, 270}
        ):
            raise CropValidationError("Rotation must be 0, 90, 180, or 270 degrees.")
        if shutil.which(self.ffmpeg_path) is None:
            raise FFmpegNotFoundError(
                f"FFmpeg executable {self.ffmpeg_path!r} was not found. Install "
                "FFmpeg and ensure ffmpeg is on PATH."
            )

        info = self.probe(source)
        effective_start, effective_end, _, duration = _time_interval(
            info, request.start_time, request.end_time
        )
        if request.region is None:
            if request.aspect_ratio is None:
                raise CropValidationError(
                    "Provide exactly one of a crop region or an aspect ratio."
                )
            region = calculate_center_crop(
                info.width,
                info.height,
                parse_aspect_ratio(request.aspect_ratio),
                info.sample_aspect_ratio,
                position=request.position,
            )
        elif request.position != "center":
            raise CropValidationError(
                "Crop position anchors can only be used with an aspect ratio."
            )
        else:
            region = request.region
        base_region = region
        window_width, window_height = region.width, region.height
        if request.keyframes:
            validate_keyframes(
                request.keyframes,
                base_region.width,
                base_region.height,
                info.width,
                info.height,
                info.duration,
            )
            start_x, start_y, start_width, start_height = keyframe_window(
                request.keyframes,
                effective_start,
                base_region.width,
                base_region.height,
            )
            region = CropRegion(
                x=start_x,
                y=start_y,
                width=start_width,
                height=start_height,
            )
            window_width, window_height = keyframe_output_size(
                request.keyframes,
                base_region.width,
                base_region.height,
                info.width,
                info.height,
            )
            if has_zoom(request.keyframes) and info.frame_rate <= 0:
                raise CropValidationError(
                    "Zooming keyframes need a known source frame rate, but it "
                    f"could not be read from {source}."
                )
        validate_region(region, info.width, info.height)

        if request.rotate in {90, 270}:
            rotated_dimensions = (window_height, window_width)
        else:
            rotated_dimensions = (window_width, window_height)
        output_width, output_height = request.resize or rotated_dimensions
        if request.video_codec in _SUBSAMPLED_CODECS and (
            output_width % 2 or output_height % 2
        ):
            raise CropValidationError(
                f"{request.video_codec} with yuv420p requires even output dimensions; "
                f"got {output_width}x{output_height}. Choose an even-sized crop "
                "or resize target."
            )

        return CropPlan(
            input_path=source,
            output_path=destination,
            source_info=info,
            region=region,
            output_width=output_width,
            output_height=output_height,
            start_time=effective_start,
            end_time=effective_end,
            duration_seconds=duration,
            video_codec=request.video_codec,
            audio_codec=request.audio_codec,
            crf=crf,
            preset=preset,
            encoding_profile=request.encoding_profile,
            flip=request.flip,
            rotate=request.rotate,
            keyframes=request.keyframes,
            base_region=base_region,
        )

    def crop(
        self,
        input_path: str | Path,
        output_path: str | Path,
        region: CropRegion | None = None,
        *,
        aspect_ratio: str | Fraction | None = None,
        resize: tuple[int, int] | None = None,
        video_codec: str = "libx264",
        crf: int | None = None,
        preset: str | None = None,
        encoding_profile: str = "balanced",
        audio_codec: str = "copy",
        overwrite: bool = False,
        progress_callback: Callable[[CropProgress], None] | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        position: str = "center",
        flip: str | Sequence[str] = (),
        rotate: int = 0,
        keyframes: Sequence[CropKeyframe] = (),
        cancel_token: CancelToken | None = None,
    ) -> Path:
        if cancel_token is not None and cancel_token.cancelled:
            raise OperationCancelledError("Crop cancelled before it started.")
        plan = self.plan(
            input_path,
            output_path,
            CropRequest(
                region=region,
                aspect_ratio=aspect_ratio,
                resize=resize,
                video_codec=video_codec,
                crf=crf,
                preset=preset,
                encoding_profile=encoding_profile,
                audio_codec=audio_codec,
                start_time=start_time,
                end_time=end_time,
                position=position,
                flip=_flip_directions(flip),
                rotate=rotate,
                keyframes=tuple(keyframes),
            ),
            overwrite=overwrite,
        )
        source = plan.input_path
        destination = plan.output_path
        region = plan.region
        video_codec = plan.video_codec
        crf = plan.crf
        preset = plan.preset
        audio_codec = plan.audio_codec
        effective_start = plan.start_time
        progress_duration = plan.duration_seconds
        trim_requested = start_time is not None or end_time is not None

        if plan.keyframes and has_zoom(plan.keyframes):
            filters = _zooming_filters(plan, effective_start)
        elif plan.keyframes:
            filters = [
                f"crop=w={region.width}:h={region.height}"
                f":x='{keyframe_expression(plan.keyframes, 'x', effective_start)}'"
                f":y='{keyframe_expression(plan.keyframes, 'y', effective_start)}'"
                ":exact=1"
            ]
        else:
            filters = [
                f"crop={region.width}:{region.height}:{region.x}:{region.y}:exact=1"
            ]
        filters.extend(
            "hflip" if direction == "horizontal" else "vflip"
            for direction in plan.flip
        )
        if plan.rotate == 90:
            filters.append("transpose=clock")
        elif plan.rotate == 180:
            filters.extend(("hflip", "vflip"))
        elif plan.rotate == 270:
            filters.append("transpose=cclock")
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
        # Encode into a hidden temporary file beside the destination and move it
        # into place only on success, so a cancel, crash or failure can never
        # touch an existing output (even with overwrite=True).
        temporary = destination.with_name(
            f".{destination.stem}.{uuid.uuid4().hex[:8]}.part{destination.suffix}"
        )
        command[command.index(str(destination))] = str(temporary)
        command[command.index("-y" if overwrite else "-n")] = "-y"

        def run_ffmpeg() -> None:
            if progress_callback is None and cancel_token is None:
                try:
                    result = subprocess.run(
                        command,
                        capture_output=True,
                        text=True,
                        check=False,
                        creationflags=NO_WINDOW,
                    )
                except OSError as error:
                    raise ProcessingError(f"Could not run FFmpeg: {error}") from error
                if result.returncode:
                    detail = result.stderr.strip() or "FFmpeg returned an unknown error."
                    raise ProcessingError(
                        f"FFmpeg could not create {destination}: {detail}"
                    )
                return

            def report(progress: CropProgress) -> None:
                if progress_callback is not None:
                    progress_callback(progress)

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
                        creationflags=NO_WINDOW,
                    )
                except OSError as error:
                    raise ProcessingError(f"Could not run FFmpeg: {error}") from error

                def stop_process() -> None:
                    try:
                        process.terminate()
                    except OSError:
                        pass

                if cancel_token is not None:
                    cancel_token.add_callback(stop_process)
                elapsed_seconds = 0.0
                speed: str | None = None
                progress_values: dict[str, str] = {}
                try:
                    report(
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
                        report(
                            CropProgress(
                                elapsed_seconds=elapsed_seconds,
                                duration_seconds=progress_duration,
                                percentage=percentage,
                                speed=speed,
                            )
                        )
                        progress_values.clear()
                    return_code = process.wait()
                except BaseException:
                    stop_process()
                    process.wait()
                    raise
                finally:
                    if cancel_token is not None:
                        cancel_token.remove_callback(stop_process)
                    if process.poll() is None:
                        process.terminate()
                        process.wait()
                    if process.stdout is not None:
                        process.stdout.close()

                if cancel_token is not None and cancel_token.cancelled:
                    raise OperationCancelledError(f"Crop cancelled: {destination}")
                if return_code:
                    error_file.seek(0)
                    detail = error_file.read().strip() or "FFmpeg returned an unknown error."
                    raise ProcessingError(
                        f"FFmpeg could not create {destination}: {detail}"
                    )
                report(
                    CropProgress(
                        elapsed_seconds=progress_duration,
                        duration_seconds=progress_duration,
                        percentage=100.0,
                        speed=speed,
                    )
                )
            return

        try:
            run_ffmpeg()
            if not overwrite and destination.exists():
                raise ProcessingError(
                    f"Output file already exists: {destination}. "
                    "Pass overwrite=True to replace it."
                )
            try:
                os.replace(temporary, destination)
            except OSError as error:
                raise ProcessingError(
                    f"Could not write {destination}: {error}"
                ) from error
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return destination

    def crop_many(
        self,
        input_path: str | Path,
        output_dir: str | Path,
        regions: Sequence[CropRegion | CropRequest],
        *,
        output_prefix: str | None = None,
        output_extension: str = ".mp4",
        resize: tuple[int, int] | None = None,
        video_codec: str = "libx264",
        crf: int | None = None,
        preset: str | None = None,
        encoding_profile: str = "balanced",
        audio_codec: str = "copy",
        overwrite: bool = False,
        progress_callback: Callable[[CropProgress], None] | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        flip: str | Sequence[str] = (),
        rotate: int = 0,
        cancel_token: CancelToken | None = None,
    ) -> list[Path]:
        if not regions:
            raise CropValidationError("Provide at least one crop region.")
        if not output_extension.startswith(".") or any(
            separator in output_extension for separator in ("/", "\\")
        ):
            raise CropValidationError(
                "Output extension must be a file extension such as '.mp4'."
            )
        if output_prefix is not None and (
            not output_prefix.strip()
            or Path(output_prefix).name != output_prefix
            or output_prefix in {".", ".."}
        ):
            raise CropValidationError("Output prefix must be a file name.")

        source = Path(input_path).expanduser().resolve()
        if not source.exists() or not source.is_file():
            raise CropValidationError(f"Input file does not exist: {source}")
        directory = Path(output_dir).expanduser().resolve()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise CropValidationError(
                f"Could not create output directory {directory}: {error}"
            ) from error
        if not directory.is_dir():
            raise CropValidationError(f"Output path is not a directory: {directory}")

        prefix = output_prefix or source.stem
        outputs = [
            directory / f"{prefix}_crop_{index:02d}{output_extension}"
            for index in range(1, len(regions) + 1)
        ]
        for output in outputs:
            validate_paths(source, output)
        if not overwrite:
            existing = [path for path in outputs if path.exists()]
            if existing:
                raise CropValidationError(
                    "Output file already exists: "
                    f"{existing[0]}. Pass overwrite=True to replace it."
                )

        requests: list[CropRequest] = []
        for item in regions:
            request = (
                item
                if isinstance(item, CropRequest)
                else CropRequest(
                    region=item,
                    resize=resize,
                    video_codec=video_codec,
                    crf=crf,
                    preset=preset,
                    encoding_profile=encoding_profile,
                    audio_codec=audio_codec,
                    start_time=start_time,
                    end_time=end_time,
                    flip=_flip_directions(flip),
                    rotate=rotate,
                )
            )
            requests.append(request)
        plans = [
            self.plan(source, output, request, overwrite=overwrite)
            for output, request in zip(outputs, requests)
        ]
        durations = [plan.duration_seconds for plan in plans]

        total_duration = sum(durations)

        def report_progress(output_index: int, progress: CropProgress) -> None:
            if progress_callback is None:
                return
            elapsed = sum(durations[:output_index]) + progress.elapsed_seconds
            percentage = (
                min(100.0, elapsed / total_duration * 100)
                if total_duration > 0
                else 0.0
            )
            progress_callback(
                CropProgress(
                    elapsed_seconds=elapsed,
                    duration_seconds=total_duration,
                    percentage=percentage,
                    speed=progress.speed,
                )
            )

        for index, (request, output) in enumerate(zip(requests, outputs)):
            if cancel_token is not None and cancel_token.cancelled:
                raise OperationCancelledError(
                    f"Cancelled after {index} of {len(outputs)} outputs."
                )
            output_progress_callback = None
            if progress_callback is not None:
                output_progress_callback = (
                    lambda progress, output_index=index: report_progress(
                        output_index, progress
                    )
                )
            self.crop(
                source,
                output,
                request.region,
                aspect_ratio=request.aspect_ratio,
                resize=request.resize,
                video_codec=request.video_codec,
                crf=request.crf,
                preset=request.preset,
                encoding_profile=request.encoding_profile,
                audio_codec=request.audio_codec,
                overwrite=overwrite,
                start_time=request.start_time,
                end_time=request.end_time,
                position=request.position,
                flip=request.flip,
                rotate=request.rotate,
                keyframes=request.keyframes,
                progress_callback=output_progress_callback,
                cancel_token=cancel_token,
            )
        return outputs
