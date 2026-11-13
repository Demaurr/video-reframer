"""Subprocess helpers shared by the engine and the desktop app."""

import os
import subprocess

# Windowed apps (pythonw / gui-scripts) would otherwise flash a console window
# for every FFmpeg/FFprobe call.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
