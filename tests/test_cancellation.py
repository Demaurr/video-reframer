import shutil
import threading
from pathlib import Path

import pytest

from video_reframer import (
    CancelToken,
    CropProgress,
    CropRegion,
    OperationCancelledError,
    VideoCropError,
    VideoCropper,
)
from video_reframer.cli.main import CANCELLED_EXIT_CODE, main

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"
REGION = CropRegion(180, 160, 360, 640)

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg and FFprobe are required for integration tests",
)


def test_token_starts_clear_and_cancel_is_idempotent() -> None:
    token = CancelToken()
    calls: list[int] = []
    token.add_callback(lambda: calls.append(1))
    assert not token.cancelled
    token.cancel()
    token.cancel()
    assert token.cancelled
    assert calls == [1]
    assert token.wait(0)


def test_callback_added_after_cancel_runs_immediately() -> None:
    token = CancelToken()
    token.cancel()
    calls: list[int] = []
    token.add_callback(lambda: calls.append(1))
    assert calls == [1]


def test_removed_callback_is_not_called_and_failing_callback_is_isolated() -> None:
    token = CancelToken()
    calls: list[str] = []

    def removed() -> None:
        calls.append("removed")

    def failing() -> None:
        raise RuntimeError("boom")

    token.add_callback(removed)
    token.add_callback(failing)
    token.add_callback(lambda: calls.append("last"))
    token.remove_callback(removed)
    token.remove_callback(removed)  # removing twice is harmless
    token.cancel()
    assert calls == ["last"]


def test_cancelled_error_is_a_library_error() -> None:
    assert issubclass(OperationCancelledError, VideoCropError)


def test_crop_with_precancelled_token_does_nothing(tmp_path: Path) -> None:
    token = CancelToken()
    token.cancel()
    output = tmp_path / "out.mp4"
    with pytest.raises(OperationCancelledError):
        VideoCropper().crop(SAMPLE_VIDEO, output, REGION, cancel_token=token)
    assert not output.exists()


@requires_ffmpeg
def test_unused_token_does_not_change_crop_result(tmp_path: Path) -> None:
    output = tmp_path / "out.mp4"
    result = VideoCropper().crop(
        SAMPLE_VIDEO, output, REGION, cancel_token=CancelToken()
    )
    assert result == output.resolve() and output.stat().st_size > 0


@requires_ffmpeg
def test_cancel_during_progress_stops_ffmpeg_and_removes_partial_output(
    tmp_path: Path,
) -> None:
    token = CancelToken()
    output = tmp_path / "out.mp4"
    seen: list[CropProgress] = []

    def on_progress(progress: CropProgress) -> None:
        seen.append(progress)
        token.cancel()

    with pytest.raises(OperationCancelledError):
        VideoCropper().crop(
            SAMPLE_VIDEO,
            output,
            REGION,
            preset="veryslow",
            progress_callback=on_progress,
            cancel_token=token,
        )
    assert seen and seen[-1].percentage < 100.0
    assert not output.exists()


@requires_ffmpeg
def test_cancel_from_another_thread_without_progress_callback(
    tmp_path: Path,
) -> None:
    token = CancelToken()
    output = tmp_path / "out.mp4"
    timer = threading.Timer(0.3, token.cancel)
    timer.start()
    try:
        with pytest.raises(OperationCancelledError):
            VideoCropper().crop(
                SAMPLE_VIDEO, output, REGION, preset="veryslow", cancel_token=token
            )
    finally:
        timer.cancel()
    assert not output.exists()


@requires_ffmpeg
def test_exception_in_progress_callback_removes_partial_output(
    tmp_path: Path,
) -> None:
    output = tmp_path / "out.mp4"

    def explode(progress: CropProgress) -> None:
        if progress.elapsed_seconds > 0:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        VideoCropper().crop(
            SAMPLE_VIDEO, output, REGION, preset="veryslow", progress_callback=explode
        )
    assert not output.exists()


