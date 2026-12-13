"""Shared settings: paths, platform presets, caption styles, music moods."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FONTS_DIR = ASSETS / "fonts"
MUSIC_DIR = ASSETS / "music"
MODELS_DIR = Path(os.environ.get("CUTROOM_MODELS_DIR", ROOT / ".models"))
DATA_DIR = Path(os.environ.get("CUTROOM_DATA_DIR", ROOT / ".data"))

# Working format every upload is converted to before editing.
WORK_FPS = 30
WORK_AUDIO_RATE = 48000

WHISPER_MODEL = os.environ.get("CUTROOM_WHISPER_MODEL", "small.en")

# ---------------------------------------------------------------- platforms
# safe: fraction of the frame covered by platform UI (top, bottom, left, right)
PLATFORMS: dict[str, dict] = {
    "tiktok": {"label": "TikTok", "width": 1080, "height": 1920, "lufs": -14, "max_seconds": 600,
               "safe": {"top": 0.10, "bottom": 0.22, "left": 0.06, "right": 0.16}},
    "reels": {"label": "Instagram Reels", "width": 1080, "height": 1920, "lufs": -14, "max_seconds": 180,
              "safe": {"top": 0.12, "bottom": 0.24, "left": 0.06, "right": 0.14}},
    "shorts": {"label": "YouTube Shorts", "width": 1080, "height": 1920, "lufs": -14, "max_seconds": 180,
               "safe": {"top": 0.10, "bottom": 0.20, "left": 0.06, "right": 0.14}},
    "youtube": {"label": "YouTube", "width": 1920, "height": 1080, "lufs": -14, "max_seconds": None,
                "safe": {"top": 0.05, "bottom": 0.08, "left": 0.05, "right": 0.05}},
    "square": {"label": "Square 1:1", "width": 1080, "height": 1080, "lufs": -14, "max_seconds": None,
               "safe": {"top": 0.06, "bottom": 0.10, "left": 0.06, "right": 0.06}},
    "portrait": {"label": "Feed 4:5", "width": 1080, "height": 1350, "lufs": -14, "max_seconds": None,
                 "safe": {"top": 0.06, "bottom": 0.12, "left": 0.06, "right": 0.06}},
}
ASPECT_TO_PLATFORM = {"9:16": "tiktok", "16:9": "youtube", "1:1": "square", "4:5": "portrait"}

# ---------------------------------------------------------------- captions
CAPTION_STYLES: dict[str, dict] = {
    # word-by-word: small groups, active word highlighted and popped
    "pop": {"font": "Montserrat ExtraBold", "size": 0.062, "uppercase": True, "words_per_group": 3,
            "color": "#FFFFFF", "highlight_color": "#FFE600", "stroke_color": "#000000", "stroke": 0.0075,
            "shadow": 0.004, "box": False, "animate": "pop"},
    # karaoke: line fills with colour as each word is spoken
    "karaoke": {"font": "Montserrat ExtraBold", "size": 0.054, "uppercase": False, "words_per_group": 5,
                "color": "#FFFFFF", "highlight_color": "#3CFF7A", "stroke_color": "#000000", "stroke": 0.006,
                "shadow": 0.003, "box": False, "animate": "karaoke"},
    # bold: big condensed creator style, one or two words at a time
    "bold": {"font": "Anton", "size": 0.085, "uppercase": True, "words_per_group": 2,
             "color": "#FFFFFF", "highlight_color": "#FFFFFF", "stroke_color": "#000000", "stroke": 0.009,
             "shadow": 0.006, "box": False, "animate": "none"},
    # boxed: readable sentence chunks on a dark box
    "boxed": {"font": "Montserrat SemiBold", "size": 0.056, "uppercase": False, "words_per_group": 6,
              "color": "#FFFFFF", "highlight_color": "#FFFFFF", "stroke_color": "#000000", "stroke": 0.0,
              "shadow": 0.0, "box": True, "box_color": "#000000", "box_opacity": 0.65, "animate": "none"},
    # minimal: clean subtitles
    "minimal": {"font": "Montserrat SemiBold", "size": 0.046, "uppercase": False, "words_per_group": 8,
                "color": "#FFFFFF", "highlight_color": "#FFFFFF", "stroke_color": "#000000", "stroke": 0.003,
                "shadow": 0.002, "box": False, "animate": "none"},
}

# ---------------------------------------------------------------- fillers
HARD_FILLERS = {"um", "umm", "ummm", "uh", "uhh", "uhm", "erm", "er", "ah", "ahh", "hmm", "mm", "mhm"}
# removed only when they stand alone between commas / at phrase start (they can be real words)
SOFT_FILLERS = {"like", "so", "basically", "actually", "literally", "right", "okay", "ok", "well"}
SOFT_FILLER_PHRASES = [("you", "know"), ("i", "mean"), ("kind", "of"), ("sort", "of")]

TRANSITIONS = ["cut", "crossfade", "dip_black", "dip_white", "zoom", "whip", "slide", "spin", "glitch"]
LOOKS = ["none", "cinematic", "warm", "cool", "vintage", "bw", "vibrant", "moody", "teal_orange", "pastel"]
PACES = {
    # min_silence, padding, jump-cut zoom, emphasis zoom, interrupt every N s (0 = off)
    "calm": (0.9, 0.22, 1.06, 1.12, 0.0),
    "normal": (0.45, 0.10, 1.12, 1.22, 0.0),
    "fast": (0.30, 0.06, 1.14, 1.25, 3.5),
    "hyper": (0.20, 0.04, 1.18, 1.30, 2.2),
}
RESOLUTIONS = {"720p": 720, "1080p": 1080, "1440p": 1440, "4k": 2160}
