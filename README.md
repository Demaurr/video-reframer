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

Add `--dry-run` to validate the crop and print the resolved region, output
dimensions, timeline interval, and encoding settings without encoding or
creating output files/directories:

```powershell
video-crop input.mp4 --region 400 100 800 800 --start-time 1 --end-time 4 `
    --output cropped.mp4 --dry-run
```

Repeat `--region` to export multiple pixel crops from one input. Each output
is named from the input file and numbered in the selected output directory:

```powershell
python -m video_crop.cli.main input.mp4 `
    --region 0 0 800 800 `
    --region 400 100 800 800 `
    --output-dir crops
```

Percentage regions can also be repeated with `--region-percent`. These
convenience forms apply the same time interval, resize, and encoding options
to every output.
Existing output files are not replaced unless `--overwrite` is supplied.
For independent settings on each output, use repeatable `--job` JSON objects
or the reusable `VideoCropper.crop_many(...)` API with `CropRequest` objects.

Each job can specify its own crop, time interval, resize, codecs, CRF, preset,
encoding profile, flip, and rotation. For example, crop one region from 1–4
seconds and another from 6–9:

```powershell
python -m video_crop.cli.main input.mp4 `
    --job '{"region":[0,0,800,800],"start_time":1,"end_time":4,"resize":"720x720","crf":20}' `
    --job '{"region_percent":[25,10,50,80],"duration":"6:9","encoding_profile":"fast"}' `
    --output-dir crops
```

Each job must define exactly one of `region` (pixel `[x,y,width,height]`),
`region_percent` (percentage `[x,y,width,height]`), or `aspect_ratio` (such as
`"9:16"`). Optional per-job settings are `position`, `start_time`, `end_time`,
`duration` (`"start:end"`), `resize` (`"WIDTHxHEIGHT"` or a two-number array),
`video_codec`, `audio_codec`, `crf`, `preset`, `flip` (a direction or an array
of directions), `encoding_profile` (`fast`, `balanced`, or `small`), and
`rotate` (`90`, `180`, or `270`). If omitted, the normal CLI options/defaults
are used. A job's `duration` overrides that job's individual time bounds.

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

Flip or rotate the cropped frame:

```powershell
video-crop input.mp4 --region 400 100 800 800 --flip horizontal --output flipped.mp4
video-crop input.mp4 --region 400 100 800 800 --rotate 90 --output rotated.mp4
```

`--flip` accepts `horizontal` or `vertical`; repeat it to apply both flips.
`--rotate` accepts clockwise `90`, `180`, or `270` degrees. Transforms apply
after cropping and before `--resize`. Without resizing, quarter-turn rotation
swaps output width and height. Both options also work with repeated regions
and can be set independently in each `--job` JSON object.

## Encoding profiles

Choose a named profile for common speed/size tradeoffs:

```powershell
video-crop input.mp4 --region 400 100 800 800 --encoding-profile fast --output fast.mp4
video-crop input.mp4 --region 400 100 800 800 --encoding-profile balanced --output balanced.mp4
video-crop input.mp4 --region 400 100 800 800 --encoding-profile small --output small.mp4
```

`fast` uses CRF 23 with FFmpeg's `ultrafast` preset, `balanced` uses the
existing CRF 18 and `medium` defaults, and `small` uses CRF 24 with the `slow`
preset to favor a smaller file at the cost of processing time and some quality.
These profiles target CRF-based encoders such as the default `libx264`.
Specify `--crf` or `--preset` to override either profile setting; the
`--encoding-profile` and those individual settings are also available per job.
Audio remains stream-copied by default.

## Named configurations and logs

Save reusable crop and encoding settings under a name. Configurations can
include a crop region or aspect ratio, position, time bounds, resize, codecs,
encoding profile, CRF/preset overrides, flips, rotation, and a log-file path:

```powershell
video-crop config create socials `
    --aspect-ratio 9:16 --position top `
    --start-time 1 --end-time 8 `
    --encoding-profile small `
    --log-file logs/socials.log

