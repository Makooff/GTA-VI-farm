"""Etape 5 — assemblage du short vertical 1080x1920 avec ffmpeg.

Chaine : voix off -> clips par beat -> concatenation -> piste audio mixee ->
incrustation des sous-titres ASS -> encodage final.

Chaque etape ecrit un fichier intermediaire dans workspace/jobs/<id>/ : en cas
d'echec, on voit exactement ou ca a casse.
"""

from __future__ import annotations

import logging
import random
from pathlib import Path

from .config import Config
from .tts import synth
from .util import (
    StepError,
    lavfi_escape,
    media_duration,
    read_json,
    require,
    run,
    wrap_lines,
    write_json,
)

log = logging.getLogger("gta6farm.render")

AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")


# --------------------------------------------------------------------------- #
# Sous-titres ASS
# --------------------------------------------------------------------------- #
def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _ass_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "/")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\n", "\\N")
    )


def _ass_header(cfg: Config) -> str:
    font = cfg.get("render.font_name", "DejaVu Sans")
    width = int(cfg.get("render.width", 1080))
    height = int(cfg.get("render.height", 1920))
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,{font},98,&H00FFFFFF,&H000000FF,&H00101010,&H90000000,1,0,0,0,100,100,1,0,1,8,4,5,70,70,0,1
Style: Body,{font},68,&H00FFFFFF,&H000000FF,&H00101010,&H90000000,1,0,0,0,100,100,0,0,1,6,3,2,80,80,300,1
Style: Cta,{font},74,&H0033E8FF,&H000000FF,&H00101010,&H90000000,1,0,0,0,100,100,0,0,1,7,3,5,80,80,0,1
Style: Disc,{font},32,&H00B4B4B4,&H000000FF,&H00101010,&H60000000,0,0,0,0,100,100,0,0,1,3,0,8,40,40,52,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def build_subtitles(cfg: Config, idea: dict, beats: list[dict], total: float) -> str:
    """Genere le fichier ASS : hook plein ecran, incrustations, CTA, mention."""
    lines = [_ass_header(cfg)]

    def dialogue(start: float, end: float, style: str, text: str, effect: str = "") -> None:
        if end <= start or not text.strip():
            return
        lines.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},{style},,0,0,0,,"
            f"{effect}{_ass_escape(text)}"
        )

    # Hook : plein ecran sur les premieres secondes, par-dessus le premier plan
    hook_seconds = min(float(cfg.get("render.hook_seconds", 2.2)), total * 0.4)
    hook_text = "\n".join(wrap_lines(idea["hook"], 17))
    dialogue(0.0, hook_seconds, "Hook", hook_text, r"{\fad(120,180)}")

    # Incrustations par beat
    cursor = 0.0
    for i, beat in enumerate(beats):
        start, end = cursor, cursor + beat["seconds"]
        cursor = end
        text = beat.get("onscreen") or ""
        if not text:
            continue
        # Le premier beat est occupe par le hook : on decale son incrustation.
        visible_from = max(start, hook_seconds + 0.15) if i == 0 else start + 0.1
        dialogue(visible_from, end - 0.05, "Body",
                 "\n".join(wrap_lines(text, 24)), r"{\fad(100,100)}")

    # CTA sur la fin
    cta = (idea.get("cta") or "").strip()
    if cta:
        dialogue(max(0.0, total - 2.6), total, "Cta",
                 "\n".join(wrap_lines(cta, 20)), r"{\fad(150,0)}")

    # Mention permanente
    if cfg.get("disclosure.enabled", True):
        watermark = (cfg.get("disclosure.watermark") or "").strip()
        if watermark:
            dialogue(0.0, total, "Disc", watermark)

    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Filtres video
# --------------------------------------------------------------------------- #
def _vertical_filter(cfg: Config) -> str:
    width = int(cfg.get("render.width", 1080))
    height = int(cfg.get("render.height", 1920))
    fps = int(cfg.get("render.fps", 30))
    mode = (cfg.get("render.fit") or "blur").lower()

    if mode == "crop":
        return (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p"
        )

    # Mode "blur" : image entiere conservee, fond floute pour remplir le 9:16.
    return (
        f"split[bgsrc][fgsrc];"
        f"[bgsrc]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},gblur=sigma=28,eq=brightness=-0.10[bg];"
        f"[fgsrc]scale={width}:-2:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={fps},format=yuv420p"
    )


def _encode_args(cfg: Config) -> list[str]:
    return [
        "-c:v", "libx264",
        "-preset", str(cfg.get("render.preset", "medium")),
        "-crf", str(cfg.get("render.crf", 20)),
        "-pix_fmt", "yuv420p",
        "-r", str(int(cfg.get("render.fps", 30))),
    ]


