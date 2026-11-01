import shutil
import tkinter as tk
from pathlib import Path
from typing import Iterator

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"


@pytest.fixture(scope="session")
def tk_root() -> Iterator[tk.Tk]:
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tkinter needs a display: {error}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture()
def crop_tester(tk_root: tk.Tk) -> Iterator[object]:
    from video_crop.desktop.main import CropTester

    window = tk.Toplevel(tk_root)
    window.withdraw()
    tester = CropTester(window)
    window.update_idletasks()
    try:
        yield tester
    finally:
        tester.root.after_cancel(tester.poll_after_id)
        window.destroy()


@pytest.fixture()
def loaded_tester(crop_tester: object) -> object:
    if shutil.which("ffprobe") is None:
        pytest.skip("FFprobe is required to load the sample video")
    crop_tester.video_info = crop_tester.cropper.probe(SAMPLE_VIDEO)
    return crop_tester
