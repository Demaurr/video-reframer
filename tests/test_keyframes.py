import json
import shutil
import subprocess
from pathlib import Path

import pytest

from fractions import Fraction

from video_reframer import (
    CropKeyframe,
    CropRegion,
    CropRequest,
    CropValidationError,
    VideoCropper,
    keyframe_expression,
    keyframe_position,
)
from video_reframer.keyframes import (
    has_zoom,
    keyframe_output_size,
    keyframe_window,
    keyframe_zoom,
)
from video_reframer.cli.main import main
from video_reframer.config import ConfigError, validate_configuration

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"
REQUIRES_FFMPEG = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for keyframe integration tests",
)


def _keyframes() -> tuple[CropKeyframe, ...]:
    return (
        CropKeyframe(0, 100, 100),
        CropKeyframe(5, 300, 100),
        CropKeyframe(10, 500, 100),
    )


@pytest.mark.parametrize(
    "time,expected_x",
    [(0, 100), (2.5, 200), (5, 300), (7.5, 400), (10, 500)],
)
def test_linear_interpolation_matches_requested_positions(
    time: float, expected_x: int
) -> None:
    assert keyframe_position(_keyframes(), time) == (expected_x, 100)


def test_positions_hold_outside_the_keyframe_range() -> None:
    keyframes = _keyframes()
    assert keyframe_position(keyframes, -5) == (100, 100)
    assert keyframe_position(keyframes, 99) == (500, 100)


def test_hold_interpolation_keeps_a_position_until_the_next_keyframe() -> None:
    keyframes = (
        CropKeyframe(1, 0, 0, "hold"),
        CropKeyframe(200, 360, 0),
    )
    assert keyframe_position(keyframes, 100)[0] == 0
    assert keyframe_position(keyframes, 199.9)[0] == 0
    assert keyframe_position(keyframes, 200)[0] == 360


def test_ease_interpolation_is_symmetric_and_slower_at_the_edges() -> None:
    keyframes = (CropKeyframe(0, 0, 0, "ease"), CropKeyframe(10, 100, 0))
    quarter = keyframe_position(keyframes, 2.5)[0]
    middle = keyframe_position(keyframes, 5)[0]
    three_quarters = keyframe_position(keyframes, 7.5)[0]

    assert middle == 50
    assert quarter < 25
    assert three_quarters > 75
    assert quarter + three_quarters == 100


def test_expression_offsets_keyframe_times_onto_the_trimmed_timeline() -> None:
    expression = keyframe_expression(_keyframes(), "x", time_offset=4.0)

    assert "(t+4)" in expression
    assert "t)" not in expression.replace("(t+4)", "")


def test_expression_quotes_nothing_that_breaks_a_filter_chain() -> None:
    expression = keyframe_expression(_keyframes(), "x")

    assert "'" not in expression
    assert ";" not in expression


def test_keyframes_require_at_least_two_positions(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="at least two crop keyframes"):
        cropper.plan(
            SAMPLE_VIDEO,
            tmp_path / "single.mp4",
            CropRequest(
                region=CropRegion(0, 0, 360, 640),
                keyframes=(CropKeyframe(0, 0, 0),),
            ),
        )


def test_keyframe_times_must_increase(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="must increase"):
        cropper.plan(
            SAMPLE_VIDEO,
            tmp_path / "unordered.mp4",
            CropRequest(
                region=CropRegion(0, 0, 360, 640),
                keyframes=(CropKeyframe(5, 0, 0), CropKeyframe(2, 10, 0)),
            ),
        )


def test_keyframe_outside_the_frame_is_rejected(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="can start at x=360 at most"):
        cropper.plan(
            SAMPLE_VIDEO,
            tmp_path / "offscreen.mp4",
            CropRequest(
                region=CropRegion(0, 0, 360, 640),
                keyframes=(CropKeyframe(0, 0, 0), CropKeyframe(5, 400, 0)),
            ),
        )


def test_keyframe_past_the_video_duration_is_rejected(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="exceeds the video duration"):
        cropper.plan(
            SAMPLE_VIDEO,
            tmp_path / "late.mp4",
            CropRequest(
                region=CropRegion(0, 0, 360, 640),
                keyframes=(CropKeyframe(0, 0, 0), CropKeyframe(500, 100, 0)),
            ),
        )


def test_invalid_interpolation_is_rejected() -> None:
    with pytest.raises(CropValidationError, match="Invalid keyframe interpolation"):
        CropKeyframe(0, 0, 0, "bounce")


