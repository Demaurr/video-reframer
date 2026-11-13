"""Main window of the PySide6 desktop editor."""

import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QImage,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from video_reframer_gui._version import __version__
from video_reframer.engine import VideoCropper
from video_reframer.exceptions import VideoCropError
from video_reframer_gui import theme
from video_reframer_gui.model import (
    FLIPS,
    MODES,
    POSITIONS,
    ROTATIONS,
    EditorModel,
    format_time,
    planned_outputs,
)
from video_reframer_gui.preview import PreviewCanvas
from video_reframer_gui.timeline import Timeline
from video_reframer_gui.workers import Background, ExportWorker, FrameService, read_frame
from video_reframer.models import CropPlan, VideoInfo
from video_reframer.models import KEYFRAME_INTERPOLATIONS
from video_reframer.profiles import ENCODING_PROFILES
from video_reframer_gui.store import ExportRecord, Store

VIDEO_FILTER = "Video files (*.mp4 *.mkv *.mov *.avi *.webm *.m4v);;All files (*.*)"
_VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
_ASPECT_PRESETS = ("9:16", "16:9", "1:1", "4:5", "5:4", "4:3", "3:4", "21:9")
_X264_PRESETS = (
    "ultrafast",
    "superfast",
    "veryfast",
    "faster",
    "fast",
    "medium",
    "slow",
    "slower",
    "veryslow",
)


def _card() -> QFrame:
    frame = QFrame()
    frame.setObjectName("card")
    return frame


