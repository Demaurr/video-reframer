import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SAMPLE_VIDEO = Path(__file__).resolve().parents[2] / "tests" / "videos" / "DCrdzShMDGd.mp4"


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture()
def model(qapp):
    from video_reframer import VideoCropper
    from video_reframer_gui.model import EditorModel

    if shutil.which("ffprobe") is None or not SAMPLE_VIDEO.exists():
        pytest.skip("FFprobe and the sample video are required")
    editor = EditorModel()
    editor.load_video(VideoCropper().probe(SAMPLE_VIDEO))
    return editor
