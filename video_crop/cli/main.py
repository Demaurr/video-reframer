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
from video_crop.models import CropPlan, CropProgress, CropRegion, CropRequest, VideoInfo
from video_crop.profiles import ENCODING_PROFILES, encoding_profile_settings
from video_crop.validators import (
    calculate_center_crop,
    parse_aspect_ratio,
    region_from_percentages,
)

_POSITIONS = (
    "center",
    "top",
    "bottom",
    "left",
    "right",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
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


def _job_value(value: str) -> dict[str, object]:
    try:
        job = json.loads(value)
    except json.JSONDecodeError as error:
        raise argparse.ArgumentTypeError(
            f"job must be a JSON object: {error.msg}."
        ) from error
    if not isinstance(job, dict) or any(not isinstance(key, str) for key in job):
        raise argparse.ArgumentTypeError("job must be a JSON object.")
    return job


def _job_request(
    job: dict[str, object],
    source_info: VideoInfo,
    args: argparse.Namespace,
) -> CropRequest:
    allowed = {
        "region",
        "region_percent",
        "aspect_ratio",
        "position",
        "resize",
        "video_codec",
        "audio_codec",
        "crf",
        "preset",
        "encoding_profile",
        "start_time",
        "end_time",
        "duration",
        "flip",
        "rotate",
    }
    unknown = set(job) - allowed
    if unknown:
        raise CropValidationError(
            f"Unknown crop job option(s): {', '.join(sorted(unknown))}."
        )
    crop_keys = ("region", "region_percent", "aspect_ratio")
    supplied_crops = [key for key in crop_keys if key in job]
    if len(supplied_crops) != 1:
        raise CropValidationError(
            "Each --job must provide exactly one of region, region_percent, "
            "or aspect_ratio."
        )

    def values(key: str, expected: int) -> list[object]:
        value = job[key]
        if not isinstance(value, list) or len(value) != expected:
            raise CropValidationError(
                f"Job {key} must be a JSON array with {expected} values."
            )
        return value

    region: CropRegion | None = None
    aspect_ratio: Fraction | None = None
    if "region" in job:
        raw_region = values("region", 4)
        if any(isinstance(value, bool) or not isinstance(value, int) for value in raw_region):
            raise CropValidationError("Job region values must be integers.")
        region = CropRegion(*raw_region)
    elif "region_percent" in job:
        raw_region = values("region_percent", 4)
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in raw_region
        ):
            raise CropValidationError("Job region_percent values must be numbers.")
        region = region_from_percentages(
            source_info.width,
            source_info.height,
            *(float(value) for value in raw_region),
        )
    else:
        ratio = job["aspect_ratio"]
        if not isinstance(ratio, str):
            raise CropValidationError("Job aspect_ratio must be a string.")
        aspect_ratio = parse_aspect_ratio(ratio)

    position = job.get("position", args.position or "center")
    if not isinstance(position, str) or position not in _POSITIONS:
        raise CropValidationError(
            f"Job position must be one of: {', '.join(_POSITIONS)}."
        )
    if "resize" in job:
        raw_resize = job["resize"]
        if raw_resize is None:
            resize = None
        elif isinstance(raw_resize, str):
            try:
                resize = _resize_value(raw_resize)
            except argparse.ArgumentTypeError as error:
                raise CropValidationError(str(error)) from error
        elif isinstance(raw_resize, list) and len(raw_resize) == 2 and all(
            isinstance(value, int) and not isinstance(value, bool)
            for value in raw_resize
        ):
            resize = tuple(raw_resize)
        else:
            raise CropValidationError(
                "Job resize must be null, 'WIDTHxHEIGHT', or a two-integer array."
            )
    else:
        resize = args.resize

    if "duration" in job:
        duration_value = job["duration"]
        if not isinstance(duration_value, str):
            raise CropValidationError("Job duration must use 'START:END' format.")
        try:
            start_time, end_time = _duration_value(duration_value)
        except argparse.ArgumentTypeError as error:
            raise CropValidationError(str(error)) from error
    elif "start_time" in job or "end_time" in job:
        try:
            start_time = (
                _time_value(str(job["start_time"]))
                if "start_time" in job and job["start_time"] is not None
                else None
            )
            end_time = (
                _time_value(str(job["end_time"]))
                if "end_time" in job and job["end_time"] is not None
                else None
            )
        except argparse.ArgumentTypeError as error:
            raise CropValidationError(str(error)) from error
    elif args.duration is not None:
        start_time, end_time = args.duration
    else:
        start_time, end_time = args.start_time, args.end_time

    video_codec = job.get("video_codec", args.video_codec)
    audio_codec = job.get("audio_codec", args.audio_codec)
    encoding_profile = job.get("encoding_profile", args.encoding_profile)
    if not isinstance(encoding_profile, str):
        raise CropValidationError("Job encoding_profile must be a string.")
    profile_crf, profile_preset = encoding_profile_settings(encoding_profile)
    preset = job.get("preset", args.preset)
    crf = job.get("crf", args.crf)
    if preset is None:
        preset = profile_preset
    if crf is None:
        crf = profile_crf
    if not isinstance(video_codec, str) or not isinstance(audio_codec, str):
        raise CropValidationError("Job video_codec and audio_codec must be strings.")
    if not isinstance(preset, str):
        raise CropValidationError("Job preset must be a string.")
    if isinstance(crf, bool) or not isinstance(crf, int):
        raise CropValidationError("Job crf must be an integer.")
    raw_flip = job.get("flip", args.flip or [])
    if isinstance(raw_flip, str):
        flip = (raw_flip,)
    elif isinstance(raw_flip, list) and all(
        isinstance(direction, str) for direction in raw_flip
    ):
        flip = tuple(raw_flip)
    else:
        raise CropValidationError(
            "Job flip must be a direction string or an array of direction strings."
        )
    rotate = job.get("rotate", args.rotate or 0)
    if isinstance(rotate, bool) or not isinstance(rotate, int):
        raise CropValidationError("Job rotate must be an integer.")
    return CropRequest(
        region=region,
        aspect_ratio=aspect_ratio,
        position=position,
        resize=resize,
        video_codec=video_codec,
        audio_codec=audio_codec,
        crf=crf,
        preset=preset,
        encoding_profile=encoding_profile,
        start_time=start_time,
        end_time=end_time,
        flip=flip,
        rotate=rotate,
    )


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
        action="append",
        metavar=("X", "Y", "WIDTH", "HEIGHT"),
        help="crop rectangle in display-oriented frame pixels; repeat for multiple crops",
    )
    crop.add_argument(
        "--region-percent",
        nargs=4,
        type=float,
        action="append",
        metavar=("X", "Y", "WIDTH", "HEIGHT"),
        help=(
            "crop rectangle as percentages of frame width/height (0-100); "
            "repeat for multiple crops"
        ),
    )
    parser.add_argument(
        "--job",
        action="append",
        type=_job_value,
        metavar="JSON",
        help=(
            "complete settings for one output as JSON; repeat to configure "
            "each output independently"
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="directory for outputs when --region or --region-percent is repeated",
    )
    parser.add_argument("--resize", type=_resize_value, metavar="WIDTHxHEIGHT")
    parser.add_argument(
        "--position",
        choices=_POSITIONS,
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
    parser.add_argument(
        "--encoding-profile",
        choices=tuple(ENCODING_PROFILES),
        default="balanced",
        help="encoding tradeoff: fast processing, balanced quality, or smaller file",
    )
    parser.add_argument(
        "--crf",
        type=int,
        help="override the CRF quality value selected by --encoding-profile",
    )
    parser.add_argument(
        "--preset",
        help="override the FFmpeg preset selected by --encoding-profile",
    )
    parser.add_argument(
        "--flip",
        choices=("horizontal", "vertical"),
        action="append",
        help="flip the cropped frame; repeat to apply both directions",
    )
    parser.add_argument(
        "--rotate",
        type=int,
        choices=(90, 180, 270),
        help="rotate the cropped frame clockwise by this many degrees",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and show planned crops without encoding",
    )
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
    flip: Sequence[str] = (),
    rotate: int = 0,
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
    if flip or rotate:
        transforms = [f"flip {direction}" for direction in flip]
        if rotate:
            transforms.append(f"rotate {rotate} degrees clockwise")
        print(f"Transforms: {', '.join(transforms)}")
    print(
        f"Output: {output} ({output_info.width}x{output_info.height}, "
        f"video: {output_info.video_codec}, audio: {audio}, "
        f"{output_info.duration:.2f} s, {_format_file_size(output.stat().st_size)})"
    )


def _print_plan(plan: CropPlan, number: int | None = None) -> None:
    source_info = plan.source_info
    retained_area = (
        plan.region.width
        * plan.region.height
        / (source_info.width * source_info.height)
        * 100
    )
    heading = f"Crop {number}" if number is not None else "Crop"
    print(f"{heading}:")
    print(f"  Input: {plan.input_path}")
    print(f"  Source: {source_info.width}x{source_info.height}, {source_info.duration:.2f} s")
    print(
        f"  Region: x={plan.region.x}, y={plan.region.y}, "
        f"{plan.region.width}x{plan.region.height} "
        f"({retained_area:.1f}% of the original frame)"
    )
    print(f"  Interval: {_format_timestamp(plan.start_time)} to {_format_timestamp(plan.end_time)}")
    print(
        f"  Output: {plan.output_path} "
        f"({plan.output_width}x{plan.output_height})"
    )
    print(
        f"  Encoding: video={plan.video_codec}, audio={plan.audio_codec}, "
        f"CRF={plan.crf}, preset={plan.preset}, "
        f"profile={plan.encoding_profile}"
    )
    if plan.flip or plan.rotate:
        transforms = [f"flip {direction}" for direction in plan.flip]
        if plan.rotate:
            transforms.append(f"rotate {plan.rotate} degrees clockwise")
        print(f"  Transforms: {', '.join(transforms)}")


def _print_dry_run(plans: Sequence[CropPlan]) -> None:
    print("Dry run: validation passed; no encoding performed.")
    for number, plan in enumerate(plans, start=1):
        _print_plan(plan, number if len(plans) > 1 else None)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    cropper = VideoCropper()

    try:
        if args.info and args.dry_run:
            parser.error("--dry-run cannot be combined with --info.")
        if args.info:
            print(_metadata_json(cropper.probe(args.input)))
            return 0
        if args.job is not None:
            if args.region or args.region_percent or args.aspect_ratio is not None:
                parser.error("--job cannot be combined with other crop definitions.")
            if args.output is not None:
                parser.error("use --output-dir instead of --output with --job.")
            if args.output_dir is None:
                parser.error("--output-dir is required when using --job.")
            source_info = cropper.probe(args.input)
            requests = [
                _job_request(job, source_info, args) for job in args.job
            ]
            if args.dry_run:
                output_dir = args.output_dir
                plans = [
                    cropper.plan(
                        args.input,
                        output_dir / f"{args.input.stem}_crop_{index:02d}.mp4",
                        request,
                        overwrite=args.overwrite,
                        allow_missing_output_directory=True,
                    )
                    for index, request in enumerate(requests, start=1)
                ]
                _print_dry_run(plans)
                return 0
            outputs = cropper.crop_many(
                args.input,
                args.output_dir,
                requests,
                output_prefix=args.input.stem,
                overwrite=args.overwrite,
                progress_callback=_print_progress,
            )
            for output, request in zip(outputs, requests):
                region = request.region
                if region is None:
                    region = calculate_center_crop(
                        source_info.width,
                        source_info.height,
                        request.aspect_ratio,
                        source_info.sample_aspect_ratio,
                        position=request.position,
                    )
                _print_result(
                    args.input,
                    output,
                    source_info,
                    cropper.probe(output),
                    region,
                    request.start_time,
                    request.end_time,
                    request.flip,
                    request.rotate,
                )
            return 0

        region_arguments = args.region or args.region_percent
        region_count = len(region_arguments) if region_arguments is not None else 0
        if (
            region_count == 0
            and args.aspect_ratio is None
        ):
            parser.error(
                "provide --region, --region-percent, or --aspect-ratio."
            )
        if region_count > 1:
            if args.output is not None:
                parser.error("use --output-dir instead of --output for multiple crops.")
            if args.output_dir is None:
                parser.error("--output-dir is required when specifying multiple regions.")
        else:
            if args.output_dir is not None:
                parser.error("--output-dir requires multiple --region options.")
            if args.output is None:
                parser.error("--output is required unless --info is used.")
        if args.position is not None and args.aspect_ratio is None:
            parser.error("--position can only be used with --aspect-ratio.")

        source_info = cropper.probe(args.input)
        start_time = args.start_time
        end_time = args.end_time
        if args.duration is not None:
            start_time, end_time = args.duration
        if args.region is not None:
            regions = [CropRegion(*values) for values in args.region]
        elif args.region_percent is not None:
            regions = [
                region_from_percentages(
                    source_info.width, source_info.height, *values
                )
                for values in args.region_percent
            ]
        else:
            regions = [
                calculate_center_crop(
                    source_info.width,
                    source_info.height,
                    args.aspect_ratio,
                    source_info.sample_aspect_ratio,
                    position=args.position or "center",
                )
            ]

        if args.dry_run:
            requests = [
                CropRequest(
                    region=(
                        None
                        if args.aspect_ratio is not None
                        else region
                    ),
                    aspect_ratio=args.aspect_ratio,
                    resize=args.resize,
                    video_codec=args.video_codec,
                    crf=args.crf,
                    preset=args.preset,
                    encoding_profile=args.encoding_profile,
                    audio_codec=args.audio_codec,
                    start_time=start_time,
                    end_time=end_time,
                    position=args.position or "center",
                    flip=tuple(args.flip or ()),
                    rotate=args.rotate or 0,
                )
                for region in regions
            ]
            if len(requests) > 1:
                output_dir = args.output_dir
                if output_dir is None:
                    raise CropValidationError(
                        "--output-dir is required when specifying multiple regions."
                    )
                output_paths = [
                    output_dir / f"{args.input.stem}_crop_{index:02d}.mp4"
                    for index in range(1, len(requests) + 1)
                ]
                plans = [
                    cropper.plan(
                        args.input,
                        output_path,
                        request,
                        overwrite=args.overwrite,
                        allow_missing_output_directory=True,
                    )
                    for output_path, request in zip(output_paths, requests)
                ]
            else:
                output_path = args.output
                if output_path is None:
                    raise CropValidationError("--output is required for one crop.")
                plans = [
                    cropper.plan(
                        args.input,
                        output_path,
                        requests[0],
                        overwrite=args.overwrite,
                    )
                ]
            _print_dry_run(plans)
            return 0

        if len(regions) > 1:
            output_dir = args.output_dir
            if output_dir is None:
                raise CropValidationError(
                    "--output-dir is required when specifying multiple regions."
                )
            outputs = cropper.crop_many(
                args.input,
                output_dir,
                regions,
                output_prefix=args.input.stem,
                resize=args.resize,
                video_codec=args.video_codec,
                crf=args.crf,
                preset=args.preset,
                encoding_profile=args.encoding_profile,
                audio_codec=args.audio_codec,
                overwrite=args.overwrite,
                progress_callback=_print_progress,
                start_time=start_time,
                end_time=end_time,
                flip=args.flip or (),
                rotate=args.rotate or 0,
            )
            for output, region in zip(outputs, regions):
                _print_result(
                    args.input,
                    output,
                    source_info,
                    cropper.probe(output),
                    region,
                    start_time,
                    end_time,
                    args.flip or (),
                    args.rotate or 0,
                )
            return 0

        region = regions[0]
        output_path = args.output
        if output_path is None:
            raise CropValidationError("--output is required for one crop.")
        output = cropper.crop(
            args.input,
            output_path,
            None if args.aspect_ratio is not None else region,
            aspect_ratio=args.aspect_ratio,
            resize=args.resize,
            video_codec=args.video_codec,
            crf=args.crf,
            preset=args.preset,
            encoding_profile=args.encoding_profile,
            audio_codec=args.audio_codec,
            overwrite=args.overwrite,
            progress_callback=_print_progress,
            start_time=start_time,
            end_time=end_time,
            position=args.position or "center",
            flip=args.flip or (),
            rotate=args.rotate or 0,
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
        args.flip or (),
        args.rotate or 0,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
