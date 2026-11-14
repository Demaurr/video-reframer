import shutil

import pytest

from conftest import SAMPLE_VIDEO
from video_reframer import CropRegion, CropRequest, VideoCropper

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None
    or shutil.which("ffprobe") is None
    or not SAMPLE_VIDEO.exists(),
    reason="FFmpeg and the sample video are required",
)


def _worker(tmp_path, jobs):
    from video_reframer_gui.workers import ExportWorker

    request = CropRequest(region=CropRegion(180, 160, 360, 640), preset="veryslow")
    return ExportWorker(
        VideoCropper(), SAMPLE_VIDEO, tmp_path / "out.mp4", (request,) * jobs
    )


def test_cancel_stops_export_and_leaves_no_partial_files(qapp, tmp_path):
    worker = _worker(tmp_path, 2)
    events: list[str] = []
    worker.progress.connect(lambda *args: worker.cancel())
    worker.cancelled.connect(lambda: events.append("cancelled"))
    worker.completed.connect(lambda paths: events.append("completed"))
    worker.failed.connect(lambda path, message: events.append("failed"))

    worker.run()  # run synchronously; signals are direct on this thread

    assert events == ["cancelled"]
    assert list(tmp_path.iterdir()) == []


def test_cancel_before_start_cancels_without_encoding(qapp, tmp_path):
    worker = _worker(tmp_path, 1)
    events: list[str] = []
    worker.cancelled.connect(lambda: events.append("cancelled"))
    worker.completed.connect(lambda paths: events.append("completed"))
    worker.cancel()

    worker.run()

    assert events == ["cancelled"]
    assert list(tmp_path.iterdir()) == []


def test_uncancelled_export_completes(qapp, tmp_path):
    from video_reframer_gui.workers import ExportWorker

    request = CropRequest(region=CropRegion(180, 160, 360, 640))
    worker = ExportWorker(VideoCropper(), SAMPLE_VIDEO, tmp_path / "out.mp4", (request,))
    done: list[list[str]] = []
    worker.completed.connect(done.append)
    worker.run()
    assert len(done) == 1 and len(done[0]) == 1
