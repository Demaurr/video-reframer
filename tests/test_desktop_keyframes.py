from pathlib import Path

import pytest

from video_crop.models import CropKeyframe, CropRegion

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"


@pytest.fixture()
def app(loaded_tester: object) -> object:
    return loaded_tester


def _load_sample(tester: object) -> None:
    tester.mode_var.set("pixels")
    for variable, value in zip(tester.coordinate_vars, ("0", "0", "360", "640")):
        variable.set(value)
    tester._update_mode()


def test_add_keyframe_captures_the_playhead_and_crop_box(app: object) -> None:
    _load_sample(app)

    app.playhead_var.set(2.5)
    app._add_keyframe()

    assert app.keyframes == [CropKeyframe(2.5, 0, 0, "linear")]
    assert "1 keyframe so far" in app.keyframe_summary_var.get()


def test_keyframes_reach_the_request_only_once_there_are_two(app: object) -> None:
    _load_sample(app)

    app.playhead_var.set(0)
    app._add_keyframe()
    assert app._current_request(app.video_info).keyframes == ()

    app.coordinate_vars[0].set("200")
    app.playhead_var.set(5)
    app._add_keyframe()

    keyframes = app._current_request(app.video_info).keyframes
    assert [(item.time, item.x) for item in keyframes] == [(0.0, 0), (5.0, 200)]


def test_adding_at_the_same_time_replaces_the_keyframe(app: object) -> None:
    _load_sample(app)

    app.playhead_var.set(3)
    app._add_keyframe()
    app.coordinate_vars[0].set("120")
    app.playhead_var.set(3)
    app._add_keyframe()

    assert len(app.keyframes) == 1
    assert app.keyframes[0].x == 120


def test_keyframes_stay_sorted_by_time(app: object) -> None:
    _load_sample(app)

    for time in (6, 1, 3):
        app.playhead_var.set(time)
        app._add_keyframe()

    assert [item.time for item in app.keyframes] == [1.0, 3.0, 6.0]


def test_editing_a_saved_job_restores_its_keyframes(app: object) -> None:
    _load_sample(app)
    app.playhead_var.set(0)
    app._add_keyframe()
    app.coordinate_vars[0].set("300")
    app.playhead_var.set(4)
    app._add_keyframe()
    app._add_region()

    app._clear_keyframes()
    assert app.keyframes == []

    app.region_listbox.selection_set(0)
    app._edit_region()

    assert [(item.time, item.x) for item in app.keyframes] == [(0.0, 0), (4.0, 300)]


def test_out_of_frame_keyframe_is_reported_before_queueing(app: object) -> None:
    _load_sample(app)
    app.keyframes = [CropKeyframe(0, 0, 0), CropKeyframe(5, 700, 0)]

    errors: list[tuple[str, str]] = []
    from video_crop.desktop import main as desktop_main

    original = desktop_main.messagebox.showerror
    desktop_main.messagebox.showerror = lambda title, message, **kwargs: errors.append(
        (title, message)
    )
    try:
        app._add_region()
    finally:
        desktop_main.messagebox.showerror = original

    assert app.saved_regions == []
    assert errors and "can start at x=360 at most" in errors[0][1]


def test_preview_frame_crops_at_the_interpolated_position(app: object) -> None:
    _load_sample(app)
    plan_keyframes = (CropKeyframe(0, 0, 0), CropKeyframe(8, 360, 0))

    class _Plan:
        region = CropRegion(0, 0, 360, 640)
        base_region = CropRegion(0, 0, 360, 640)
        keyframes = plan_keyframes
        flip: tuple[str, ...] = ()
        rotate = 0
        output_width = 360
        output_height = 640

    captured: list[str] = []
    original = app.cropper.ffmpeg_path

    def fake_run(command, **kwargs):
        captured.append(command[command.index("-vf") + 1])
        raise RuntimeError("stop before running FFmpeg")

    from video_crop.desktop import main as desktop_main

    real_run = desktop_main.subprocess.run
    desktop_main.subprocess.run = fake_run
    try:
        with pytest.raises(RuntimeError):
            app._read_processed_frame(SAMPLE_VIDEO, 4.0, _Plan())
    finally:
        desktop_main.subprocess.run = real_run
        app.cropper.ffmpeg_path = original

    assert captured and captured[0].startswith("crop=360:640:180:0")


def test_different_box_sizes_become_zoom(app: object) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")
    app._update_mode()

    app.playhead_var.set(0)
    app._add_keyframe()
    app.drag_action = "draw"
    app.drag_start = (120, 430)
    app._apply_region_to_mode(app._region_from_drag((520, 760)))
    app.drag_action = None
    app.playhead_var.set(8)
    app._add_keyframe()

    base, zoomed = app._zoomed_keyframes()

    assert base == CropRegion(0, 0, 704, 396)
    assert zoomed[0].zoom == pytest.approx(1.0)
    assert zoomed[1].zoom > 1.0
    assert round(base.width / zoomed[1].zoom) == 384
    assert "zoom between" in app.keyframe_summary_var.get()


