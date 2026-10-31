# Video Crop

A small, independently reusable Python video crop engine with an FFmpeg-backed
CLI. The CLI and Python API use the same crop and validation logic. FFmpeg and
FFprobe must be installed and available on `PATH`; no Python runtime
dependencies are required.

## Install

From this directory:

```powershell
python -m pip install .
```

Or run the CLI directly without installing:

```powershell
python -m video_crop.cli.main input.mp4 --region 400 100 800 800 --output cropped.mp4
```

## CLI

Choose a display-oriented pixel rectangle:

```powershell
video-crop input.mp4 --region 400 100 800 800 --output cropped.mp4
```

Or specify the crop rectangle as percentages of the source frame width and
height:

```powershell
video-crop input.mp4 --region-percent 25 10 50 80 --output cropped.mp4
```

Percentage values are `X`, `Y`, `WIDTH`, and `HEIGHT`, each from 0 to 100.
Coordinates are relative to the frame's top-left corner; width and height
percentages are relative to the full frame dimensions. Values are converted
to the nearest pixel, then checked against the frame boundaries like pixel
coordinates.

Use `--start-time` and `--end-time` to crop only part of the video's timeline.
Times are measured in seconds from the beginning of the input. Omit either
bound to use the start or end of the video:

```powershell
video-crop input.mp4 --region-percent 25 10 50 80 --start-time 12.5 --end-time 30 --output clip.mp4
```

The selected interval is applied to both video and audio. Progress reflects
the selected interval's duration, and the final summary displays the interval.
The bounds work independently: `--start-time 12.5` keeps everything from
12.5 seconds to the end, while `--end-time 30` keeps the video from the
beginning through 30 seconds.

Alternatively, `--duration START_SECONDS:END_SECONDS` sets both interval
bounds at once. For example, `--duration 12.5:30` selects the same interval as
`--start-time 12.5 --end-time 30`. When `--duration` is present, it takes
precedence over either individual time option.

After a successful crop, the CLI reports the input and output dimensions,
selected crop, percentage of the original frame retained, duration, codecs,
and output file size. Crop regions must fit entirely inside the source video;
errors include the source dimensions and maximum crop size at the requested
position.

While encoding, it also updates a live terminal progress line with elapsed
time, total duration, completion percentage, and FFmpeg encoding speed. Python
callers can receive the same updates with the optional `progress_callback`
argument to `VideoCropper.crop`.

Or create a centered crop using a common aspect ratio:

```powershell
video-crop input.mp4 --aspect-ratio 9:16 --output vertical.mp4
video-crop input.mp4 --aspect-ratio 1:1 --resize 1080x1080 --output square.mp4
```

Position an aspect-ratio crop using an anchor. Anchors are `center`, `top`,
`bottom`, `left`, `right`, `top-left`, `top-right`, `bottom-left`, and
`bottom-right`. An axis not specified by the anchor remains centered:

```powershell
video-crop input.mp4 --aspect-ratio 9:16 --position top --output vertical-top.mp4
```

## Desktop test application

Launch the Tkinter-based tester with:

```powershell
python -m video_crop.desktop.main
```

The UI uses the same Python crop API as the CLI. It provides source metadata
and a frame preview with the crop overlay, pixel/percentage/aspect-ratio crop
settings, position anchors, time bounds, resizing, encoding options, and live
progress. Tkinter is included with many Python installations; FFmpeg and
FFprobe must be available on `PATH`.

Inspect metadata without cropping:

```powershell
video-crop input.mp4 --info
```

Encoding defaults to H.264 (`libx264`), CRF 18, and the `medium` preset. Audio
streams are copied without re-encoding. Use `--video-codec`, `--audio-codec`,
`--crf`, and `--preset` to change those settings. Existing outputs are not
replaced unless `--overwrite` is supplied.

Crop coordinates refer to the displayed frame after right-angle rotation is
applied. Aspect-ratio crops account for sample aspect ratio and are centered
unless a different `--position` anchor is specified.
When using the default H.264 encoder, output width and height must be even for
the default 4:2:0 pixel format; invalid output sizes are rejected with a
corrective message. `--resize` specifies the exact output pixel dimensions and
normalizes the output to square pixels. Cropping does not change the video
duration.

## Python API

```python
from video_crop import CropRegion, VideoCropper

cropper = VideoCropper()
info = cropper.probe("input.mp4")
print(info.width, info.height, info.duration, info.audio_codec)

cropper.crop(
    "input.mp4",
    "cropped.mp4",
    region=CropRegion(x=400, y=100, width=800, height=800),
)

cropper.crop(
    "input.mp4",
    "vertical.mp4",
    aspect_ratio="9:16",
)

video_crop.crop(
    "input.mp4",
    "short-clip.mp4",
    region=CropRegion(x=100, y=100, width=800, height=800),
    start_time=12.5,
    end_time=30,
)
```

The public API is independent of the CLI, so another application can reuse the
same probe, crop calculations, validation, and FFmpeg execution.

## Tests

```powershell
python -m pytest
```
