import json
import shutil
import subprocess
from pathlib import Path

import pytest

from video_reframer import CropRegion, CropRequest, CropValidationError, VideoCropper

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_probe_and_crop_preserve_audio_and_duration(tmp_path: Path) -> None:
    cropper = VideoCropper()
    source_info = cropper.probe(SAMPLE_VIDEO)
    output = tmp_path / "cropped.mp4"

    cropper.crop(
        SAMPLE_VIDEO,
        output,
        CropRegion(180, 160, 360, 640),
        resize=(180, 320),
    )

    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    metadata = json.loads(result.stdout)
    video = next(
        stream for stream in metadata["streams"] if stream["codec_type"] == "video"
    )
    audio = next(
        stream for stream in metadata["streams"] if stream["codec_type"] == "audio"
    )

    assert (video["width"], video["height"]) == (180, 320)
    assert audio["codec_name"] == source_info.audio_codec
    assert video["sample_aspect_ratio"] == "1:1"
    assert float(metadata["format"]["duration"]) == pytest.approx(
        source_info.duration, abs=0.15
    )


def test_crop_rejects_out_of_bounds_region(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="maximum crop width is 20"):
        cropper.crop(
            SAMPLE_VIDEO,
            tmp_path / "invalid.mp4",
            CropRegion(700, 0, 40, 100),
        )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_plan_resolves_aspect_ratio_crop_and_missing_output_directory(
    tmp_path: Path,
) -> None:
    cropper = VideoCropper()
    output = tmp_path / "not-created" / "planned.mp4"

    plan = cropper.plan(
        SAMPLE_VIDEO,
        output,
        CropRequest(aspect_ratio="1:1", position="top", start_time=1, end_time=4),
        allow_missing_output_directory=True,
    )

    assert plan.region == CropRegion(0, 0, 720, 720)
    assert (plan.output_width, plan.output_height) == (720, 720)
    assert (plan.start_time, plan.end_time, plan.duration_seconds) == (1, 4, 3)
    assert plan.output_path == output.resolve()
    assert not output.parent.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
@pytest.mark.parametrize(
    ("profile", "crf", "preset"),
    [
        ("fast", 23, "ultrafast"),
        ("balanced", 18, "medium"),
        ("small", 24, "slow"),
    ],
)
def test_plan_resolves_encoding_profiles(
    tmp_path: Path, profile: str, crf: int, preset: str
) -> None:
    plan = VideoCropper().plan(
        SAMPLE_VIDEO,
        tmp_path / f"{profile}.mp4",
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            encoding_profile=profile,
        ),
    )

    assert (plan.crf, plan.preset, plan.encoding_profile) == (
        crf,
        preset,
        profile,
    )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_encoding_profile_allows_crf_and_preset_overrides(tmp_path: Path) -> None:
    plan = VideoCropper().plan(
        SAMPLE_VIDEO,
        tmp_path / "overridden.mp4",
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            encoding_profile="fast",
            crf=20,
            preset="slow",
        ),
    )

    assert (plan.crf, plan.preset, plan.encoding_profile) == (20, "slow", "fast")


@pytest.mark.parametrize(
    ("crop_request", "message"),
    [
        (CropRequest(region=CropRegion(0, 0, 360, 640), video_codec=" "), "codec"),
        (
            CropRequest(
                region=CropRegion(0, 0, 360, 640), encoding_profile="unknown"
            ),
            "Encoding profile",
        ),
        (CropRequest(region=CropRegion(0, 0, 360, 640), crf=52), "CRF"),
        (CropRequest(region=CropRegion(0, 0, 360, 640), resize=(0, 320)), "Resize"),
        (
            CropRequest(region=CropRegion(0, 0, 360, 640), flip=("diagonal",)),
            "Flip",
        ),
        (
            CropRequest(
                region=CropRegion(0, 0, 360, 640), flip=(["horizontal"],)  # type: ignore[arg-type]
            ),
            "Flip",
        ),
        (
            CropRequest(
                region=CropRegion(0, 0, 360, 640),
                flip=("horizontal", "horizontal"),
            ),
            "cannot be repeated",
        ),
        (
            CropRequest(region=CropRegion(0, 0, 360, 640), rotate=45),
            "Rotation",
        ),
        (
            CropRequest(
                region=CropRegion(0, 0, 360, 640), start_time=4, end_time=4
            ),
            "greater than start time",
        ),
    ],
)
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_plan_rejects_invalid_settings(
    tmp_path: Path, crop_request: CropRequest, message: str
) -> None:
    with pytest.raises(CropValidationError, match=message):
        VideoCropper().plan(
            SAMPLE_VIDEO,
            tmp_path / "planned.mp4",
            crop_request,
            allow_missing_output_directory=True,
        )