def test_zoom_reaches_the_request_and_plan(app: object, tmp_path: Path) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")
    app._update_mode()
    app.playhead_var.set(0)
    app._add_keyframe()
    app.drag_action = "draw"
    app.drag_start = (120, 430)
    app._apply_region_to_mode(app._region_from_drag((520, 760)))
    app.drag_action = None
    app.playhead_var.set(8)
    app._add_keyframe()

    request = app._current_request(app.video_info)
    plan = app.cropper.plan(
        SAMPLE_VIDEO, tmp_path / "zoom.mp4", request, overwrite=True
    )

    assert plan.base_region == CropRegion(0, 0, 704, 396)
    assert (plan.output_width, plan.output_height) == (704, 396)
    assert any(keyframe.zoom != 1.0 for keyframe in plan.keyframes)


def test_equal_box_sizes_stay_at_zoom_one(app: object) -> None:
    _load_sample(app)
    app.playhead_var.set(0)
    app._add_keyframe()
    app.coordinate_vars[0].set("200")
    app.playhead_var.set(5)
    app._add_keyframe()

    _, zoomed = app._zoomed_keyframes()

    assert [item.zoom for item in zoomed] == [1.0, 1.0]


def test_mismatched_aspect_between_keyframes_is_rejected(app: object) -> None:
    from video_crop.exceptions import CropValidationError

    _load_sample(app)
    app.playhead_var.set(0)
    app._add_keyframe()
    app.coordinate_vars[2].set("400")
    app.coordinate_vars[3].set("400")
    app.playhead_var.set(5)
    app._add_keyframe()

    with pytest.raises(CropValidationError, match="share one aspect ratio"):
        app._zoomed_keyframes()


def _aspect_mode(tester: object, ratio: str = "16:9") -> None:
    tester.mode_var.set("aspect")
    tester.aspect_var.set(ratio)
    tester._update_mode()


def _drag_box(tester: object, start: tuple[int, int], end: tuple[int, int]):
    tester.drag_action = "draw"
    tester.drag_start = start
    region = tester._region_from_drag(end)
    tester._commit_box_edit(region)
    tester.drag_action = None
    return region


def _seek(tester: object, time: float) -> None:
    tester.playhead_var.set(time)
    tester._seek_changed(str(time))


def test_every_keyframe_after_the_second_is_still_adjustable(app: object) -> None:
    _aspect_mode(app)
    _seek(app, 0)
    app._add_keyframe()
    for time, start, end in (
        (2.0, (120, 430), (520, 760)),
        (4.0, (40, 900), (400, 1100)),
        (6.0, (200, 200), (700, 480)),
        (8.0, (300, 600), (560, 750)),
    ):
        _drag_box(app, start, end)
        _seek(app, time)
        app._add_keyframe()

    positions = [(item.x, item.y) for item in app.keyframes]
    sizes = [app.keyframe_sizes[item.time] for item in app.keyframes]

    assert len(app.keyframes) == 5
    assert len(set(positions)) == 5
    assert len(set(sizes)) == 5


def test_scrubbing_moves_the_box_along_the_animation(app: object) -> None:
    _aspect_mode(app)
    _seek(app, 0)
    app._add_keyframe()
    _drag_box(app, (120, 430), (520, 760))
    _seek(app, 8)
    app._add_keyframe()

    _seek(app, 0)
    start = app._active_crop_region()
    _seek(app, 8)
    finish = app._active_crop_region()
    _seek(app, 4)
    middle = app._active_crop_region()

    assert start != finish
    assert finish.width < start.width
    assert finish.width < middle.width < start.width


def test_scrubbing_keeps_an_uncommitted_box_edit(app: object) -> None:
    _aspect_mode(app)
    _seek(app, 0)
    app._add_keyframe()
    _drag_box(app, (120, 430), (520, 760))
    _seek(app, 8)
    app._add_keyframe()

    dragged = _drag_box(app, (300, 100), (620, 280))
    assert app.box_edited is True
    _seek(app, 3)

    assert app._active_crop_region() == dragged

    app._add_keyframe()
    assert app.box_edited is False
    assert (app.keyframes[1].x, app.keyframes[1].y) == (dragged.x, dragged.y)


def test_committing_a_keyframe_lets_the_box_follow_again(app: object) -> None:
    _aspect_mode(app)
    _seek(app, 0)
    app._add_keyframe()
    _drag_box(app, (120, 430), (520, 760))
    _seek(app, 8)
    app._add_keyframe()

    _seek(app, 0)
    assert app._active_crop_region().width == 704
