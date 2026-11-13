import json
from pathlib import Path

import pytest

from video_reframer.config import (
    ConfigError,
    delete_configuration,
    list_configurations,
    load_configuration,
    save_configuration,
    validate_configuration,
)


def test_named_configurations_can_be_saved_loaded_listed_and_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIDEO_REFRAMER_CONFIG_HOME", str(tmp_path / "settings"))
    settings = {
        "encoding_profile": "small",
        "region": [20, 30, 400, 600],
        "start_time": 1.5,
        "log_file": "custom-logs/crop.log",
    }

    path = save_configuration("social-clips", settings)

    assert path.is_file()
    assert load_configuration("social-clips") == settings
    assert list_configurations() == ["social-clips"]
    delete_configuration("social-clips")
    assert list_configurations() == []


def test_save_configuration_requires_force_to_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIDEO_REFRAMER_CONFIG_HOME", str(tmp_path))
    save_configuration("fast", {"encoding_profile": "fast"})

    with pytest.raises(ConfigError, match="already exists"):
        save_configuration("fast", {"encoding_profile": "small"})

    save_configuration("fast", {"encoding_profile": "small"}, overwrite=True)
    assert load_configuration("fast") == {"encoding_profile": "small"}


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"unknown": "value"}, "Unknown configuration setting"),
        ({"region": [0, 0, 90, 20], "aspect_ratio": "1:1"}, "only one"),
        ({"region_percent": [80, 0, 30, 40]}, "fit within 100%"),
        ({"encoding_profile": "turbo"}, "encoding_profile"),
        ({"crf": True}, "CRF"),
        ({"position": "top"}, "requires an aspect_ratio"),
        ({"duration": "nan:3"}, "finite bounds"),
        ({"flip": ["diagonal"]}, "horizontal/vertical"),
    ],
)
def test_config_validation_rejects_invalid_values(
    settings: object, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        validate_configuration(settings)


def test_config_name_cannot_escape_configuration_directory(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Configuration names"):
        save_configuration("../escape", {"encoding_profile": "fast"})


def test_corrupt_config_is_reported_instead_of_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIDEO_REFRAMER_CONFIG_HOME", str(tmp_path))
    (tmp_path / "broken.json").write_text("{ invalid", encoding="utf-8")

    with pytest.raises(ConfigError, match="Could not read configuration"):
        load_configuration("broken")


def test_config_file_contains_readable_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIDEO_REFRAMER_CONFIG_HOME", str(tmp_path))
    path = save_configuration("balanced", {"encoding_profile": "balanced"})

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "encoding_profile": "balanced"
    }