def test_plan_rejects_existing_output_without_overwrite(tmp_path: Path) -> None:
    output = tmp_path / "existing.mp4"
    output.write_bytes(b"keep this output")

    with pytest.raises(CropValidationError, match="already exists"):
        VideoCropper().plan(
            SAMPLE_VIDEO,
            output,
            CropRequest(region=CropRegion(0, 0, 360, 640)),
        )

    assert output.read_bytes() == b"keep this output"


def test_plan_rejects_input_as_output(tmp_path: Path) -> None:
    with pytest.raises(CropValidationError, match="must be different"):
        VideoCropper().plan(
            SAMPLE_VIDEO,
            SAMPLE_VIDEO,
            CropRequest(region=CropRegion(0, 0, 360, 640)),
        )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_crop_many_creates_one_audio_preserving_output_per_region(
    tmp_path: Path,
) -> None:
    cropper = VideoCropper()
    output_dir = tmp_path / "crops"
    regions = [
        CropRegion(0, 0, 360, 640),
        CropRegion(360, 640, 360, 640),
    ]

    outputs = cropper.crop_many(
        SAMPLE_VIDEO,
        output_dir,
        regions,
        output_prefix="sample",
        preset="ultrafast",
    )

    assert [path.name for path in outputs] == [
        "sample_crop_01.mp4",
        "sample_crop_02.mp4",
    ]
    assert all(path.exists() for path in outputs)
    for output in outputs:
        info = cropper.probe(output)
        assert (info.width, info.height) == (360, 640)
        assert info.has_audio


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_crop_many_applies_independent_interval_and_output_settings(
    tmp_path: Path,
) -> None:
    cropper = VideoCropper()
    requests = [
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            resize=(180, 320),
            crf=24,
            preset="ultrafast",
            start_time=1,
            end_time=4,
        ),
        CropRequest(
            aspect_ratio="1:1",
            position="top",
            resize=None,
            crf=18,
            preset="superfast",
            audio_codec="aac",
            start_time=6,
            end_time=9,
        ),
    ]

    outputs = cropper.crop_many(SAMPLE_VIDEO, tmp_path / "jobs", requests)

    first, second = (cropper.probe(output) for output in outputs)
    assert (first.width, first.height) == (180, 320)
    assert (second.width, second.height) == (720, 720)
    assert first.duration == pytest.approx(3, abs=0.15)
    assert second.duration == pytest.approx(3, abs=0.15)
    assert first.has_audio and second.has_audio


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_crop_many_applies_rotation_and_flip_per_request(tmp_path: Path) -> None:
    cropper = VideoCropper()
    requests = [
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            rotate=90,
            preset="ultrafast",
        ),
        CropRequest(
            region=CropRegion(360, 640, 360, 640),
            flip=("horizontal", "vertical"),
            rotate=180,
            preset="ultrafast",
        ),
        CropRequest(
            region=CropRegion(0, 0, 360, 640),
            flip=("vertical",),
            rotate=270,
            preset="ultrafast",
        ),
    ]

    outputs = cropper.crop_many(SAMPLE_VIDEO, tmp_path / "transforms", requests)

    infos = [cropper.probe(output) for output in outputs]
    assert [(info.width, info.height) for info in infos] == [
        (640, 360),
        (360, 640),
        (640, 360),
    ]


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_horizontal_flip_reverses_frame_content(tmp_path: Path) -> None:
    source = tmp_path / "red-blue.mkv"
    output = tmp_path / "flipped.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=16x16:r=2:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=16x16:r=2:d=1",
            "-filter_complex",
            "[0:v][1:v]hstack=inputs=2",
            "-frames:v",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        capture_output=True,
        check=True,
    )
    VideoCropper().crop(
        source,
        output,
        CropRegion(0, 0, 32, 16),
        flip="horizontal",
        preset="ultrafast",
    )

    frame = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(output),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    ).stdout

    def pixel(x: int, y: int) -> tuple[int, int, int]:
        offset = (y * 32 + x) * 3
        return frame[offset], frame[offset + 1], frame[offset + 2]

    left = pixel(4, 8)
    right = pixel(27, 8)
    assert left[2] > left[0]
    assert right[0] > right[2]


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_accepts_repeated_regions_and_output_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output_dir = tmp_path / "batch"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "0",
            "0",
            "360",
            "640",
            "--region",
            "360",
            "640",
            "360",
            "640",
            "--output-dir",
            str(output_dir),
            "--preset",
            "ultrafast",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "DCrdzShMDGd_crop_01.mp4" in captured.out
    assert "DCrdzShMDGd_crop_02.mp4" in captured.out
    assert len(list(output_dir.glob("*.mp4"))) == 2


