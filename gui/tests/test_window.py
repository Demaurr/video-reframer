import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer

from video_reframer_gui import theme
from video_reframer_gui.store import Store
from video_reframer_gui.window import MainWindow

SAMPLE = Path(__file__).resolve().parents[2] / "tests" / "videos" / "DCrdzShMDGd.mp4"


def _wait(predicate, timeout=15000):
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    timer.start(25)
    QTimer.singleShot(timeout, loop.quit)
    loop.exec()
    timer.stop()
    return predicate()


@pytest.fixture()
def window(qapp, tmp_path):
    theme.apply_theme(qapp, "dark")
    win = MainWindow(Store(tmp_path / "db.sqlite"))
    win.resize(1280, 820)
    win.show()
    yield win
    win.close()


def _need_media():
    if shutil.which("ffmpeg") is None or not SAMPLE.exists():
        pytest.skip("FFmpeg and the sample video are required")


def test_loads_in_the_background_and_exports(window, tmp_path):
    _need_media()
    window.open_video(SAMPLE)
    assert _wait(lambda: window.model.info is not None)
    assert window.canvas.image is not None
    assert window.store.recent_files() == [str(SAMPLE)]

    window.model.set_playhead(1.0)
    window.output_edit.setText(str(tmp_path / "out.mp4"))
    window.start_export()
    assert window.worker is not None and not window.export_button.isEnabled()
    assert _wait(lambda: window.worker is None, timeout=60000)
    assert (tmp_path / "out.mp4").stat().st_size > 0
    assert window.store.export_history()[0].status == "done"


def test_cancelled_export_removes_the_partial_file(window, tmp_path):
    _need_media()
    window.open_video(SAMPLE)
    assert _wait(lambda: window.model.info is not None)
    window.model.set(profile="small")
    window.output_edit.setText(str(tmp_path / "slow.mp4"))
    window.start_export()
    window.cancel_export()
    assert _wait(lambda: window.worker is None, timeout=30000)
    assert not (tmp_path / "slow.mp4").exists()


def test_theme_toggle_renders(window):
    window.toggle_theme()
    assert theme.current_theme() == "light"
    assert not window.grab().isNull()
    window.toggle_theme()
    assert theme.current_theme() == "dark"
