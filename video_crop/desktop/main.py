import queue
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from video_crop.engine import VideoCropper
from video_crop.exceptions import VideoCropError
from video_crop.models import CropProgress, CropRegion, VideoInfo
from video_crop.validators import (
    calculate_center_crop,
    parse_aspect_ratio,
    region_from_percentages,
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


class CropTester:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Video Crop Tester")
        self.root.geometry("1020x760")
        self.root.minsize(860, 620)
        self.cropper = VideoCropper()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.busy = False
        self.video_info: VideoInfo | None = None
        self.preview_photo: tk.PhotoImage | None = None
        self.preview_size = (0, 0)
        self.preview_origin = (0, 0)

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
        self.codec_var = tk.StringVar(value="libx264")
        self.audio_codec_var = tk.StringVar(value="copy")
        self.crf_var = tk.StringVar(value="18")
        self.preset_var = tk.StringVar(value="medium")
        self.metadata_var = tk.StringVar(value="Choose a video to inspect its metadata.")
        self.status_var = tk.StringVar(value="Ready")
        self.progress_var = tk.DoubleVar(value=0)

        self._build_ui()
        for variable in (
            self.mode_var,
            self.aspect_var,
            self.position_var,
            *self.coordinate_vars,
        ):
            variable.trace_add("write", self._refresh_crop_overlay)
        self.root.after(100, self._poll_events)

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
        preview_frame.rowconfigure(0, weight=1)
        preview_frame.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(
            preview_frame,
            width=600,
            height=460,
            background="#202020",
            highlightthickness=0,
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")
        ttk.Label(
            preview_frame,
            textvariable=self.metadata_var,
            justify="left",
            wraplength=580,
        ).grid(row=1, column=0, sticky="ew", pady=(8, 0))

        settings = ttk.Frame(body)
        settings.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        settings.columnconfigure(0, weight=1)
        crop = ttk.LabelFrame(settings, text="Crop", padding=8)
        crop.grid(row=0, column=0, sticky="ew")
        crop.columnconfigure(1, weight=1)
        ttk.Label(crop, text="Crop mode").grid(row=0, column=0, sticky="w", pady=3)
        mode = ttk.Combobox(
            crop,
            textvariable=self.mode_var,
            values=("aspect", "pixels", "percent"),
            state="readonly",
        )
        mode.grid(row=0, column=1, sticky="ew", pady=3)
        mode.bind("<<ComboboxSelected>>", self._update_mode)

        self.aspect_label = ttk.Label(crop, text="Aspect ratio")
        self.aspect_entry = ttk.Entry(crop, textvariable=self.aspect_var)
        self.position_label = ttk.Label(crop, text="Position")
        self.position_menu = ttk.Combobox(
            crop, textvariable=self.position_var, values=_POSITIONS, state="readonly"
        )
        self.aspect_label.grid(row=1, column=0, sticky="w", pady=3)
        self.aspect_entry.grid(row=1, column=1, sticky="ew", pady=3)
        self.position_label.grid(row=2, column=0, sticky="w", pady=3)
        self.position_menu.grid(row=2, column=1, sticky="ew", pady=3)

        self.coordinate_labels: list[ttk.Label] = []
        self.coordinate_entries: list[ttk.Entry] = []
        for row, (label, variable) in enumerate(
            zip(("X", "Y", "Width", "Height"), self.coordinate_vars), start=1
        ):
            name_label = ttk.Label(crop, text=label)
            entry = ttk.Entry(crop, textvariable=variable)
            self.coordinate_labels.append(name_label)
            self.coordinate_entries.append(entry)
            name_label.grid(row=row, column=0, sticky="w", pady=3)
            entry.grid(row=row, column=1, sticky="ew", pady=3)

        options = ttk.LabelFrame(settings, text="Time and output", padding=8)
        options.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        options.columnconfigure(1, weight=1)
        self._add_entry(options, 0, "Start (seconds)", self.start_var)
        self._add_entry(options, 1, "End (seconds)", self.end_var)
        self._add_entry(options, 2, "Duration (start:end)", self.duration_var)
        self._add_entry(options, 3, "Resize (WxH)", self.resize_var)
        self._add_entry(options, 4, "Video codec", self.codec_var)
        self._add_entry(options, 5, "Audio codec", self.audio_codec_var)
        self._add_entry(options, 6, "CRF", self.crf_var)
        self._add_entry(options, 7, "Preset", self.preset_var)

        self.crop_button = ttk.Button(
            settings, text="Crop video", command=self._start_crop
        )
        self.crop_button.grid(row=2, column=0, sticky="ew", pady=(10, 0))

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

    def _update_mode(self, _event: object | None = None) -> None:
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
        self._set_busy(True, "Loading video...")

        def worker() -> None:
            try:
                info = self.cropper.probe(source)
                result = subprocess.run(
                    [
                        self.cropper.ffmpeg_path,
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-nostdin",
                        "-i",
                        str(source),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=600:460:force_original_aspect_ratio=decrease",
                        "-f",
                        "image2pipe",
                        "-vcodec",
                        "ppm",
                        "pipe:1",
                    ],
                    capture_output=True,
                    check=True,
                )
                self.events.put(("loaded", (info, result.stdout)))
            except (OSError, subprocess.SubprocessError, VideoCropError) as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _current_region(self, info: VideoInfo) -> CropRegion:
        if self.mode_var.get() == "aspect":
            return calculate_center_crop(
                info.width,
                info.height,
                parse_aspect_ratio(self.aspect_var.get()),
                info.sample_aspect_ratio,
                position=self.position_var.get(),
            )
        values = tuple(float(variable.get()) for variable in self.coordinate_vars)
        if self.mode_var.get() == "percent":
            return region_from_percentages(info.width, info.height, *values)
        if any(not value.is_integer() for value in values):
            raise ValueError("Pixel crop coordinates and dimensions must be integers.")
        return CropRegion(*(int(value) for value in values))

    def _refresh_crop_overlay(self, *_args: object) -> None:
        if self.video_info is None or self.preview_photo is None:
            return
        try:
            region = self._current_region(self.video_info)
        except (ValueError, VideoCropError):
            self.canvas.delete("crop-overlay")
            return
        scale_x = self.preview_size[0] / self.video_info.width
        scale_y = self.preview_size[1] / self.video_info.height
        left, top = self.preview_origin
        x1 = left + region.x * scale_x
        y1 = top + region.y * scale_y
        x2 = left + (region.x + region.width) * scale_x
        y2 = top + (region.y + region.height) * scale_y
        self.canvas.delete("crop-overlay")
        self.canvas.create_rectangle(
            x1,
            y1,
            x2,
            y2,
            outline="#ff4444",
            width=3,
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
            region = self._current_region(self.video_info)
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
            start_time = float(start_text) if start_text else None
            end_time = float(end_text) if end_text else None
            crf = int(self.crf_var.get())
        except (OSError, ValueError, VideoCropError) as error:
            messagebox.showerror("Invalid crop settings", str(error), parent=self.root)
            return

        mode = self.mode_var.get()
        aspect_ratio = self.aspect_var.get() if mode == "aspect" else None
        position = self.position_var.get()
        video_codec = self.codec_var.get()
        audio_codec = self.audio_codec_var.get()
        preset = self.preset_var.get()
        self.progress_var.set(0)
        self._set_busy(True, "Starting crop...")

        def worker() -> None:
            try:
                result = self.cropper.crop(
                    source,
                    output,
                    None if mode == "aspect" else region,
                    aspect_ratio=aspect_ratio,
                    position=position if mode == "aspect" else "center",
                    resize=resize,
                    video_codec=video_codec,
                    audio_codec=audio_codec,
                    crf=crf,
                    preset=preset,
                    overwrite=True,
                    start_time=start_time,
                    end_time=end_time,
                    progress_callback=lambda progress: self.events.put(
                        ("progress", progress)
                    ),
                )
                self.events.put(("cropped", result))
            except (OSError, ValueError, VideoCropError) as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _set_busy(self, busy: bool, message: str) -> None:
        self.busy = busy
        self.crop_button.configure(state="disabled" if busy else "normal")
        self.status_var.set(message)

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
                self.preview_photo = tk.PhotoImage(
                    master=self.root,
                    data=ppm,
                    format="PPM",
                )
                self.preview_size = (
                    self.preview_photo.width(),
                    self.preview_photo.height(),
                )
                canvas_width = int(self.canvas.cget("width"))
                canvas_height = int(self.canvas.cget("height"))
                self.preview_origin = (
                    (canvas_width - self.preview_size[0]) // 2,
                    (canvas_height - self.preview_size[1]) // 2,
                )
                self.canvas.delete("all")
                self.canvas.create_image(
                    *self.preview_origin,
                    image=self.preview_photo,
                    anchor="nw",
                    tags="preview",
                )
                self.metadata_var.set(
                    f"{info.width}x{info.height} | {info.duration:.2f} s | "
                    f"{info.frame_rate} fps | video {info.video_codec} | "
                    f"audio {info.audio_codec or 'none'}"
                )
                self.coordinate_vars[2].set(str(info.width))
                self.coordinate_vars[3].set(str(info.height))
                self._set_busy(False, "Video loaded")
                self._refresh_crop_overlay()
            elif event == "progress":
                assert isinstance(payload, CropProgress)
                self.progress_var.set(payload.percentage)
                suffix = f" | {payload.speed}" if payload.speed else ""
                self.status_var.set(f"Cropping: {payload.percentage:.1f}%{suffix}")
            elif event == "cropped":
                self.progress_var.set(100)
                self._set_busy(False, f"Created {Path(str(payload)).name}")
            elif event == "error":
                self._set_busy(False, "Operation failed")
                messagebox.showerror("Video crop error", str(payload), parent=self.root)
        self.root.after(100, self._poll_events)


def main() -> None:
    root = tk.Tk()
    CropTester(root)
    root.mainloop()


if __name__ == "__main__":
    main()