video-crop config list
video-crop config show socials
video-crop input.mp4 --config socials --output vertical.mp4
```

Command-line options override saved values. For example, pass a different
`--region` or `--encoding-profile` when applying a configuration to customize
that run. Use `video-crop config create socials --force ...` to replace an
existing configuration, or `video-crop config delete socials` to remove it.
Configurations are stored as readable JSON files in the user's configuration
directory (`%APPDATA%\video-crop\configs` on Windows, or
`~/.config/video-crop/configs` on other platforms). Set
`VIDEO_CROP_CONFIG_HOME` to use a different directory.

Each crop command writes an operation log to `logs/video-crop.log` under the
current working directory. Supply `--log-file PATH` to select another file;
the option can also be saved in a named configuration. Parent directories are
created automatically. `--log-file` on the command line overrides the saved
log path.

## Desktop test application

Launch the Tkinter-based tester with:

```powershell
python -m video_crop.desktop.main
```

The UI uses the same Python crop API as the CLI. It provides source metadata
and a frame preview with the crop overlay, pixel/percentage/aspect-ratio crop
settings, position anchors, time bounds, resizing, encoding options, and live
progress. Each queued crop job keeps its own settings. Select a job and choose
**Edit selected** to load its settings, then choose **Update selected** to save
changes. Add jobs to create multiple outputs from the same source; outputs are
numbered beside the selected output path. Tkinter is included with many Python
installations; FFmpeg and FFprobe must be available on `PATH`. Select the
encoding profile for a job; the CRF and FFmpeg preset fields update to its
defaults and can then be adjusted independently.

Use **Preview transformed crop** to inspect the current crop, flip, rotation,
and resize at the playhead before exporting. This decodes and displays one
frame without creating an output video. Scrubbing the timeline updates the
transformed preview; choose **Show source** to return to the original frame and
crop overlay.

Drag outside the crop on the preview to draw a freeform rectangle; hold Shift
while dragging to draw over the current crop. Drag inside the rectangle to move
it, or drag one of its handles to resize it. The pixel coordinate fields update
to match. Scrub the media timeline to preview a frame, then use **Set start
here** and **Set end here** to mark the trim interval. The time fields remain
editable for precise values. Export progress shows percentage and elapsed/total
time. The active crop rectangle uses a hand cursor when it can be moved. The
media timeline shows a separate colored trim-range lane for each queued crop;
solid lines mark starts, dashed lines mark ends, and lane numbers match the
crop-job list colors. The crop settings also include horizontal/vertical flips
and clockwise 90°, 180°, and 270° rotations.

Inspect metadata without cropping:

```powershell
video-crop input.mp4 --info
```

Encoding defaults to H.264 (`libx264`) with the `balanced` profile (CRF 18,
`medium` preset). Audio streams are copied without re-encoding. Use
`--encoding-profile` to select `fast`, `balanced`, or `small`, or use
`--video-codec`, `--audio-codec`, `--crf`, and `--preset` to adjust the
individual settings. Existing outputs are not replaced unless `--overwrite`
is supplied.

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
from video_crop import CropRegion, CropRequest, VideoCropper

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

cropper.crop(
    "input.mp4",
    "short-clip.mp4",
    region=CropRegion(x=100, y=100, width=800, height=800),
    start_time=12.5,
    end_time=30,
    encoding_profile="small",
)

cropper.crop_many(
    "input.mp4",
    "crops",
    [
        CropRequest(
            region=CropRegion(x=0, y=0, width=800, height=800),
            start_time=1,
            end_time=4,
            resize=(720, 720),
        ),
        CropRequest(
            region=CropRegion(x=400, y=100, width=800, height=800),
            start_time=6,
            end_time=9,
            encoding_profile="fast",
        ),
    ],
)
```

Each `CropRequest` can independently set a pixel region or aspect ratio,
position, time bounds, resize, video/audio codecs, encoding profile, CRF,
preset, flips, and rotation. An explicit CRF or preset overrides that setting
from the profile. Pass `flip=("horizontal",)` or
`flip=("vertical", "horizontal")`; `rotate` is clockwise degrees (`90`, `180`,
or `270`). The `VideoCropper.crop` and `crop_many` methods accept a flip
direction string or a sequence. The public API is independent of the CLI, so
another application can reuse the same probe, crop calculations, validation,
and FFmpeg execution.

## Tests

```powershell
python -m pytest
```
