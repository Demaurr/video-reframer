import json
import shutil
import subprocess
from pathlib import Path

import pytest

from video_crop import CropRegion, CropValidationError, VideoCropper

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


def test_crop_error_explains_available_size(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_crop.cli.main import main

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
    from video_crop.cli.main import main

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
