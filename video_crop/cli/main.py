import argparse
import json
import sys
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from typing import Sequence

from video_crop.engine import VideoCropper
from video_crop.exceptions import CropValidationError, VideoCropError
from video_crop.models import CropProgress, CropRegion, VideoInfo
from video_crop.validators import calculate_center_crop, parse_aspect_ratio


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
        help="center crop to a ratio such as 16:9, 9:16, 1:1, or 4:3",
    )
    crop.add_argument(
        "--region",
        nargs=4,
        type=int,
        metavar=("X", "Y", "WIDTH", "HEIGHT"),
        help="crop rectangle in display-oriented frame pixels",
    )
    parser.add_argument("--resize", type=_resize_value, metavar="WIDTHxHEIGHT")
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
        if args.region is None and args.aspect_ratio is None:
            parser.error("provide either --region X Y WIDTH HEIGHT or --aspect-ratio.")

        source_info = cropper.probe(args.input)
        region = CropRegion(*args.region) if args.region is not None else None
        if region is None:
            region = calculate_center_crop(
                source_info.width,
                source_info.height,
                args.aspect_ratio,
                source_info.sample_aspect_ratio,
            )
        output = cropper.crop(
            args.input,
            args.output,
            region,
            resize=args.resize,
            video_codec=args.video_codec,
            crf=args.crf,
            preset=args.preset,
            audio_codec=args.audio_codec,
            overwrite=args.overwrite,
            progress_callback=_print_progress,
        )
        output_info = cropper.probe(output)
    except VideoCropError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    _print_result(args.input, output, source_info, output_info, region)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
