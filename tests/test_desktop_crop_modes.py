from fractions import Fraction
from pathlib import Path

import pytest

from video_crop.models import CropRegion
from video_crop.validators import calculate_center_crop, fit_dimensions

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_VIDEO = ROOT / "tests" / "videos" / "DCrdzShMDGd.mp4"


def test_fit_dimensions_hits_the_ratio_exactly() -> None:
    width, height = fit_dimensions(Fraction(16, 9), 720, 1280)

    assert Fraction(width, height) == Fraction(16, 9)
    assert width % 2 == 0 and height % 2 == 0
    assert (width, height) == (704, 396)


def test_fit_dimensions_never_exceeds_the_bounds() -> None:
    for bounds in ((720, 1280), (1920, 1080), (361, 207), (100, 100)):
        width, height = fit_dimensions(Fraction(16, 9), *bounds)
        assert width <= bounds[0] and height <= bounds[1]


def test_fit_dimensions_is_idempotent() -> None:
    first = fit_dimensions(Fraction(16, 9), 720, 1280)
    second = fit_dimensions(Fraction(16, 9), *first)

    assert first == second


def test_fit_dimensions_falls_back_for_unreachable_ratios() -> None:
    width, height = fit_dimensions(Fraction(17777777, 10000000), 720, 1280)

    assert width > 0 and height > 0
    assert width % 2 == 0 and height % 2 == 0


def test_center_crop_now_returns_an_exact_ratio() -> None:
    region = calculate_center_crop(720, 1280, "16:9")

    assert Fraction(region.width, region.height) == Fraction(16, 9)


@pytest.fixture()
def app(loaded_tester: object) -> object:
    return loaded_tester


def _drag(tester: object, start: tuple[int, int], end: tuple[int, int]) -> CropRegion:
    tester.drag_action = "draw"
    tester.drag_start = start
    return tester._region_from_drag(end)


def test_aspect_mode_drag_snaps_to_the_ratio(app: object) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")

    region = _drag(app, (100, 400), (460, 700))

    assert Fraction(region.width, region.height) == Fraction(16, 9)
    assert region.width <= 360 and region.height <= 300


def test_aspect_mode_keeps_a_small_box_rather_than_the_anchored_maximum(
    app: object,
) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")

    app._apply_region_to_mode(_drag(app, (100, 400), (460, 700)))
    request = app._current_request(app.video_info)

    assert request.aspect_ratio is None
    assert request.region is not None
    assert request.region.width < 704
    assert Fraction(request.region.width, request.region.height) == Fraction(16, 9)


def test_aspect_region_survives_a_request_round_trip(app: object) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")
    app._apply_region_to_mode(_drag(app, (100, 400), (460, 700)))

    first = app._current_request(app.video_info).region
    second = app._current_request(app.video_info).region

    assert first == second


def test_pixels_mode_drag_keeps_the_drawn_rectangle(app: object) -> None:
    app.mode_var.set("pixels")

    region = _drag(app, (100, 400), (460, 700))
    app._apply_region_to_mode(region)

    assert region == CropRegion(100, 400, 360, 300)
    assert [variable.get() for variable in app.coordinate_vars] == [
        "100",
        "400",
        "360",
        "300",
    ]


def test_percent_mode_drag_writes_percentages(app: object) -> None:
    app.mode_var.set("percent")

    app._apply_region_to_mode(_drag(app, (0, 0), (360, 640)))

    assert [variable.get() for variable in app.coordinate_vars] == ["0", "0", "50", "50"]
    resolved = app._request_region(app._current_request(app.video_info), app.video_info)
    assert resolved == CropRegion(0, 0, 360, 640)


def test_changing_the_position_returns_to_the_anchored_box(app: object) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")
    app._apply_region_to_mode(_drag(app, (100, 400), (460, 700)))
    assert app.aspect_region is not None

    app.position_var.set("top")

    assert app.aspect_region is None
    assert app._current_request(app.video_info).aspect_ratio is not None


def test_changing_the_ratio_resnaps_an_explicit_box(app: object) -> None:
    app.mode_var.set("aspect")
    app.aspect_var.set("16:9")
    app._apply_region_to_mode(_drag(app, (100, 400), (460, 700)))

    app.aspect_var.set("1:1")

    assert app.aspect_region is not None
    assert Fraction(app.aspect_region.width, app.aspect_region.height) == Fraction(1, 1)


def test_region_caption_reports_ratio_and_pixels(app: object) -> None:
    assert app._region_caption(CropRegion(0, 0, 704, 396)) == "16:9   704x396"
    assert app._region_caption(CropRegion(0, 0, 360, 300)) == "6:5   360x300"
    assert app._region_caption(CropRegion(0, 0, 721, 405)).startswith("~1.78:1")