def test_plan_reports_the_window_position_at_the_trim_start(tmp_path: Path) -> None:
    cropper = VideoCropper()

    plan = cropper.plan(
        SAMPLE_VIDEO,
        tmp_path / "planned.mp4",
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            keyframes=(CropKeyframe(0, 0, 0), CropKeyframe(8, 360, 0)),
            start_time=4,
            end_time=8,
        ),
    )

    assert plan.region == CropRegion(180, 0, 360, 640)
    assert plan.keyframes[-1].x == 360


def test_region_coordinates_only_supply_the_window_size(tmp_path: Path) -> None:
    cropper = VideoCropper()

    plan = cropper.plan(
        SAMPLE_VIDEO,
        tmp_path / "sized.mp4",
        CropRequest(
            region=CropRegion(700, 600, 360, 640),
            keyframes=(CropKeyframe(0, 0, 0), CropKeyframe(5, 100, 0)),
        ),
    )

    assert (plan.region.width, plan.region.height) == (360, 640)
    assert (plan.region.x, plan.region.y) == (0, 0)


@REQUIRES_FFMPEG
def test_keyframed_crop_tracks_the_interpolated_position(tmp_path: Path) -> None:
    cropper = VideoCropper()
    keyframes = (CropKeyframe(0, 0, 0), CropKeyframe(8, 360, 0))
    moving = tmp_path / "moving.mp4"

    cropper.crop(
        SAMPLE_VIDEO,
        moving,
        CropRegion(0, 0, 360, 640),
        keyframes=keyframes,
        end_time=8,
        encoding_profile="fast",
    )

    sample_time = 4.0
    expected_x = keyframe_position(keyframes, sample_time)[0]
    assert expected_x == 180

    moving_frame = tmp_path / "moving.png"
    expected_frame = tmp_path / "expected.png"
    control_frame = tmp_path / "control.png"
    _extract_frame(moving, sample_time, moving_frame)
    _extract_frame(
        SAMPLE_VIDEO, sample_time, expected_frame, crop=f"360:640:{expected_x}:0"
    )
    _extract_frame(
        SAMPLE_VIDEO, sample_time, control_frame, crop=f"360:640:{expected_x + 120}:0"
    )

    assert _similarity(moving_frame, expected_frame, tmp_path) > 0.95
    assert _similarity(moving_frame, control_frame, tmp_path) < 0.95


@REQUIRES_FFMPEG
def test_keyframed_crop_keeps_audio_and_full_duration(tmp_path: Path) -> None:
    cropper = VideoCropper()
    source_info = VideoCropper().probe(SAMPLE_VIDEO)
    output = tmp_path / "panned.mp4"

    cropper.crop(
        SAMPLE_VIDEO,
        output,
        CropRegion(0, 0, 720, 720),
        keyframes=(CropKeyframe(0, 0, 0), CropKeyframe(8, 0, 560)),
        encoding_profile="fast",
    )

    output_info = cropper.probe(output)
    assert (output_info.width, output_info.height) == (720, 720)
    assert output_info.audio_codec == source_info.audio_codec
    assert output_info.duration == pytest.approx(source_info.duration, abs=0.15)


@REQUIRES_FFMPEG
def test_cli_accepts_pixel_and_anchor_keyframes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                str(SAMPLE_VIDEO),
                "--aspect-ratio",
                "1:1",
                "--keyframe",
                "0:top",
                "--keyframe",
                "8:bottom",
                "--output",
                str(tmp_path / "anchored.mp4"),
                "--dry-run",
            ]
        )
        == 0
    )
    captured = capsys.readouterr().out
    assert "Keyframes: 2 positions from a 720x720 base window" in captured
    assert "x=0, y=560" in captured


@REQUIRES_FFMPEG
def test_cli_rejects_keyframes_with_multiple_regions(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(
            [
                str(SAMPLE_VIDEO),
                "--region",
                "0",
                "0",
                "360",
                "640",
                "--region",
                "10",
                "10",
                "360",
                "640",
                "--keyframe",
                "0:0:0",
                "--keyframe",
                "5:100:0",
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )


def test_cli_rejects_a_keyframe_without_a_position() -> None:
    with pytest.raises(SystemExit):
        main([str(SAMPLE_VIDEO), "--keyframe", "5:hold", "--output", "out.mp4"])


@REQUIRES_FFMPEG
def test_job_json_accepts_keyframes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                str(SAMPLE_VIDEO),
                "--output-dir",
                str(tmp_path / "jobs"),
                "--dry-run",
                "--job",
                json.dumps(
                    {
                        "aspect_ratio": "1:1",
                        "keyframes": [
                            {"time": 0, "position": "top"},
                            {"time": 8, "position": "bottom"},
                        ],
                        "keyframe_interpolation": "ease",
                    }
                ),
            ]
        )
        == 0
    )
    captured = capsys.readouterr().out
    assert "Keyframes: 2 positions from a 720x720 base window" in captured
    assert "(ease)" in captured


