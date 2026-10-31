from fractions import Fraction

import pytest

from video_crop import CropRegion, CropValidationError
from video_crop.validators import (
    calculate_center_crop,
    parse_aspect_ratio,
    region_from_percentages,
    validate_region,
)


def test_crop_region_rejects_invalid_values() -> None:
    with pytest.raises(CropValidationError, match="cannot be negative"):
        CropRegion(-1, 0, 10, 10)
    with pytest.raises(CropValidationError, match="greater than zero"):
        CropRegion(0, 0, 0, 10)
    with pytest.raises(CropValidationError, match="integers"):
        CropRegion(0, 0, 10.5, 10)  # type: ignore[arg-type]


def test_parse_aspect_ratio() -> None:
    assert parse_aspect_ratio("16:9") == Fraction(16, 9)
    assert parse_aspect_ratio("1.5") == Fraction(3, 2)

    with pytest.raises(CropValidationError, match="greater than zero"):
        parse_aspect_ratio("0:1")
    with pytest.raises(CropValidationError, match="Invalid aspect ratio"):
        parse_aspect_ratio("wide")


def test_center_crop_respects_ratio_and_even_dimensions() -> None:
    region = calculate_center_crop(1920, 1080, "1:1")

    assert region == CropRegion(420, 0, 1080, 1080)


def test_center_crop_accounts_for_sample_aspect_ratio() -> None:
    region = calculate_center_crop(
        720, 576, "16:9", sample_aspect_ratio=Fraction(16, 15)
    )

    assert region.width == 720
    assert region.height == 432


def test_region_from_percentages_uses_frame_dimensions() -> None:
    region = region_from_percentages(720, 1280, 25, 10, 50, 80)

    assert region == CropRegion(180, 128, 360, 1024)


@pytest.mark.parametrize(
    "percentages",
    [
        (-1, 0, 50, 50),
        (0, 0, 101, 50),
        (0, 0, 0, 50),
        (0, 0, 50, float("inf")),
    ],
)
def test_region_from_percentages_rejects_invalid_values(
    percentages: tuple[float, float, float, float],
) -> None:
    with pytest.raises(CropValidationError, match="percentages"):
        region_from_percentages(720, 1280, *percentages)


def test_region_must_fit_the_display_frame() -> None:
    with pytest.raises(CropValidationError, match="maximum crop width is 15"):
        validate_region(CropRegion(10, 10, 20, 20), 25, 30)
