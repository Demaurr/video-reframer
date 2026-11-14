class VideoCropError(Exception):
    """Base exception for video crop operations."""


class CropValidationError(VideoCropError, ValueError):
    """Raised when crop or output settings are invalid."""


class ProbeError(VideoCropError):
    """Raised when video metadata cannot be read."""


class FFmpegNotFoundError(VideoCropError):
    """Raised when FFmpeg or FFprobe is unavailable."""


class ProcessingError(VideoCropError):
    """Raised when FFmpeg cannot produce the requested output."""


class OperationCancelledError(VideoCropError):
    """Raised when a crop job is cancelled before it finishes."""
