"""Background work: nothing here runs on the UI thread.

FFmpeg/FFprobe always run as child processes. Probing and frame grabs go
through a thread pool (latest request wins, results are cached); exports run in
a dedicated ``QThread`` that drives one FFmpeg process per crop job and can be
cancelled mid-encode.
"""

import subprocess
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Signal
from PySide6.QtGui import QImage

from video_reframer._process import NO_WINDOW
from video_reframer.engine import VideoCropper
from video_reframer.exceptions import VideoCropError
from video_reframer.keyframes import keyframe_window
from video_reframer.models import CropPlan, CropProgress, CropRegion, CropRequest
from video_reframer_gui.model import planned_outputs

_FRAME_CACHE_SIZE = 96


def frame_filters(
    plan: CropPlan | None, timestamp: float, max_width: int, max_height: int
) -> str:
    """FFmpeg filter chain for one preview frame (optionally post-crop)."""
    filters: list[str] = []
    if plan is not None:
        region = plan.region
        if plan.keyframes:
            base = plan.base_region or plan.region
            window = keyframe_window(plan.keyframes, timestamp, base.width, base.height)
            region = CropRegion(*window)
        filters.append(
            f"crop={region.width}:{region.height}:{region.x}:{region.y}:exact=1"
        )
        filters.extend(
            "hflip" if direction == "horizontal" else "vflip" for direction in plan.flip
        )
        if plan.rotate == 90:
            filters.append("transpose=clock")
        elif plan.rotate == 180:
            filters.extend(("hflip", "vflip"))
        elif plan.rotate == 270:
            filters.append("transpose=cclock")
        rotated = plan.rotate in {90, 270}
        if plan.output_width != (region.height if rotated else region.width) or (
            plan.output_height != (region.width if rotated else region.height)
        ):
            filters.extend(
                [
                    f"scale={plan.output_width}:{plan.output_height}:flags=lanczos",
                    "setsar=1",
                ]
            )
    filters.append(
        f"scale={max_width}:{max_height}:force_original_aspect_ratio=decrease"
    )
    return ",".join(filters)


def read_frame(
    ffmpeg_path: str,
    source: Path,
    timestamp: float,
    plan: CropPlan | None,
    max_width: int,
    max_height: int,
) -> QImage:
    command = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-ss",
        f"{timestamp:.6f}",
        "-i",
        str(source),
        "-an",
        "-sn",
        "-frames:v",
        "1",
        "-vf",
        frame_filters(plan, timestamp, max_width, max_height),
        "-f",
        "image2pipe",
        "-vcodec",
        "ppm",
        "pipe:1",
    ]
    result = subprocess.run(
        command, capture_output=True, check=True, creationflags=NO_WINDOW
    )
    image = QImage.fromData(result.stdout, "PPM")
    if image.isNull():
        raise VideoCropError("FFmpeg did not return a frame for this position.")
    return image


class _JobSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Job(QRunnable):
    def __init__(self, function: Callable[[], object]) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.function = function
        self.signals = _JobSignals()

    def run(self) -> None:
        try:
            result = self.function()
        except (OSError, ValueError, subprocess.SubprocessError, VideoCropError) as error:
            detail = getattr(error, "stderr", None)
            if isinstance(detail, bytes) and detail.strip():
                message = detail.decode("utf-8", "replace").strip()
            else:
                message = str(error)
            self.signals.failed.emit(message)
        else:
            self.signals.done.emit(result)


class Background(QObject):
    """Runs callables on a thread pool and reports back on the UI thread."""

    def __init__(self, parent: QObject | None = None, max_threads: int = 2) -> None:
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max_threads)
        self._jobs: set[_Job] = set()

    def submit(
        self,
        function: Callable[[], object],
        on_done: Callable[[object], None],
        on_failed: Callable[[str], None],
    ) -> None:
        job = _Job(function)
        self._jobs.add(job)

        def finish(handler: Callable, value: object) -> None:
            self._jobs.discard(job)
            handler(value)

        job.signals.done.connect(lambda value: finish(on_done, value))
        job.signals.failed.connect(lambda message: finish(on_failed, message))
        self.pool.start(job)

    def shutdown(self) -> None:
        self.pool.waitForDone(3000)


