import argparse
import json
import math
import sys
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from typing import Sequence

from video_crop.engine import VideoCropper
from video_crop.exceptions import CropValidationError, VideoCropError
from video_crop.models import CropProgress, CropRegion, VideoInfo
from video_crop.validators import (
    calculate_center_crop,
    parse_aspect_ratio,
    region_from_percentages,
)


def _resize_value(value: str) -> tuple[int, int]:
    try:
        width, height = value.lower().split("x", maxsplit=1)
        dimensions = int(width), int(height)
    except (ValueError, TypeError) as error:
        raise argparse.ArgumentTypeError(
            "resize must use WIDTHxHEIGHT, for example 1080x1080."
        ) from error
    if dimensions[0] <= 0 or dimensions[1] <= 0:
        raise argparse.ArgumentTypeError("resize dimensions must be positive.")
    return dimensions


def _aspect_value(value: str) -> Fraction:
    try:
        return parse_aspect_ratio(value)
    except CropValidationError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _time_value(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "time must be a number of seconds."
        ) from error
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError(
            "time must be a finite, non-negative number of seconds."
        )
    return seconds


def _duration_value(value: str) -> tuple[float, float]:
    parts = value.split(":")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(
            "duration must be START_SECONDS:END_SECONDS, for example 2:4."
        )
    start_time = _time_value(parts[0])
    end_time = _time_value(parts[1])
    if end_time <= start_time:
        raise argparse.ArgumentTypeError(
            "duration end time must be greater than its start time."
        )
    return start_time, end_time


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="video-crop",
        description="Crop a video frame while preserving its duration and audio.",
    )
    parser.add_argument("input", type=Path, help="input video path")
    parser.add_argument("-o", "--output", type=Path, help="output video path")
    parser.add_argument(
        "--info",
        action="store_true",
        help="print video metadata as JSON instead of cropping",
    )
    crop = parser.add_mutually_exclusive_group()
    crop.add_argument(
        "--aspect-ratio",
        type=_aspect_value,
        help="crop to a ratio such as 16:9, 9:16, 1:1, or 4:3",
    )
    crop.add_argument(
        "--region",
        nargs=4,
        type=int,
        metavar=("X", "Y", "WIDTH", "HEIGHT"),
        help="crop rectangle in display-oriented frame pixels",
    )
    crop.add_argument(
        "--region-percent",
        nargs=4,
        type=float,
        metavar=("X", "Y", "WIDTH", "HEIGHT"),
        help="crop rectangle as percentages of frame width/height (0-100)",
    )
    parser.add_argument("--resize", type=_resize_value, metavar="WIDTHxHEIGHT")
    parser.add_argument(
        "--position",
        choices=(
            "center",
            "top",
            "bottom",
            "left",
            "right",
            "top-left",
            "top-right",
            "bottom-left",
            "bottom-right",
        ),
        help="anchor for an aspect-ratio crop (default: center)",
    )
    parser.add_argument(
        "--start-time",
        type=_time_value,
        metavar="SECONDS",
        help="start time for the output interval (default: start of video)",
    )
    parser.add_argument(
        "--end-time",
        type=_time_value,
        metavar="SECONDS",
        help="end time for the output interval (default: end of video)",
    )
    parser.add_argument(
        "--duration",
        type=_duration_value,
        metavar="START_SECONDS:END_SECONDS",
        help=(
            "set both interval bounds, for example 2:4; overrides "
            "--start-time and --end-time"
        ),
    )
    parser.add_argument("--video-codec", default="libx264")
    parser.add_argument("--audio-codec", default="copy")
    parser.add_argument("--crf", type=int, default=18)
    parser.add_argument("--preset", default="medium")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace the output if it already exists",
    )
    return parser


def _metadata_json(info: VideoInfo) -> str:
    data = asdict(info)
    data["frame_rate"] = str(data["frame_rate"])
    data["sample_aspect_ratio"] = str(data["sample_aspect_ratio"])
    return json.dumps(data, indent=2)


