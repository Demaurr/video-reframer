# video-reframer

A small, independently reusable Python video reframing library (crop, pan and
zoom) with an FFmpeg-backed CLI. The CLI and Python API use the same crop and
validation logic. FFmpeg and FFprobe must be installed and available on `PATH`;
no Python runtime dependencies are required.

The project ships as two distributions from one repository:

| Distribution | Contents | Dependencies |
| --- | --- | --- |
| `video-reframer` | `video_reframer` library + `video-reframer` CLI | none |
| `video-reframer-gui` | PySide6 desktop editor (`video-reframer-gui`) | `video-reframer`, PySide6 |

## Install

From this directory:

```powershell
python -m pip install .          # library + CLI only
python -m pip install ./gui      # optional: desktop app (also installs the library)
```

Check the installed version with `video-reframer --version` or
`video_reframer.__version__`. Versions follow [Semantic Versioning](https://semver.org/);
see [CHANGELOG.md](docs/CHANGELOG.md).

Or run the CLI directly without installing:

```powershell
python -m video_reframer.cli.main input.mp4 --region 400 100 800 800 --output cropped.mp4
```

## CLI

Choose a display-oriented pixel rectangle:

```powershell
video-reframer input.mp4 --region 400 100 800 800 --output cropped.mp4
```

Add `--dry-run` to validate the crop and print the resolved region, output
dimensions, timeline interval, and encoding settings without encoding or
creating output files/directories:

```powershell
video-reframer input.mp4 --region 400 100 800 800 --start-time 1 --end-time 4 `
    --output cropped.mp4 --dry-run
```

Repeat `--region` to export multiple pixel crops from one input. Each output
is named from the input file and numbered in the selected output directory:

```powershell
python -m video_reframer.cli.main input.mp4 `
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
python -m video_reframer.cli.main input.mp4 `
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

A job can also move its crop window over time with `keyframes`, an array of at
least two `{"time": seconds, ...}` objects that each set either `x` and `y` or
a named `position`, plus an optional `interpolation`. A job-level
`keyframe_interpolation` sets the default for that job's keyframes. This gives
each output its own motion, which repeated `--keyframe` options cannot express:

```powershell
python -m video_reframer.cli.main input.mp4 --output-dir crops `
    --job '{"aspect_ratio":"1:1","keyframes":[{"time":0,"position":"top"},{"time":8,"position":"bottom"}],"keyframe_interpolation":"ease"}' `
    --job '{"region":[0,0,360,640],"keyframes":[{"time":0,"x":0,"y":0},{"time":5,"x":360,"y":0}],"duration":"1:6"}'
```

Or specify the crop rectangle as percentages of the source frame width and
height:

```powershell
video-reframer input.mp4 --region-percent 25 10 50 80 --output cropped.mp4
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
video-reframer input.mp4 --region-percent 25 10 50 80 --start-time 12.5 --end-time 30 --output clip.mp4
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

### Cancelling a job

Press `Ctrl+C` to cancel a running crop from the command line: FFmpeg is
stopped, the unfinished output file is removed, and the command exits with
status `130`. Outputs already finished by a multi-output run are kept.

Python callers can cancel from any thread with a `CancelToken`:

```python
from video_reframer import CancelToken, OperationCancelledError, VideoCropper

token = CancelToken()
# ... elsewhere: token.cancel()
try:
    VideoCropper().crop("in.mp4", "out.mp4", region, cancel_token=token)
except OperationCancelledError:
    ...  # FFmpeg was stopped and the partial out.mp4 was deleted
```

`crop_many` accepts the same `cancel_token` and stops before starting the next
output.

Or create a centered crop using a common aspect ratio:

```powershell
video-reframer input.mp4 --aspect-ratio 9:16 --output vertical.mp4
video-reframer input.mp4 --aspect-ratio 1:1 --resize 1080x1080 --output square.mp4
```

Position an aspect-ratio crop using an anchor. Anchors are `center`, `top`,
`bottom`, `left`, `right`, `top-left`, `top-right`, `bottom-left`, and
`bottom-right`. An axis not specified by the anchor remains centered. The crop
is sized to hit the requested ratio exactly while keeping both dimensions even,
so a 16:9 crop of a 720x1280 frame is 704x396 rather than a 720x404 box that is
only approximately 16:9:

```powershell
video-reframer input.mp4 --aspect-ratio 9:16 --position top --output vertical-top.mp4
```

Flip or rotate the cropped frame:

```powershell
video-reframer input.mp4 --region 400 100 800 800 --flip horizontal --output flipped.mp4
video-reframer input.mp4 --region 400 100 800 800 --rotate 90 --output rotated.mp4
```

`--flip` accepts `horizontal` or `vertical`; repeat it to apply both flips.
`--rotate` accepts clockwise `90`, `180`, or `270` degrees. Transforms apply
after cropping and before `--resize`. Without resizing, quarter-turn rotation
swaps output width and height. Both options also work with repeated regions
and can be set independently in each `--job` JSON object.

## Moving crops (keyframes)

Repeat `--keyframe` to move one crop window over time and produce a single
output. Unlike repeated `--region`, which writes one file per region, the
window keeps a fixed size and only its position changes, so a subject can stay
framed for the whole clip:

```powershell
video-reframer input.mp4 --region 0 0 800 800 `
    --keyframe 0:100:100 `
    --keyframe 5:300:100 `
    --keyframe 10:500:100 `
    --output tracked.mp4
```

Keyframe times are **source** timestamps, so they keep their meaning alongside
`--start-time`, `--end-time`, and `--duration`. The window holds the first
position before the first keyframe and the last position after the last one,
and the engine interpolates between them. `--region` and `--aspect-ratio`
supply only the window **size** here; the keyframes supply every position.

A keyframe takes either pixels (`TIME:X:Y`) or a named anchor
(`TIME:ANCHOR`), using the same anchors as `--position`:

```powershell
video-reframer input.mp4 --aspect-ratio 1:1 --keyframe 0:top --keyframe 8:bottom `
    --output pan-down.mp4
```

An optional trailing interpolation sets how the window reaches the *next*
keyframe. `linear` moves at a constant rate, `hold` keeps the position and
then jumps, and `ease` accelerates and decelerates. `--keyframe-interpolation`
changes the default for keyframes that do not name one:

```powershell
video-reframer input.mp4 --aspect-ratio 9:16 `
    --keyframe 1:center:hold `
    --keyframe 110:center `
    --keyframe 200:top-left `
    --output focus.mp4
```

That holds a centered 9:16 window from 1s to 110s, glides to the top-left
corner between 110s and 200s, and holds there to the end. Replace the middle
keyframe's interpolation with `hold` to cut straight to the corner at 200s
instead.

Keyframes are validated before encoding: times must increase, must fall within
the video duration, and every position must keep the window inside the frame.
`--dry-run` prints the resolved window size and each position. Keyframes can
also be saved in a named configuration, and anchors are stored by name so they
resolve against whichever source the configuration is applied to.

### Zooming between keyframes

A keyframe can also carry a **zoom factor**, so the window changes size as well
as position. `1` is the base window, `2` is twice as close (a half-size
window), `0.5` would be twice as wide. Add it after the position:

```powershell
video-reframer input.mp4 --aspect-ratio 16:9 `
    --keyframe 0:center:1 `
    --keyframe 8:120:430:2 `
    --output zoom-in.mp4
```

The output is the **largest** window in the set, so wide shots stay
pixel-exact and only the zoomed-in parts are scaled up. A named anchor is
resolved against that keyframe's own zoomed window, so `8:top:2` puts the
half-size window at the top rather than the base window.

Because the window is resized, every frame is scaled to that one output size.
Zoomed-in stretches are therefore softer than the wide ones, which is inherent
to zooming rather than a quality setting. Keep one aspect ratio across the
keyframes: the ratio is taken from the base window, so mixing ratios would
stretch the picture.

Zoom interpolates with the same `linear`, `hold`, and `ease` modes as position,
and a zooming export is encoded at a constant frame rate matching the source,
so variable-frame-rate input is normalised.

`--keyframe` describes one moving window, so it cannot be combined with
repeated regions, and it cannot be mixed with `--job`. Inside `--job`, a
keyframe object takes the same `zoom` field. To give several outputs
their own motion in one run, put a `keyframes` array inside each `--job`
object instead.

## Encoding profiles

Choose a named profile for common speed/size tradeoffs:

```powershell
video-reframer input.mp4 --region 400 100 800 800 --encoding-profile fast --output fast.mp4
video-reframer input.mp4 --region 400 100 800 800 --encoding-profile balanced --output balanced.mp4
video-reframer input.mp4 --region 400 100 800 800 --encoding-profile small --output small.mp4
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
video-reframer config create socials `
    --aspect-ratio 9:16 --position top `
    --start-time 1 --end-time 8 `
    --encoding-profile small `
    --log-file logs/socials.log

video-reframer config list
video-reframer config show socials
video-reframer input.mp4 --config socials --output vertical.mp4
```

Command-line options override saved values. For example, pass a different
`--region` or `--encoding-profile` when applying a configuration to customize
that run. Use `video-reframer config create socials --force ...` to replace an
existing configuration, or `video-reframer config delete socials` to remove it.
Configurations are stored as readable JSON files in the user's configuration
directory (`%APPDATA%\video-reframer\configs` on Windows, or
`~/.config/video-reframer/configs` on other platforms). Set
`VIDEO_REFRAMER_CONFIG_HOME` to use a different directory.

Each crop command writes an operation log to `logs/video-reframer.log` under the
current working directory. Supply `--log-file PATH` to select another file;
the option can also be saved in a named configuration. Parent directories are
created automatically. `--log-file` on the command line overrides the saved
log path.

## Desktop app

The graphical editor is a separate, optional package so the library and CLI stay
dependency-free. Install `video-reframer-gui` (see [gui/README.md](gui/README.md))
to get the `video-reframer-gui` command.

Inspect metadata without cropping:

```powershell
video-reframer input.mp4 --info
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
from video_reframer import CropKeyframe, CropRegion, CropRequest, VideoCropper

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

cropper.crop(
    "input.mp4",
    "tracked.mp4",
    region=CropRegion(x=0, y=0, width=800, height=800),
    keyframes=(
        CropKeyframe(time=0, x=100, y=100),
        CropKeyframe(time=5, x=300, y=100),
        CropKeyframe(time=10, x=500, y=100, interpolation="ease"),
    ),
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
python -m pip install -e ".[dev]" -e "./gui[dev]"
python -m pytest            # library tests (tests/) and GUI tests (gui/tests/)
```

The GUI tests run headless (`QT_QPA_PLATFORM=offscreen`).
