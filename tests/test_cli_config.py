import shutil
from pathlib import Path

import pytest

from video_reframer.cli.main import main

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"


def test_config_cli_creates_lists_shows_and_deletes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VIDEO_REFRAMER_CONFIG_HOME", str(tmp_path / "configs"))

    assert main(["config", "create", "vertical", "--aspect-ratio", "9:16"]) == 0
    assert main(["config", "list"]) == 0
    assert "vertical" in capsys.readouterr().out
    assert main(["config", "show", "vertical"]) == 0
    assert '"aspect_ratio": "9:16"' in capsys.readouterr().out
    assert main(["config", "delete", "vertical"]) == 0
    assert main(["config", "list"]) == 0
    assert "No saved configurations." in capsys.readouterr().out


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for CLI configuration tests",
)
def test_cli_config_defaults_and_command_line_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("VIDEO_REFRAMER_CONFIG_HOME", str(tmp_path / "configs"))
    assert main(
        [
            "config",
            "create",
            "social",
            "--region",
            "0",
            "0",
            "500",
            "600",
            "--encoding-profile",
            "small",
            "--start-time",
            "1",
            "--log-file",
            str(tmp_path / "from-config.log"),
        ]
    ) == 0

    output = tmp_path / "planned.mp4"
    override_log = tmp_path / "custom-logs" / "run.log"
    result = main(
        [
            str(SAMPLE_VIDEO),
            "--config",
            "social",
            "--region",
            "0",
            "0",
            "360",
            "640",
            "--encoding-profile",
            "fast",
            "--output",
            str(output),
            "--log-file",
            str(override_log),
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "Region: x=0, y=0, 360x640" in captured.out
    assert "Interval: 00:01.0 to 00:09.9" in captured.out
    assert "CRF=23, preset=ultrafast, profile=fast" in captured.out
    assert override_log.is_file()
    assert "Validated 1 dry-run crop job(s)" in override_log.read_text(
        encoding="utf-8"
    )
    assert not (tmp_path / "from-config.log").exists()
    assert not output.exists()

    saved_log_output = tmp_path / "saved-log-plan.mp4"
    assert main(
        [
            str(SAMPLE_VIDEO),
            "--config",
            "social",
            "--output",
            str(saved_log_output),
            "--dry-run",
        ]
    ) == 0
    assert (tmp_path / "from-config.log").is_file()
    assert not saved_log_output.exists()


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for logging tests",
)
def test_cli_default_log_file_records_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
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

    assert result == 2
    assert "exceeds frame" in capsys.readouterr().err
    log_file = tmp_path / "logs" / "video-reframer.log"
    assert log_file.is_file()
    assert "Video crop failed" in log_file.read_text(encoding="utf-8")