def _format_file_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{size} B"
        value /= 1000
    return f"{value:.1f} TB"


def _format_timestamp(seconds: float) -> str:
    whole_seconds = max(0, int(seconds))
    hours, remainder = divmod(whole_seconds, 3600)
    minutes, seconds_part = divmod(remainder, 60)
    tenths = int((seconds - whole_seconds) * 10)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds_part:02}.{tenths}"
    return f"{minutes:02}:{seconds_part:02}.{tenths}"


def _print_progress(progress: CropProgress) -> None:
    duration = (
        _format_timestamp(progress.duration_seconds)
        if progress.duration_seconds > 0
        else "unknown"
    )
    speed = f" | speed {progress.speed}" if progress.speed else ""
    line = (
        f"Progress: {progress.percentage:5.1f}% | "
        f"{_format_timestamp(progress.elapsed_seconds)} / {duration}{speed}"
    )
    print(line, end="\n" if progress.percentage >= 100 else "\r", file=sys.stderr, flush=True)


def _print_result(
    source: Path,
    output: Path,
    source_info: VideoInfo,
    output_info: VideoInfo,
    region: CropRegion,
    start_time: float | None = None,
    end_time: float | None = None,
) -> None:
    retained_area = (
        region.width * region.height / (source_info.width * source_info.height) * 100
    )
    audio = output_info.audio_codec or "none"
    print("Crop completed successfully")
    print(
        f"Input: {source} ({source_info.width}x{source_info.height}, "
        f"{source_info.duration:.2f} s)"
    )
    print(
        f"Crop: x={region.x}, y={region.y}, width={region.width}, "
        f"height={region.height} ({retained_area:.1f}% of the original frame)"
    )
    if start_time is not None or end_time is not None:
        start_label = _format_timestamp(start_time or 0)
        end_label = (
            _format_timestamp(end_time)
            if end_time is not None
            else _format_timestamp(source_info.duration)
        )
        print(f"Interval: {start_label} to {end_label}")
    print(
        f"Output: {output} ({output_info.width}x{output_info.height}, "
        f"video: {output_info.video_codec}, audio: {audio}, "
        f"{output_info.duration:.2f} s, {_format_file_size(output.stat().st_size)})"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    cropper = VideoCropper()

    try:
        if args.info:
            print(_metadata_json(cropper.probe(args.input)))
            return 0
        if args.output is None:
            parser.error("--output is required unless --info is used.")
        if (
            args.region is None
            and args.region_percent is None
            and args.aspect_ratio is None
        ):
            parser.error(
                "provide --region, --region-percent, or --aspect-ratio."
            )
        if args.position is not None and args.aspect_ratio is None:
            parser.error("--position can only be used with --aspect-ratio.")

        source_info = cropper.probe(args.input)
        region = CropRegion(*args.region) if args.region is not None else None
        if args.region_percent is not None:
            region = region_from_percentages(
                source_info.width,
                source_info.height,
                *args.region_percent,
            )
        if region is None:
            region = calculate_center_crop(
                source_info.width,
                source_info.height,
                args.aspect_ratio,
                source_info.sample_aspect_ratio,
                position=args.position or "center",
            )
        start_time = args.start_time
        end_time = args.end_time
        if args.duration is not None:
            start_time, end_time = args.duration
        output = cropper.crop(
            args.input,
            args.output,
            None if args.aspect_ratio is not None else region,
            aspect_ratio=args.aspect_ratio,
            resize=args.resize,
            video_codec=args.video_codec,
            crf=args.crf,
            preset=args.preset,
            audio_codec=args.audio_codec,
            overwrite=args.overwrite,
            progress_callback=_print_progress,
            start_time=start_time,
            end_time=end_time,
            position=args.position or "center",
        )
        output_info = cropper.probe(output)
    except VideoCropError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    _print_result(
        args.input,
        output,
        source_info,
        output_info,
        region,
        start_time,
        end_time,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