@REQUIRES_FFMPEG
def test_job_keyframes_respect_the_job_interval(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                str(SAMPLE_VIDEO),
                "--output-dir",
                str(tmp_path / "jobs"),
                "--dry-run",
                "--job",
                json.dumps(
                    {
                        "region": [0, 0, 360, 640],
                        "keyframes": [
                            {"time": 0, "x": 0, "y": 0},
                            {"time": 5, "x": 360, "y": 0},
                        ],
                        "duration": "1:4",
                    }
                ),
            ]
        )
        == 0
    )
    captured = capsys.readouterr().out
    assert "Start region: x=72, y=0" in captured


@REQUIRES_FFMPEG
def test_job_rejects_keyframe_interpolation_without_keyframes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                str(SAMPLE_VIDEO),
                "--output-dir",
                str(tmp_path / "jobs"),
                "--dry-run",
                "--job",
                json.dumps({"aspect_ratio": "1:1", "keyframe_interpolation": "ease"}),
            ]
        )
        == 2
    )
    assert "requires keyframes" in capsys.readouterr().err


def test_configuration_round_trips_keyframes() -> None:
    settings = {
        "aspect_ratio": "1:1",
        "keyframes": [
            {"time": 0, "position": "top", "interpolation": "hold"},
            {"time": 8, "x": 0, "y": 560},
        ],
    }

    assert validate_configuration(settings) == settings


@pytest.mark.parametrize(
    "keyframes,message",
    [
        ([{"time": 0, "x": 0, "y": 0}], "at least two positions"),
        (
            [{"time": 5, "x": 0, "y": 0}, {"time": 1, "x": 0, "y": 0}],
            "must increase",
        ),
        (
            [{"time": 0, "x": 0, "y": 0, "position": "top"}, {"time": 5, "x": 0, "y": 0}],
            "either x and y, or position",
        ),
        (
            [{"time": 0, "x": 0}, {"time": 5, "x": 0, "y": 0}],
            "x and y must both be set",
        ),
        (
            [
                {"time": 0, "x": 0, "y": 0, "interpolation": "bounce"},
                {"time": 5, "x": 0, "y": 0},
            ],
            "interpolation must be one of",
        ),
    ],
)
def test_configuration_rejects_invalid_keyframes(
    keyframes: list[dict[str, object]], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        validate_configuration({"keyframes": keyframes})


def _extract_frame(
    source: Path,
    time: float,
    destination: Path,
    crop: str | None = None,
    filters: str | None = None,
) -> None:
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(time)]
    command.extend(["-i", str(source)])
    if filters is not None:
        command.extend(["-vf", filters])
    elif crop is not None:
        command.extend(["-vf", f"crop={crop}:exact=1"])
    command.extend(["-frames:v", "1", str(destination)])
    subprocess.run(command, check=True, capture_output=True)


def _similarity(first: Path, second: Path, working_directory: Path) -> float:
    stats = working_directory / "ssim.txt"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            first.name,
            "-i",
            second.name,
            "-lavfi",
            f"ssim=stats_file={stats.name}",
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        cwd=working_directory,
    )
    report = stats.read_text(encoding="utf-8").strip().split()
    return float(next(part for part in report if part.startswith("All:"))[4:])


def test_zoom_interpolates_between_keyframes() -> None:
    keyframes = (
        CropKeyframe(0, 0, 0, "linear", 1.0),
        CropKeyframe(8, 0, 0, "linear", 2.0),
    )

    assert keyframe_zoom(keyframes, 0) == pytest.approx(1.0)
    assert keyframe_zoom(keyframes, 4) == pytest.approx(1.5)
    assert keyframe_zoom(keyframes, 8) == pytest.approx(2.0)
    assert keyframe_zoom(keyframes, 99) == pytest.approx(2.0)


