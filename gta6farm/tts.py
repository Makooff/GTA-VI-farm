"""Voix off locale (piper) ou en ligne gratuite (edge-tts). Optionnelle."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from .config import Config
from .util import estimate_speech_seconds, have, media_duration, run

log = logging.getLogger("gta6farm.tts")


def _piper(cfg: Config, text: str, out: Path) -> bool:
    binary = cfg.get("tts.piper_bin", "piper")
    model = (cfg.get("tts.piper_model") or "").strip()
    if not have(binary):
        log.warning("`%s` introuvable — voix off desactivee", binary)
        return False
    if not model:
        log.warning("`tts.piper_model` vide — voix off desactivee")
        return False

    proc = subprocess.run(
        [binary, "--model", str(Path(model).expanduser()), "--output_file", str(out)],
        input=text,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0 or not out.exists():
        log.warning("piper a echoue : %s", (proc.stderr or "")[-200:])
        return False
    return True


def _edge(cfg: Config, text: str, out: Path) -> bool:
    if not have("edge-tts"):
        log.warning("`edge-tts` introuvable (pip install edge-tts) — voix off desactivee")
        return False

    mp3 = out.with_suffix(".mp3")
    proc = run(
        [
            "edge-tts",
            "--voice", cfg.get("tts.edge_voice", "fr-FR-HenriNeural"),
            "--text", text,
            "--write-media", str(mp3),
        ],
        check=False,
        timeout=120,
    )
    if proc.returncode != 0 or not mp3.exists():
        log.warning("edge-tts a echoue")
        return False

    run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(mp3),
         "-ar", "44100", "-ac", "2", str(out)],
        check=False,
    )
    mp3.unlink(missing_ok=True)
    return out.exists()


def synth(cfg: Config, text: str, out: Path) -> float | None:
    """Genere la voix off. Retourne la duree en secondes, ou None si desactivee."""
    backend = (cfg.get("tts.backend") or "none").lower()
    text = (text or "").strip()
    if backend == "none" or not text:
        return None

    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    ok = _piper(cfg, text, out) if backend == "piper" else (
        _edge(cfg, text, out) if backend == "edge" else False
    )
    if not ok:
        return None

    # Ajustement de vitesse (atempo accepte 0.5 a 2.0)
    speed = float(cfg.get("tts.speed", 1.0) or 1.0)
    if abs(speed - 1.0) > 0.02 and 0.5 <= speed <= 2.0:
        tmp = out.with_name(out.stem + "_sp.wav")
        proc = run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(out),
             "-filter:a", f"atempo={speed:.3f}", str(tmp)],
            check=False,
        )
        if proc.returncode == 0 and tmp.exists():
            tmp.replace(out)

    try:
        return media_duration(out)
    except Exception:  # noqa: BLE001 - une duree illisible ne doit pas tout casser
        return estimate_speech_seconds(text)