def _render_clip(cfg: Config, source: Path, src_duration: float,
                 beat: dict, out: Path) -> bool:
    """Extrait un segment de la video source, recadre en vertical."""
    duration = beat["seconds"]
    start = max(0.0, min(beat["t"], src_duration - duration - 0.05))
    proc = run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-ss", f"{start:.3f}",
            "-i", str(source),
            "-t", f"{duration:.3f}",
            "-an",
            "-filter_complex", _vertical_filter(cfg),
            *_encode_args(cfg),
            str(out),
        ],
        check=False,
    )
    return proc.returncode == 0 and out.exists() and out.stat().st_size > 0


def _render_still(cfg: Config, image: Path, beat: dict, out: Path) -> bool:
    """Repli : image fixe animee d'un lent zoom (Ken Burns)."""
    width = int(cfg.get("render.width", 1080))
    height = int(cfg.get("render.height", 1920))
    fps = int(cfg.get("render.fps", 30))
    duration = beat["seconds"]
    frames = max(2, int(duration * fps))

    zoom = (
        f"scale={width * 2}:-2,"
        f"zoompan=z='min(zoom+0.0009,1.22)':d={frames}"
        f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":s={width}x{height}:fps={fps},setsar=1,format=yuv420p"
    )
    # Surtout pas de `-loop 1` ici : zoompan produit `d` images par image
    # d'ENTREE. Avec une entree bouclee, la sortie durait d x nb_images_entree.
    # Une seule image en entree => exactement `frames` images en sortie.
    proc = run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(image),
            "-vf", zoom,
            "-frames:v", str(frames),
            "-t", f"{duration:.3f}",
            *_encode_args(cfg),
            str(out),
        ],
        check=False,
    )
    return proc.returncode == 0 and out.exists() and out.stat().st_size > 0


# --------------------------------------------------------------------------- #
# Audio
# --------------------------------------------------------------------------- #
def _pick_music(cfg: Config) -> Path | None:
    directory = (cfg.get("render.music_dir") or "").strip()
    if not directory:
        return None
    path = cfg.resolve(directory)
    if not path.is_dir():
        return None
    tracks = [p for p in sorted(path.iterdir()) if p.suffix.lower() in AUDIO_EXT]
    return random.choice(tracks) if tracks else None


def _build_audio(cfg: Config, beats: list[dict], total: float, out: Path) -> bool:
    """Assemble voix off (positionnee sur chaque beat) + musique de fond."""
    inputs: list[str] = ["-f", "lavfi", "-t", f"{total:.3f}",
                         "-i", "anullsrc=r=44100:cl=stereo"]
    filters: list[str] = []
    mix_labels: list[str] = ["[0:a]"]
    idx = 1

    cursor = 0.0
    for beat in beats:
        vo = beat.get("vo_file")
        start_ms = int(cursor * 1000)
        cursor += beat["seconds"]
        if not vo:
            continue
        inputs += ["-i", str(vo)]
        label = f"[vo{idx}]"
        filters.append(
            f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"adelay={start_ms}|{start_ms}{label}"
        )
        mix_labels.append(label)
        idx += 1

    music = _pick_music(cfg)
    if music:
        volume = float(cfg.get("render.music_volume", 0.10))
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        filters.append(
            f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume={volume:.3f},atrim=0:{total:.3f}[music]"
        )
        mix_labels.append("[music]")
        idx += 1

    if len(mix_labels) == 1:
        # Ni voix off ni musique : piste muette, mais presente (certains
        # encodeurs de plateforme rejettent les fichiers sans piste audio).
        proc = run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-t", f"{total:.3f}",
             "-i", "anullsrc=r=44100:cl=stereo", "-c:a", "pcm_s16le", str(out)],
            check=False,
        )
        return proc.returncode == 0 and out.exists()

    filters.append(
        "".join(mix_labels)
        + f"amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
        f"alimiter=limit=0.95,atrim=0:{total:.3f}[aout]"
    )

    proc = run(
        ["ffmpeg", "-v", "error", "-y", *inputs,
         "-filter_complex", ";".join(filters),
         "-map", "[aout]", "-c:a", "pcm_s16le", str(out)],
        check=False,
    )
    if proc.returncode != 0:
        log.warning("Mixage audio en echec — le short sortira sans son")
        return False
    return out.exists()


