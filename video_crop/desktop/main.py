import math
import queue
import subprocess
import tempfile
import threading
import tkinter as tk
from fractions import Fraction
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from video_crop.engine import VideoCropper
from video_crop.exceptions import CropValidationError, VideoCropError
from video_crop.keyframes import keyframe_window, keyframe_zoom
from video_crop.models import (
    KEYFRAME_INTERPOLATIONS,
    CropKeyframe,
    CropPlan,
    CropProgress,
    CropRegion,
    CropRequest,
    VideoInfo,
)
from video_crop.profiles import ENCODING_PROFILES, encoding_profile_settings
from video_crop.validators import (
    calculate_center_crop,
    fit_dimensions,
    parse_aspect_ratio,
    region_from_percentages,
    validate_keyframes,
    validate_region,
)

_POSITIONS = (
    "center",
    "top",
    "bottom",
    "left",
    "right",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
)
_JOB_COLORS = (
    "#45c8ff",
    "#ffb84d",
    "#a78bfa",
    "#52d273",
    "#ff6b81",
    "#37cfc5",
    "#f2df4e",
    "#f08cdd",
)
_PALETTE = {
    "background": "#191b1f",
    "panel": "#23262b",
    "field": "#2e323a",
    "hover": "#3a3f49",
    "text": "#e6e8eb",
    "muted": "#98a0ab",
    "accent": "#45c8ff",
    "accent_hover": "#6fd6ff",
    "accent_text": "#06202c",
    "border": "#383d45",
    "canvas": "#121417",
    "keyframe": "#ffb84d",
}
_MONOSPACE = ("Consolas", 9)