class FrameService(QObject):
    """Preview frames: coalesces rapid seeks and caches decoded frames."""

    frame_ready = Signal(int, QImage)
    frame_failed = Signal(int, str)

    def __init__(self, ffmpeg_path: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.ffmpeg_path = ffmpeg_path
        self._background = Background(self, max_threads=1)
        self._cache: OrderedDict[tuple, QImage] = OrderedDict()
        self._busy = False
        self._pending: tuple | None = None

    def clear_cache(self) -> None:
        self._cache.clear()

    def request(
        self,
        token: int,
        source: Path,
        timestamp: float,
        plan: CropPlan | None,
        width: int,
        height: int,
    ) -> None:
        key = (str(source), round(timestamp, 3), plan, width, height)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            self._pending = None
            self.frame_ready.emit(token, cached)
            return
        self._pending = (token, key, source, timestamp, plan, width, height)
        if not self._busy:
            self._start_next()

    def _start_next(self) -> None:
        if self._pending is None:
            return
        token, key, source, timestamp, plan, width, height = self._pending
        self._pending = None
        self._busy = True

        def finish() -> None:
            self._busy = False
            self._start_next()

        def done(image: object) -> None:
            assert isinstance(image, QImage)
            self._cache[key] = image
            while len(self._cache) > _FRAME_CACHE_SIZE:
                self._cache.popitem(last=False)
            self.frame_ready.emit(token, image)
            finish()

        def failed(message: str) -> None:
            self.frame_failed.emit(token, message)
            finish()

        self._background.submit(
            lambda: read_frame(
                self.ffmpeg_path, source, timestamp, plan, width, height
            ),
            done,
            failed,
        )

    def shutdown(self) -> None:
        self._pending = None
        self._background.shutdown()


class _Cancelled(Exception):
    pass


class ExportWorker(QThread):
    """Encodes each crop job in turn; FFmpeg itself is a child process."""

    progress = Signal(float, str, float, float, int, int)  # pct, speed, el, total, i, n
    output_done = Signal(str, float)  # path, seconds
    failed = Signal(str, str)  # output path, message
    cancelled = Signal()
    completed = Signal(list)

    def __init__(
        self,
        cropper: VideoCropper,
        source: Path,
        output: Path,
        requests: tuple[CropRequest, ...],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.cropper = cropper
        self.source = source
        self.output = output
        self.requests = requests
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        outputs = planned_outputs(self.output, len(self.requests))
        current: Path | None = None
        job_started = 0.0
        try:
            self.output.parent.mkdir(parents=True, exist_ok=True)
            plans = [
                self.cropper.plan(self.source, path, request, overwrite=True)
                for path, request in zip(outputs, self.requests)
            ]
            durations = [plan.duration_seconds for plan in plans]
            total = sum(durations) or 1.0
            count = len(plans)
            finished: list[str] = []
            for index, (path, request) in enumerate(zip(outputs, self.requests)):
                current = path
                job_started = time.time()
                offset = sum(durations[:index])

                def on_progress(
                    value: CropProgress, index: int = index, offset: float = offset
                ) -> None:
                    # Raising here makes the engine terminate its FFmpeg process.
                    if self._cancel.is_set():
                        raise _Cancelled
                    elapsed = offset + value.elapsed_seconds
                    self.progress.emit(
                        min(100.0, elapsed / total * 100),
                        value.speed or "",
                        elapsed,
                        total,
                        index + 1,
                        count,
                    )

                started = time.monotonic()
                self.cropper.crop(
                    self.source,
                    path,
                    request.region,
                    aspect_ratio=request.aspect_ratio,
                    position=request.position,
                    resize=request.resize,
                    video_codec=request.video_codec,
                    audio_codec=request.audio_codec,
                    crf=request.crf,
                    preset=request.preset,
                    encoding_profile=request.encoding_profile,
                    flip=request.flip,
                    rotate=request.rotate,
                    keyframes=request.keyframes,
                    overwrite=True,
                    start_time=request.start_time,
                    end_time=request.end_time,
                    progress_callback=on_progress,
                )
                finished.append(str(path))
                self.output_done.emit(str(path), time.monotonic() - started)
            self.completed.emit(finished)
        except _Cancelled:
            self._discard(current, job_started)
            self.cancelled.emit()
        except (OSError, ValueError, VideoCropError) as error:
            self._discard(current, job_started)
            self.failed.emit(str(current or self.output), str(error))

    @staticmethod
    def _discard(path: Path | None, since: float) -> None:
        """Remove a partial output, but never a file this run did not write."""
        if path is None:
            return
        try:
            if path.exists() and path.stat().st_mtime >= since - 1:
                path.unlink()
        except OSError:
            pass
