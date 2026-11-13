"""Editor state and crop logic, independent of any widget.

The window and its widgets read and mutate this object; it owns the crop box,
keyframes and queued crop jobs and raises ``ValueError``/``VideoCropError`` for
invalid input so the UI layer decides how to present problems.
"""

from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from video_reframer.exceptions import CropValidationError, VideoCropError
from video_reframer.keyframes import keyframe_window, keyframe_zoom
from video_reframer.models import CropKeyframe, CropRegion, CropRequest, VideoInfo
from video_reframer.profiles import encoding_profile_settings
from video_reframer.validators import (
    calculate_center_crop,
    fit_dimensions,
    parse_aspect_ratio,
    region_from_percentages,
    validate_keyframes,
    validate_region,
)

POSITIONS = (
    "center",
    "top",
    "bottom",
    "left",
    "right",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
)
MODES = ("aspect", "pixels", "percent")
FLIPS = ("none", "horizontal", "vertical", "both")
ROTATIONS = ("0", "90", "180", "270")
_FLIP_DIRECTIONS = {
    "none": (),
    "horizontal": ("horizontal",),
    "vertical": ("vertical",),
    "both": ("horizontal", "vertical"),
}
_FIELDS = {
    "mode",
    "aspect",
    "position",
    "coords",
    "resize",
    "start",
    "end",
    "duration",
    "codec",
    "audio_codec",
    "crf",
    "preset",
    "profile",
    "flip",
    "rotate",
    "interpolation",
}


def format_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    minutes, seconds_part = divmod(seconds, 60)
    hours, minutes = divmod(int(minutes), 60)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds_part:04.1f}"
    return f"{minutes:02}:{seconds_part:04.1f}"


def planned_outputs(output: Path, count: int) -> list[Path]:
    """Files an export will write, mirroring ``VideoCropper.crop_many`` naming."""
    if count <= 1:
        return [output]
    suffix = output.suffix or ".mp4"
    return [
        output.parent / f"{output.stem}_crop_{index:02d}{suffix}"
        for index in range(1, count + 1)
    ]


def region_from_drag(
    action: str,
    start: tuple[int, int],
    point: tuple[int, int],
    initial: CropRegion | None,
    frame_size: tuple[int, int],
) -> CropRegion | None:
    """Rectangle produced by a draw/move/resize gesture (before ratio snapping)."""
    start_x, start_y = start
    point_x, point_y = point
    frame_width, frame_height = frame_size
    if action == "draw":
        x1, x2 = sorted((start_x, point_x))
        y1, y2 = sorted((start_y, point_y))
        if x2 - x1 < 2 or y2 - y1 < 2:
            return None
        return CropRegion(x1, y1, x2 - x1, y2 - y1)
    if initial is None:
        return None
    if action == "move":
        x = min(max(0, initial.x + point_x - start_x), frame_width - initial.width)
        y = min(max(0, initial.y + point_y - start_y), frame_height - initial.height)
        return CropRegion(x, y, initial.width, initial.height)

    handle = action.removeprefix("resize-")
    left = initial.x
    top = initial.y
    right = initial.x + initial.width
    bottom = initial.y + initial.height
    if "w" in handle:
        left = min(max(0, initial.x + point_x - start_x), right - 2)
    if "e" in handle:
        right = min(
            max(left + 2, initial.x + initial.width + point_x - start_x), frame_width
        )
    if "n" in handle:
        top = min(max(0, initial.y + point_y - start_y), bottom - 2)
    if "s" in handle:
        bottom = min(
            max(top + 2, initial.y + initial.height + point_y - start_y), frame_height
        )
    return CropRegion(left, top, right - left, bottom - top)


