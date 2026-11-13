"""Entry point for the desktop app: ``video-reframer-ui [video]``."""

import sys
from pathlib import Path

from video_reframer_gui._version import __version__


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print(
            "video-reframer-gui needs PySide6. Install it with:\n"
            "    pip install PySide6",
            file=sys.stderr,
        )
        return 1

    from video_reframer_gui import theme
    from video_reframer_gui.window import MainWindow
    from video_reframer_gui.store import Store

    if "--version" in argv[1:]:
        print(f"video-reframer-gui {__version__}")
        return 0

    app = QApplication(argv)
    app.setApplicationName("Video Crop")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("video-reframer")
    app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings, True)

    store = Store()
    saved_theme = store.get_setting("theme") or theme.system_theme(app)
    theme.apply_theme(app, saved_theme)

    window = MainWindow(store)
    window.show()
    paths = [a for a in argv[1:] if not a.startswith("-")]
    if paths and Path(paths[0]).is_file():
        window.open_video(Path(paths[0]).resolve())
    code = app.exec()
    store.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