def test_crop_many_requires_regions_and_distinct_outputs(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="at least one crop region"):
        cropper.crop_many(SAMPLE_VIDEO, tmp_path / "empty", [])

    existing_dir = tmp_path / "existing"
    existing_dir.mkdir()
    (existing_dir / "sample_crop_01.mp4").touch()
    with pytest.raises(CropValidationError, match="already exists"):
        cropper.crop_many(
            SAMPLE_VIDEO,
            existing_dir,
            [
                CropRegion(0, 0, 360, 640),
                CropRegion(0, 0, 360, 640),
            ],
            output_prefix="sample",
        )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_accepts_repeated_percentage_regions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output_dir = tmp_path / "percentage-batch"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region-percent",
            "0",
            "0",
            "50",
            "50",
            "--region-percent",
            "50",
            "50",
            "50",
            "50",
            "--output-dir",
            str(output_dir),
            "--preset",
            "ultrafast",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Crop: x=0, y=0, width=360, height=640" in captured.out
    assert "Crop: x=360, y=640, width=360, height=640" in captured.out
    assert len(list(output_dir.glob("*.mp4"))) == 2


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_accepts_independent_crop_job_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output_dir = tmp_path / "independent-jobs"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--job",
            '{"region":[0,0,360,640],"start_time":1,"end_time":4,"resize":"180x320","preset":"ultrafast"}',
            "--job",
            '{"region_percent":[50,50,50,50],"duration":"6:9","preset":"superfast","flip":"horizontal","rotate":90}',
            "--output-dir",
            str(output_dir),
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert len(list(output_dir.glob("*.mp4"))) == 2
    assert "Interval: 00:01.0 to 00:04.0" in captured.out
    assert "Interval: 00:06.0 to 00:09.0" in captured.out
    assert "Transforms: flip horizontal, rotate 90 degrees clockwise" in captured.out
    outputs = sorted(output_dir.glob("*.mp4"))
    first, second = (VideoCropper().probe(output) for output in outputs)
    assert (first.width, first.height) == (180, 320)
    assert (second.width, second.height) == (640, 360)
    assert first.duration == pytest.approx(3, abs=0.15)
    assert second.duration == pytest.approx(3, abs=0.15)


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_supports_flip_and_rotation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from video_reframer.cli.main import main

    output = tmp_path / "flipped-rotated.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "0",
            "0",
            "360",
            "640",
            "--flip",
            "horizontal",
            "--flip",
            "vertical",
            "--rotate",
            "90",
            "--output",
            str(output),
            "--preset",
            "ultrafast",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Transforms: flip horizontal, flip vertical, rotate 90 degrees clockwise" in captured.out
    info = VideoCropper().probe(output)
    assert (info.width, info.height) == (640, 360)


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_validates_and_displays_single_crop_without_encoding(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_reframer.cli.main import main

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("dry run must not encode")

    monkeypatch.setattr(VideoCropper, "crop", fail_if_called)
    monkeypatch.setattr(VideoCropper, "crop_many", fail_if_called)
    output = tmp_path / "planned.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "0",
            "0",
            "360",
            "640",
            "--start-time",
            "1",
            "--end-time",
            "4",
            "--resize",
            "180x320",
            "--output",
            str(output),
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Dry run: validation passed; no encoding performed." in captured.out
    assert "Region: x=0, y=0, 360x640" in captured.out
    assert "Interval: 00:01.0 to 00:04.0" in captured.out
    assert f"Output: {output.resolve()} (180x320)" in captured.out
    assert "video=libx264, audio=copy, CRF=18, preset=medium" in captured.out
    assert not output.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_uses_encoding_profile_and_explicit_overrides(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_reframer.cli.main import main

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("dry run must not encode")

    monkeypatch.setattr(VideoCropper, "crop", fail_if_called)
    output = tmp_path / "planned-small.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "0",
            "0",
            "360",
            "640",
            "--encoding-profile",
            "small",
            "--crf",
            "25",
            "--output",
            str(output),
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "CRF=25, preset=slow, profile=small" in captured.out
    assert not output.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_supports_batch_jobs_without_creating_output_directory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_reframer.cli.main import main

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("dry run must not encode")

    monkeypatch.setattr(VideoCropper, "crop", fail_if_called)
    monkeypatch.setattr(VideoCropper, "crop_many", fail_if_called)
    output_dir = tmp_path / "not-created"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--job",
            '{"region":[0,0,360,640],"start_time":1,"end_time":4,"resize":"180x320","crf":22,"flip":"horizontal","rotate":90}',
            "--job",
            '{"region_percent":[50,50,50,50],"duration":"6:9","preset":"fast","rotate":270}',
            "--output-dir",
            str(output_dir),
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Crop 1:" in captured.out and "Crop 2:" in captured.out
    assert "Interval: 00:01.0 to 00:04.0" in captured.out
    assert "Interval: 00:06.0 to 00:09.0" in captured.out
    assert "CRF=22, preset=medium" in captured.out
    assert "CRF=18, preset=fast" in captured.out
    assert "Transforms: flip horizontal, rotate 90 degrees clockwise" in captured.out
    assert "rotate 270 degrees clockwise" in captured.out
    assert "(640x360)" in captured.out
    assert not output_dir.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_supports_repeated_regions(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_reframer.cli.main import main

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("dry run must not encode")

    monkeypatch.setattr(VideoCropper, "crop", fail_if_called)
    monkeypatch.setattr(VideoCropper, "crop_many", fail_if_called)
    output_dir = tmp_path / "planned-crops"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "0",
            "0",
            "360",
            "640",
            "--region",
            "360",
            "640",
            "360",
            "640",
            "--output-dir",
            str(output_dir),
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Crop 1:" in captured.out and "Crop 2:" in captured.out
    assert "DCrdzShMDGd_crop_01.mp4" in captured.out
    assert "DCrdzShMDGd_crop_02.mp4" in captured.out
    assert not output_dir.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_rejects_invalid_crop_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "700",
            "0",
            "40",
            "100",
            "--output",
            str(tmp_path / "invalid.mp4"),
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert result == 2
    assert "maximum crop width is 20 pixels" in captured.err
    assert not (tmp_path / "invalid.mp4").exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_honors_overwrite_without_touching_existing_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_reframer.cli.main import main

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("dry run must not encode")

    monkeypatch.setattr(VideoCropper, "crop", fail_if_called)
    monkeypatch.setattr(VideoCropper, "crop_many", fail_if_called)
    output = tmp_path / "existing.mp4"
    output.write_bytes(b"keep this output")
    arguments = [
        str(SAMPLE_VIDEO),
        "--region",
        "0",
        "0",
        "360",
        "640",
        "--output",
        str(output),
        "--dry-run",
    ]

    assert main(arguments) == 2
    assert "already exists" in capsys.readouterr().err
    assert output.read_bytes() == b"keep this output"

    assert main([*arguments, "--overwrite"]) == 0
    assert "no encoding performed" in capsys.readouterr().out
    assert output.read_bytes() == b"keep this output"


@pytest.mark.parametrize(
    ("job", "error"),
    [
        ('{"region":[0,0,360,640],"unknown":true}', "Unknown crop job option"),
        ('{"region":[0,0,360]}', "4 values"),
        ('{"region":[0,0,360,640],"aspect_ratio":"1:1"}', "exactly one"),
        (
            '{"region":[0,0,360,640],"resize":[-1,320]}',
            "Resize dimensions",
        ),
        ('{"region":[0,0,360,640],"start_time":"bad"}', "number of seconds"),
    ],
)
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_dry_run_rejects_invalid_job_definitions(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    job: str,
    error: str,
) -> None:
    from video_reframer.cli.main import main

    result = main(
        [
            str(SAMPLE_VIDEO),
            "--job",
            job,
            "--output-dir",
            str(tmp_path / "planned"),
            "--dry-run",
        ]
    )

    assert result == 2
    assert error in capsys.readouterr().err
    assert not (tmp_path / "planned").exists()


def test_crop_error_explains_available_size(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "400",
            "100",
            "800",
            "800",
            "--output",
            str(tmp_path / "invalid.mp4"),
        ]
    )

    captured = capsys.readouterr()
    assert result == 2
    assert "frame 720x1280" in captured.err
    assert "maximum crop width is 320 pixels" in captured.err


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_reports_crop_result_and_retained_percentage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output = tmp_path / "cli-crop.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region",
            "180",
            "160",
            "360",
            "640",
            "--resize",
            "180x320",
            "--output",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Crop completed successfully" in captured.out
    assert "25.0% of the original frame" in captured.out
    assert "Output:" in captured.out
    assert "video: h264, audio: aac" in captured.out
    assert "180x320" in captured.out
    assert "Progress:" in captured.err
    assert "100.0%" in captured.err
    assert "speed" in captured.err
    assert output.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_crops_using_relative_percentages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output = tmp_path / "percent-crop.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region-percent",
            "25",
            "10",
            "50",
            "80",
            "--output",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "x=180, y=128, width=360, height=1024" in captured.out
    assert (360 * 1024) / (720 * 1280) * 100 == 40
    assert "40.0% of the original frame" in captured.out
    assert output.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_accepts_aspect_ratio_position(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output = tmp_path / "top-square.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--aspect-ratio",
            "1:1",
            "--position",
            "top",
            "--preset",
            "ultrafast",
            "--output",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "x=0, y=0, width=720, height=720" in captured.out
    assert output.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_crop_trims_requested_time_interval_and_preserves_audio(
    tmp_path: Path,
) -> None:
    cropper = VideoCropper()
    output = tmp_path / "trimmed.mp4"

    cropper.crop(
        SAMPLE_VIDEO,
        output,
        CropRegion(0, 0, 720, 800),
        start_time=2,
        end_time=4,
    )

    info = cropper.probe(output)
    assert info.duration == pytest.approx(2, abs=0.15)
    assert info.has_audio


@pytest.mark.parametrize(
    ("start_time", "end_time", "expected_duration"),
    [
        (2, None, pytest.approx(7.96, abs=0.15)),
        (None, 4, pytest.approx(4, abs=0.15)),
    ],
)
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_crop_accepts_either_time_bound_independently(
    tmp_path: Path,
    start_time: float | None,
    end_time: float | None,
    expected_duration: float,
) -> None:
    output = tmp_path / "single-bound.mp4"

    VideoCropper().crop(
        SAMPLE_VIDEO,
        output,
        CropRegion(0, 0, 720, 800),
        start_time=start_time,
        end_time=end_time,
    )

    assert VideoCropper().probe(output).duration == expected_duration


@pytest.mark.parametrize(
    ("start_time", "end_time", "message"),
    [
        (-1, 2, "Start time"),
        (4, 3, "greater than start time"),
        (0, 20, "exceeds the video duration"),
    ],
)
def test_crop_rejects_invalid_time_intervals(
    tmp_path: Path,
    start_time: float,
    end_time: float,
    message: str,
) -> None:
    with pytest.raises(CropValidationError, match=message):
        VideoCropper().crop(
            SAMPLE_VIDEO,
            tmp_path / "invalid-time.mp4",
            CropRegion(0, 0, 720, 800),
            start_time=start_time,
            end_time=end_time,
        )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_cli_accepts_time_interval_with_percentage_region(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_reframer.cli.main import main

    output = tmp_path / "percent-trim.mp4"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--region-percent",
            "0",
            "0",
            "100",
            "50",
            "--start-time",
            "0",
            "--end-time",
            "1",
            "--duration",
            "2:4",
            "--output",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Interval: 00:02.0 to 00:04.0" in captured.out
    assert "100.0%" in captured.err
    assert VideoCropper().probe(output).duration == pytest.approx(2, abs=0.15)


def test_crop_rejects_odd_h264_output_dimensions(tmp_path: Path) -> None:
    cropper = VideoCropper()

    with pytest.raises(CropValidationError, match="requires even output dimensions"):
        cropper.crop(
            SAMPLE_VIDEO,
            tmp_path / "odd.mp4",
            CropRegion(0, 0, 359, 640),
        )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)
def test_rotated_video_uses_display_oriented_crop_coordinates(tmp_path: Path) -> None:
    rotated = tmp_path / "rotated.mp4"
    output = tmp_path / "rotated-crop.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-display_rotation:v:0",
            "90",
            "-i",
            str(SAMPLE_VIDEO),
            "-c",
            "copy",
            str(rotated),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    cropper = VideoCropper()
    source_info = cropper.probe(rotated)
    assert (source_info.width, source_info.height) == (1280, 720)

    cropper.crop(rotated, output, CropRegion(0, 0, 640, 360))

    output_info = cropper.probe(output)
    assert (output_info.width, output_info.height) == (640, 360)
    assert output_info.rotation == 0