class EditorModel(QObject):
    video_changed = Signal()
    settings_changed = Signal()
    keyframes_changed = Signal()
    jobs_changed = Signal()
    playhead_changed = Signal(float)
    notice = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.info: VideoInfo | None = None
        self.playhead = 0.0
        self.saved_regions: list[CropRequest] = []
        self.keyframes: list[CropKeyframe] = []
        self.keyframe_sizes: dict[float, tuple[int, int]] = {}
        self.aspect_region: CropRegion | None = None
        self.last_region: CropRegion | None = None
        self.box_edited = False

        self.mode = "aspect"
        self.aspect = "9:16"
        self.position = "center"
        self.coords = ["0", "0", "720", "1280"]
        self.resize = ""
        self.start = ""
        self.end = ""
        self.duration = ""
        self.codec = "libx264"
        self.audio_codec = "copy"
        self.profile = "balanced"
        self.crf, self.preset = (str(value) for value in encoding_profile_settings("balanced"))
        self.flip = "none"
        self.rotate = "0"
        self.interpolation = "linear"

    # ------------------------------------------------------------------ settings
    def set(self, **changes: object) -> None:
        for name in changes:
            if name not in _FIELDS:
                raise AttributeError(f"Unknown editor setting {name!r}")
        for name, value in changes.items():
            setattr(self, name, value)
        if "position" in changes:
            self.aspect_region = None
        if "aspect" in changes and self.aspect_region is not None:
            self.aspect_region = self.snap_to_ratio(self.aspect_region)
        if "profile" in changes:
            crf, preset = encoding_profile_settings(self.profile)
            self.crf, self.preset = str(crf), preset
        self.settings_changed.emit()

    def set_mode(self, mode: str, *, carry: bool = True) -> None:
        """Switch crop mode, carrying the current box into the new mode."""
        carried = None
        if carry and self.info is not None:
            carried = self.active_crop_region() or self.last_region
        self.mode = mode
        if carried is not None:
            if mode != "aspect":
                self.aspect_region = None
            self.apply_region_to_mode(carried)
        self.settings_changed.emit()

    def clear_interval(self) -> None:
        self.start = self.end = self.duration = ""
        self.settings_changed.emit()

    def mark_start(self) -> None:
        self.start = f"{self.playhead:.3f}".rstrip("0").rstrip(".")
        self.duration = ""
        self.settings_changed.emit()

    def mark_end(self) -> None:
        self.end = f"{self.playhead:.3f}".rstrip("0").rstrip(".")
        self.duration = ""
        self.settings_changed.emit()

    def interval_label(self) -> str:
        start, end, duration = (
            self.start.strip(),
            self.end.strip(),
            self.duration.strip(),
        )
        if duration:
            return f"{duration.replace(':', ' to ')} s"
        if start or end:
            return f"{start or 'start'} to {end or 'end'} s"
        return "full video"

    # --------------------------------------------------------------------- video
    def load_video(self, info: VideoInfo) -> None:
        self.info = info
        self.saved_regions.clear()
        self.keyframes.clear()
        self.keyframe_sizes.clear()
        self.aspect_region = None
        self.last_region = None
        self.box_edited = False
        self.coords[2] = str(info.width)
        self.coords[3] = str(info.height)
        self.start = self.end = self.duration = ""
        self.playhead = 0.0
        self.video_changed.emit()
        self.jobs_changed.emit()
        self.keyframes_changed.emit()
        self.settings_changed.emit()
        self.playhead_changed.emit(0.0)

    @property
    def last_frame_time(self) -> float:
        if self.info is None:
            return 0.0
        return max(0.0, self.info.duration - 1 / max(float(self.info.frame_rate), 1))

    def set_playhead(self, seconds: float) -> None:
        if self.info is None:
            return
        seconds = min(max(0.0, float(seconds)), self.last_frame_time)
        self.playhead = seconds
        if len(self.keyframes) >= 2:
            self.sync_box_to_playhead(seconds)
            self.settings_changed.emit()
        self.playhead_changed.emit(seconds)

    # ------------------------------------------------------------------- request
    def zoomed_keyframes(
        self,
    ) -> tuple[CropRegion | None, tuple[CropKeyframe, ...]]:
        if len(self.keyframes) < 2:
            return None, ()
        sizes = [self.keyframe_sizes.get(item.time) for item in self.keyframes]
        if any(size is None for size in sizes):
            return None, tuple(self.keyframes)
        ratios = {round(width / height, 4) for width, height in sizes}
        if len(ratios) > 1:
            captured = ", ".join(f"{width}x{height}" for width, height in sizes)
            raise CropValidationError(
                "Keyframe windows must share one aspect ratio to zoom between "
                f"them, but these do not: {captured}. Use aspect crop mode so "
                "every box keeps the same ratio."
            )
        base_width, base_height = max(sizes, key=lambda size: size[0] * size[1])
        keyframes = tuple(
            CropKeyframe(
                time=item.time,
                x=item.x,
                y=item.y,
                interpolation=item.interpolation,
                zoom=base_width / size[0],
            )
            for item, size in zip(self.keyframes, sizes)
        )
        return CropRegion(0, 0, base_width, base_height), keyframes

    def keyframe_zoom_at(self, time: float) -> float:
        _, keyframes = self.zoomed_keyframes()
        return keyframe_zoom(keyframes, time) if keyframes else 1.0

    def current_request(
        self, info: VideoInfo | None = None, *, include_keyframes: bool = True
    ) -> CropRequest:
        info = info or self.info
        if info is None:
            raise ValueError("Load a video first.")
        mode = self.mode
        base_region, zoomed = (
            self.zoomed_keyframes() if include_keyframes else (None, ())
        )
        if base_region is not None:
            region = base_region
            aspect_ratio = None
        elif mode == "aspect":
            if self.aspect_region is not None:
                region = self.aspect_region
                aspect_ratio = None
            else:
                region = None
                aspect_ratio = parse_aspect_ratio(self.aspect)
        else:
            values = tuple(float(value) for value in self.coords)
            if mode == "percent":
                region = region_from_percentages(info.width, info.height, *values)
            else:
                if any(not value.is_integer() for value in values):
                    raise ValueError(
                        "Pixel crop coordinates and dimensions must be integers."
                    )
                region = CropRegion(*(int(value) for value in values))
            aspect_ratio = None

        resize_text = self.resize.strip().lower()
        resize = None
        if resize_text:
            width, height = resize_text.split("x", maxsplit=1)
            resize = int(width), int(height)
        start_text = self.start.strip()
        end_text = self.end.strip()
        duration_text = self.duration.strip()
        if duration_text:
            start_text, end_text = duration_text.split(":", maxsplit=1)
        keyframes: tuple[CropKeyframe, ...] = ()
        if include_keyframes:
            keyframes = zoomed or (
                tuple(self.keyframes) if len(self.keyframes) >= 2 else ()
            )
        return CropRequest(
            region=region,
            aspect_ratio=aspect_ratio,
            position=(
                self.position
                if mode == "aspect"
                and self.aspect_region is None
                and base_region is None
                else "center"
            ),
            resize=resize,
            video_codec=self.codec,
            audio_codec=self.audio_codec,
            crf=int(self.crf),
            preset=self.preset,
            encoding_profile=self.profile,
            start_time=float(start_text) if start_text else None,
            end_time=float(end_text) if end_text else None,
            flip=_FLIP_DIRECTIONS[self.flip],
            rotate=int(self.rotate),
            keyframes=keyframes,
        )

    @staticmethod
    def request_region(request: CropRequest, info: VideoInfo) -> CropRegion:
        if request.region is not None:
            return request.region
        if request.aspect_ratio is None:
            raise ValueError("Crop job must provide a region or aspect ratio.")
        return calculate_center_crop(
            info.width,
            info.height,
            parse_aspect_ratio(request.aspect_ratio),
            info.sample_aspect_ratio,
            position=request.position,
        )

    def active_crop_region(self) -> CropRegion | None:
        if self.info is None:
            return None
        try:
            region = self.request_region(
                self.current_request(include_keyframes=False), self.info
            )
        except (ValueError, VideoCropError):
            return None
        self.last_region = region
        return region

    def apply_request(self, request: CropRequest) -> None:
        info = self.info
        if info is None:
            return
        self.aspect_region = None
        self.keyframe_sizes = {}
        self.box_edited = False
        region = self.request_region(request, info)
        if request.keyframes:
            self.keyframe_sizes = {
                keyframe.time: (region.width, region.height)
                for keyframe in request.keyframes
            }
        if request.aspect_ratio is not None:
            self.mode = "aspect"
            self.aspect = str(request.aspect_ratio)
        else:
            self.mode = "pixels"
            self.coords = [str(v) for v in (region.x, region.y, region.width, region.height)]
        self.position = request.position
        self.resize = (
            f"{request.resize[0]}x{request.resize[1]}" if request.resize else ""
        )
        self.start = "" if request.start_time is None else str(request.start_time)
        self.end = "" if request.end_time is None else str(request.end_time)
        self.duration = ""
        self.codec = request.video_codec
        self.audio_codec = request.audio_codec
        self.profile = request.encoding_profile
        profile_crf, profile_preset = encoding_profile_settings(request.encoding_profile)
        self.crf = str(request.crf if request.crf is not None else profile_crf)
        self.preset = request.preset if request.preset is not None else profile_preset
        if len(request.flip) == 2:
            self.flip = "both"
        else:
            self.flip = request.flip[0] if request.flip else "none"
        self.rotate = str(request.rotate)
        self.keyframes = list(request.keyframes)
        if request.keyframes:
            self.interpolation = request.keyframes[0].interpolation
        self.settings_changed.emit()
        self.keyframes_changed.emit()

    # ------------------------------------------------------------- aspect/snap
    def target_pixel_ratio(self) -> Fraction | None:
        if self.info is None:
            return None
        try:
            ratio = parse_aspect_ratio(self.aspect)
        except (ValueError, VideoCropError):
            return None
        return ratio / self.info.sample_aspect_ratio

    def snap_to_ratio(self, region: CropRegion) -> CropRegion:
        target = self.target_pixel_ratio()
        if target is None or self.info is None:
            return region
        width, height = fit_dimensions(
            target,
            min(max(region.width, target.numerator * 2), self.info.width),
            min(max(region.height, target.denominator * 2), self.info.height),
        )
        x = max(0, min(region.x, self.info.width - width))
        y = max(0, min(region.y, self.info.height - height))
        return CropRegion(x, y, width, height)

    def region_caption(self, region: CropRegion) -> str:
        ratio = Fraction(region.width, region.height)
        if self.info is not None:
            ratio *= self.info.sample_aspect_ratio
        reduced = ratio.limit_denominator(64)
        if abs(float(reduced) - float(ratio)) < 1e-9:
            label = f"{reduced.numerator}:{reduced.denominator}"
        else:
            label = f"~{float(ratio):.2f}:1"
        return f"{label}   {region.width}x{region.height}"

    def apply_region_to_mode(self, region: CropRegion, *, snap: bool = True) -> None:
        if self.mode == "aspect":
            self.aspect_region = self.snap_to_ratio(region) if snap else region
            return
        if self.mode == "percent" and self.info is not None:
            percentages = (
                region.x / self.info.width * 100,
                region.y / self.info.height * 100,
                region.width / self.info.width * 100,
                region.height / self.info.height * 100,
            )
            self.coords = [f"{v:.2f}".rstrip("0").rstrip(".") for v in percentages]
            return
        self.coords = [str(v) for v in (region.x, region.y, region.width, region.height)]

    def region_from_gesture(
        self,
        action: str,
        start: tuple[int, int],
        point: tuple[int, int],
        initial: CropRegion | None,
    ) -> CropRegion | None:
        if self.info is None:
            return None
        region = region_from_drag(
            action, start, point, initial, (self.info.width, self.info.height)
        )
        if region is not None and action != "move" and self.mode == "aspect":
            return self.snap_to_ratio(region)
        return region

    def commit_box_edit(self, region: CropRegion) -> None:
        self.apply_region_to_mode(region)
        if self.keyframes:
            self.box_edited = True
            self.notice.emit("Box moved - choose Add keyframe to keep it here")
        self.settings_changed.emit()

    def sync_box_to_playhead(self, timestamp: float) -> None:
        if self.info is None or len(self.keyframes) < 2 or self.box_edited:
            return
        try:
            base_region, zoomed = self.zoomed_keyframes()
        except CropValidationError:
            return
        base = base_region or self.active_crop_region()
        if base is None:
            return
        window = keyframe_window(
            zoomed or tuple(self.keyframes), timestamp, base.width, base.height
        )
        self.apply_region_to_mode(CropRegion(*window), snap=False)

    # --------------------------------------------------------------------- jobs
    def _validated_request(self) -> tuple[CropRequest, CropRegion]:
        info = self.info
        if info is None:
            raise ValueError("Load an input video before adding crop regions.")
        request = self.current_request()
        region = self.request_region(request, info)
        validate_region(region, info.width, info.height)
        self.validate_request_keyframes(request, region)
        return request, region

    def validate_request_keyframes(
        self, request: CropRequest, region: CropRegion
    ) -> None:
        if not request.keyframes or self.info is None:
            return
        validate_keyframes(
            request.keyframes,
            region.width,
            region.height,
            self.info.width,
            self.info.height,
            self.info.duration,
        )

    def add_job(self) -> None:
        request, _ = self._validated_request()
        self.saved_regions.append(request)
        self.jobs_changed.emit()
        self.notice.emit(f"{len(self.saved_regions)} crop job(s) queued")

    def update_job(self, index: int) -> None:
        request, _ = self._validated_request()
        self.saved_regions[index] = request
        self.jobs_changed.emit()
        self.notice.emit(f"Updated crop job {index + 1}")

    def remove_job(self, index: int) -> None:
        del self.saved_regions[index]
        self.jobs_changed.emit()
        self.notice.emit(f"{len(self.saved_regions)} crop job(s) queued")

    def edit_job(self, index: int) -> None:
        self.apply_request(self.saved_regions[index])
        self.notice.emit(f"Editing crop job {index + 1}")

    def job_label(self, index: int, request: CropRequest) -> str:
        assert self.info is not None
        region = self.request_region(request, self.info)
        interval = ""
        if request.start_time is not None or request.end_time is not None:
            interval = (
                f", {request.start_time if request.start_time is not None else 'start'}"
                f"-{request.end_time if request.end_time is not None else 'end'}s"
            )
        resize = (
            f" -> {request.resize[0]}x{request.resize[1]}"
            if request.resize is not None
            else ""
        )
        transforms = [f"flip {direction}" for direction in request.flip]
        if request.rotate:
            transforms.append(f"rotate {request.rotate}")
        if request.keyframes:
            transforms.append(f"{len(request.keyframes)} keyframes")
        transform_label = f", {', '.join(transforms)}" if transforms else ""
        profile_crf, _ = encoding_profile_settings(request.encoding_profile)
        crf = request.crf if request.crf is not None else profile_crf
        return (
            f"{index:02d}  {region.width}x{region.height} at {region.x},{region.y}"
            f"{resize}{interval}  |  {request.encoding_profile}, "
            f"{request.video_codec} CRF {crf}{transform_label}"
        )

    def timeline_requests(self) -> list[CropRequest]:
        if self.saved_regions:
            return list(self.saved_regions)
        if self.info is None:
            return []
        try:
            return [self.current_request()]
        except (ValueError, VideoCropError):
            return []

    # ---------------------------------------------------------------- keyframes
    def add_keyframe(self) -> None:
        if self.info is None:
            raise ValueError("Load an input video before adding keyframes.")
        region = self.active_crop_region()
        if region is None:
            raise ValueError("Set a valid crop box before adding a keyframe.")
        time = round(float(self.playhead), 3)
        self.keyframes = [item for item in self.keyframes if item.time != time]
        self.keyframes.append(
            CropKeyframe(time=time, x=region.x, y=region.y, interpolation=self.interpolation)
        )
        self.keyframes.sort(key=lambda item: item.time)
        self.keyframe_sizes[time] = (region.width, region.height)
        self.box_edited = False
        self.keyframes_changed.emit()
        self.settings_changed.emit()
        self.notice.emit(
            f"Keyframe at {format_time(time)} ({len(self.keyframes)} total)"
        )

    def update_keyframe(self, index: int) -> None:
        region = self.active_crop_region()
        if region is None:
            raise ValueError("Set a valid crop box before moving a keyframe.")
        existing = self.keyframes[index]
        self.keyframes[index] = CropKeyframe(
            time=existing.time,
            x=region.x,
            y=region.y,
            interpolation=self.interpolation,
        )
        self.keyframe_sizes[existing.time] = (region.width, region.height)
        self.box_edited = False
        self.keyframes_changed.emit()
        self.settings_changed.emit()
        self.notice.emit(f"Moved keyframe {index + 1}")

    def remove_keyframe(self, index: int) -> None:
        del self.keyframes[index]
        self.keyframes_changed.emit()
        self.settings_changed.emit()
        self.notice.emit(f"{len(self.keyframes)} keyframe(s)")

    def clear_keyframes(self) -> None:
        self.keyframes.clear()
        self.keyframe_sizes.clear()
        self.box_edited = False
        self.keyframes_changed.emit()
        self.settings_changed.emit()
        self.notice.emit("Keyframes cleared")

    def keyframe_label(self, index: int) -> str:
        keyframe = self.keyframes[index]
        try:
            _, zoomed = self.zoomed_keyframes()
        except CropValidationError:
            zoomed = ()
        zooms = {item.time: item.zoom for item in zoomed}
        size = self.keyframe_sizes.get(keyframe.time)
        size_label = f"  {size[0]}x{size[1]}" if size is not None else ""
        zoom = zooms.get(keyframe.time, 1.0)
        zoom_label = f"  {zoom:.2f}x" if zoom != 1.0 else ""
        return (
            f"{index + 1:02d}  {format_time(keyframe.time):>8}   "
            f"x={keyframe.x} y={keyframe.y}  {keyframe.interpolation}"
            f"{size_label}{zoom_label}"
        )

    def keyframe_summary(self) -> str:
        if not self.keyframes:
            return "No keyframes: the crop stays still."
        window = self.active_crop_region()
        size = f"{window.width}x{window.height}" if window else "current"
        if len(self.keyframes) == 1:
            return f"1 keyframe so far. Add another to start moving the {size} window."
        try:
            base_region, zoomed = self.zoomed_keyframes()
        except CropValidationError as error:
            return str(error)
        span = self.keyframes[-1].time - self.keyframes[0].time
        if base_region is not None and any(item.zoom != 1.0 for item in zoomed):
            closest = max(item.zoom for item in zoomed)
            return (
                f"{len(self.keyframes)} keyframes zoom between "
                f"{base_region.width}x{base_region.height} and "
                f"{round(base_region.width / closest)}x"
                f"{round(base_region.height / closest)} over {span:.2f} s. "
                f"The export is {base_region.width}x{base_region.height}, so "
                "zoomed-in parts are scaled up."
            )
        return (
            f"{len(self.keyframes)} keyframes move a {size} window over "
            f"{span:.2f} s, into one output. The window holds its first and last "
            "position outside that range."
        )

    # ------------------------------------------------------------------- export
    def prepare_export(
        self, source_text: str, output_text: str
    ) -> tuple[Path, Path, tuple[CropRequest, ...]]:
        source_text, output_text = source_text.strip(), output_text.strip()
        if not source_text:
            raise ValueError("Choose an input video.")
        if not output_text:
            raise ValueError("Choose an output path.")
        source = Path(source_text).expanduser()
        output = Path(output_text).expanduser()
        info = self.info
        if info is None or source.resolve() != Path(info.path):
            raise ValueError("Choose and load a valid input video first.")
        current_request = self.current_request()
        validate_region(
            self.request_region(current_request, info), info.width, info.height
        )
        requests = tuple(self.saved_regions) or (current_request,)
        for request in requests:
            region = self.request_region(request, info)
            validate_region(region, info.width, info.height)
            self.validate_request_keyframes(request, region)
        return source, output, requests


__all__ = [
    "EditorModel",
    "FLIPS",
    "MODES",
    "POSITIONS",
    "ROTATIONS",
    "format_time",
    "planned_outputs",
    "region_from_drag",
]