@requires_ffmpeg
def test_overwrite_cancel_mid_encode_keeps_the_original_file(tmp_path: Path) -> None:
    output = tmp_path / "out.mp4"
    output.write_bytes(b"original")
    token = CancelToken()
    with pytest.raises(OperationCancelledError):
        VideoCropper().crop(
            SAMPLE_VIDEO,
            output,
            REGION,
            overwrite=True,
            preset="veryslow",
            progress_callback=lambda progress: token.cancel(),
            cancel_token=token,
        )
    assert output.read_bytes() == b"original"
    assert [path.name for path in tmp_path.iterdir()] == ["out.mp4"]


@requires_ffmpeg
def test_overwrite_failure_keeps_the_original_file(tmp_path: Path) -> None:
    output = tmp_path / "out.mp4"
    output.write_bytes(b"original")
    with pytest.raises(VideoCropError):
        VideoCropper().crop(
            SAMPLE_VIDEO, output, REGION, overwrite=True, video_codec="not_a_codec"
        )
    assert output.read_bytes() == b"original"
    assert [path.name for path in tmp_path.iterdir()] == ["out.mp4"]


@requires_ffmpeg
def test_overwrite_success_replaces_file_and_leaves_no_temporary(
    tmp_path: Path,
) -> None:
    output = tmp_path / "out.mp4"
    output.write_bytes(b"original")
    VideoCropper().crop(SAMPLE_VIDEO, output, REGION, overwrite=True)
    assert output.stat().st_size > len(b"original")
    assert [path.name for path in tmp_path.iterdir()] == ["out.mp4"]


@requires_ffmpeg
def test_output_appears_only_when_encoding_is_complete(tmp_path: Path) -> None:
    output = tmp_path / "out.mp4"
    seen_during_encode: list[bool] = []
    VideoCropper().crop(
        SAMPLE_VIDEO,
        output,
        REGION,
        progress_callback=lambda progress: seen_during_encode.append(output.exists())
        if progress.percentage < 100
        else None,
    )
    assert not any(seen_during_encode) and output.exists()


@requires_ffmpeg
def test_crop_many_keeps_finished_outputs_and_skips_the_rest(
    tmp_path: Path,
) -> None:
    token = CancelToken()
    cropper = VideoCropper()
    original_crop = cropper.crop

    def crop_then_cancel(*args, **kwargs):  # type: ignore[no-untyped-def]
        result = original_crop(*args, **kwargs)
        token.cancel()
        return result

    cropper.crop = crop_then_cancel  # type: ignore[method-assign]
    with pytest.raises(OperationCancelledError, match="1 of 3"):
        cropper.crop_many(
            SAMPLE_VIDEO,
            tmp_path,
            [REGION, REGION, REGION],
            output_prefix="clip",
            cancel_token=token,
        )
    assert sorted(path.name for path in tmp_path.iterdir()) == ["clip_crop_01.mp4"]


@requires_ffmpeg
def test_crop_many_cancel_mid_encode_removes_the_partial_output(
    tmp_path: Path,
) -> None:
    token = CancelToken()
    with pytest.raises(OperationCancelledError):
        VideoCropper().crop_many(
            SAMPLE_VIDEO,
            tmp_path,
            [REGION, REGION],
            preset="veryslow",
            progress_callback=lambda progress: token.cancel(),
            cancel_token=token,
        )
    assert list(tmp_path.iterdir()) == []


def _cli_args(tmp_path: Path) -> list[str]:
    return [
        str(SAMPLE_VIDEO),
        "--output",
        str(tmp_path / "out.mp4"),
        "--region",
        "180",
        "160",
        "360",
        "640",
        "--log-file",
        str(tmp_path / "log.txt"),
    ]


@requires_ffmpeg
def test_cli_ctrl_c_exits_130_with_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def interrupted(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(VideoCropper, "crop", interrupted)
    code = main(_cli_args(tmp_path))
    assert code == CANCELLED_EXIT_CODE == 130
    assert "Cancelled" in capsys.readouterr().err


@requires_ffmpeg
def test_cli_reports_cancelled_error_as_cancel_not_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def cancelled(*args: object, **kwargs: object) -> None:
        raise OperationCancelledError("Crop cancelled: out.mp4")

    monkeypatch.setattr(VideoCropper, "crop", cancelled)
    code = main(_cli_args(tmp_path))
    err = capsys.readouterr().err
    assert code == 130 and "Cancelled" in err and "error:" not in err
