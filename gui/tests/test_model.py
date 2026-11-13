from fractions import Fraction
from pathlib import Path

import pytest

from video_reframer.exceptions import VideoCropError
from video_reframer.models import CropKeyframe, CropRegion
from video_reframer_gui.model import planned_outputs, region_from_drag


def _drag(model, start, end, action="draw"):
    return model.region_from_gesture(action, start, end, None)


def _pixels(model, *values):
    model.set_mode("pixels", carry=False)
    model.set(coords=[str(v) for v in values])


def test_aspect_mode_drag_snaps_to_the_ratio(model):
    model.set(mode="aspect", aspect="16:9")
    region = _drag(model, (100, 400), (460, 700))
    assert Fraction(region.width, region.height) == Fraction(16, 9)
    assert region.width <= 360 and region.height <= 300


def test_aspect_region_is_used_instead_of_the_anchored_maximum(model):
    model.set(mode="aspect", aspect="16:9")
    model.apply_region_to_mode(_drag(model, (100, 400), (460, 700)))
    request = model.current_request()
    assert request.aspect_ratio is None
    assert request.region.width < 704
    assert model.current_request().region == request.region


def test_pixels_and_percent_drag_write_coordinates(model):
    model.set(mode="pixels")
    region = _drag(model, (100, 400), (460, 700))
    model.apply_region_to_mode(region)
    assert region == CropRegion(100, 400, 360, 300)
    assert model.coords == ["100", "400", "360", "300"]

    model.set(mode="percent")
    model.apply_region_to_mode(_drag(model, (0, 0), (360, 640)))
    assert model.coords == ["0", "0", "50", "50"]
    resolved = model.request_region(model.current_request(), model.info)
    assert resolved == CropRegion(0, 0, 360, 640)


def test_position_change_returns_to_anchored_box_and_ratio_resnaps(model):
    model.set(mode="aspect", aspect="16:9")
    model.apply_region_to_mode(_drag(model, (100, 400), (460, 700)))
    model.set(aspect="1:1")
    assert model.aspect_region.width == model.aspect_region.height
    model.set(position="top")
    assert model.aspect_region is None
    assert model.current_request().aspect_ratio is not None


def test_mode_switch_carries_the_box(model):
    model.set(mode="aspect", aspect="16:9")
    model.apply_region_to_mode(_drag(model, (100, 400), (460, 700)))
    box = model.active_crop_region()
    model.set_mode("pixels")
    assert model.coords == [str(v) for v in (box.x, box.y, box.width, box.height)]


def test_region_caption(model):
    assert model.region_caption(CropRegion(0, 0, 704, 396)) == "16:9   704x396"
    assert model.region_caption(CropRegion(0, 0, 360, 300)) == "6:5   360x300"
    assert model.region_caption(CropRegion(0, 0, 721, 405)).startswith("~1.78:1")


def test_move_and_resize_gestures_stay_in_frame():
    initial = CropRegion(10, 10, 100, 100)
    moved = region_from_drag("move", (50, 50), (5000, 5000), initial, (720, 1280))
    assert (moved.x, moved.y) == (620, 1180)
    resized = region_from_drag("resize-nw", (10, 10), (500, 500), initial, (720, 1280))
    assert resized.width >= 2 and resized.height >= 2
    assert region_from_drag("draw", (5, 5), (5, 5), None, (720, 1280)) is None


def test_keyframes_capture_playhead_and_box(model):
    _pixels(model, 0, 0, 360, 640)
    model.set_playhead(2.5)
    model.add_keyframe()
    assert model.keyframes == [CropKeyframe(2.5, 0, 0, "linear")]
    assert "1 keyframe so far" in model.keyframe_summary()
    assert model.current_request().keyframes == ()

    model.set(coords=["200", "0", "360", "640"])
    model.set_playhead(5)
    model.add_keyframe()
    keyframes = model.current_request().keyframes
    assert [(k.time, k.x) for k in keyframes] == [(2.5, 0), (5.0, 200)]


def test_same_time_replaces_and_keyframes_stay_sorted(model):
    _pixels(model, 0, 0, 360, 640)
    for time in (6, 1, 3, 3):
        model.set_playhead(time)
        model.add_keyframe()
    assert [k.time for k in model.keyframes] == [1.0, 3.0, 6.0]


def test_jobs_round_trip_with_keyframes(model):
    _pixels(model, 0, 0, 360, 640)
    model.set_playhead(0)
    model.add_keyframe()
    model.box_edited = False
    model.set(coords=["300", "0", "360", "640"])
    model.set_playhead(4)
    model.add_keyframe()
    model.add_job()
    model.clear_keyframes()
    model.edit_job(0)
    assert [(k.time, k.x) for k in model.keyframes] == [(0.0, 0), (4.0, 300)]


def test_out_of_frame_keyframe_is_rejected_before_queueing(model):
    _pixels(model, 0, 0, 360, 640)
    model.keyframes = [CropKeyframe(0, 0, 0), CropKeyframe(5, 700, 0)]
    with pytest.raises((ValueError, VideoCropError), match="can start at x=360 at most"):
        model.add_job()
    assert model.saved_regions == []


def test_playhead_is_clamped_to_the_last_frame(model):
    model.set_playhead(10_000)
    assert model.playhead == model.last_frame_time
    model.set_playhead(-3)
    assert model.playhead == 0


def test_prepare_export_validates_paths(model, tmp_path):
    with pytest.raises(ValueError):
        model.prepare_export("", str(tmp_path / "o.mp4"))
    with pytest.raises(ValueError):
        model.prepare_export(model.info.path, "")
    _, output, requests = model.prepare_export(model.info.path, str(tmp_path / "o.mp4"))
    assert len(requests) == 1 and output.name == "o.mp4"


def test_planned_outputs_match_the_engine_naming():
    assert planned_outputs(Path("a/out.mp4"), 1) == [Path("a/out.mp4")]
    assert planned_outputs(Path("a/out.mp4"), 2) == [
        Path("a/out_crop_01.mp4"),
        Path("a/out_crop_02.mp4"),
    ]
