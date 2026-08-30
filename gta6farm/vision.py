"""Etape 2a — description des images cles par un modele vision local (Ollama).

Le cout est en temps GPU, pas en tokens d'API : aucune image ne quitte la
machine. Le resultat est un JSONL reprenable (on peut interrompre et relancer).
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import Config
from .ollama_client import Ollama, from_config
from .util import StepError, append_jsonl, extract_json, read_jsonl, read_json

log = logging.getLogger("gta6farm.vision")

PROMPT = """Tu analyses une image extraite d'une video de jeu video (GTA VI, univers Vice City / Floride moderne).

Decris ce que tu VOIS uniquement. N'invente rien, ne suppose rien sur le scenario.

Reponds en JSON strict, sans texte autour :
{
  "caption": "1 a 2 phrases factuelles : lieu, personnages, action, cadrage",
  "subjects": ["personnage ou objet principal", "..."],
  "setting": "exterieur plage / interieur bar / autoroute de nuit / ...",
  "vehicles": ["type de vehicule visible"],
  "text_on_screen": "texte lisible a l'ecran, sinon chaine vide",
  "mood": "un ou deux mots (ensoleille, tendu, nocturne, chaotique...)",
  "interest": 1
}

"interest" est un entier de 1 a 5 : 5 = plan spectaculaire ou detail
inhabituel qui ferait une bonne vignette, 1 = plan banal ou transition.
Sois concis : maximum 45 mots pour "caption"."""

FIELDS = ("caption", "subjects", "setting", "vehicles", "text_on_screen", "mood", "interest")


def _normalize(raw: dict) -> dict:
    """Les petits modeles vision improvisent sur le schema — on recadre."""
    out: dict = {}
    for key in FIELDS:
        out[key] = raw.get(key)

    out["caption"] = str(out.get("caption") or "").strip()[:400]
    for list_key in ("subjects", "vehicles"):
        value = out.get(list_key)
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        out[list_key] = [str(v)[:60] for v in (value or []) if v][:6]
    out["setting"] = str(out.get("setting") or "").strip()[:80]
    out["text_on_screen"] = str(out.get("text_on_screen") or "").strip()[:120]
    out["mood"] = str(out.get("mood") or "").strip()[:40]
    try:
        out["interest"] = max(1, min(5, int(out.get("interest") or 2)))
    except (TypeError, ValueError):
        out["interest"] = 2
    return out


def caption_one(client: Ollama, model: str, frame: Path) -> dict:
    text = client.generate(model, PROMPT, images=[frame], temperature=0.2, json_mode=True)
    try:
        raw = extract_json(text)
    except StepError:
        # Un plan rate ne doit pas casser un run de 300 images.
        return {"caption": "", "subjects": [], "vehicles": [], "setting": "",
                "text_on_screen": "", "mood": "", "interest": 1, "error": "json"}
    if not isinstance(raw, dict):
        return {"caption": str(raw)[:400], "subjects": [], "vehicles": [], "setting": "",
                "text_on_screen": "", "mood": "", "interest": 2}
    return _normalize(raw)


def analyze(cfg: Config, force: bool = False) -> list[dict]:
    manifest = read_json(cfg.workdir / "shots.json")
    shots = manifest.get("shots", [])
    if not shots:
        raise StepError("shots.json est vide — lance d'abord `ingest`.")

    out_path = cfg.workdir / "captions.jsonl"
    if force and out_path.exists():
        out_path.unlink()

    done = {row["index"]: row for row in read_jsonl(out_path) if "index" in row}
    todo = [s for s in shots if s["index"] not in done]
    if not todo:
        log.info("Toutes les images sont deja decrites (%d)", len(done))
        return [done[s["index"]] for s in shots if s["index"] in done]

    client = from_config(cfg)
    model = cfg.get("ollama.vision_model")
    if not client.has_model(model):
        raise StepError(
            f"Modele vision `{model}` absent d'Ollama.\n"
            f"Installe-le :  ollama pull {model}"
        )

    frames_dir = cfg.sub("frames")
    workers = max(1, int(cfg.get("ollama.vision_parallel", 1)))
    log.info("Analyse de %d images avec %s (%d en parallele)...", len(todo), model, workers)

    def work(shot: dict) -> dict:
        row = caption_one(client, model, frames_dir / shot["frame"])
        row["index"] = shot["index"]
        row["t"] = shot["t"]
        return row

    completed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(work, todo):
            append_jsonl(out_path, row)
            done[row["index"]] = row
            completed += 1
            if completed % 20 == 0 or completed == len(todo):
                log.info("  ... %d/%d", completed, len(todo))

    failed = sum(1 for r in done.values() if r.get("error"))
    if failed:
        log.warning("%d images n'ont pas produit de JSON exploitable", failed)

    log.info("OK — descriptions dans %s", out_path)
    return [done[s["index"]] for s in shots if s["index"] in done]