# --------------------------------------------------------------------------- #
# Rendu d'une idee
# --------------------------------------------------------------------------- #
def render_idea(cfg: Config, idea: dict, source: Path | None,
                src_duration: float, frames_dir: Path) -> dict:
    job = cfg.sub("jobs", idea["id"])
    beats = [dict(b) for b in idea["beats"]]

    # 1. Voix off d'abord : c'est elle qui fixe la duree reelle de chaque beat.
    min_beat = float(cfg.get("render.min_beat_seconds", 1.6))
    for i, beat in enumerate(beats):
        wav = job / f"vo_{i:02d}.wav"
        duration = synth(cfg, beat.get("vo", ""), wav)
        if duration:
            beat["vo_file"] = str(wav)
            beat["seconds"] = round(max(min_beat, duration + 0.35), 2)

    total = round(sum(b["seconds"] for b in beats), 2)

    # 2. Un clip par beat
    clips: list[Path] = []
    for i, beat in enumerate(beats):
        clip = job / f"beat_{i:02d}.mp4"
        ok = False
        if source and source.exists():
            ok = _render_clip(cfg, source, src_duration, beat, clip)
        if not ok:
            still = frames_dir / beat.get("frame", "")
            if still.exists():
                log.debug("Beat %d : repli sur l'image fixe", i)
                ok = _render_still(cfg, still, beat, clip)
        if not ok:
            raise StepError(
                f"Impossible de produire le beat {i} de `{idea['id']}` "
                "(ni segment video, ni image fixe exploitable)."
            )
        clips.append(clip)

    # 3. Concatenation (parametres d'encodage identiques -> demuxer concat sur)
    listfile = job / "concat.txt"
    listfile.write_text(
        "".join(f"file '{c.resolve().as_posix()}'\n" for c in clips), encoding="utf-8"
    )
    silent = job / "video_raw.mp4"
    run(
        ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(listfile), "-c", "copy", str(silent)]
    )

    # La duree reelle peut deriver de quelques images : on se recale dessus.
    try:
        total = round(media_duration(silent), 2)
    except StepError:
        pass

    # 4. Audio et sous-titres
    audio = job / "audio.wav"
    has_audio = _build_audio(cfg, beats, total, audio)

    subs = job / "subs.ass"
    subs.write_text(build_subtitles(cfg, idea, beats, total), encoding="utf-8")

    # 5. Encodage final
    out_dir = cfg.sub("out")
    final = out_dir / f"{idea['id']}.mp4"

    burn = f"subtitles={lavfi_escape(subs)}"
    fonts_dir = (cfg.get("render.fonts_dir") or "").strip()
    if fonts_dir:
        burn += f":fontsdir={lavfi_escape(cfg.resolve(fonts_dir))}"

    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(silent)]
    if has_audio:
        cmd += ["-i", str(audio)]
    cmd += ["-vf", burn, *_encode_args(cfg)]
    if has_audio:
        cmd += ["-c:a", "aac", "-b:a", "160k", "-shortest"]
    cmd += ["-movflags", "+faststart", str(final)]
    run(cmd)

    idea["video"] = str(final)
    idea["duration"] = total
    idea["beats"] = beats
    write_json(job / "idea.json", idea)
    log.info("  -> %s (%.1fs)", final.name, total)
    return idea


def render_all(cfg: Config, ideas: list[dict] | None = None) -> list[dict]:
    require("ffmpeg", "Sur Debian/Ubuntu : sudo apt install ffmpeg")

    if ideas is None:
        ideas = read_json(cfg.workdir / "latest_ideas.json")
    if not ideas:
        raise StepError("Aucune idee a rendre — lance d'abord `ideas`.")

    manifest = read_json(cfg.workdir / "shots.json", default={})
    source_path = manifest.get("video")
    source = Path(source_path) if source_path else None
    if source and not source.exists():
        log.warning("Video source introuvable (%s) — rendu sur images fixes", source)
        source = None

    src_duration = float(manifest.get("duration") or 0)
    if source and src_duration <= 0:
        src_duration = media_duration(source)

    frames_dir = cfg.sub("frames")
    rendered: list[dict] = []
    for idea in ideas:
        log.info("Rendu de [%s] %s", idea["angle"], idea["hook"])
        try:
            rendered.append(render_idea(cfg, idea, source, src_duration, frames_dir))
        except StepError as exc:
            log.error("Rendu abandonne pour %s : %s", idea.get("id"), exc)

    if not rendered:
        raise StepError("Aucun short n'a pu etre rendu.")

    write_json(cfg.workdir / "latest_rendered.json", rendered)
    log.info("OK — %d short(s) dans %s", len(rendered), cfg.sub("out"))
    return rendered
