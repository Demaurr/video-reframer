# Generated Crop Examples

These example outputs were generated from the sample videos in `tests/videos`
using the project's CLI. All examples use H.264 with the `ultrafast` preset,
CRF 26, and copied AAC audio.

| Folder | Input | Features | CLI options |
| --- | --- | --- | --- |
| `01-pixel-region` | `DCrdzShMDGd.mp4` | Pixel crop | `--region 180 160 360 640` |
| `02-percentage-region` | `DCrSsLtKIFW.mp4` | Relative crop | `--region-percent 25 10 50 80` |
| `03-aspect-ratio` | `DKomN2LTme-.mp4` | Center square crop | `--aspect-ratio 1:1` |
| `04-resize` | `DCrdzShMDGd.mp4` | Pixel crop and resize | `--region 180 160 360 640 --resize 180x320` |
| `05-start-time-only` | `DCrdzShMDGd.mp4` | Start bound only | `--region 0 0 720 800 --start-time 2` |
| `06-end-time-only` | `DCrSsLtKIFW.mp4` | End bound only | `--region 0 0 720 800 --end-time 4` |
| `07-duration-interval` | `DKomN2LTme-.mp4` | Explicit interval | `--region 0 0 720 800 --duration 2:5` |
| `08-combined-percentage-and-duration` | `DCrdzShMDGd.mp4` | Relative crop and interval | `--region-percent 0 0 100 50 --duration 2:4` |
| `09-crop-alignment` | `DCrdzShMDGd.mp4` | Top and bottom square anchors | `--aspect-ratio 1:1 --position top` / `bottom` |
| `10-multiple-regions` | `DCrdzShMDGd.mp4` | Two independent regions from one input | Repeated `--region` and `--output-dir` |
| `11-horizontal-flip` | `DCrdzShMDGd.mp4` | Horizontal flip | `--region 0 0 360 640 --flip horizontal` |
| `12-vertical-flip` | `DCrdzShMDGd.mp4` | Vertical flip | `--region 0 0 360 640 --flip vertical` |
| `13-rotation-90` | `DCrdzShMDGd.mp4` | Clockwise 90° rotation | `--region 0 0 360 640 --rotate 90` |
| `14-rotation-180` | `DCrdzShMDGd.mp4` | Clockwise 180° rotation | `--region 0 0 360 640 --rotate 180` |
| `15-rotation-270` | `DCrdzShMDGd.mp4` | Clockwise 270° rotation | `--region 0 0 360 640 --rotate 270` |
| `16-keyframe-pan` | `DCrdzShMDGd.mp4` | Moving crop between two anchors | `--aspect-ratio 1:1 --keyframe 0:top --keyframe 8:bottom` |
| `17-keyframe-hold-then-move` | `DCrdzShMDGd.mp4` | Held framing, then a move | `--aspect-ratio 1:1 --keyframe 0:top:hold --keyframe 5:top --keyframe 8:bottom` |
| `18-keyframe-ease` | `DCrdzShMDGd.mp4` | Eased moving crop | `--aspect-ratio 1:1 --keyframe 0:top --keyframe 8:bottom --keyframe-interpolation ease` |
| `19-keyframe-zoom` | `DCrdzShMDGd.mp4` | Moving crop that zooms in | `--aspect-ratio 16:9 --keyframe 0:center:1 --keyframe 8:120:430:2` |

For example, reproduce the percentage-and-duration example from the project
root with:

```powershell
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --region-percent 0 0 100 50 --duration 2:4 --preset ultrafast --crf 26 --output tests\videos\generated\08-combined-percentage-and-duration\percentage-region-seconds-2-through-4.mp4
```

The latest transform examples can be reproduced with:

```powershell
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --region 0 0 360 640 --flip horizontal --preset ultrafast --crf 26 --output tests\videos\generated\11-horizontal-flip\horizontal-flip.mp4
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --region 0 0 360 640 --rotate 90 --preset ultrafast --crf 26 --output tests\videos\generated\13-rotation-90\rotate-90.mp4
```

The keyframe examples can be reproduced with:

```powershell
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --aspect-ratio 1:1 --keyframe 0:top --keyframe 8:bottom --preset ultrafast --crf 26 --output tests\videos\generated\16-keyframe-pan\pan-top-to-bottom.mp4
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --aspect-ratio 1:1 --keyframe 0:top:hold --keyframe 5:top --keyframe 8:bottom --preset ultrafast --crf 26 --output tests\videos\generated\17-keyframe-hold-then-move\hold-then-pan.mp4
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --aspect-ratio 1:1 --keyframe 0:top --keyframe 8:bottom --keyframe-interpolation ease --preset ultrafast --crf 26 --output tests\videos\generated\18-keyframe-ease\ease-top-to-bottom.mp4
python -m video_reframer.cli.main tests\videos\DCrdzShMDGd.mp4 --aspect-ratio 16:9 --keyframe 0:center:1 --keyframe 8:120:430:2 --preset ultrafast --crf 26 --output tests\videos\generated\19-keyframe-zoom\zoom-in.mp4
```

Generated video files are local test artifacts and are intentionally ignored
by Git.
