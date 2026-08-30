"""Chargement de la configuration YAML avec valeurs par defaut fusionnees."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

from .util import StepError

DEFAULTS: dict[str, Any] = {
    "project": {"name": "gta6-farm", "workdir": "./workspace", "language": "fr"},
    "source": {"video": "", "url": ""},
    "ingest": {
        "scene_threshold": 0.30,
        "min_gap_seconds": 1.5,
        "max_keyframes": 350,
        "fallback_every_seconds": 6,
        "frame_width": 512,
        "jpeg_quality": 6,
        "phash_distance": 5,
        "extract_audio": True,
    },
    "ollama": {
        "host": "http://localhost:11434",
        "vision_model": "qwen2.5vl:7b",
        "text_model": "qwen2.5:14b-instruct",
        "timeout": 300,
        "num_ctx": 8192,
        "temperature": 0.8,
        "vision_parallel": 1,
    },
    "transcribe": {
        "enabled": True,
        "backend": "faster-whisper",
        "model": "small",
        "language": "",
        "whisper_cpp_bin": "",
        "whisper_cpp_model": "",
    },
    "ideas": {
        "per_run": 3,
        "target_seconds": [22, 38],
        "hook_pass": True,
        "angles": ["detail", "theory", "meme", "comparison", "wishlist", "ranking", "debate"],
        "avoid_repeats_days": 14,
    },
    "render": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "fit": "blur",
        "font_name": "DejaVu Sans",
        "fonts_dir": "",
        "hook_seconds": 2.2,
        "min_beat_seconds": 1.6,
        "music_dir": "assets/music",
        "music_volume": 0.10,
        "crf": 20,
        "preset": "medium",
    },
    "tts": {
        "backend": "none",
        "piper_bin": "piper",
        "piper_model": "",
        "edge_voice": "fr-FR-HenriNeural",
        "speed": 1.05,
    },
    "disclosure": {
        "enabled": True,
        "watermark": "CONCEPT — NON OFFICIEL",
        "caption_suffix": "Concept / theorie de fan — rien d'officiel.",
        "hashtags": ["#concept", "#fanmade"],
    },
    "deliver": {
        "mode": ["email"],
        "email": {
            "enabled": True,
            "to": "",
            "from": "",
            "subject": "GTA VI farm — {n} shorts du {date}",
            "max_attachment_mb": 20,
            "starttls": True,
        },
        "tiktok": {"enabled": False, "mode": "inbox", "privacy": "SELF_ONLY"},
        "instagram": {"enabled": False, "public_base_url": "", "share_to_feed": True},
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    """Acces par chemin pointe : cfg.get('render.fps', 30)."""

    def __init__(self, data: dict, path: Path | None = None):
        self.data = data
        self.path = path

    # -- acces ------------------------------------------------------------- #
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def __getitem__(self, dotted: str) -> Any:
        sentinel = object()
        value = self.get(dotted, sentinel)
        if value is sentinel:
            raise KeyError(dotted)
        return value

    # -- chemins ----------------------------------------------------------- #
    @property
    def root(self) -> Path:
        """Racine du projet (dossier contenant config.yaml)."""
        return self.path.parent.resolve() if self.path else Path.cwd()

    @property
    def workdir(self) -> Path:
        wd = Path(self.get("project.workdir", "./workspace"))
        if not wd.is_absolute():
            wd = self.root / wd
        wd.mkdir(parents=True, exist_ok=True)
        return wd

    def sub(self, *parts: str) -> Path:
        """Sous-dossier du workspace, cree a la volee."""
        p = self.workdir.joinpath(*parts)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def resolve(self, value: str) -> Path:
        """Resout un chemin relatif a la racine du projet."""
        p = Path(os.path.expanduser(value))
        return p if p.is_absolute() else (self.root / p)


def load_config(path: str | Path | None = None) -> Config:
    """Charge config.yaml (ou le chemin fourni) fusionne avec les defauts."""
    if path:
        cfg_path = Path(path)
    else:
        cfg_path = Path("config.yaml")
        if not cfg_path.exists():
            here = Path(__file__).resolve().parent.parent
            cfg_path = here / "config.yaml"

    if not cfg_path.exists():
        raise StepError(
            f"Configuration introuvable : {cfg_path}\n"
            "Cree-la avec :  cp config.example.yaml config.yaml"
        )

    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise StepError(f"{cfg_path} ne contient pas un mapping YAML valide.")

    return Config(_deep_merge(DEFAULTS, raw), cfg_path.resolve())
