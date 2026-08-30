"""Etape 2b — transcription locale de la piste audio.

Backends supportes :
  - faster-whisper (pip install faster-whisper) : le plus simple
  - whisper-cpp     (binaire compile) : le plus leger en CPU
  - none            : saute l'etape
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .config import Config
from .util import StepError, read_json, run, write_json

log = logging.getLogger("gta6farm.transcribe")


def _faster_whisper(cfg: Config, audio: Path) -> list[dict]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise StepError(
            "Backend `faster-whisper` demande mais paquet absent.\n"
            "Installe-le :  pip install faster-whisper\n"
            "Ou mets `transcribe.backend: none` dans config.yaml."
        ) from exc

    name = cfg.get("transcribe.model", "small")
    language = (cfg.get("transcribe.language") or "").strip() or None
    log.info("Transcription avec faster-whisper (%s)...", name)

    model = WhisperModel(name, device="auto", compute_type="auto")
    segments, info = model.transcribe(str(audio), language=language, vad_filter=True)
    log.info("Langue detectee : %s", getattr(info, "language", "?"))

    return [
        {"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
        for s in segments
        if s.text and s.text.strip()
    ]


def _whisper_cpp(cfg: Config, audio: Path) -> list[dict]:
    binary = (cfg.get("transcribe.whisper_cpp_bin") or "").strip()
    model = (cfg.get("transcribe.whisper_cpp_model") or "").strip()
    if not binary or not model:
        raise StepError(
            "Backend `whisper-cpp` : renseigne `transcribe.whisper_cpp_bin` "
            "et `transcribe.whisper_cpp_model` dans config.yaml."
        )

    out_prefix = audio.with_suffix("")
    cmd = [binary, "-m", model, "-f", str(audio), "-oj", "-of", str(out_prefix)]
    language = (cfg.get("transcribe.language") or "").strip()
    if language:
        cmd += ["-l", language]

    log.info("Transcription avec whisper.cpp...")
    run(cmd, capture=False, timeout=7200)

    json_out = Path(f"{out_prefix}.json")
    if not json_out.exists():
        raise StepError(f"whisper.cpp n'a pas produit {json_out}")

    data = json.loads(json_out.read_text(encoding="utf-8"))
    segments = []
    for item in data.get("transcription", []):
        offsets = item.get("offsets", {})
        text = (item.get("text") or "").strip()
        if text:
            segments.append(
                {
                    "start": round(offsets.get("from", 0) / 1000, 2),
                    "end": round(offsets.get("to", 0) / 1000, 2),
                    "text": text,
                }
            )
    return segments


def transcribe(cfg: Config, force: bool = False) -> list[dict]:
    out_path = cfg.workdir / "transcript.json"
    if out_path.exists() and not force:
        log.info("transcript.json existe deja")
        return read_json(out_path)

    backend = (cfg.get("transcribe.backend") or "none").lower()
    if not cfg.get("transcribe.enabled", True) or backend == "none":
        log.info("Transcription desactivee")
        write_json(out_path, [])
        return []

    manifest = read_json(cfg.workdir / "shots.json")
    audio_path = manifest.get("audio")
    if not audio_path or not Path(audio_path).exists():
        log.warning("Pas de piste audio extraite — transcription sautee")
        write_json(out_path, [])
        return []

    audio = Path(audio_path)
    if backend in ("faster-whisper", "faster_whisper"):
        segments = _faster_whisper(cfg, audio)
    elif backend in ("whisper-cpp", "whisper.cpp", "whisper_cpp"):
        segments = _whisper_cpp(cfg, audio)
    else:
        raise StepError(f"Backend de transcription inconnu : {backend}")

    write_json(out_path, segments)
    log.info("OK — %d segments transcrits", len(segments))
    return segments