class CropTester:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Video Crop Tester")
        width = min(1180, max(900, root.winfo_screenwidth() - 120))
        height = min(940, max(660, root.winfo_screenheight() - 120))
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(880, 640)
        self._configure_style()
        self.cropper = VideoCropper()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.busy = False
        self.video_info: VideoInfo | None = None
        self.preview_photo: tk.PhotoImage | None = None
        self.preview_size = (0, 0)
        self.preview_origin = (0, 0)
        self.preview_image_id: int | None = None
        self.preview_mode = "source"
        self.preview_plan: CropPlan | None = None
        self.saved_regions: list[CropRequest] = []
        self.keyframes: list[CropKeyframe] = []
        self.keyframe_sizes: dict[float, tuple[int, int]] = {}
        self.aspect_region: CropRegion | None = None
        self.last_region: CropRegion | None = None
        self.box_edited = False
        self.drag_action: str | None = None
        self.drag_start: tuple[int, int] | None = None
        self.drag_region: CropRegion | None = None
        self.seek_after_id: str | None = None
        self.canvas_resize_after_id: str | None = None
        self.preview_resize_pending = False
        self.frame_request_id = 0

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="aspect")
        self.aspect_var = tk.StringVar(value="9:16")
        self.position_var = tk.StringVar(value="center")
        self.coordinate_vars = [tk.StringVar(value=value) for value in ("0", "0", "720", "1280")]
        self.resize_var = tk.StringVar()
        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        self.duration_var = tk.StringVar()
        self.playhead_var = tk.DoubleVar(value=0)
        self.playhead_label_var = tk.StringVar(value="00:00.0 / 00:00.0")
        self.timeline_range_var = tk.StringVar(value="Selected interval: full video")
        self.timeline_markers: tk.Canvas | None = None
        self.codec_var = tk.StringVar(value="libx264")
        self.audio_codec_var = tk.StringVar(value="copy")
        self.crf_var = tk.StringVar(value="18")
        self.preset_var = tk.StringVar(value="medium")
        self.encoding_profile_var = tk.StringVar(value="balanced")
        self.flip_var = tk.StringVar(value="none")
        self.rotate_var = tk.StringVar(value="0")
        self.keyframe_interpolation_var = tk.StringVar(value="linear")
        self.keyframe_summary_var = tk.StringVar(
            value="No keyframes: the crop stays still."
        )
        self.metadata_var = tk.StringVar(value="Choose a video to inspect its metadata.")
        self.status_var = tk.StringVar(value="Ready")
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_detail_var = tk.StringVar(value="Export progress: 0.0%")

        self._build_ui()
        self.position_var.trace_add("write", self._position_changed)
        self.aspect_var.trace_add("write", self._aspect_changed)
        for variable in (
            self.mode_var,
            self.aspect_var,
            self.position_var,
            *self.coordinate_vars,
        ):
            variable.trace_add("write", self._refresh_crop_overlay)
        for variable in (self.start_var, self.end_var, self.duration_var):
            variable.trace_add("write", self._refresh_timeline_range)
            variable.trace_add("write", self._draw_timeline_markers)
        self.poll_after_id = self.root.after(100, self._poll_events)

    def _configure_style(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        self.root.configure(background=_PALETTE["background"])
        for option, value in (
            ("*TCombobox*Listbox.background", _PALETTE["field"]),
            ("*TCombobox*Listbox.foreground", _PALETTE["text"]),
            ("*TCombobox*Listbox.selectBackground", _PALETTE["accent"]),
            ("*TCombobox*Listbox.selectForeground", _PALETTE["accent_text"]),
        ):
            self.root.option_add(option, value)

        style.configure(
            ".",
            background=_PALETTE["background"],
            foreground=_PALETTE["text"],
            fieldbackground=_PALETTE["field"],
            bordercolor=_PALETTE["border"],
            lightcolor=_PALETTE["border"],
            darkcolor=_PALETTE["border"],
        )
        style.configure("TFrame", background=_PALETTE["background"])
        style.configure("TLabel", background=_PALETTE["background"])
        style.configure("Muted.TLabel", foreground=_PALETTE["muted"])
        style.configure(
            "Metadata.TLabel", foreground=_PALETTE["accent"], font=("Segoe UI", 9)
        )
        style.configure(
            "TLabelframe",
            background=_PALETTE["background"],
            bordercolor=_PALETTE["border"],
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "TLabelframe.Label",
            background=_PALETTE["background"],
            foreground=_PALETTE["accent"],
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "TButton",
            background=_PALETTE["field"],
            foreground=_PALETTE["text"],
            bordercolor=_PALETTE["border"],
            relief="flat",
            padding=(10, 6),
        )
        style.map(
            "TButton",
            background=[("active", _PALETTE["hover"]), ("disabled", _PALETTE["panel"])],
            foreground=[("disabled", _PALETTE["muted"])],
        )
        style.configure(
            "Accent.TButton",
            background=_PALETTE["accent"],
            foreground=_PALETTE["accent_text"],
            font=("Segoe UI", 10, "bold"),
            padding=(10, 10),
        )
        style.map(
            "Accent.TButton",
            background=[
                ("active", _PALETTE["accent_hover"]),
                ("disabled", _PALETTE["field"]),
            ],
            foreground=[("disabled", _PALETTE["muted"])],
        )
        style.configure(
            "TEntry",
            fieldbackground=_PALETTE["field"],
            foreground=_PALETTE["text"],
            insertcolor=_PALETTE["text"],
            bordercolor=_PALETTE["border"],
            padding=4,
        )
        style.configure(
            "TCombobox",
            fieldbackground=_PALETTE["field"],
            background=_PALETTE["field"],
            foreground=_PALETTE["text"],
            arrowcolor=_PALETTE["text"],
            bordercolor=_PALETTE["border"],
            padding=4,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", _PALETTE["field"])],
            foreground=[("disabled", _PALETTE["muted"])],
        )
        style.configure(
            "TNotebook", background=_PALETTE["background"], borderwidth=0, tabmargins=(0, 4, 0, 0)
        )
        style.configure(
            "TNotebook.Tab",
            background=_PALETTE["panel"],
            foreground=_PALETTE["muted"],
            bordercolor=_PALETTE["border"],
            padding=(14, 7),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", _PALETTE["field"])],
            foreground=[("selected", _PALETTE["accent"])],
        )
        style.configure(
            "TProgressbar",
            background=_PALETTE["accent"],
            troughcolor=_PALETTE["field"],
            bordercolor=_PALETTE["border"],
            lightcolor=_PALETTE["accent"],
            darkcolor=_PALETTE["accent"],
        )
        style.configure(
            "Horizontal.TScale",
            background=_PALETTE["accent"],
            troughcolor=_PALETTE["field"],
            bordercolor=_PALETTE["border"],
            lightcolor=_PALETTE["accent"],
            darkcolor=_PALETTE["accent"],
        )
        style.map(
            "Horizontal.TScale",
            background=[
                ("active", _PALETTE["accent_hover"]),
                ("disabled", _PALETTE["muted"]),
            ],
        )

    def _listbox(self, parent: tk.Misc, height: int) -> tk.Listbox:
        return tk.Listbox(
            parent,
            height=height,
            exportselection=False,
            background=_PALETTE["panel"],
            foreground=_PALETTE["text"],
            selectbackground=_PALETTE["accent"],
            selectforeground=_PALETTE["accent_text"],
            highlightthickness=1,
            highlightbackground=_PALETTE["border"],
            highlightcolor=_PALETTE["accent"],
            borderwidth=0,
            font=_MONOSPACE,
            activestyle="none",
        )

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        files = ttk.LabelFrame(self.root, text="Video files", padding=8)
        files.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 5))
        files.columnconfigure(1, weight=1)
        ttk.Label(files, text="Input").grid(row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Entry(files, textvariable=self.input_var).grid(
            row=0, column=1, sticky="ew"
        )
        ttk.Button(files, text="Browse...", command=self._choose_input).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Label(files, text="Output").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0)
        )
        ttk.Entry(files, textvariable=self.output_var).grid(
            row=1, column=1, sticky="ew", pady=(6, 0)
        )
        ttk.Button(files, text="Save as...", command=self._choose_output).grid(
            row=1, column=2, padx=(6, 0), pady=(6, 0)
        )

        body = ttk.Frame(self.root)
        body.grid(row=1, column=0, sticky="nsew", padx=10, pady=5)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        preview_frame = ttk.LabelFrame(body, text="Preview", padding=8)
        preview_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        preview_frame.rowconfigure(1, weight=1)
        preview_frame.columnconfigure(0, weight=1)
        preview_controls = ttk.Frame(preview_frame)
        preview_controls.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        self.preview_button = ttk.Button(
            preview_controls,
            text="Preview transformed crop",
            command=self._preview_transformed_crop,
        )
        self.preview_button.pack(side="left")
        self.source_button = ttk.Button(
            preview_controls,
            text="Show source",
            command=self._show_source_preview,
        )
        self.source_button.pack(side="left", padx=(6, 0))
        self.preview_state_var = tk.StringVar(value="Source preview")
        ttk.Label(preview_controls, textvariable=self.preview_state_var).pack(
            side="right"
        )
        self.canvas = tk.Canvas(
            preview_frame,
            width=600,
            height=460,
            background=_PALETTE["canvas"],
            highlightthickness=0,
        )
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", self._canvas_resized)
        self.canvas.bind("<ButtonPress-1>", self._begin_crop_drag)
        self.canvas.bind("<B1-Motion>", self._update_crop_drag)
        self.canvas.bind("<ButtonRelease-1>", self._finish_crop_drag)
        self.canvas.bind("<Motion>", self._update_crop_cursor)
        self.canvas.bind("<Leave>", self._reset_crop_cursor)
        timeline = ttk.LabelFrame(preview_frame, text="Media timeline", padding=(8, 4))
        timeline.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        timeline.columnconfigure(0, weight=1)
        self.timeline_scale = ttk.Scale(
            timeline,
            from_=0,
            to=1,
            variable=self.playhead_var,
            command=self._seek_changed,
        )
        self.timeline_scale.grid(row=0, column=0, sticky="ew")
        ttk.Label(timeline, textvariable=self.playhead_label_var, width=19).grid(
            row=0, column=1, sticky="e", padx=(8, 0)
        )
        self.timeline_markers = tk.Canvas(
            timeline,
            height=28,
            background=_PALETTE["canvas"],
            highlightthickness=0,
        )
        self.timeline_markers.grid(row=1, column=0, sticky="ew")
        self.timeline_markers.bind("<Configure>", self._draw_timeline_markers)
        ttk.Button(
            timeline, text="Set start here", command=self._mark_start
        ).grid(row=2, column=0, sticky="w", pady=(3, 0))
        ttk.Button(
            timeline, text="Set end here", command=self._mark_end
        ).grid(row=2, column=0, sticky="w", padx=(105, 0), pady=(3, 0))
        ttk.Button(
            timeline, text="Clear interval", command=self._clear_interval
        ).grid(row=2, column=0, sticky="e", pady=(3, 0))
        ttk.Label(timeline, textvariable=self.timeline_range_var).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(3, 0)
        )
        ttk.Label(
            preview_frame,
            text="Drag outside the crop to draw a new rectangle. Drag inside it to "
            "move, or drag a handle to resize. Hold Shift to draw over the crop.",
            style="Muted.TLabel",
            justify="left",
            wraplength=580,
        ).grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(
            preview_frame,
            textvariable=self.metadata_var,
            style="Metadata.TLabel",
            justify="left",
            wraplength=580,
        ).grid(row=4, column=0, sticky="ew", pady=(4, 0))

        settings = ttk.Frame(body)
        settings.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        settings.columnconfigure(0, weight=1)
        settings.rowconfigure(0, weight=1)

        notebook = ttk.Notebook(settings)
        notebook.grid(row=0, column=0, sticky="nsew")
        self.notebook = notebook
        crop = ttk.Frame(notebook, padding=12)
        timing = ttk.Frame(notebook, padding=12)
        motion = ttk.Frame(notebook, padding=12)
        output = ttk.Frame(notebook, padding=12)
        notebook.add(crop, text="Crop")
        notebook.add(timing, text="Timing")
        notebook.add(motion, text="Motion")
        notebook.add(output, text="Output")

        crop.columnconfigure(1, weight=1)
        ttk.Label(crop, text="Crop mode").grid(row=0, column=0, sticky="w", pady=4)
        mode = ttk.Combobox(
            crop,
            textvariable=self.mode_var,
            values=("aspect", "pixels", "percent"),
            state="readonly",
        )
        mode.grid(row=0, column=1, sticky="ew", pady=4)
        mode.bind("<<ComboboxSelected>>", self._update_mode)

        self.aspect_label = ttk.Label(crop, text="Aspect ratio")
        self.aspect_entry = ttk.Entry(crop, textvariable=self.aspect_var)
        self.position_label = ttk.Label(crop, text="Position")
        self.position_menu = ttk.Combobox(
            crop, textvariable=self.position_var, values=_POSITIONS, state="readonly"
        )
        self.aspect_label.grid(row=1, column=0, sticky="w", pady=4)
        self.aspect_entry.grid(row=1, column=1, sticky="ew", pady=4)
        self.position_label.grid(row=2, column=0, sticky="w", pady=4)
        self.position_menu.grid(row=2, column=1, sticky="ew", pady=4)

        self.coordinate_labels: list[ttk.Label] = []
        self.coordinate_entries: list[ttk.Entry] = []
        for row, (label, variable) in enumerate(
            zip(("X", "Y", "Width", "Height"), self.coordinate_vars), start=1
        ):
            name_label = ttk.Label(crop, text=label)
            entry = ttk.Entry(crop, textvariable=variable)
            self.coordinate_labels.append(name_label)
            self.coordinate_entries.append(entry)
            name_label.grid(row=row, column=0, sticky="w", pady=4)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Label(
            crop,
            text="Aspect mode keeps the ratio and anchors the box. Pixels and "
            "percent take explicit coordinates.",
            style="Muted.TLabel",
            wraplength=290,
            justify="left",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))

        timing.columnconfigure(1, weight=1)
        self._add_entry(timing, 0, "Start (seconds)", self.start_var)
        self._add_entry(timing, 1, "End (seconds)", self.end_var)
        self._add_entry(timing, 2, "Duration (start:end)", self.duration_var)
        ttk.Label(
            timing,
            text="Set these from the playhead with the buttons under the timeline. "
            "Duration overrides start and end.",
            style="Muted.TLabel",
            wraplength=290,
            justify="left",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))

        motion.columnconfigure(0, weight=1)
        motion.columnconfigure(1, weight=1)
        motion.rowconfigure(1, weight=1)
        ttk.Label(
            motion,
            text="Move one crop window over time. Scrub the timeline, place the "
            "crop box, then add a keyframe. Select one to jump the playhead to it.",
            style="Muted.TLabel",
            wraplength=290,
            justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.keyframe_listbox = self._listbox(motion, 8)
        self.keyframe_listbox.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.keyframe_listbox.bind("<<ListboxSelect>>", self._keyframe_selected)
        ttk.Button(
            motion, text="Add at playhead", command=self._add_keyframe
        ).grid(row=2, column=0, sticky="ew", padx=(0, 3), pady=(8, 0))
        ttk.Button(
            motion, text="Move to box", command=self._update_keyframe
        ).grid(row=2, column=1, sticky="ew", padx=(3, 0), pady=(8, 0))
        ttk.Button(
            motion, text="Remove selected", command=self._remove_keyframe
        ).grid(row=3, column=0, sticky="ew", padx=(0, 3), pady=(5, 0))
        ttk.Button(
            motion, text="Clear all", command=self._clear_keyframes
        ).grid(row=3, column=1, sticky="ew", padx=(3, 0), pady=(5, 0))
        ttk.Label(motion, text="Interpolation").grid(
            row=4, column=0, sticky="w", pady=(10, 0)
        )
        ttk.Combobox(
            motion,
            textvariable=self.keyframe_interpolation_var,
            values=KEYFRAME_INTERPOLATIONS,
            state="readonly",
        ).grid(row=4, column=1, sticky="ew", pady=(10, 0))
        ttk.Label(
            motion,
            textvariable=self.keyframe_summary_var,
            style="Muted.TLabel",
            wraplength=290,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(10, 0))

        output.columnconfigure(1, weight=1)
        self._add_entry(output, 0, "Resize (WxH)", self.resize_var)
        ttk.Label(output, text="Flip").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(
            output,
            textvariable=self.flip_var,
            values=("none", "horizontal", "vertical", "both"),
            state="readonly",
        ).grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(output, text="Rotate").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(
            output,
            textvariable=self.rotate_var,
            values=("0", "90", "180", "270"),
            state="readonly",
        ).grid(row=2, column=1, sticky="ew", pady=4)
        ttk.Separator(output, orient="horizontal").grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=10
        )
        ttk.Label(output, text="Encoding profile").grid(
            row=4, column=0, sticky="w", pady=4
        )
        ttk.Combobox(
            output,
            textvariable=self.encoding_profile_var,
            values=tuple(ENCODING_PROFILES),
            state="readonly",
        ).grid(row=4, column=1, sticky="ew", pady=4)
        ttk.Label(output, text="CRF").grid(row=5, column=0, sticky="w", pady=4)
        ttk.Entry(output, textvariable=self.crf_var).grid(
            row=5, column=1, sticky="ew", pady=4
        )
        ttk.Label(output, text="FFmpeg preset").grid(
            row=6, column=0, sticky="w", pady=4
        )
        ttk.Entry(output, textvariable=self.preset_var).grid(
            row=6, column=1, sticky="ew", pady=4
        )
        self._add_entry(output, 7, "Video codec", self.codec_var)
        self._add_entry(output, 8, "Audio codec", self.audio_codec_var)
        self.encoding_profile_var.trace_add("write", self._apply_encoding_profile)

        region_list = ttk.LabelFrame(settings, text="Crop jobs", padding=10)
        region_list.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        region_list.columnconfigure(0, weight=1)
        region_list.columnconfigure(1, weight=1)
        self.region_listbox = self._listbox(region_list, 4)
        self.region_listbox.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Button(
            region_list, text="Add current region", command=self._add_region
        ).grid(row=1, column=0, sticky="ew", padx=(0, 3), pady=(6, 0))
        ttk.Button(
            region_list, text="Remove selected", command=self._remove_region
        ).grid(row=1, column=1, sticky="ew", padx=(3, 0), pady=(6, 0))
        ttk.Button(
            region_list, text="Edit selected", command=self._edit_region
        ).grid(row=2, column=0, sticky="ew", padx=(0, 3), pady=(5, 0))
        ttk.Button(
            region_list, text="Update selected", command=self._update_region
        ).grid(row=2, column=1, sticky="ew", padx=(3, 0), pady=(5, 0))

        self.crop_button = ttk.Button(
            settings,
            text="Export crop",
            style="Accent.TButton",
            command=self._start_crop,
        )
        self.crop_button.grid(row=2, column=0, sticky="ew", pady=(12, 0))

        footer = ttk.Frame(self.root, padding=(10, 5, 10, 10))
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.progress_bar = ttk.Progressbar(
            footer, maximum=100, variable=self.progress_var
        )
        self.progress_bar.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ttk.Label(footer, textvariable=self.status_var, width=28).grid(
            row=0, column=1, sticky="e"
        )
        ttk.Label(footer, textvariable=self.progress_detail_var).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )
        self._update_mode()

    @staticmethod
    def _add_entry(
        parent: ttk.LabelFrame, row: int, label: str, variable: tk.StringVar
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row, column=0, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky="ew", pady=3
        )

    def _apply_encoding_profile(self, *_args: object) -> None:
        crf, preset = encoding_profile_settings(self.encoding_profile_var.get())
        self.crf_var.set(str(crf))
        self.preset_var.set(preset)

    def _update_mode(self, _event: object | None = None) -> None:
        if _event is not None and self.video_info is not None:
            carried = self.last_region or self._active_crop_region()
            if carried is not None:
                if self.mode_var.get() != "aspect":
                    self.aspect_region = None
                self._apply_region_to_mode(carried)
        if self.mode_var.get() == "aspect":
            self.aspect_label.grid()
            self.aspect_entry.grid()
            self.position_label.grid()
            self.position_menu.grid()
            for label, entry in zip(self.coordinate_labels, self.coordinate_entries):
                label.grid_remove()
                entry.grid_remove()
        else:
            self.aspect_label.grid_remove()
            self.aspect_entry.grid_remove()
            self.position_label.grid_remove()
            self.position_menu.grid_remove()
            unit = "(%)" if self.mode_var.get() == "percent" else "(px)"
            for label, entry in zip(self.coordinate_labels, self.coordinate_entries):
                label.configure(text=f"{label.cget('text').split()[0]} {unit}")
                label.grid()
                entry.grid()
        self._refresh_crop_overlay()

    def _choose_input(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose input video",
            filetypes=(("Video files", "*.mp4 *.mkv *.mov *.avi *.webm"), ("All files", "*.*")),
        )
        if not path:
            return
        source = Path(path)
        self.input_var.set(str(source))
        if not self.output_var.get():
            self.output_var.set(str(source.with_name(f"{source.stem}_cropped.mp4")))
        self._load_source(source)

    def _choose_output(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Choose output video",
            defaultextension=".mp4",
            filetypes=(("MP4 video", "*.mp4"), ("All files", "*.*")),
        )
        if path:
            self.output_var.set(path)

    def _load_source(self, source: Path) -> None:
        if self.busy:
            return
        self.preview_mode = "source"
        self.preview_plan = None
        self.preview_state_var.set("Source preview")
        self.frame_request_id += 1
        if self.seek_after_id is not None:
            self.root.after_cancel(self.seek_after_id)
            self.seek_after_id = None
        if self.canvas_resize_after_id is not None:
            self.root.after_cancel(self.canvas_resize_after_id)
            self.canvas_resize_after_id = None
        self.preview_resize_pending = False
        self._set_busy(True, "Loading video...")
        canvas_width = max(1, self.canvas.winfo_width())
        canvas_height = max(1, self.canvas.winfo_height())

        def worker() -> None:
            try:
                info = self.cropper.probe(source)
                ppm = self._read_preview_frame(
                    source, 0, canvas_width, canvas_height
                )
                self.events.put(("loaded", (info, ppm)))
            except (OSError, subprocess.SubprocessError, VideoCropError) as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _read_preview_frame(
        self, source: Path, timestamp: float, max_width: int, max_height: int
    ) -> bytes:
        return self._read_processed_frame(
            source, timestamp, max_width=max_width, max_height=max_height
        )

    def _read_processed_frame(
        self,
        source: Path,
        timestamp: float,
        plan: CropPlan | None = None,
        *,
        max_width: int = 600,
        max_height: int = 460,
    ) -> bytes:
        filters: list[str] = []
        if plan is not None:
            region = plan.region
            if plan.keyframes:
                base = plan.base_region or plan.region
                window = keyframe_window(
                    plan.keyframes, timestamp, base.width, base.height
                )
                region = CropRegion(*window)
            filters.append(
                f"crop={region.width}:{region.height}:"
                f"{region.x}:{region.y}:exact=1"
            )
            filters.extend(
                "hflip" if direction == "horizontal" else "vflip"
                for direction in plan.flip
            )
            if plan.rotate == 90:
                filters.append("transpose=clock")
            elif plan.rotate == 180:
                filters.extend(("hflip", "vflip"))
            elif plan.rotate == 270:
                filters.append("transpose=cclock")
            if plan.output_width != (
                region.height if plan.rotate in {90, 270} else region.width
            ) or plan.output_height != (
                region.width if plan.rotate in {90, 270} else region.height
            ):
                filters.extend(
                    [
                        f"scale={plan.output_width}:{plan.output_height}:flags=lanczos",
                        "setsar=1",
                    ]
                )
        filters.append(
            f"scale={max_width}:{max_height}:force_original_aspect_ratio=decrease"
        )
        command = [
            self.cropper.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-ss",
            f"{timestamp:.6f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            ",".join(filters),
            "-f",
            "image2pipe",
            "-vcodec",
            "ppm",
            "pipe:1",
        ]
        result = subprocess.run(command, capture_output=True, check=True)
        return result.stdout

    def _preview_transformed_crop(self) -> None:
        if self.video_info is None or self.busy:
            return
        try:
            source = Path(self.video_info.path)
            request = self._current_request(self.video_info)
            preview_output = Path(tempfile.gettempdir()) / (
                f"video-crop-preview-{id(self)}.mp4"
            )
            self.preview_plan = self.cropper.plan(
                source,
                preview_output,
                request,
                overwrite=True,
                allow_missing_output_directory=True,
            )
        except (OSError, ValueError, VideoCropError) as error:
            messagebox.showerror(
                "Invalid preview settings", str(error), parent=self.root
            )
            return
        self.preview_mode = "output"
        self.preview_state_var.set("Transformed preview (no file written)")
        self.frame_request_id += 1
        self._request_preview_frame(self.playhead_var.get())

    def _show_source_preview(self) -> None:
        if self.video_info is None or self.busy:
            return
        self.preview_mode = "source"
        self.preview_plan = None
        self.preview_state_var.set("Source preview")
        self.frame_request_id += 1
        self._request_preview_frame(self.playhead_var.get())

    @staticmethod
    def _format_time(seconds: float) -> str:
        seconds = max(0.0, seconds)
        minutes, seconds_part = divmod(seconds, 60)
        hours, minutes = divmod(int(minutes), 60)
        if hours:
            return f"{hours:02}:{minutes:02}:{seconds_part:04.1f}"
        return f"{minutes:02}:{seconds_part:04.1f}"

    def _seek_changed(self, value: str) -> None:
        if self.video_info is None:
            return
        last_frame_time = max(
            0.0,
            self.video_info.duration - 1 / max(float(self.video_info.frame_rate), 1),
        )
        timestamp = min(max(0.0, float(value)), last_frame_time)
        self.playhead_label_var.set(
            f"{self._format_time(timestamp)} / "
            f"{self._format_time(self.video_info.duration)}"
        )
        self._draw_timeline_markers()
        if len(self.keyframes) >= 2:
            self._sync_box_to_playhead(timestamp)
            self._refresh_crop_overlay()
        if self.busy:
            return
        if self.seek_after_id is not None:
            self.root.after_cancel(self.seek_after_id)
        self.seek_after_id = self.root.after(
            250, lambda position=timestamp: self._request_preview_frame(position)
        )

    def _request_preview_frame(self, timestamp: float) -> None:
        self.seek_after_id = None
        if self.video_info is None or self.busy:
            return
        source = Path(self.video_info.path)
        preview_plan = self.preview_plan if self.preview_mode == "output" else None
        self.frame_request_id += 1
        request_id = self.frame_request_id
        canvas_width = max(1, self.canvas.winfo_width())
        canvas_height = max(1, self.canvas.winfo_height())

        def worker() -> None:
            try:
                ppm = self._read_processed_frame(
                    source,
                    timestamp,
                    preview_plan,
                    max_width=canvas_width,
                    max_height=canvas_height,
                )
                self.events.put(("frame", (request_id, ppm)))
            except (OSError, subprocess.SubprocessError) as error:
                self.events.put(("frame-error", (request_id, str(error))))

        threading.Thread(target=worker, daemon=True).start()

    def _center_preview(self) -> None:
        canvas_width = self.canvas.winfo_width()
        canvas_height = self.canvas.winfo_height()
        self.preview_origin = (
            (canvas_width - self.preview_size[0]) // 2,
            (canvas_height - self.preview_size[1]) // 2,
        )
        if self.preview_image_id is not None:
            self.canvas.coords(self.preview_image_id, *self.preview_origin)
            self._refresh_crop_overlay()

    def _canvas_resized(self, event: tk.Event) -> None:
        if self.preview_photo is not None:
            self.preview_origin = (
                (event.width - self.preview_size[0]) // 2,
                (event.height - self.preview_size[1]) // 2,
            )
            if self.preview_image_id is not None:
                self.canvas.coords(self.preview_image_id, *self.preview_origin)
                self._refresh_crop_overlay()
        if self.video_info is None:
            if self.busy:
                self.preview_resize_pending = True
            return
        self.preview_resize_pending = True
        if self.canvas_resize_after_id is not None:
            self.root.after_cancel(self.canvas_resize_after_id)
        self.canvas_resize_after_id = self.root.after(
            150, self._refresh_preview_after_resize
        )

    def _refresh_preview_after_resize(self) -> None:
        self.canvas_resize_after_id = None
        if not self.preview_resize_pending or self.video_info is None or self.busy:
            return
        self.preview_resize_pending = False
        self._request_preview_frame(self.playhead_var.get())

    def _mark_start(self) -> None:
        self.start_var.set(f"{self.playhead_var.get():.3f}".rstrip("0").rstrip("."))
        self.duration_var.set("")

    def _mark_end(self) -> None:
        self.end_var.set(f"{self.playhead_var.get():.3f}".rstrip("0").rstrip("."))
        self.duration_var.set("")

    def _clear_interval(self) -> None:
        self.start_var.set("")
        self.end_var.set("")
        self.duration_var.set("")

    def _refresh_timeline_range(self, *_args: object) -> None:
        start = self.start_var.get().strip()
        end = self.end_var.get().strip()
        duration = self.duration_var.get().strip()
        if duration:
            selection = f"{duration.replace(':', ' to ')} s"
        elif start or end:
            selection = (
                f"{start or 'start'} to {end or 'end'} s"
            )
        else:
            selection = "full video"
        self.timeline_range_var.set(f"Selected interval: {selection}")
        self._draw_timeline_markers()

    def _timeline_requests(self) -> list[CropRequest]:
        if self.saved_regions:
            return self.saved_regions
        if self.video_info is None:
            return []
        try:
            return [self._current_request(self.video_info)]
        except (ValueError, VideoCropError):
            return []

    def _draw_timeline_markers(self, *_args: object) -> None:
        if self.timeline_markers is None:
            return
        canvas = self.timeline_markers
        canvas.delete("crop-marker")
        if self.video_info is None or self.video_info.duration <= 0:
            return

        requests = self._timeline_requests()
        lane_height = 16
        keyframe_lanes = 1 if self.keyframes else 0
        canvas_height = max(28, (len(requests) + keyframe_lanes) * lane_height + 4)
        if int(float(canvas.cget("height"))) != canvas_height:
            canvas.configure(height=canvas_height)
        canvas_width = canvas.winfo_width()
        if canvas_width <= 1:
            return
        padding = 8
        track_width = max(1, canvas_width - padding * 2)
        duration = self.video_info.duration

        for index, request in enumerate(requests):
            try:
                start = float(request.start_time) if request.start_time is not None else 0.0
                end = float(request.end_time) if request.end_time is not None else duration
                if not math.isfinite(start) or not math.isfinite(end):
                    continue
            except (TypeError, ValueError):
                continue
            start = min(max(start, 0.0), duration)
            end = min(max(end, 0.0), duration)
            x_start = padding + track_width * start / duration
            x_end = padding + track_width * end / duration
            y = index * lane_height + 3
            color = _JOB_COLORS[index % len(_JOB_COLORS)]
            canvas.create_line(
                padding,
                y + 5,
                padding + track_width,
                y + 5,
                fill=_PALETTE["border"],
                tags="crop-marker",
            )
            canvas.create_rectangle(
                x_start,
                y + 1,
                max(x_end, x_start + 1),
                y + 9,
                fill=color,
                outline=color,
                tags="crop-marker",
            )
            canvas.create_line(
                x_start,
                y - 1,
                x_start,
                y + 12,
                fill=color,
                width=2,
                tags="crop-marker",
            )
            canvas.create_line(
                x_end,
                y - 1,
                x_end,
                y + 12,
                fill=color,
                width=2,
                dash=(2, 2),
                tags="crop-marker",
            )
            canvas.create_text(
                1,
                y + 5,
                text=str(index + 1),
                fill=color,
                anchor="w",
                font=("TkDefaultFont", 8, "bold"),
                tags="crop-marker",
            )

        if self.keyframes:
            y = len(requests) * lane_height + 3
            canvas.create_line(
                padding,
                y + 5,
                padding + track_width,
                y + 5,
                fill=_PALETTE["border"],
                tags="crop-marker",
            )
            for keyframe in self.keyframes:
                position = min(max(keyframe.time, 0.0), duration)
                x = padding + track_width * position / duration
                canvas.create_line(
                    x,
                    y,
                    x,
                    y + 10,
                    fill=_PALETTE["keyframe"],
                    width=2,
                    tags="crop-marker",
                )
            canvas.create_text(
                1,
                y + 5,
                text="K",
                fill=_PALETTE["keyframe"],
                anchor="w",
                font=("TkDefaultFont", 8, "bold"),
                tags="crop-marker",
            )

        playhead = min(max(float(self.playhead_var.get()), 0.0), duration)
        playhead_x = padding + track_width * playhead / duration
        canvas.create_line(
            playhead_x,
            0,
            playhead_x,
            canvas_height,
            fill=_PALETTE["accent"],
            width=1,
            tags="crop-marker",
        )

    def _current_request(
        self, info: VideoInfo, *, include_keyframes: bool = True
    ) -> CropRequest:
        mode = self.mode_var.get()
        base_region, zoomed = (
            self._zoomed_keyframes() if include_keyframes else (None, ())
        )
        if base_region is not None:
            region = base_region
            aspect_ratio = None
        elif mode == "aspect":
            if self.aspect_region is not None:
                region = self.aspect_region
                aspect_ratio = None
            else:
                region = None
                aspect_ratio = parse_aspect_ratio(self.aspect_var.get())
        else:
            values = tuple(float(variable.get()) for variable in self.coordinate_vars)
            if mode == "percent":
                region = region_from_percentages(info.width, info.height, *values)
            else:
                if any(not value.is_integer() for value in values):
                    raise ValueError(
                        "Pixel crop coordinates and dimensions must be integers."
                    )
                region = CropRegion(*(int(value) for value in values))
            aspect_ratio = None

        resize_text = self.resize_var.get().strip().lower()
        resize = None
        if resize_text:
            width, height = resize_text.split("x", maxsplit=1)
            resize = int(width), int(height)
        start_text = self.start_var.get().strip()
        end_text = self.end_var.get().strip()
        duration_text = self.duration_var.get().strip()
        if duration_text:
            start_text, end_text = duration_text.split(":", maxsplit=1)
        flip = {
            "none": (),
            "horizontal": ("horizontal",),
            "vertical": ("vertical",),
            "both": ("horizontal", "vertical"),
        }[self.flip_var.get()]
        return CropRequest(
            region=region,
            aspect_ratio=aspect_ratio,
            position=(
                self.position_var.get()
                if mode == "aspect"
                and self.aspect_region is None
                and base_region is None
                else "center"
            ),
            resize=resize,
            video_codec=self.codec_var.get(),
            audio_codec=self.audio_codec_var.get(),
            crf=int(self.crf_var.get()),
            preset=self.preset_var.get(),
            encoding_profile=self.encoding_profile_var.get(),
            start_time=float(start_text) if start_text else None,
            end_time=float(end_text) if end_text else None,
            flip=flip,
            rotate=int(self.rotate_var.get()),
            keyframes=(
                zoomed
                or (tuple(self.keyframes) if len(self.keyframes) >= 2 else ())
                if include_keyframes
                else ()
            ),
        )

    @staticmethod
    def _request_region(request: CropRequest, info: VideoInfo) -> CropRegion:
        if request.region is not None:
            return request.region
        if request.aspect_ratio is None:
            raise ValueError("Crop job must provide a region or aspect ratio.")
        return calculate_center_crop(
            info.width,
            info.height,
            parse_aspect_ratio(request.aspect_ratio),
            info.sample_aspect_ratio,
            position=request.position,
        )

    def _apply_request(self, request: CropRequest, info: VideoInfo) -> None:
        self.aspect_region = None
        self.keyframe_sizes = {}
        self.box_edited = False
        if request.keyframes:
            restored = self._request_region(request, info)
            self.keyframe_sizes = {
                keyframe.time: (restored.width, restored.height)
                for keyframe in request.keyframes
            }
        if request.aspect_ratio is not None:
            self.mode_var.set("aspect")
            self.aspect_var.set(str(request.aspect_ratio))
        else:
            self.mode_var.set("pixels")
            region = self._request_region(request, info)
            for variable, value in zip(
                self.coordinate_vars,
                (region.x, region.y, region.width, region.height),
            ):
                variable.set(str(value))
        self.position_var.set(request.position)
        self.resize_var.set(
            f"{request.resize[0]}x{request.resize[1]}" if request.resize else ""
        )
        self.start_var.set("" if request.start_time is None else str(request.start_time))
        self.end_var.set("" if request.end_time is None else str(request.end_time))
        self.duration_var.set("")
        self.codec_var.set(request.video_codec)
        self.audio_codec_var.set(request.audio_codec)
        self.encoding_profile_var.set(request.encoding_profile)
        profile_crf, profile_preset = encoding_profile_settings(
            request.encoding_profile
        )
        self.crf_var.set(str(request.crf if request.crf is not None else profile_crf))
        self.preset_var.set(
            request.preset if request.preset is not None else profile_preset
        )
        if len(request.flip) == 2:
            self.flip_var.set("both")
        else:
            self.flip_var.set(request.flip[0] if request.flip else "none")
        self.rotate_var.set(str(request.rotate))
        self.keyframes = list(request.keyframes)
        if request.keyframes:
            self.keyframe_interpolation_var.set(request.keyframes[0].interpolation)
        self._refresh_keyframe_list()
        self._update_mode()

    @staticmethod
    def _request_label(index: int, request: CropRequest, region: CropRegion) -> str:
        interval = ""
        if request.start_time is not None or request.end_time is not None:
            interval = (
                f", {request.start_time if request.start_time is not None else 'start'}"
                f"-{request.end_time if request.end_time is not None else 'end'}s"
            )
        resize = (
            f" -> {request.resize[0]}x{request.resize[1]}"
            if request.resize is not None
            else ""
        )
        transforms = [f"flip {direction}" for direction in request.flip]
        if request.rotate:
            transforms.append(f"rotate {request.rotate}")
        if request.keyframes:
            transforms.append(f"{len(request.keyframes)} keyframes")
        transform_label = f", {', '.join(transforms)}" if transforms else ""
        profile_crf, _ = encoding_profile_settings(request.encoding_profile)
        crf = request.crf if request.crf is not None else profile_crf
        return (
            f"{index:02d}: x={region.x}, y={region.y}, "
            f"{region.width}x{region.height}{resize}{interval}, "
            f"{request.encoding_profile}, {request.video_codec} CRF {crf}"
            f"{transform_label}"
        )

    def _refresh_crop_overlay(self, *_args: object) -> None:
        if self.video_info is None or self.preview_photo is None:
            return
        self.canvas.delete("crop-overlay")
        if self.preview_mode == "output":
            return
        regions: list[CropRegion] = []
        for request in self.saved_regions:
            try:
                regions.append(self._request_region(request, self.video_info))
            except (ValueError, VideoCropError):
                continue
        editing = self._active_crop_region()
        if editing is not None:
            regions.append(editing)
        scale_x = self.preview_size[0] / self.video_info.width
        scale_y = self.preview_size[1] / self.video_info.height
        left, top = self.preview_origin
        for index, region in enumerate(regions):
            x1 = left + region.x * scale_x
            y1 = top + region.y * scale_y
            x2 = left + (region.x + region.width) * scale_x
            y2 = top + (region.y + region.height) * scale_y
            self.canvas.create_rectangle(
                x1,
                y1,
                x2,
                y2,
                outline="#ff4444" if index == len(regions) - 1 else "#44c8ff",
                width=3,
                tags="crop-overlay",
            )
            if index == len(regions) - 1:
                self._draw_region_caption(region, x1, y1, "#ff6b6b")
                for handle_x, handle_y in self._handle_points(x1, y1, x2, y2):
                    self.canvas.create_rectangle(
                        handle_x - 4,
                        handle_y - 4,
                        handle_x + 4,
                        handle_y + 4,
                        fill="#ff4444",
                        outline="white",
                        tags="crop-overlay",
                    )
        if self.keyframes and regions:
            self._draw_keyframe_path(regions[-1], scale_x, scale_y, left, top)

    def _position_changed(self, *_args: object) -> None:
        self.aspect_region = None

    def _aspect_changed(self, *_args: object) -> None:
        if self.aspect_region is not None:
            self.aspect_region = self._snap_to_ratio(self.aspect_region)

    def _target_pixel_ratio(self) -> Fraction | None:
        if self.video_info is None:
            return None
        try:
            ratio = parse_aspect_ratio(self.aspect_var.get())
        except (ValueError, VideoCropError):
            return None
        return ratio / self.video_info.sample_aspect_ratio

    def _snap_to_ratio(self, region: CropRegion) -> CropRegion:
        target = self._target_pixel_ratio()
        if target is None or self.video_info is None:
            return region
        width, height = fit_dimensions(
            target,
            min(max(region.width, target.numerator * 2), self.video_info.width),
            min(max(region.height, target.denominator * 2), self.video_info.height),
        )
        x = max(0, min(region.x, self.video_info.width - width))
        y = max(0, min(region.y, self.video_info.height - height))
        return CropRegion(x, y, width, height)

    def _region_caption(self, region: CropRegion) -> str:
        ratio = Fraction(region.width, region.height)
        if self.video_info is not None:
            ratio *= self.video_info.sample_aspect_ratio
        reduced = ratio.limit_denominator(64)
        if abs(float(reduced) - float(ratio)) < 1e-9:
            label = f"{reduced.numerator}:{reduced.denominator}"
        else:
            label = f"~{float(ratio):.2f}:1"
        return f"{label}   {region.width}x{region.height}"

    def _draw_region_caption(
        self, region: CropRegion, x1: float, y1: float, color: str
    ) -> None:
        text_y = y1 - 11 if y1 > 24 else y1 + 13
        text = self.canvas.create_text(
            x1 + 3,
            text_y,
            text=self._region_caption(region),
            anchor="w",
            fill=color,
            font=("Segoe UI", 9, "bold"),
            tags="crop-overlay",
        )
        left, top, right, bottom = self.canvas.bbox(text)
        backdrop = self.canvas.create_rectangle(
            left - 4,
            top - 2,
            right + 4,
            bottom + 2,
            fill=_PALETTE["canvas"],
            outline=color,
            tags="crop-overlay",
        )
        self.canvas.tag_lower(backdrop, text)

    def _active_crop_region(self) -> CropRegion | None:
        if self.video_info is None:
            return None
        try:
            region = self._request_region(
                self._current_request(self.video_info, include_keyframes=False),
                self.video_info,
            )
        except (ValueError, VideoCropError):
            return None
        self.last_region = region
        return region

    def _update_crop_cursor(self, event: tk.Event) -> None:
        if self.preview_mode == "output":
            self.canvas.configure(cursor="")
            return
        if self.busy or self._active_crop_region() is None:
            self.canvas.configure(cursor="crosshair")
            return
        region = self._active_crop_region()
        if region is None:
            self.canvas.configure(cursor="crosshair")
            return
        x1, y1, x2, y2 = self._canvas_region(region)
        if x1 <= event.x <= x2 and y1 <= event.y <= y2:
            self.canvas.configure(cursor="hand2")
        else:
            self.canvas.configure(cursor="crosshair")

    def _reset_crop_cursor(self, _event: tk.Event) -> None:
        self.canvas.configure(cursor="")

    @staticmethod
    def _handle_points(
        x1: float, y1: float, x2: float, y2: float
    ) -> tuple[tuple[float, float], ...]:
        middle_x = (x1 + x2) / 2
        middle_y = (y1 + y2) / 2
        return (
            (x1, y1),
            (middle_x, y1),
            (x2, y1),
            (x2, middle_y),
            (x2, y2),
            (middle_x, y2),
            (x1, y2),
            (x1, middle_y),
        )

    def _video_point(
        self, canvas_x: float, canvas_y: float, *, clamp: bool = False
    ) -> tuple[int, int] | None:
        if self.video_info is None:
            return None
        left, top = self.preview_origin
        x = (canvas_x - left) / self.preview_size[0] * self.video_info.width
        y = (canvas_y - top) / self.preview_size[1] * self.video_info.height
        if not clamp and not (
            0 <= x <= self.video_info.width and 0 <= y <= self.video_info.height
        ):
            return None
        return (
            round(min(max(0, x), self.video_info.width)),
            round(min(max(0, y), self.video_info.height)),
        )

    def _canvas_region(
        self, region: CropRegion
    ) -> tuple[float, float, float, float]:
        if self.video_info is None:
            raise ValueError("Load a video before selecting a crop rectangle.")
        scale_x = self.preview_size[0] / self.video_info.width
        scale_y = self.preview_size[1] / self.video_info.height
        left, top = self.preview_origin
        return (
            left + region.x * scale_x,
            top + region.y * scale_y,
            left + (region.x + region.width) * scale_x,
            top + (region.y + region.height) * scale_y,
        )

    def _begin_crop_drag(self, event: tk.Event) -> None:
        if (
            self.video_info is None
            or self.busy
            or self.preview_mode == "output"
            or not self.preview_size[0]
        ):
            return
        point = self._video_point(event.x, event.y)
        if point is None:
            return
        self.drag_start = point
        if event.state & 0x0001:
            self.drag_action = "draw"
            self.drag_region = None
            return
        region = self._active_crop_region()
        self.drag_region = region
        if region is None:
            self.drag_action = "draw"
            return

        x1, y1, x2, y2 = self._canvas_region(region)
        handles = self._handle_points(x1, y1, x2, y2)
        handle_names = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
        distances = [
            math.hypot(event.x - handle_x, event.y - handle_y)
            for handle_x, handle_y in handles
        ]
        nearest = min(range(len(distances)), key=distances.__getitem__)
        if distances[nearest] <= 9:
            self.drag_action = f"resize-{handle_names[nearest]}"
        elif x1 <= event.x <= x2 and y1 <= event.y <= y2:
            self.drag_action = "move"
        else:
            self.drag_action = "draw"
            self.drag_region = None

    def _region_from_drag(self, point: tuple[int, int]) -> CropRegion | None:
        if (
            self.video_info is None
            or self.drag_action is None
            or self.drag_start is None
        ):
            return None
        start_x, start_y = self.drag_start
        point_x, point_y = point
        frame_width, frame_height = self.video_info.width, self.video_info.height
        aspect_mode = self.mode_var.get() == "aspect"
        if self.drag_action == "draw":
            x1, x2 = sorted((start_x, point_x))
            y1, y2 = sorted((start_y, point_y))
            if x2 - x1 < 2 or y2 - y1 < 2:
                return None
            drawn = CropRegion(x1, y1, x2 - x1, y2 - y1)
            return self._snap_to_ratio(drawn) if aspect_mode else drawn

        initial = self.drag_region
        if initial is None:
            return None
        if self.drag_action == "move":
            x = min(max(0, initial.x + point_x - start_x), frame_width - initial.width)
            y = min(max(0, initial.y + point_y - start_y), frame_height - initial.height)
            return CropRegion(x, y, initial.width, initial.height)

        handle = self.drag_action.removeprefix("resize-")
        left = initial.x
        top = initial.y
        right = initial.x + initial.width
        bottom = initial.y + initial.height
        if "w" in handle:
            left = min(max(0, initial.x + point_x - start_x), right - 2)
        if "e" in handle:
            right = min(max(left + 2, initial.x + initial.width + point_x - start_x), frame_width)
        if "n" in handle:
            top = min(max(0, initial.y + point_y - start_y), bottom - 2)
        if "s" in handle:
            bottom = min(max(top + 2, initial.y + initial.height + point_y - start_y), frame_height)
        resized = CropRegion(left, top, right - left, bottom - top)
        return self._snap_to_ratio(resized) if aspect_mode else resized

    def _update_crop_drag(self, event: tk.Event) -> None:
        if self.drag_action is None:
            return
        point = self._video_point(event.x, event.y, clamp=True)
        if point is None:
            return
        region = self._region_from_drag(point)
        self.canvas.delete("drag-overlay")
        if region is not None:
            self.canvas.create_rectangle(
                *self._canvas_region(region),
                outline="#ff4444",
                width=2,
                dash=(5, 3),
                tags="drag-overlay",
            )

    def _finish_crop_drag(self, event: tk.Event) -> None:
        if self.drag_action is None:
            return
        point = self._video_point(event.x, event.y, clamp=True)
        region = self._region_from_drag(point) if point is not None else None
        self.drag_action = None
        self.drag_start = None
        self.drag_region = None
        self.canvas.delete("drag-overlay")
        if region is None:
            return
        self._commit_box_edit(region)
        self._update_crop_cursor(event)

    def _commit_box_edit(self, region: CropRegion) -> None:
        self._apply_region_to_mode(region)
        if self.keyframes:
            self.box_edited = True
            self.status_var.set(
                "Box moved - choose Add at playhead to keyframe it here"
            )
        self._refresh_crop_overlay()

    def _apply_region_to_mode(self, region: CropRegion, *, snap: bool = True) -> None:
        mode = self.mode_var.get()
        if mode == "aspect":
            self.aspect_region = self._snap_to_ratio(region) if snap else region
            return
        if mode == "percent" and self.video_info is not None:
            percentages = (
                region.x / self.video_info.width * 100,
                region.y / self.video_info.height * 100,
                region.width / self.video_info.width * 100,
                region.height / self.video_info.height * 100,
            )
            for variable, value in zip(self.coordinate_vars, percentages):
                variable.set(f"{value:.2f}".rstrip("0").rstrip("."))
            return
        for variable, value in zip(
            self.coordinate_vars, (region.x, region.y, region.width, region.height)
        ):
            variable.set(str(value))

    def _add_region(self) -> None:
        if self.video_info is None:
            messagebox.showerror(
                "No video loaded", "Load an input video before adding crop regions."
            )
            return
        try:
            request = self._current_request(self.video_info)
            region = self._request_region(request, self.video_info)
            validate_region(region, self.video_info.width, self.video_info.height)
            self._validate_request_keyframes(request, region)
        except (ValueError, VideoCropError) as error:
            messagebox.showerror("Invalid crop region", str(error), parent=self.root)
            return
        self.saved_regions.append(request)
        self._refresh_region_list()
        self._refresh_crop_overlay()
        self.status_var.set(f"{len(self.saved_regions)} crop job(s) queued")

    def _refresh_region_list(self) -> None:
        self.region_listbox.delete(0, tk.END)
        if self.video_info is None:
            return
        for index, request in enumerate(self.saved_regions, start=1):
            region = self._request_region(request, self.video_info)
            self.region_listbox.insert(
                tk.END, self._request_label(index, request, region)
            )
            self.region_listbox.itemconfigure(
                index - 1, foreground=_JOB_COLORS[(index - 1) % len(_JOB_COLORS)]
            )
        self._draw_timeline_markers()

    def _edit_region(self) -> None:
        selection = self.region_listbox.curselection()
        if not selection or self.video_info is None:
            return
        request = self.saved_regions[selection[0]]
        self._apply_request(request, self.video_info)
        self.status_var.set(f"Editing crop job {selection[0] + 1}")

    def _update_region(self) -> None:
        selection = self.region_listbox.curselection()
        if not selection or self.video_info is None:
            return
        index = selection[0]
        try:
            request = self._current_request(self.video_info)
            region = self._request_region(request, self.video_info)
            validate_region(region, self.video_info.width, self.video_info.height)
        except (ValueError, VideoCropError) as error:
            messagebox.showerror("Invalid crop job", str(error), parent=self.root)
            return
        self.saved_regions[index] = request
        self._refresh_region_list()
        self.region_listbox.selection_set(index)
        self._refresh_crop_overlay()
        self.status_var.set(f"Updated crop job {index + 1}")

    def _remove_region(self) -> None:
        selection = self.region_listbox.curselection()
        if not selection:
            return
        index = selection[0]
        del self.saved_regions[index]
        self._refresh_region_list()
        self._refresh_crop_overlay()
        self.status_var.set(f"{len(self.saved_regions)} crop job(s) queued")

    def _keyframe_window_sizes(self) -> list[tuple[int, int]]:
        times = {item.time for item in self.keyframes}
        self.keyframe_sizes = {
            time: size for time, size in self.keyframe_sizes.items() if time in times
        }
        return sorted(set(self.keyframe_sizes.values()))

    def _zoomed_keyframes(self) -> tuple[CropRegion | None, tuple[CropKeyframe, ...]]:
        if len(self.keyframes) < 2:
            return None, ()
        sizes = [self.keyframe_sizes.get(item.time) for item in self.keyframes]
        if any(size is None for size in sizes):
            return None, tuple(self.keyframes)
        ratios = {round(width / height, 4) for width, height in sizes}
        if len(ratios) > 1:
            captured = ", ".join(f"{width}x{height}" for width, height in sizes)
            raise CropValidationError(
                "Keyframe windows must share one aspect ratio to zoom between "
                f"them, but these do not: {captured}. Use aspect crop mode so "
                "every box keeps the same ratio."
            )
        base_width, base_height = max(sizes, key=lambda size: size[0] * size[1])
        keyframes = tuple(
            CropKeyframe(
                time=item.time,
                x=item.x,
                y=item.y,
                interpolation=item.interpolation,
                zoom=base_width / size[0],
            )
            for item, size in zip(self.keyframes, sizes)
        )
        return CropRegion(0, 0, base_width, base_height), keyframes

    def _keyframe_zoom_at(self, time: float) -> float:
        _, keyframes = self._zoomed_keyframes()
        return keyframe_zoom(keyframes, time) if keyframes else 1.0

    def _sync_box_to_playhead(self, timestamp: float) -> None:
        if self.video_info is None or len(self.keyframes) < 2 or self.box_edited:
            return
        try:
            base_region, zoomed = self._zoomed_keyframes()
        except CropValidationError:
            return
        base = base_region or self._active_crop_region()
        if base is None:
            return
        window = keyframe_window(
            zoomed or tuple(self.keyframes), timestamp, base.width, base.height
        )
        self._apply_region_to_mode(CropRegion(*window), snap=False)

    def _validate_request_keyframes(
        self, request: CropRequest, region: CropRegion
    ) -> None:
        if not request.keyframes or self.video_info is None:
            return
        validate_keyframes(
            request.keyframes,
            region.width,
            region.height,
            self.video_info.width,
            self.video_info.height,
            self.video_info.duration,
        )

    def _add_keyframe(self) -> None:
        if self.video_info is None:
            messagebox.showerror(
                "No video loaded",
                "Load an input video before adding keyframes.",
                parent=self.root,
            )
            return
        region = self._active_crop_region()
        if region is None:
            messagebox.showerror(
                "Invalid crop box",
                "Set a valid crop box before adding a keyframe.",
                parent=self.root,
            )
            return
        time = round(float(self.playhead_var.get()), 3)
        self.keyframes = [item for item in self.keyframes if item.time != time]
        self.keyframes.append(
            CropKeyframe(
                time=time,
                x=region.x,
                y=region.y,
                interpolation=self.keyframe_interpolation_var.get(),
            )
        )
        self.keyframes.sort(key=lambda item: item.time)
        self.keyframe_sizes[time] = (region.width, region.height)
        self.box_edited = False
        self._refresh_keyframe_list()
        self._refresh_crop_overlay()
        self.status_var.set(
            f"Keyframe at {self._format_time(time)} ({len(self.keyframes)} total)"
        )

    def _update_keyframe(self) -> None:
        selection = self.keyframe_listbox.curselection()
        if not selection:
            return
        region = self._active_crop_region()
        if region is None:
            messagebox.showerror(
                "Invalid crop box",
                "Set a valid crop box before moving a keyframe.",
                parent=self.root,
            )
            return
        index = selection[0]
        existing = self.keyframes[index]
        self.keyframes[index] = CropKeyframe(
            time=existing.time,
            x=region.x,
            y=region.y,
            interpolation=self.keyframe_interpolation_var.get(),
        )
        self.keyframe_sizes[existing.time] = (region.width, region.height)
        self.box_edited = False
        self._refresh_keyframe_list()
        self.keyframe_listbox.selection_set(index)
        self._refresh_crop_overlay()
        self.status_var.set(f"Moved keyframe {index + 1}")

    def _remove_keyframe(self) -> None:
        selection = self.keyframe_listbox.curselection()
        if not selection:
            return
        del self.keyframes[selection[0]]
        self._refresh_keyframe_list()
        self._refresh_crop_overlay()
        self.status_var.set(f"{len(self.keyframes)} keyframe(s)")

    def _clear_keyframes(self) -> None:
        self.keyframes.clear()
        self.keyframe_sizes.clear()
        self.box_edited = False
        self._refresh_keyframe_list()
        self._refresh_crop_overlay()
        self.status_var.set("Keyframes cleared")

    def _keyframe_selected(self, _event: object) -> None:
        selection = self.keyframe_listbox.curselection()
        if not selection or self.busy:
            return
        keyframe = self.keyframes[selection[0]]
        self.playhead_var.set(keyframe.time)
        self._seek_changed(str(keyframe.time))

    def _refresh_keyframe_list(self) -> None:
        self.keyframe_listbox.delete(0, tk.END)
        try:
            _, zoomed = self._zoomed_keyframes()
        except CropValidationError:
            zoomed = ()
        zooms = {item.time: item.zoom for item in zoomed}
        for index, keyframe in enumerate(self.keyframes, start=1):
            size = self.keyframe_sizes.get(keyframe.time)
            size_label = f"  {size[0]}x{size[1]}" if size is not None else ""
            zoom = zooms.get(keyframe.time, 1.0)
            zoom_label = f"  {zoom:.2f}x" if zoom != 1.0 else ""
            self.keyframe_listbox.insert(
                tk.END,
                f"{index:02d} {self._format_time(keyframe.time):>8}  "
                f"x={keyframe.x:<5} y={keyframe.y:<5} "
                f"{keyframe.interpolation}{size_label}{zoom_label}",
            )
            self.keyframe_listbox.itemconfigure(
                index - 1, foreground=_PALETTE["keyframe"]
            )
        self._refresh_keyframe_summary()
        self._draw_timeline_markers()

    def _refresh_keyframe_summary(self) -> None:
        if not self.keyframes:
            self.keyframe_summary_var.set("No keyframes: the crop stays still.")
            return
        window = self._active_crop_region()
        size = f"{window.width}x{window.height}" if window else "current"
        if len(self.keyframes) == 1:
            self.keyframe_summary_var.set(
                f"1 keyframe so far. Add another to start moving the {size} window."
            )
            return
        try:
            base_region, zoomed = self._zoomed_keyframes()
        except CropValidationError as error:
            self.keyframe_summary_var.set(str(error))
            return
        span = self.keyframes[-1].time - self.keyframes[0].time
        if base_region is not None and any(item.zoom != 1.0 for item in zoomed):
            closest = max(item.zoom for item in zoomed)
            self.keyframe_summary_var.set(
                f"{len(self.keyframes)} keyframes zoom between "
                f"{base_region.width}x{base_region.height} and "
                f"{round(base_region.width / closest)}x"
                f"{round(base_region.height / closest)} over {span:.2f} s. "
                f"The export is {base_region.width}x{base_region.height}, so "
                "zoomed-in parts are scaled up."
            )
            return
        self.keyframe_summary_var.set(
            f"{len(self.keyframes)} keyframes move a {size} window over "
            f"{span:.2f} s, into one output. The window holds its first and last "
            f"position outside that range."
        )

    def _draw_keyframe_path(
        self, window: CropRegion, scale_x: float, scale_y: float, left: int, top: int
    ) -> None:
        points = [
            (
                left + (keyframe.x + window.width / 2) * scale_x,
                top + (keyframe.y + window.height / 2) * scale_y,
            )
            for keyframe in self.keyframes
        ]
        if len(points) >= 2:
            self.canvas.create_line(
                *[value for point in points for value in point],
                fill=_PALETTE["keyframe"],
                width=2,
                dash=(6, 4),
                tags="crop-overlay",
            )
        for index, (x, y) in enumerate(points, start=1):
            self.canvas.create_oval(
                x - 5,
                y - 5,
                x + 5,
                y + 5,
                fill=_PALETTE["keyframe"],
                outline=_PALETTE["canvas"],
                width=2,
                tags="crop-overlay",
            )
            self.canvas.create_text(
                x,
                y - 14,
                text=str(index),
                fill=_PALETTE["keyframe"],
                font=("TkDefaultFont", 8, "bold"),
                tags="crop-overlay",
            )

    def _start_crop(self) -> None:
        if self.busy:
            return
        try:
            source_text = self.input_var.get().strip()
            output_text = self.output_var.get().strip()
            if not source_text:
                raise ValueError("Choose an input video.")
            if not output_text:
                raise ValueError("Choose an output path.")
            source = Path(source_text).expanduser()
            output = Path(output_text).expanduser()
            if self.video_info is None or source.resolve() != Path(self.video_info.path):
                raise ValueError("Choose and load a valid input video first.")
            current_request = self._current_request(self.video_info)
            current_region = self._request_region(current_request, self.video_info)
            validate_region(current_region, self.video_info.width, self.video_info.height)
            requests = tuple(self.saved_regions) or (current_request,)
            for request in requests:
                region = self._request_region(request, self.video_info)
                validate_region(region, self.video_info.width, self.video_info.height)
                self._validate_request_keyframes(request, region)
        except (OSError, ValueError, VideoCropError) as error:
            messagebox.showerror("Invalid crop settings", str(error), parent=self.root)
            return

        progress_callback = lambda progress: self.events.put(
            ("progress", progress)
        )
        self.progress_var.set(0)
        self.progress_detail_var.set("Export progress: 0.0%")
        self._set_busy(True, f"Starting {len(requests)} crop(s)...")

        def worker() -> None:
            try:
                if len(requests) > 1:
                    results = self.cropper.crop_many(
                        source,
                        output.parent,
                        requests,
                        output_prefix=output.stem,
                        output_extension=output.suffix or ".mp4",
                        overwrite=True,
                        progress_callback=progress_callback,
                    )
                    self.events.put(("batch-cropped", results))
                else:
                    request = requests[0]
                    result = self.cropper.crop(
                        source,
                        output,
                        request.region,
                        aspect_ratio=request.aspect_ratio,
                        position=request.position,
                        resize=request.resize,
                        video_codec=request.video_codec,
                        audio_codec=request.audio_codec,
                        crf=request.crf,
                        preset=request.preset,
                        encoding_profile=request.encoding_profile,
                        flip=request.flip,
                        rotate=request.rotate,
                        keyframes=request.keyframes,
                        overwrite=True,
                        start_time=request.start_time,
                        end_time=request.end_time,
                        progress_callback=progress_callback,
                    )
                    self.events.put(("cropped", result))
            except (OSError, ValueError, VideoCropError) as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _set_busy(self, busy: bool, message: str) -> None:
        self.busy = busy
        self.crop_button.configure(state="disabled" if busy else "normal")
        preview_state = "disabled" if busy else "normal"
        self.preview_button.configure(state=preview_state)
        self.source_button.configure(state=preview_state)
        timeline_state = "disabled" if busy else "normal"
        self.timeline_scale.configure(state=timeline_state)
        self.status_var.set(message)
        if (
            not busy
            and self.preview_resize_pending
            and self.canvas_resize_after_id is None
        ):
            self.canvas_resize_after_id = self.root.after(
                150, self._refresh_preview_after_resize
            )

    def _poll_events(self) -> None:
        while True:
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if event == "loaded":
                info, ppm = payload
                assert isinstance(info, VideoInfo)
                assert isinstance(ppm, bytes)
                self.video_info = info
                self.preview_mode = "source"
                self.preview_plan = None
                self.preview_state_var.set("Source preview")
                self.saved_regions.clear()
                self.region_listbox.delete(0, tk.END)
                self.keyframes.clear()
                self.keyframe_sizes.clear()
                self.aspect_region = None
                self.last_region = None
                self.box_edited = False
                self._refresh_keyframe_list()
                self.preview_photo = tk.PhotoImage(
                    master=self.root,
                    data=ppm,
                    format="PPM",
                )
                self.preview_size = (
                    self.preview_photo.width(),
                    self.preview_photo.height(),
                )
                self.canvas.delete("all")
                self.preview_image_id = self.canvas.create_image(
                    0,
                    0,
                    image=self.preview_photo,
                    anchor="nw",
                    tags="preview",
                )
                self._center_preview()
                self.metadata_var.set(
                    f"{info.width}x{info.height} | {info.duration:.2f} s | "
                    f"{info.frame_rate} fps | video {info.video_codec} | "
                    f"audio {info.audio_codec or 'none'}"
                )
                self.coordinate_vars[2].set(str(info.width))
                self.coordinate_vars[3].set(str(info.height))
                self._clear_interval()
                self.playhead_var.set(0)
                self.timeline_scale.configure(to=max(info.duration, 0.001))
                self.playhead_label_var.set(
                    f"{self._format_time(0)} / {self._format_time(info.duration)}"
                )
                self._refresh_timeline_range()
                self._set_busy(False, "Video loaded")
                self._refresh_crop_overlay()
            elif event == "frame":
                request_id, ppm = payload
                if request_id != self.frame_request_id or not isinstance(ppm, bytes):
                    continue
                self.preview_photo = tk.PhotoImage(
                    master=self.root,
                    data=ppm,
                    format="PPM",
                )
                self.preview_size = (
                    self.preview_photo.width(),
                    self.preview_photo.height(),
                )
                self.canvas.itemconfigure(
                    self.preview_image_id, image=self.preview_photo
                )
                self._center_preview()
            elif event == "frame-error":
                request_id, error = payload
                if request_id == self.frame_request_id:
                    messagebox.showerror(
                        "Preview error", str(error), parent=self.root
                    )
            elif event == "progress":
                assert isinstance(payload, CropProgress)
                self.progress_var.set(payload.percentage)
                self.progress_detail_var.set(
                    "Export progress: "
                    f"{payload.percentage:.1f}% | "
                    f"{self._format_time(payload.elapsed_seconds)} / "
                    f"{self._format_time(payload.duration_seconds)}"
                )
                suffix = f" | {payload.speed}" if payload.speed else ""
                self.status_var.set(f"Cropping: {payload.percentage:.1f}%{suffix}")
            elif event == "cropped":
                self.progress_var.set(100)
                self.progress_detail_var.set("Export progress: 100.0%")
                self._set_busy(False, f"Created {Path(str(payload)).name}")
            elif event == "batch-cropped":
                paths = payload
                assert isinstance(paths, list)
                self.progress_var.set(100)
                self.progress_detail_var.set("Export progress: 100.0%")
                self._set_busy(False, f"Created {len(paths)} crop(s)")
            elif event == "error":
                self.progress_detail_var.set("Export progress: failed")
                self._set_busy(False, "Operation failed")
                messagebox.showerror("Video crop error", str(payload), parent=self.root)
        self.poll_after_id = self.root.after(100, self._poll_events)


def main() -> None:
    root = tk.Tk()
    CropTester(root)
    root.mainloop()


if __name__ == "__main__":
    main()
