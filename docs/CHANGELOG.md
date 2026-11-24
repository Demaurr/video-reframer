# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/); versions follow
[Semantic Versioning](https://semver.org/). The desktop app is versioned
separately in [gui/CHANGELOG.md](../gui/CHANGELOG.md).

## [0.4.0]

### Changed

- Added the MIT license and author metadata to the package.

### Added

- Job cancellation: `CancelToken` and `OperationCancelledError`, and a
  `cancel_token` argument on `VideoCropper.crop` and `crop_many`. Cancelling
  stops FFmpeg immediately and deletes the unfinished output.
- `Ctrl+C` on the CLI cancels cleanly (partial output removed, exit status 130).

### Fixed

- Crops are now encoded into a temporary file and moved into place only on
  success, so a failure, cancel or crash can no longer destroy an existing output
  (including with `overwrite=True`).
- An exception raised in a progress callback no longer leaves a half-written
  output file.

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
