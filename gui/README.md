# video-reframer-gui

Optional PySide6 desktop editor for [video-reframer](../README.md). It uses the
same crop engine as the CLI, so a crop previewed here exports identically.

## Install

```powershell
python -m pip install ./gui        # from the repository root
video-reframer-gui [video.mp4]     # or: python -m video_reframer_gui
```

FFmpeg and FFprobe must be on `PATH`. The app runs on Windows, macOS and Linux.

## Features

- **Responsive by design** – probing, preview frames and exports all run off the
  UI thread. FFmpeg is always a child process; seeks coalesce so only the latest
  frame is decoded, and decoded frames are cached.
- **Direct manipulation** – draw, move and resize the crop box on the preview;
  aspect mode keeps the ratio exact. Thirds guide and live ratio/size caption.
- **Timeline** – scrub by dragging, step frames with the arrow keys (Shift = 1 s),
  trim interval shading, a lane per crop job and keyframe markers.
- **Motion** – keyframe pan and zoom with linear, hold or ease interpolation; the
  preview shows the interpolated window and path.
- **Result preview** – see the transformed frame (crop, flip, rotate, resize)
  without writing a file; it refreshes as you change settings.
- **Multiple crop jobs** per source, exported in turn with one progress bar and a
  **Cancel** button (partial files are removed).
- **Light and dark themes**, following the system by default.
- **Drag and drop** a video onto the window; recent files and export history are
  remembered.

## Local data

Preferences, recent files and export history live in a SQLite database:

| Platform | Location |
| --- | --- |
| Windows | `%LOCALAPPDATA%\video-reframer\video-reframer.db` |
| Linux / macOS | `$XDG_DATA_HOME` or `~/.local/share/video-reframer/video-reframer.db` |

Set `VIDEO_REFRAMER_DATA_HOME` to use another directory.

## Shortcuts

| Key | Action |
| --- | --- |
| Ctrl+O | Open video |
| Ctrl+E | Export |
| Ctrl+K | Add keyframe at the playhead |
| Left / Right (timeline focused) | Previous / next frame |

## Development

```powershell
python -m pip install -e . -e "./gui[dev]"
python -m pytest gui/tests
```