def _label(text: str, name: str = "", *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    if name:
        label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def _button(
    text: str,
    callback: object | None = None,
    *,
    accent: bool = False,
    ghost: bool = False,
    danger: bool = False,
) -> QPushButton:
    button = QPushButton(text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if accent:
        button.setProperty("accent", True)
    if ghost:
        button.setProperty("ghost", True)
    if danger:
        button.setProperty("danger", True)
    if callback is not None:
        button.clicked.connect(callback)
    return button


@contextmanager
def _quiet(*widgets: QWidget):
    previous = [widget.blockSignals(True) for widget in widgets]
    try:
        yield
    finally:
        for widget, state in zip(widgets, previous):
            widget.blockSignals(state)


def _set_combo(combo: QComboBox, value: str) -> None:
    index = combo.findText(value)
    if index >= 0:
        combo.setCurrentIndex(index)
    elif combo.isEditable():
        combo.setEditText(value)
    else:
        combo.addItem(value)
        combo.setCurrentIndex(combo.count() - 1)


class HistoryDialog(QDialog):
    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Export history")
        self.resize(860, 440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["When", "Result", "Output", "Source"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(_button("Show in folder", self._reveal))
        row.addWidget(_button("Clear history", self._clear, danger=True))
        row.addStretch()
        row.addWidget(_button("Close", self.accept))
        layout.addLayout(row)
        self._records: list[ExportRecord] = []
        self.reload()

    def reload(self) -> None:
        self._records = self.store.export_history()
        self.table.setRowCount(len(self._records))
        colors = theme.palette()
        for row, record in enumerate(self._records):
            when = datetime.fromtimestamp(record.created_at).strftime("%b %d, %H:%M")
            status = QTableWidgetItem(
                {"done": "Done", "failed": "Failed", "cancelled": "Cancelled"}.get(
                    record.status, record.status
                )
            )
            status.setForeground(
                QColor(
                    colors["success"]
                    if record.status == "done"
                    else colors["danger"]
                    if record.status == "failed"
                    else colors["muted"]
                )
            )
            if record.detail:
                status.setToolTip(record.detail)
            self.table.setItem(row, 0, QTableWidgetItem(when))
            self.table.setItem(row, 1, status)
            self.table.setItem(row, 2, QTableWidgetItem(Path(record.output_path).name))
            self.table.item(row, 2).setToolTip(record.output_path)
            self.table.setItem(row, 3, QTableWidgetItem(Path(record.input_path).name))
            self.table.item(row, 3).setToolTip(record.input_path)

    def _reveal(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._records):
            reveal_in_folder(Path(self._records[row].output_path))

    def _clear(self) -> None:
        self.store.clear_export_history()
        self.reload()


def reveal_in_folder(path: Path) -> None:
    folder = path.parent if path.exists() or path.parent.exists() else Path.home()
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


class MainWindow(QMainWindow):
    def __init__(self, store: Store, cropper: VideoCropper | None = None) -> None:
        super().__init__()
        self.store = store
        self.cropper = cropper or VideoCropper()
        self.model = EditorModel(self)
        self.background = Background(self, max_threads=2)
        self.frames = FrameService(self.cropper.ffmpeg_path, self)
        self.worker: ExportWorker | None = None
        self.preview_plan: CropPlan | None = None
        self._frame_token = 0
        self._last_output: Path | None = None
        self._loading = False
        self._requested_size = (0, 0)

        self.setWindowTitle("Video Crop")
        self.setAcceptDrops(True)
        self.resize(1280, 820)
        self.setMinimumSize(980, 660)

        self._build()
        self._wire()
        self._sync_widgets()
        self._refresh_recent()

        self._resize_timer = QTimer(self, singleShot=True, interval=140)
        self._resize_timer.timeout.connect(self._request_frame)
        self._replan_timer = QTimer(self, singleShot=True, interval=350)
        self._replan_timer.timeout.connect(self._replan)

        QShortcut(QKeySequence.StandardKey.Open, self, self.choose_input)
        QShortcut(QKeySequence("Ctrl+E"), self, self.start_export)
        QShortcut(QKeySequence("Ctrl+K"), self, self._add_keyframe)
        saved = self.store.get_setting("window_geometry")
        if saved:
            self.restoreGeometry(QByteArray.fromBase64(saved.encode("ascii")))

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)

        layout.addLayout(self._build_header())
        self.banner = _label("", "muted", wrap=True)
        self.banner.setStyleSheet(
            f"color: {theme.palette()['danger']}; font-weight: 600;"
        )
        self.banner.setVisible(False)
        layout.addWidget(self.banner)
        if shutil.which(self.cropper.ffmpeg_path) is None or (
            shutil.which(self.cropper.ffprobe_path) is None
        ):
            self.banner.setText(
                "FFmpeg and FFprobe were not found on PATH. Install FFmpeg to open "
                "and export videos."
            )
            self.banner.setVisible(True)
        layout.addWidget(self._build_files())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_preview())
        splitter.addWidget(self._build_settings())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([780, 440])
        layout.addWidget(splitter, 1)
        layout.addLayout(self._build_footer())

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_label("Video Crop", "title"))
        row.addWidget(_label(f"v{__version__}", "version"), 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch()
        self.open_button = _button("Open video", self.choose_input, accent=True)
        self.open_button.setStyleSheet("padding: 8px 16px;")
        self.recent_button = _button("Recent")
        self.recent_menu = QMenu(self)
        self.recent_button.setMenu(self.recent_menu)
        self.history_button = _button("History", self.show_history)
        self.theme_button = _button("", self.toggle_theme, ghost=True)
        for button in (
            self.open_button,
            self.recent_button,
            self.history_button,
            self.theme_button,
        ):
            row.addWidget(button)
        self._update_theme_button()
        return row

    def _build_files(self) -> QFrame:
        card = _card()
        grid = QFormLayout(card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("Choose or drop a video file")
        self.input_edit.editingFinished.connect(self._input_edited)
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("Where the cropped video is saved")
        for label, edit, text, callback in (
            ("Input", self.input_edit, "Browse...", self.choose_input),
            ("Output", self.output_edit, "Save as...", self.choose_output),
        ):
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            row.addWidget(_button(text, callback))
            grid.addRow(_label(label, "muted"), row)
        return card

    def _build_preview(self) -> QFrame:
        card = _card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        self.source_button = _button("Source", self.show_source)
        self.result_button = _button("Result preview", self.show_result)
        for button in (self.source_button, self.result_button):
            button.setCheckable(True)
        self.source_button.setChecked(True)
        bar.addWidget(self.source_button)
        bar.addWidget(self.result_button)
        bar.addStretch()
        self.preview_state = _label("Source frame", "muted")
        bar.addWidget(self.preview_state)
        layout.addLayout(bar)

        self.canvas = PreviewCanvas(self.model)
        layout.addWidget(self.canvas, 1)

        self.timeline = Timeline(self.model)
        layout.addWidget(self.timeline)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.prev_button = _button("‹", lambda: self._step(-1), ghost=True)
        self.next_button = _button("›", lambda: self._step(1), ghost=True)
        for button in (self.prev_button, self.next_button):
            button.setFixedWidth(34)
        self.time_label = _label("00:00.0 / 00:00.0")
        self.time_label.setMinimumWidth(110)
        controls.addWidget(self.prev_button)
        controls.addWidget(self.time_label)
        controls.addWidget(self.next_button)
        controls.addStretch()
        controls.addWidget(_button("Set start", self.model.mark_start))
        controls.addWidget(_button("Set end", self.model.mark_end))
        controls.addWidget(_button("Clear", self.model.clear_interval, ghost=True))
        layout.addLayout(controls)

        self.interval_label = _label("Interval: full video", "muted")
        layout.addWidget(self.interval_label)
        layout.addWidget(
            _label(
                "Drag to draw a new box, drag inside to move, drag a handle to "
                "resize. Hold Shift to draw over the box. Arrow keys step frames.",
                "muted",
                wrap=True,
            )
        )
        self.metadata = _label("Open a video to inspect its metadata.", "metadata", wrap=True)
        layout.addWidget(self.metadata)
        return card

    def _build_settings(self) -> QWidget:
        holder = QWidget()
        holder.setObjectName("flat")
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        tabs_card = _card()
        tabs_layout = QVBoxLayout(tabs_card)
        tabs_layout.setContentsMargins(14, 8, 14, 12)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_crop(), "Crop")
        self.tabs.addTab(self._tab_timing(), "Timing")
        self.tabs.addTab(self._tab_motion(), "Motion")
        self.tabs.addTab(self._tab_output(), "Output")
        tabs_layout.addWidget(self.tabs)
        layout.addWidget(tabs_card, 1)

        jobs = _card()
        jobs_layout = QVBoxLayout(jobs)
        jobs_layout.setContentsMargins(14, 12, 14, 12)
        jobs_layout.addWidget(_label("CROP JOBS", "section"))
        self.job_list = QListWidget()
        self.job_list.setFixedHeight(96)
        jobs_layout.addWidget(self.job_list)
        row = QHBoxLayout()
        row.setSpacing(6)
        for text, callback in (
            ("Add", self._add_job),
            ("Edit", self._edit_job),
            ("Update", self._update_job),
            ("Remove", self._remove_job),
        ):
            row.addWidget(_button(text, callback))
        jobs_layout.addLayout(row)
        layout.addWidget(jobs)

        self.export_button = _button("Export crop", self.start_export, accent=True)
        layout.addWidget(self.export_button)
        return holder

    @staticmethod
    def _form(parent: QWidget) -> QFormLayout:
        form = QFormLayout(parent)
        form.setContentsMargins(2, 14, 2, 2)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        return form

    def _tab_crop(self) -> QWidget:
        page = QWidget()
        page.setObjectName("flat")
        form = self.crop_form = self._form(page)
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(MODES)
        self.mode_combo.activated.connect(
            lambda _i: self._guard(lambda: self.model.set_mode(self.mode_combo.currentText()))
        )
        self.aspect_combo = QComboBox()
        self.aspect_combo.setEditable(True)
        self.aspect_combo.addItems(_ASPECT_PRESETS)
        self.aspect_combo.editTextChanged.connect(
            lambda text: self.model.set(aspect=text)
        )
        self.position_combo = QComboBox()
        self.position_combo.addItems(POSITIONS)
        self.position_combo.activated.connect(
            lambda _i: self.model.set(position=self.position_combo.currentText())
        )
        self.coord_edits = [QLineEdit() for _ in range(4)]
        for index, edit in enumerate(self.coord_edits):
            edit.textEdited.connect(lambda _t, i=index: self._coord_edited(i))

        form.addRow("Crop mode", self.mode_combo)
        form.addRow("Aspect ratio", self.aspect_combo)
        form.addRow("Position", self.position_combo)
        for name, edit in zip(("X", "Y", "Width", "Height"), self.coord_edits):
            form.addRow(name, edit)
        hint = _label(
            "Aspect mode keeps the ratio and anchors the box. Pixels and percent "
            "take explicit coordinates.",
            "muted",
            wrap=True,
        )
        form.addRow(hint)
        return page

    def _tab_timing(self) -> QWidget:
        page = QWidget()
        page.setObjectName("flat")
        form = self._form(page)
        self.start_edit, self.end_edit, self.duration_edit = (
            QLineEdit(),
            QLineEdit(),
            QLineEdit(),
        )
        self.duration_edit.setPlaceholderText("start:end, e.g. 2:8")
        for key, edit in (
            ("start", self.start_edit),
            ("end", self.end_edit),
            ("duration", self.duration_edit),
        ):
            edit.textEdited.connect(lambda text, k=key: self.model.set(**{k: text}))
        form.addRow("Start (s)", self.start_edit)
        form.addRow("End (s)", self.end_edit)
        form.addRow("Duration", self.duration_edit)
        form.addRow(
            _label(
                "Set these from the playhead with the buttons under the timeline. "
                "Duration overrides start and end.",
                "muted",
                wrap=True,
            )
        )
        return page

    def _tab_motion(self) -> QWidget:
        page = QWidget()
        page.setObjectName("flat")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 12, 2, 2)
        layout.setSpacing(8)
        layout.addWidget(
            _label(
                "Move one crop window over time: scrub the timeline, place the box, "
                "then add a keyframe. Select one to jump to it.",
                "muted",
                wrap=True,
            )
        )
        self.keyframe_list = QListWidget()
        self.keyframe_list.currentRowChanged.connect(self._keyframe_selected)
        layout.addWidget(self.keyframe_list, 1)
        grid = QHBoxLayout()
        grid.setSpacing(6)
        grid.addWidget(_button("Add keyframe", self._add_keyframe))
        grid.addWidget(_button("Move to box", self._update_keyframe))
        layout.addLayout(grid)
        grid = QHBoxLayout()
        grid.setSpacing(6)
        grid.addWidget(_button("Remove", self._remove_keyframe))
        grid.addWidget(_button("Clear all", self.model.clear_keyframes, danger=True))
        layout.addLayout(grid)
        row = QHBoxLayout()
        row.addWidget(_label("Interpolation", "muted"))
        self.interp_combo = QComboBox()
        self.interp_combo.addItems(KEYFRAME_INTERPOLATIONS)
        self.interp_combo.activated.connect(
            lambda _i: self.model.set(interpolation=self.interp_combo.currentText())
        )
        row.addWidget(self.interp_combo, 1)
        layout.addLayout(row)
        self.keyframe_summary = _label("", "muted", wrap=True)
        layout.addWidget(self.keyframe_summary)
        return page

    def _tab_output(self) -> QWidget:
        page = QWidget()
        page.setObjectName("flat")
        form = self._form(page)
        self.resize_edit = QLineEdit()
        self.resize_edit.setPlaceholderText("e.g. 1080x1920 (optional)")
        self.resize_edit.textEdited.connect(lambda text: self.model.set(resize=text))
        self.flip_combo = QComboBox()
        self.flip_combo.addItems(FLIPS)
        self.flip_combo.activated.connect(
            lambda _i: self.model.set(flip=self.flip_combo.currentText())
        )
        self.rotate_combo = QComboBox()
        self.rotate_combo.addItems(ROTATIONS)
        self.rotate_combo.activated.connect(
            lambda _i: self.model.set(rotate=self.rotate_combo.currentText())
        )
        self.profile_combo = QComboBox()
        self.profile_combo.addItems(tuple(ENCODING_PROFILES))
        self.profile_combo.activated.connect(
            lambda _i: self.model.set(profile=self.profile_combo.currentText())
        )
        self.crf_spin = QSpinBox()
        self.crf_spin.setRange(0, 63)
        self.crf_spin.valueChanged.connect(lambda v: self.model.set(crf=str(v)))
        self.preset_combo = QComboBox()
        self.preset_combo.setEditable(True)
        self.preset_combo.addItems(_X264_PRESETS)
        self.preset_combo.editTextChanged.connect(lambda t: self.model.set(preset=t))
        self.codec_edit = QLineEdit()
        self.codec_edit.textEdited.connect(lambda t: self.model.set(codec=t))
        self.audio_combo = QComboBox()
        self.audio_combo.setEditable(True)
        self.audio_combo.addItems(("copy", "aac", "libopus", "libmp3lame"))
        self.audio_combo.editTextChanged.connect(lambda t: self.model.set(audio_codec=t))
        form.addRow("Resize (WxH)", self.resize_edit)
        form.addRow("Flip", self.flip_combo)
        form.addRow("Rotate", self.rotate_combo)
        form.addRow("Encoding profile", self.profile_combo)
        form.addRow("CRF", self.crf_spin)
        form.addRow("FFmpeg preset", self.preset_combo)
        form.addRow("Video codec", self.codec_edit)
        form.addRow("Audio codec", self.audio_combo)
        return page

    def _build_footer(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.status = _label("Ready", "status")
        self.status.setMinimumWidth(260)
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.cancel_button = _button("Cancel", self.cancel_export, danger=True)
        self.cancel_button.setVisible(False)
        self.reveal_button = _button("Show in folder", self._reveal_last)
        self.reveal_button.setVisible(False)
        row.addWidget(self.progress, 1)
        row.addWidget(self.status)
        row.addWidget(self.cancel_button)
        row.addWidget(self.reveal_button)
        return row

    # ------------------------------------------------------------------- wire
    def _wire(self) -> None:
        model = self.model
        model.settings_changed.connect(self._sync_widgets)
        model.keyframes_changed.connect(self._refresh_keyframes)
        model.jobs_changed.connect(self._refresh_jobs)
        model.playhead_changed.connect(self._playhead_changed)
        model.notice.connect(self.status.setText)
        self.timeline.seek_requested.connect(model.set_playhead)
        self.frames.frame_ready.connect(self._frame_ready)
        self.frames.frame_failed.connect(self._frame_failed)
        self.canvas.resized.connect(self._canvas_resized)
        model.settings_changed.connect(self._settings_touched)

    def _guard(self, action: object) -> None:
        try:
            action()
        except (ValueError, VideoCropError) as error:
            QMessageBox.warning(self, "Cannot do that", str(error))

    # ------------------------------------------------------------ widget sync
    def _sync_widgets(self) -> None:
        m = self.model
        with _quiet(
            self.mode_combo,
            self.aspect_combo,
            self.position_combo,
            *self.coord_edits,
            self.start_edit,
            self.end_edit,
            self.duration_edit,
            self.resize_edit,
            self.flip_combo,
            self.rotate_combo,
            self.profile_combo,
            self.crf_spin,
            self.preset_combo,
            self.codec_edit,
            self.audio_combo,
            self.interp_combo,
        ):
            _set_combo(self.mode_combo, m.mode)
            if self.aspect_combo.currentText() != m.aspect:
                self.aspect_combo.setCurrentText(m.aspect)
            _set_combo(self.position_combo, m.position)
            for edit, value in zip(self.coord_edits, m.coords):
                if edit.text() != value:
                    edit.setText(value)
            for edit, value in (
                (self.start_edit, m.start),
                (self.end_edit, m.end),
                (self.duration_edit, m.duration),
                (self.resize_edit, m.resize),
                (self.codec_edit, m.codec),
            ):
                if edit.text() != value:
                    edit.setText(value)
            _set_combo(self.flip_combo, m.flip)
            _set_combo(self.rotate_combo, m.rotate)
            _set_combo(self.profile_combo, m.profile)
            try:
                self.crf_spin.setValue(int(m.crf))
            except ValueError:
                pass
            if self.preset_combo.currentText() != m.preset:
                self.preset_combo.setCurrentText(m.preset)
            if self.audio_combo.currentText() != m.audio_codec:
                self.audio_combo.setCurrentText(m.audio_codec)
            _set_combo(self.interp_combo, m.interpolation)

        aspect = m.mode == "aspect"
        form = self.crop_form
        form.setRowVisible(self.aspect_combo, aspect)
        form.setRowVisible(self.position_combo, aspect)
        unit = "(%)" if m.mode == "percent" else "(px)"
        for name, edit in zip(("X", "Y", "Width", "Height"), self.coord_edits):
            form.setRowVisible(edit, not aspect)
            label = form.labelForField(edit)
            if isinstance(label, QLabel):
                label.setText(f"{name} {unit}")
        self.interval_label.setText(f"Interval: {m.interval_label()}")
        self.keyframe_summary.setText(m.keyframe_summary())

    def _coord_edited(self, index: int) -> None:
        coords = list(self.model.coords)
        coords[index] = self.coord_edits[index].text()
        self.model.set(coords=coords)

    def _refresh_keyframes(self) -> None:
        current = self.keyframe_list.currentRow()
        with _quiet(self.keyframe_list):
            self.keyframe_list.clear()
            for index in range(len(self.model.keyframes)):
                self.keyframe_list.addItem(self.model.keyframe_label(index))
            for item_index in range(self.keyframe_list.count()):
                self.keyframe_list.item(item_index).setForeground(
                    QColor(theme.palette()["keyframe"])
                )
            if 0 <= current < self.keyframe_list.count():
                self.keyframe_list.setCurrentRow(current)
        self.keyframe_summary.setText(self.model.keyframe_summary())

    def _refresh_jobs(self) -> None:
        current = self.job_list.currentRow()
        self.job_list.clear()
        if self.model.info is not None:
            for index, request in enumerate(self.model.saved_regions, start=1):
                self.job_list.addItem(self.model.job_label(index, request))
                self.job_list.item(index - 1).setForeground(
                    QColor(theme.JOB_COLORS[(index - 1) % len(theme.JOB_COLORS)])
                )
        if 0 <= current < self.job_list.count():
            self.job_list.setCurrentRow(current)

    # ----------------------------------------------------------------- files
    def choose_input(self) -> None:
        if self._loading:
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose input video",
            self.store.get_setting("last_dir", "") or "",
            VIDEO_FILTER,
        )
        if path:
            self.open_video(Path(path))

    def choose_output(self) -> None:
        start = self.output_edit.text() or self.store.get_setting("last_dir", "") or ""
        path, _ = QFileDialog.getSaveFileName(
            self, "Choose output video", start, "MP4 video (*.mp4);;All files (*.*)"
        )
        if path:
            self.output_edit.setText(path if Path(path).suffix else f"{path}.mp4")

    def _input_edited(self) -> None:
        text = self.input_edit.text().strip()
        current = self.model.info.path if self.model.info else None
        if not text or self._loading:
            return
        path = Path(text).expanduser()
        if path.is_file() and (current is None or path.resolve() != Path(current)):
            self.open_video(path)

    def open_video(self, source: Path) -> None:
        if self._loading or self.worker is not None:
            return
        if not source.is_file():
            QMessageBox.warning(self, "File not found", f"{source} does not exist.")
            self.store.remove_recent_file(source)
            self._refresh_recent()
            return
        self._loading = True
        self._frame_token += 1
        self.preview_plan = None
        self._set_preview_mode(False)
        self.canvas.set_loading(True)
        self.status.setText("Loading video...")
        self.open_button.setEnabled(False)
        width, height = self.canvas.request_size()
        self._requested_size = (width, height)
        cropper = self.cropper

        def work() -> tuple[VideoInfo, QImage]:
            info = cropper.probe(source)
            return info, read_frame(cropper.ffmpeg_path, source, 0, None, width, height)

        self.background.submit(
            work,
            lambda result: self._video_loaded(source, result),
            self._load_failed,
        )

    def _video_loaded(self, source: Path, result: object) -> None:
        info, image = result
        self._loading = False
        self.open_button.setEnabled(True)
        self.frames.clear_cache()
        self.input_edit.setText(str(source))
        if not self.output_edit.text():
            self.output_edit.setText(str(source.with_name(f"{source.stem}_cropped.mp4")))
        self.model.load_video(info)
        self.canvas.set_loading(False)
        self.canvas.set_image(image)
        self.metadata.setText(
            f"{info.width}x{info.height}  |  {info.duration:.2f} s  |  "
            f"{float(info.frame_rate):.2f} fps  |  video {info.video_codec}  |  "
            f"audio {info.audio_codec or 'none'}"
        )
        self.status.setText("Video loaded")
        self.progress.setValue(0)
        self.store.add_recent_file(source)
        self.store.set_setting("last_dir", str(source.parent))
        self._refresh_recent()
        self.canvas.setFocus()

    def _load_failed(self, message: str) -> None:
        self._loading = False
        self.open_button.setEnabled(True)
        self.canvas.set_loading(False)
        self.status.setText("Could not load video")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Could not open video")
        box.setText("This video could not be opened.")
        box.setDetailedText(message)
        box.exec()

    def _refresh_recent(self) -> None:
        self.recent_menu.clear()
        recent = self.store.recent_files()
        for path in recent:
            action = self.recent_menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.triggered.connect(lambda _c=False, p=path: self.open_video(Path(p)))
        if recent:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Clear recent").triggered.connect(
                lambda: (self.store.clear_recent_files(), self._refresh_recent())
            )
        self.recent_button.setEnabled(bool(recent))

    def dragEnterEvent(self, event: object) -> None:
        urls = event.mimeData().urls()
        if urls and Path(urls[0].toLocalFile()).suffix.lower() in _VIDEO_SUFFIXES:
            event.acceptProposedAction()

    def dropEvent(self, event: object) -> None:
        urls = event.mimeData().urls()
        if urls:
            self.open_video(Path(urls[0].toLocalFile()))

    # --------------------------------------------------------------- preview
    def _set_preview_mode(self, output: bool) -> None:
        self.canvas.set_output_mode(output)
        self.source_button.setChecked(not output)
        self.result_button.setChecked(output)
        self.preview_state.setText(
            "Transformed preview (no file written)" if output else "Source frame"
        )

    def show_source(self) -> None:
        self.preview_plan = None
        self._set_preview_mode(False)
        if self.model.info is not None:
            self._request_frame()

    def show_result(self) -> None:
        if self.model.info is None:
            self.source_button.setChecked(True)
            self.result_button.setChecked(False)
            return
        self._replan(announce=True)

    def _replan(self, announce: bool = False) -> None:
        info = self.model.info
        if info is None or (not announce and not self.canvas.output_mode):
            return
        try:
            request = self.model.current_request()
        except (ValueError, VideoCropError) as error:
            if announce:
                self.source_button.setChecked(True)
                self.result_button.setChecked(False)
                QMessageBox.warning(self, "Invalid preview settings", str(error))
            return
        source = Path(info.path)
        cropper = self.cropper
        scratch = Path.home() / "video-reframer-preview.mp4"

        def work() -> CropPlan:
            return cropper.plan(
                source,
                scratch,
                request,
                overwrite=True,
                allow_missing_output_directory=True,
            )

        def done(plan: object) -> None:
            self.preview_plan = plan
            self._set_preview_mode(True)
            self._request_frame()

        def failed(message: str) -> None:
            if announce:
                self.source_button.setChecked(True)
                self.result_button.setChecked(False)
            self.status.setText(message)
            if announce:
                QMessageBox.warning(self, "Invalid preview settings", message)

        self.background.submit(work, done, failed)

    def _settings_touched(self) -> None:
        if self.canvas.output_mode:
            self._replan_timer.start()

    def _playhead_changed(self, _seconds: float) -> None:
        self.time_label.setText(Timeline.label(self.model))
        self._request_frame()

    def _step(self, direction: int) -> None:
        info = self.model.info
        if info is not None:
            frame = 1 / max(float(info.frame_rate), 1)
            self.model.set_playhead(self.model.playhead + direction * frame)

    def _request_frame(self) -> None:
        info = self.model.info
        if info is None or self._loading:
            return
        width, height = self.canvas.request_size()
        self._requested_size = (width, height)
        self._frame_token += 1
        plan = self.preview_plan if self.canvas.output_mode else None
        self.frames.request(
            self._frame_token, Path(info.path), self.model.playhead, plan, width, height
        )

    def _canvas_resized(self) -> None:
        if self.model.info is not None:
            self._resize_timer.start()

    def _frame_ready(self, token: int, image: QImage) -> None:
        if token == self._frame_token:
            self.canvas.set_image(image)

    def _frame_failed(self, token: int, message: str) -> None:
        if token == self._frame_token:
            self.status.setText(f"Preview error: {message[:120]}")

    # ---------------------------------------------------------- jobs/keyframes
    def _add_job(self) -> None:
        self._guard(self.model.add_job)

    def _selected(self, widget: QListWidget) -> int | None:
        row = widget.currentRow()
        return row if row >= 0 else None

    def _edit_job(self) -> None:
        row = self._selected(self.job_list)
        if row is not None:
            self._guard(lambda: self.model.edit_job(row))

    def _update_job(self) -> None:
        row = self._selected(self.job_list)
        if row is not None:
            self._guard(lambda: self.model.update_job(row))

    def _remove_job(self) -> None:
        row = self._selected(self.job_list)
        if row is not None:
            self.model.remove_job(row)

    def _add_keyframe(self) -> None:
        self._guard(self.model.add_keyframe)

    def _update_keyframe(self) -> None:
        row = self._selected(self.keyframe_list)
        if row is not None:
            self._guard(lambda: self.model.update_keyframe(row))

    def _remove_keyframe(self) -> None:
        row = self._selected(self.keyframe_list)
        if row is not None:
            self.model.remove_keyframe(row)

    def _keyframe_selected(self, row: int) -> None:
        if 0 <= row < len(self.model.keyframes):
            self.model.set_playhead(self.model.keyframes[row].time)

    # ---------------------------------------------------------------- export
    def start_export(self) -> None:
        if self.worker is not None or self._loading:
            return
        try:
            source, output, requests = self.model.prepare_export(
                self.input_edit.text(), self.output_edit.text()
            )
        except (OSError, ValueError, VideoCropError) as error:
            QMessageBox.warning(self, "Invalid crop settings", str(error))
            return
        existing = [p for p in planned_outputs(output, len(requests)) if p.exists()]
        if existing:
            names = "\n".join(p.name for p in existing[:5])
            answer = QMessageBox.question(
                self,
                "Replace existing file?",
                f"These files already exist and will be replaced:\n\n{names}",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        worker = ExportWorker(self.cropper, source, output, requests, self)
        worker.progress.connect(self._export_progress)
        worker.output_done.connect(
            lambda path, seconds: self._record(source, path, "done", "", seconds)
        )
        worker.failed.connect(self._export_failed)
        worker.cancelled.connect(self._export_cancelled)
        worker.completed.connect(self._export_completed)
        worker.finished.connect(self._export_finished)
        self.worker = worker
        self._source_for_export = source
        self.progress.setValue(0)
        self.reveal_button.setVisible(False)
        self.cancel_button.setVisible(True)
        self.export_button.setEnabled(False)
        self.open_button.setEnabled(False)
        self.status.setText(f"Starting {len(requests)} crop(s)...")
        worker.start()

    def cancel_export(self) -> None:
        if self.worker is not None:
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling...")
            self.worker.cancel()

    def _export_progress(
        self, percent: float, speed: str, elapsed: float, total: float, index: int, count: int
    ) -> None:
        self.progress.setValue(round(percent * 10))
        part = f"{index}/{count}  " if count > 1 else ""
        suffix = f"  |  {speed}" if speed else ""
        self.status.setText(
            f"Exporting {part}{percent:.1f}%  "
            f"({format_time(elapsed)} / {format_time(total)}){suffix}"
        )

    def _record(
        self, source: Path, output: str, status: str, detail: str, seconds: float
    ) -> None:
        self.store.record_export(source, output, status, detail, seconds)

    def _export_completed(self, outputs: list) -> None:
        self.progress.setValue(1000)
        self._last_output = Path(outputs[-1])
        self.reveal_button.setVisible(True)
        noun = "file" if len(outputs) == 1 else "files"
        self.status.setText(f"Created {len(outputs)} {noun}: {self._last_output.name}")

    def _export_failed(self, output: str, message: str) -> None:
        self._record(self._source_for_export, output, "failed", message, 0.0)
        self.status.setText("Export failed")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Export failed")
        box.setText(f"Could not create {Path(output).name}.")
        box.setDetailedText(message)
        box.exec()

    def _export_cancelled(self) -> None:
        self.progress.setValue(0)
        self.status.setText("Export cancelled")

    def _export_finished(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
        self.worker = None
        self.cancel_button.setVisible(False)
        self.cancel_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self.open_button.setEnabled(True)

    def _reveal_last(self) -> None:
        if self._last_output is not None:
            reveal_in_folder(self._last_output)

    # ----------------------------------------------------------------- misc
    def show_history(self) -> None:
        HistoryDialog(self.store, self).exec()

    def toggle_theme(self) -> None:
        name = "light" if theme.current_theme() == "dark" else "dark"
        theme.apply_theme(QApplication.instance(), name)
        self.store.set_setting("theme", name)
        self.banner.setStyleSheet(
            f"color: {theme.palette()['danger']}; font-weight: 600;"
        )
        self._update_theme_button()
        self._refresh_keyframes()
        self._refresh_jobs()
        self.canvas.update()
        self.timeline.update()

    def _update_theme_button(self) -> None:
        self.theme_button.setText("Light mode" if theme.current_theme() == "dark" else "Dark mode")

    def closeEvent(self, event: object) -> None:
        if self.worker is not None:
            answer = QMessageBox.question(
                self, "Export in progress", "Cancel the running export and quit?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.worker.cancel()
            self.worker.wait(8000)
        self.store.set_setting(
            "window_geometry", bytes(self.saveGeometry().toBase64()).decode("ascii")
        )
        self.frames.shutdown()
        self.background.shutdown()
        super().closeEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(1280, 820)