def test_keyframe_window_shrinks_as_zoom_rises() -> None:
    keyframes = (
        CropKeyframe(0, 0, 0, "linear", 1.0),
        CropKeyframe(8, 0, 0, "linear", 2.0),
    )

    assert keyframe_window(keyframes, 0, 704, 396) == (0, 0, 704, 396)
    assert keyframe_window(keyframes, 8, 704, 396) == (0, 0, 352, 198)


def test_output_size_is_the_largest_window() -> None:
    keyframes = (
        CropKeyframe(0, 0, 0, "linear", 1.0),
        CropKeyframe(8, 0, 0, "linear", 2.0),
    )

    assert keyframe_output_size(keyframes, 704, 396, 720, 1280) == (704, 396)


def test_output_size_uses_the_minimum_zoom_when_nothing_is_at_one() -> None:
    keyframes = (
        CropKeyframe(0, 0, 0, "linear", 2.0),
        CropKeyframe(8, 0, 0, "linear", 4.0),
    )

    width, height = keyframe_output_size(keyframes, 704, 396, 720, 1280)

    assert (width, height) == (352, 198)
    assert Fraction(width, height) == Fraction(16, 9)


def test_zoom_that_leaves_the_frame_is_rejected(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="zooms out to"):
        cropper.plan(
            SAMPLE_VIDEO,
            tmp_path / "wide.mp4",
            CropRequest(
                aspect_ratio="16:9",
                keyframes=(
                    CropKeyframe(0, 0, 0, "linear", 0.5),
                    CropKeyframe(5, 0, 0, "linear", 1.0),
                ),
            ),
        )


def test_zoomed_keyframe_position_is_bounded_by_its_own_window(
    tmp_path: Path,
) -> None:
    cropper = VideoCropper()

    cropper.plan(
        SAMPLE_VIDEO,
        tmp_path / "ok.mp4",
        CropRequest(
            region=CropRegion(0, 0, 704, 396),
            keyframes=(
                CropKeyframe(0, 0, 0, "linear", 1.0),
                CropKeyframe(5, 360, 0, "linear", 2.0),
            ),
        ),
    )

    with pytest.raises(CropValidationError, match="can start at x=16 at most"):
        cropper.plan(
            SAMPLE_VIDEO,
            tmp_path / "bad.mp4",
            CropRequest(
                region=CropRegion(0, 0, 704, 396),
                keyframes=(
                    CropKeyframe(0, 360, 0, "linear", 1.0),
                    CropKeyframe(5, 0, 0, "linear", 2.0),
                ),
            ),
        )


@REQUIRES_FFMPEG
def test_zooming_export_tracks_the_interpolated_window(tmp_path: Path) -> None:
    cropper = VideoCropper()
    keyframes = (
        CropKeyframe(0, 8, 442, "linear", 1.0),
        CropKeyframe(8, 120, 430, "linear", 2.0),
    )
    output = tmp_path / "zoomed.mp4"

    cropper.crop(
        SAMPLE_VIDEO,
        output,
        aspect_ratio="16:9",
        keyframes=keyframes,
        end_time=8,
        encoding_profile="fast",
    )

    info = cropper.probe(output)
    assert (info.width, info.height) == (704, 396)

    sample_time = 4.0
    x, y, width, height = keyframe_window(keyframes, sample_time, 704, 396)
    assert (width, height) == (469, 264)

    got = tmp_path / "got.png"
    expected = tmp_path / "expected.png"
    control = tmp_path / "control.png"
    _extract_frame(output, sample_time, got)
    _extract_frame(
        SAMPLE_VIDEO,
        sample_time,
        expected,
        filters=f"crop={width}:{height}:{x}:{y}:exact=1,scale=704:396:flags=lanczos",
    )
    _extract_frame(
        SAMPLE_VIDEO,
        sample_time,
        control,
        filters=(
            f"crop={width}:{height}:{x + 140}:{y}:exact=1,"
            "scale=704:396:flags=lanczos"
        ),
    )

    assert _similarity(got, expected, tmp_path) > 0.93
    assert _similarity(got, control, tmp_path) < 0.90


@REQUIRES_FFMPEG
def test_keyframes_without_zoom_still_use_the_single_crop_filter(
    tmp_path: Path,
) -> None:
    cropper = VideoCropper()
    plan = cropper.plan(
        SAMPLE_VIDEO,
        tmp_path / "flat.mp4",
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            keyframes=(CropKeyframe(0, 0, 0), CropKeyframe(5, 100, 0)),
        ),
    )

    assert not has_zoom(plan.keyframes)
    assert (plan.output_width, plan.output_height) == (360, 640)
