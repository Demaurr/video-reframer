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

For example, reproduce the percentage-and-duration example from the project
root with:

```powershell
python -m video_crop.cli.main tests\videos\DCrdzShMDGd.mp4 --region-percent 0 0 100 50 --duration 2:4 --preset ultrafast --crf 26 --output tests\videos\generated\08-combined-percentage-and-duration\percentage-region-seconds-2-through-4.mp4
```
