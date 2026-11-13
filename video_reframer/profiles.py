from video_reframer.exceptions import CropValidationError

ENCODING_PROFILES: dict[str, tuple[int, str]] = {
    "fast": (23, "ultrafast"),
    "balanced": (18, "medium"),
    "small": (24, "slow"),
}


def encoding_profile_settings(profile: str) -> tuple[int, str]:
    try:
        return ENCODING_PROFILES[profile]
    except (KeyError, TypeError) as error:
        choices = ", ".join(ENCODING_PROFILES)
        raise CropValidationError(
            f"Encoding profile must be one of: {choices}."
        ) from error
