"""Etape 3 — fusionner plans + descriptions + transcription en une base compacte.

Sortie :
  kb.json  base structuree, consommee par le generateur d'idees
  kb.md    digest lisible (~3 000 tokens) — c'est CE fichier qu'on montre a un
           LLM distant si besoin, jamais les images ni la video.
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

from .config import Config
from .util import hhmmss, read_json, read_jsonl, write_json

log = logging.getLogger("gta6farm.kb")


def _merge_consecutive(shots: list[dict]) -> list[dict]:
    """Fusionne les plans consecutifs dont la description est quasi identique."""
    merged: list[dict] = []
    for shot in shots:
        prev = merged[-1] if merged else None
        same = (
            prev is not None
            and prev["caption"]
            and shot["caption"]
            and prev["caption"][:70].lower() == shot["caption"][:70].lower()
        )
        if same:
            prev["end"] = shot.get("end") or prev.get("end")
            prev["merged"] = prev.get("merged", 1) + 1
            prev["interest"] = max(prev["interest"], shot["interest"])
        else:
            merged.append(dict(shot))
    return merged


def build(cfg: Config) -> dict:
    manifest = read_json(cfg.workdir / "shots.json")
    captions = {row["index"]: row for row in read_jsonl(cfg.workdir / "captions.jsonl")}
    transcript = read_json(cfg.workdir / "transcript.json", default=[])

    shots: list[dict] = []
    for shot in manifest.get("shots", []):
        cap = captions.get(shot["index"], {})
        if cap.get("error") and not cap.get("caption"):
            continue
        shots.append(
            {
                "index": shot["index"],
                "t": shot["t"],
                "end": shot.get("end"),
                "frame": shot["frame"],
                "caption": (cap.get("caption") or "").strip(),
                "subjects": cap.get("subjects") or [],
                "setting": cap.get("setting") or "",
                "vehicles": cap.get("vehicles") or [],
                "text_on_screen": cap.get("text_on_screen") or "",
                "mood": cap.get("mood") or "",
                "interest": int(cap.get("interest") or 2),
            }
        )

    shots = _merge_consecutive(shots)

    # Statistiques utiles au generateur d'idees (sur quoi le contenu peut s'ancrer)
    settings = Counter(s["setting"].lower() for s in shots if s["setting"])
    moods = Counter(s["mood"].lower() for s in shots if s["mood"])
    subjects = Counter(
        subj.lower() for s in shots for subj in s["subjects"] if subj
    )
    vehicles = Counter(v.lower() for s in shots for v in s["vehicles"] if v)
    on_screen = [s["text_on_screen"] for s in shots if s["text_on_screen"]]

    kb = {
        "source": manifest.get("video"),
        "duration": manifest.get("duration"),
        "n_shots": len(shots),
        "top_settings": settings.most_common(12),
        "top_moods": moods.most_common(8),
        "top_subjects": subjects.most_common(20),
        "top_vehicles": vehicles.most_common(12),
        "text_on_screen": on_screen[:40],
        "highlights": sorted(shots, key=lambda s: -s["interest"])[:30],
        "shots": shots,
        "transcript": transcript,
    }

    write_json(cfg.workdir / "kb.json", kb)
    (cfg.workdir / "kb.md").write_text(digest(kb), encoding="utf-8")
    log.info(
        "OK — kb.json (%d plans) et kb.md (%d caracteres)",
        len(shots),
        len(digest(kb)),
    )
    return kb


def digest(kb: dict, max_shots: int = 90) -> str:
    """Version markdown compacte : ce qui rentre dans un prompt sans exploser."""
    lines: list[str] = []
    lines.append(f"# Analyse video — {Path(kb.get('source') or '?').name}")
    lines.append(f"Duree : {hhmmss(kb.get('duration') or 0)} · {kb.get('n_shots')} plans indexes\n")

    def _fmt(counter_list: list, label: str) -> None:
        if counter_list:
            items = ", ".join(f"{name} ({n})" for name, n in counter_list)
            lines.append(f"**{label}** : {items}")

    _fmt(kb.get("top_settings", []), "Lieux recurrents")
    _fmt(kb.get("top_subjects", []), "Sujets recurrents")
    _fmt(kb.get("top_vehicles", []), "Vehicules")
    _fmt(kb.get("top_moods", []), "Ambiances")

    on_screen = kb.get("text_on_screen") or []
    if on_screen:
        lines.append("**Textes lus a l'ecran** : " + " | ".join(on_screen[:15]))

    lines.append("\n## Plans marquants")
    for shot in kb.get("highlights", [])[:25]:
        lines.append(
            f"- [{hhmmss(shot['t'])}] (#{shot['index']}, interet {shot['interest']}/5) {shot['caption']}"
        )

    shots = kb.get("shots", [])
    lines.append(f"\n## Deroule ({min(len(shots), max_shots)} plans)")
    step = max(1, len(shots) // max_shots) if shots else 1
    for shot in shots[::step]:
        cap = shot["caption"][:150]
        lines.append(f"- [{hhmmss(shot['t'])}] #{shot['index']} — {cap}")

    transcript = kb.get("transcript") or []
    if transcript:
        lines.append("\n## Transcription")
        for seg in transcript[:120]:
            lines.append(f"- [{hhmmss(seg['start'])}] {seg['text']}")

    return "\n".join(lines)
