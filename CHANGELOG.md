# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/); versions follow
[Semantic Versioning](https://semver.org/). The desktop app is versioned
separately in [gui/CHANGELOG.md](gui/CHANGELOG.md).

## [0.2.0]

### Changed

- **Renamed** the project and import package from `video-crop` / `video_crop`
  to `video-reframer` / `video_reframer`. The CLI command is now
  `video-reframer`; environment variables are now `VIDEO_REFRAMER_*`, and saved
  configurations live under a `video-reframer` directory.
- The desktop app moved out of the core package into the separate optional
  `video-reframer-gui` distribution (now PySide6 instead of Tkinter).
- The version has a single source, `video_reframer/_version.py`.

### Added

- `video-reframer --version` and `video_reframer.__version__`.

### Fixed

- FFmpeg/FFprobe no longer flash a console window when called from a windowed
  Windows application.

## [0.1.0]

- Initial crop engine, CLI, encoding profiles, named configurations, logging and
  keyframe pan/zoom.
