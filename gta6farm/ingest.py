"""Etape 1 — reduire 30 min de video a ~300 images cles + une piste audio.

C'est ici que se joue l'economie de tokens : au lieu de 54 000 frames, on ne
garde qu'une image par changement de plan, redimensionnee en 512 px.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .config import Config
from .util import (
    LOG,
    StepError,
    hhmmss,
    lavfi_escape,
    media_duration,
    read_json,
    require,
    run,
    write_json,
)

log = logging.getLogger("gta6farm.ingest")


# --------------------------------------------------------------------------- #
# Resolution de la source
# --------------------------------------------------------------------------- #
def resolve_source(cfg: Config) -> Path:
    """Retourne le chemin local de la video, en la telechargeant si besoin."""
    local = (cfg.get("source.video") or "").strip()
    if local:
        path = cfg.resolve(local)
        if not path.exists():
            raise StepError(f"Video introuvable : {path}")
        return path

    url = (cfg.get("source.url") or "").strip()
    if not url:
        raise StepError(
            "Aucune source. Renseigne `source.video` (fichier local) "
            "ou `source.url` (lien yt-dlp) dans config.yaml."
        )

    require("yt-dlp", "Installe-le : pip install yt-dlp")
    dest_dir = cfg.sub("source")
    existing = sorted(dest_dir.glob("source.*"))
    if existing:
        log.info("Source deja telechargee : %s", existing[0].name)
        return existing[0]

    log.info("Telechargement de la source...")
    run(
        [
            "yt-dlp",
            "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
            "--merge-output-format", "mp4",
            "-o", str(dest_dir / "source.%(ext)s"),
            url,
        ],
        capture=False,
        timeout=3600,
    )
    found = sorted(dest_dir.glob("source.*"))
    if not found:
        raise StepError("yt-dlp n'a produit aucun fichier.")
    return found[0]


# --------------------------------------------------------------------------- #
# Detection de plans
# --------------------------------------------------------------------------- #
def scene_timestamps(video: Path, threshold: float) -> list[float]:
    """Horodatages des changements de plan, via le filtre `select=gt(scene,..)`."""
    graph = f"movie={lavfi_escape(video)},select=gt(scene\\,{threshold})"
    proc = run(
        [
            "ffprobe", "-v", "error",
            "-f", "lavfi", "-i", graph,
            # `pts_time` sur ffmpeg >= 6, `pkt_pts_time` sur les versions plus anciennes :
            # on demande les deux et on garde la premiere valeur numerique.
            "-show_entries", "frame=pts_time,pkt_pts_time",
            "-of", "csv=p=0",
        ],
        check=False,
        timeout=7200,
    )
    times: list[float] = []
    for line in (proc.stdout or "").splitlines():
        for field in line.split(","):
            field = field.strip()
            if not field or field == "N/A":
                continue
            try:
                times.append(float(field))
                break
            except ValueError:
                continue
    return sorted(set(times))


def _thin_out(times: list[float], min_gap: float, cap: int, duration: float) -> list[float]:
    """Applique l'ecart minimum puis sous-echantillonne uniformement si trop long."""
    kept: list[float] = []
    for t in times:
        if t < 0.2 or t > duration - 0.2:
            continue
        if not kept or t - kept[-1] >= min_gap:
            kept.append(t)

    if cap > 0 and len(kept) > cap:
        step = len(kept) / cap
        kept = [kept[int(i * step)] for i in range(cap)]
    return kept


