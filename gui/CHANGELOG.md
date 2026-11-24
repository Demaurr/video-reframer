# Changelog

Versions follow [Semantic Versioning](https://semver.org/). Each release states
the `video-reframer` range it requires.

## [0.1.2]

Requires `video-reframer>=0.4,<0.5`.

### Changed

- Now requires `video-reframer` 0.4 (adds the MIT license metadata).

## [0.1.1]

Requires `video-reframer>=0.3,<0.4`.

### Changed

- Cancelling an export now stops FFmpeg immediately instead of at its next
  progress update.

## [0.1.0]

Requires `video-reframer>=0.2,<0.3`.

### Added

- PySide6 desktop editor replacing the Tkinter tester: dark/light themes,
  background probing, preview and export, cancellable exports, frame cache,
  scrubbable timeline, keyframe pan/zoom, multiple crop jobs, drag and drop.
- SQLite store for preferences, recent files and export history.
