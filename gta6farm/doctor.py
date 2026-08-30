"""`doctor` — verifie que la machine est prete avant de lancer un run de 30 min."""

from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

from .config import Config
from .ollama_client import from_config
from .util import have

OK, WARN, FAIL = "  OK  ", " ATTN ", " ECHEC"


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def add(self, status: str, label: str, detail: str = "") -> None:
        self.rows.append((status, label, detail))

    @property
    def failed(self) -> bool:
        return any(status == FAIL for status, _, _ in self.rows)

    def render(self) -> str:
        lines = []
        for status, label, detail in self.rows:
            line = f"[{status}] {label}"
            if detail:
                line += f"\n           {detail}"
            lines.append(line)
        return "\n".join(lines)


def _check_binaries(rep: Report, cfg: Config) -> None:
    for binary, hint in (
        ("ffmpeg", "sudo apt install ffmpeg  /  brew install ffmpeg"),
        ("ffprobe", "fourni avec ffmpeg"),
    ):
        if have(binary):
            rep.add(OK, f"binaire `{binary}`")
        else:
            rep.add(FAIL, f"binaire `{binary}` introuvable", hint)

    if have("yt-dlp"):
        rep.add(OK, "binaire `yt-dlp` (source par URL)")
    elif (cfg.get("source.url") or "").strip():
        rep.add(FAIL, "`yt-dlp` requis car `source.url` est renseigne",
                "pip install yt-dlp")
    else:
        rep.add(WARN, "`yt-dlp` absent", "sans importance si tu fournis un fichier local")


def _check_python_deps(rep: Report, cfg: Config) -> None:
    for module, label, hard in (
        ("yaml", "PyYAML", True),
        ("requests", "requests", True),
        ("PIL", "Pillow (dedup images)", False),
        ("imagehash", "ImageHash (dedup images)", False),
    ):
        found = importlib.util.find_spec(module) is not None
        if found:
            rep.add(OK, f"module {label}")
        else:
            rep.add(FAIL if hard else WARN, f"module {label} absent",
                    "pip install -r requirements.txt")

    backend = (cfg.get("transcribe.backend") or "none").lower()
    if cfg.get("transcribe.enabled", True) and backend in ("faster-whisper", "faster_whisper"):
        if importlib.util.find_spec("faster_whisper"):
            rep.add(OK, "module faster-whisper")
        else:
            rep.add(WARN, "faster-whisper absent",
                    "pip install faster-whisper — ou `transcribe.backend: none`")


def _check_ollama(rep: Report, cfg: Config) -> None:
    client = from_config(cfg)
    if not client.ping():
        rep.add(FAIL, f"Ollama injoignable sur {client.host}",
                "demarre-le : ollama serve")
        return
    rep.add(OK, f"Ollama repond sur {client.host}")

    for key, label in (("ollama.vision_model", "modele vision"),
                       ("ollama.text_model", "modele texte")):
        name = cfg.get(key)
        if client.has_model(name):
            rep.add(OK, f"{label} `{name}`")
        else:
            rep.add(FAIL, f"{label} `{name}` non installe", f"ollama pull {name}")


def _check_source(rep: Report, cfg: Config) -> None:
    local = (cfg.get("source.video") or "").strip()
    url = (cfg.get("source.url") or "").strip()
    if local:
        path = cfg.resolve(local)
        if path.exists():
            size_mb = path.stat().st_size / 1024 / 1024
            rep.add(OK, f"source locale ({size_mb:.0f} Mo)", str(path))
        else:
            rep.add(FAIL, "source locale introuvable", str(path))
    elif url:
        rep.add(OK, "source par URL", url)
    else:
        rep.add(FAIL, "aucune source video",
                "renseigne `source.video` ou `source.url` dans config.yaml")


def _check_render(rep: Report, cfg: Config) -> None:
    music_dir = (cfg.get("render.music_dir") or "").strip()
    if music_dir:
        path = cfg.resolve(music_dir)
        tracks = list(path.glob("*")) if path.is_dir() else []
        audio = [t for t in tracks if t.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".ogg")]
        if audio:
            rep.add(OK, f"musique de fond ({len(audio)} piste(s))")
        else:
            rep.add(WARN, "aucune musique dans " + str(path),
                    "les shorts sortiront sans fond sonore")

    backend = (cfg.get("tts.backend") or "none").lower()
    if backend == "piper":
        model = (cfg.get("tts.piper_model") or "").strip()
        if not have(cfg.get("tts.piper_bin", "piper")):
            rep.add(WARN, "piper introuvable", "les shorts sortiront sans voix off")
        elif not model or not Path(model).expanduser().exists():
            rep.add(WARN, "modele piper introuvable", "renseigne `tts.piper_model`")
        else:
            rep.add(OK, "voix off piper")
    elif backend == "edge":
        rep.add(OK if have("edge-tts") else WARN,
                "voix off edge-tts",
                "" if have("edge-tts") else "pip install edge-tts")
    else:
        rep.add(WARN, "voix off desactivee", "les shorts n'auront que du texte a l'ecran")

    if shutil.which("fc-list"):
        rep.add(OK, "fontconfig present (polices des sous-titres)")
    else:
        rep.add(WARN, "fc-list absent",
                "verifie que la police `render.font_name` est bien installee")


def _check_delivery(rep: Report, cfg: Config) -> None:
    modes = cfg.get("deliver.mode") or []
    if isinstance(modes, str):
        modes = [modes]
    active = [m for m in modes if cfg.get(f"deliver.{m}.enabled", False)]
    if not active:
        rep.add(WARN, "aucun canal de livraison actif",
                "les shorts resteront dans workspace/out/")
        return

    if "email" in active:
        missing = [v for v in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS") if not os.environ.get(v)]
        if missing:
            rep.add(FAIL, "email : variables manquantes " + ", ".join(missing),
                    "set -a; source .env; set +a")
        elif not (cfg.get("deliver.email.to") or "").strip():
            rep.add(FAIL, "email : `deliver.email.to` vide")
        else:
            rep.add(OK, f"email vers {cfg.get('deliver.email.to')}")

    if "tiktok" in active:
        if os.environ.get("TIKTOK_ACCESS_TOKEN"):
            rep.add(OK, f"TikTok (mode {cfg.get('deliver.tiktok.mode')})")
        else:
            rep.add(FAIL, "TikTok : TIKTOK_ACCESS_TOKEN manquant")

    if "instagram" in active:
        missing = [v for v in ("IG_USER_ID", "IG_ACCESS_TOKEN") if not os.environ.get(v)]
        if missing:
            rep.add(FAIL, "Instagram : variables manquantes " + ", ".join(missing))
        elif not (cfg.get("deliver.instagram.public_base_url") or "").strip():
            rep.add(FAIL, "Instagram : `public_base_url` vide",
                    "l'API Graph telecharge la video depuis une URL publique")
        else:
            rep.add(OK, "Instagram")


def run_doctor(cfg: Config) -> int:
    rep = Report()
    _check_binaries(rep, cfg)
    _check_python_deps(rep, cfg)
    _check_ollama(rep, cfg)
    _check_source(rep, cfg)
    _check_render(rep, cfg)
    _check_delivery(rep, cfg)

    print(rep.render())
    if rep.failed:
        print("\nCorrige les lignes ECHEC avant de lancer un run complet.")
        return 1
    print("\nTout est pret. Lance :  python -m gta6farm all")
    return 0