def plan_keyframes(cfg: Config, video: Path, duration: float) -> list[float]:
    threshold = float(cfg.get("ingest.scene_threshold", 0.30))
    min_gap = float(cfg.get("ingest.min_gap_seconds", 1.5))
    cap = int(cfg.get("ingest.max_keyframes", 350))
    fallback_every = float(cfg.get("ingest.fallback_every_seconds", 6))

    log.info("Detection des changements de plan (seuil %.2f)... cela prend quelques minutes", threshold)
    times = scene_timestamps(video, threshold)
    log.info("%d changements de plan bruts detectes", len(times))

    kept = _thin_out(times, min_gap, cap, duration)

    # Filet de securite : plan fixe, video sans coupe, ou detection en echec.
    if len(kept) < 12:
        log.warning(
            "Trop peu de plans (%d) — bascule sur un echantillonnage regulier toutes les %.0fs",
            len(kept), fallback_every,
        )
        n = max(1, int(duration // fallback_every))
        kept = [round(i * fallback_every + fallback_every / 2, 2) for i in range(n)]
        kept = _thin_out(kept, min_gap, cap, duration)

    log.info("%d images cles retenues", len(kept))
    return kept


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #
def extract_frames(cfg: Config, video: Path, times: list[float]) -> list[dict]:
    frames_dir = cfg.sub("frames")
    width = int(cfg.get("ingest.frame_width", 512))
    quality = int(cfg.get("ingest.jpeg_quality", 6))

    shots: list[dict] = []
    for idx, t in enumerate(times):
        out = frames_dir / f"kf_{idx:05d}.jpg"
        if not out.exists():
            # `-ss` avant `-i` = seek rapide par mots-cles, indispensable ici.
            run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-ss", f"{t:.3f}",
                    "-i", str(video),
                    "-frames:v", "1",
                    "-vf", f"scale={width}:-2:flags=bicubic",
                    "-q:v", str(quality),
                    str(out),
                ],
                check=False,
            )
        if out.exists() and out.stat().st_size > 0:
            shots.append({"index": idx, "t": round(t, 2), "frame": out.name})
        if idx and idx % 50 == 0:
            log.info("  ... %d/%d images extraites", idx, len(times))

    # Bornes de fin : chaque plan court jusqu'au suivant.
    for i, shot in enumerate(shots):
        shot["end"] = shots[i + 1]["t"] if i + 1 < len(shots) else None
    return shots


def dedupe_frames(cfg: Config, shots: list[dict]) -> list[dict]:
    """Supprime les images perceptuellement identiques (fondus, plans repetes)."""
    max_dist = int(cfg.get("ingest.phash_distance", 5))
    if max_dist <= 0:
        return shots
    try:
        import imagehash  # type: ignore
        from PIL import Image  # type: ignore
    except ImportError:
        log.warning("Pillow/ImageHash absents — dedup perceptuelle desactivee")
        return shots

    frames_dir = cfg.sub("frames")
    kept: list[dict] = []
    hashes: list = []
    for shot in shots:
        try:
            with Image.open(frames_dir / shot["frame"]) as img:
                h = imagehash.phash(img)
        except OSError:
            continue
        if any((h - prev) <= max_dist for prev in hashes[-8:]):
            continue
        hashes.append(h)
        kept.append(shot)

    removed = len(shots) - len(kept)
    if removed:
        log.info("Dedup perceptuelle : %d images quasi identiques ecartees", removed)
    for i, shot in enumerate(kept):
        shot["end"] = kept[i + 1]["t"] if i + 1 < len(kept) else shot.get("end")
    return kept


def extract_audio(cfg: Config, video: Path) -> Path | None:
    if not cfg.get("ingest.extract_audio", True):
        return None
    out = cfg.sub("audio") / "source_16k.wav"
    if out.exists() and out.stat().st_size > 0:
        return out
    log.info("Extraction de la piste audio (16 kHz mono)...")
    proc = run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(video),
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le",
            str(out),
        ],
        check=False,
        timeout=3600,
    )
    if proc.returncode != 0 or not out.exists():
        log.warning("Pas de piste audio exploitable — la transcription sera sautee")
        return None
    return out


# --------------------------------------------------------------------------- #
# Entree publique
# --------------------------------------------------------------------------- #
def ingest(cfg: Config, force: bool = False) -> dict:
    require("ffmpeg", "Sur Debian/Ubuntu : sudo apt install ffmpeg")
    require("ffprobe", "Fourni par le paquet ffmpeg.")

    manifest_path = cfg.workdir / "shots.json"
    if manifest_path.exists() and not force:
        log.info("shots.json existe deja — utilise `--force` pour recommencer")
        return read_json(manifest_path)

    video = resolve_source(cfg)
    duration = media_duration(video)
    log.info("Source : %s (%s)", video.name, hhmmss(duration))

    times = plan_keyframes(cfg, video, duration)
    shots = extract_frames(cfg, video, times)
    shots = dedupe_frames(cfg, shots)
    if not shots:
        raise StepError("Aucune image cle extraite — verifie que la video est lisible.")

    audio = extract_audio(cfg, video)

    manifest = {
        "video": str(video),
        "duration": round(duration, 2),
        "n_shots": len(shots),
        "audio": str(audio) if audio else None,
        "shots": shots,
    }
    write_json(manifest_path, manifest)
    log.info("OK — %d plans indexes dans %s", len(shots), manifest_path)
    return manifest
