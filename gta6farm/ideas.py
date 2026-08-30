"""Etape 4 — generer les concepts de shorts a partir de la base de connaissance.

Deux passes :
  1. generation d'idees ancrees sur des plans reels de la video ;
  2. "hook doctor" : reecriture et notation des accroches (option `ideas.hook_pass`).
"""

from __future__ import annotations

import datetime as dt
import logging
import random
from pathlib import Path

from .config import Config
from .knowledge import digest
from .ollama_client import from_config
from .util import (
    StepError,
    dedupe_keep_order,
    estimate_speech_seconds,
    extract_json,
    read_json,
    slugify,
    write_json,
)

log = logging.getLogger("gta6farm.ideas")

BASE_HASHTAGS = ["#gta6", "#gtavi", "#gta6news", "#rockstargames", "#gaming"]


# --------------------------------------------------------------------------- #
# Prompts (surchargeables dans prompts/)
# --------------------------------------------------------------------------- #
def _load_prompt(cfg: Config, name: str) -> str:
    path = cfg.root / "prompts" / f"{name}.txt"
    if not path.exists():
        raise StepError(f"Prompt manquant : {path}")
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Historique (anti-repetition)
# --------------------------------------------------------------------------- #
def _history_path(cfg: Config) -> Path:
    return cfg.workdir / "history.json"


def load_history(cfg: Config) -> list[dict]:
    return read_json(_history_path(cfg), default=[])


def recent_titles(cfg: Config) -> list[str]:
    days = int(cfg.get("ideas.avoid_repeats_days", 14))
    cutoff = dt.datetime.now() - dt.timedelta(days=days)
    out = []
    for entry in load_history(cfg):
        try:
            when = dt.datetime.fromisoformat(entry.get("date", ""))
        except ValueError:
            continue
        if when >= cutoff:
            out.append(f"{entry.get('angle', '?')} — {entry.get('title', '?')}")
    return out[-40:]


def remember(cfg: Config, ideas: list[dict]) -> None:
    history = load_history(cfg)
    now = dt.datetime.now().isoformat(timespec="seconds")
    for idea in ideas:
        history.append(
            {"date": now, "angle": idea.get("angle"), "title": idea.get("title"),
             "hook": idea.get("hook"), "slug": idea.get("slug")}
        )
    write_json(_history_path(cfg), history[-500:])


# --------------------------------------------------------------------------- #
# Validation / reparation
# --------------------------------------------------------------------------- #
def _sanitize(cfg: Config, idea: dict, valid_shots: dict[int, dict], seq: int) -> dict | None:
    """Recadre une idee produite par un modele local, ou la rejette."""
    hook = str(idea.get("hook") or "").strip()
    title = str(idea.get("title") or "").strip() or hook[:50]
    if not hook:
        log.warning("Idee sans hook ignoree : %r", title)
        return None

    min_beat = float(cfg.get("render.min_beat_seconds", 1.6))
    lo, hi = cfg.get("ideas.target_seconds", [22, 38])

    beats: list[dict] = []
    for raw in idea.get("beats") or []:
        if not isinstance(raw, dict):
            continue
        try:
            shot_idx = int(raw.get("shot"))
        except (TypeError, ValueError):
            continue
        if shot_idx not in valid_shots:
            # Le modele a halluciné un numero : on prend le plan le plus proche.
            if not valid_shots:
                continue
            shot_idx = min(valid_shots, key=lambda k: abs(k - shot_idx))

        vo = str(raw.get("vo") or "").strip()
        onscreen = str(raw.get("onscreen") or "").strip()
        if not vo and not onscreen:
            continue

        try:
            seconds = float(raw.get("seconds") or 0)
        except (TypeError, ValueError):
            seconds = 0.0
        if seconds <= 0:
            seconds = estimate_speech_seconds(vo or onscreen)
        seconds = max(min_beat, min(9.0, seconds))

        beats.append(
            {
                "shot": shot_idx,
                "t": valid_shots[shot_idx]["t"],
                "frame": valid_shots[shot_idx]["frame"],
                "onscreen": onscreen[:90],
                "vo": vo[:220],
                "seconds": round(seconds, 2),
            }
        )

    if len(beats) < 3:
        log.warning("Idee avec %d beat(s) exploitable(s) ignoree : %r", len(beats), title)
        return None
    beats = beats[:7]

    # Ajustement de la duree totale sur la cible
    total = sum(b["seconds"] for b in beats)
    if total > hi:
        factor = hi / total
        for beat in beats:
            beat["seconds"] = round(max(min_beat, beat["seconds"] * factor), 2)
    elif total < lo:
        extra = (lo - total) / len(beats)
        for beat in beats:
            beat["seconds"] = round(beat["seconds"] + extra, 2)

    hashtags = [str(h).strip() for h in (idea.get("hashtags") or []) if str(h).strip()]
    hashtags = [h if h.startswith("#") else f"#{h}" for h in hashtags]
    hashtags = dedupe_keep_order(BASE_HASHTAGS + hashtags)
    if cfg.get("disclosure.enabled", True):
        hashtags = dedupe_keep_order(hashtags + list(cfg.get("disclosure.hashtags") or []))

    caption = str(idea.get("caption") or "").strip() or hook
    suffix = (cfg.get("disclosure.caption_suffix") or "").strip()
    if cfg.get("disclosure.enabled", True) and suffix and suffix.lower() not in caption.lower():
        caption = f"{caption}\n\n{suffix}"

    stamp = dt.datetime.now().strftime("%Y%m%d")
    return {
        "id": f"{stamp}-{seq:02d}-{slugify(title, 40)}",
        "slug": slugify(title, 40),
        "angle": str(idea.get("angle") or "theory").strip().lower(),
        "title": title[:120],
        "hook": hook[:120],
        "beats": beats,
        "caption": caption[:2000],
        "hashtags": hashtags[:18],
        "pinned_comment": str(idea.get("pinned_comment") or "").strip()[:300],
        "cta": str(idea.get("cta") or "").strip()[:120],
        "duration": round(sum(b["seconds"] for b in beats), 2),
        "created": dt.datetime.now().isoformat(timespec="seconds"),
    }


# --------------------------------------------------------------------------- #
# Passe 2 : hook doctor
# --------------------------------------------------------------------------- #
def improve_hook(cfg, client, idea: dict) -> dict:
    template = _load_prompt(cfg, "hooks")
    summary = " / ".join(b["vo"] or b["onscreen"] for b in idea["beats"][:4])
    prompt = template.format(
        angle=idea["angle"],
        title=idea["title"],
        summary=summary[:600],
        hook=idea["hook"],
        language=cfg.get("project.language", "fr"),
    )
    try:
        raw = extract_json(
            client.chat(
                cfg.get("ollama.text_model"),
                [{"role": "user", "content": prompt}],
                temperature=0.9,
                json_mode=True,
            )
        )
    except StepError as exc:
        log.warning("Hook doctor indisponible pour %r (%s)", idea["title"], exc)
        return idea

    variants = raw.get("variants") if isinstance(raw, dict) else None
    best = (raw.get("best") if isinstance(raw, dict) else "") or ""
    best = str(best).strip()

    if not best and isinstance(variants, list) and variants:
        ranked = sorted(
            (v for v in variants if isinstance(v, dict) and v.get("hook")),
            key=lambda v: -(int(v.get("score") or 0)),
        )
        best = str(ranked[0]["hook"]).strip() if ranked else ""

    if best and len(best) <= 120:
        idea["hook_original"] = idea["hook"]
        idea["hook"] = best
        idea["hook_variants"] = [
            {"hook": str(v.get("hook", ""))[:120], "score": v.get("score")}
            for v in (variants or [])
            if isinstance(v, dict)
        ][:5]
    return idea


# --------------------------------------------------------------------------- #
# Entree publique
# --------------------------------------------------------------------------- #
def generate(cfg: Config, n: int | None = None) -> list[dict]:
    kb = read_json(cfg.workdir / "kb.json")
    shots = {s["index"]: s for s in kb.get("shots", [])}
    if not shots:
        raise StepError("kb.json ne contient aucun plan — relance `analyze` puis `kb`.")

    count = int(n or cfg.get("ideas.per_run", 3))
    angles = list(cfg.get("ideas.angles") or ["theory"])
    random.shuffle(angles)
    picked = angles[:count] if len(angles) >= count else [random.choice(angles) for _ in range(count)]

    lo, hi = cfg.get("ideas.target_seconds", [22, 38])
    template = _load_prompt(cfg, "ideas")
    prompt = template.format(
        digest=digest(kb, max_shots=90),
        angles="\n".join(f"- idee {i + 1} : angle `{a}`" for i, a in enumerate(picked)),
        language=cfg.get("project.language", "fr"),
        min_s=lo,
        max_s=hi,
        n=count,
        recent="\n".join(f"- {t}" for t in recent_titles(cfg)) or "- (rien pour l'instant)",
    )

    client = from_config(cfg)
    model = cfg.get("ollama.text_model")
    if not client.has_model(model):
        raise StepError(f"Modele texte `{model}` absent.\nInstalle-le :  ollama pull {model}")

    log.info("Generation de %d idees avec %s (angles : %s)...", count, model, ", ".join(picked))
    raw = extract_json(
        client.chat(
            model,
            [{"role": "user", "content": prompt}],
            temperature=float(cfg.get("ollama.temperature", 0.8)),
            json_mode=True,
        )
    )

    # Le modele renvoie parfois {"ideas": [...]} au lieu d'un tableau nu.
    if isinstance(raw, dict):
        for key in ("ideas", "shorts", "results", "items"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
        else:
            raw = [raw]
    if not isinstance(raw, list):
        raise StepError("Le modele n'a pas renvoye une liste d'idees.")

    ideas: list[dict] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        clean = _sanitize(cfg, item, shots, len(ideas) + 1)
        if clean:
            ideas.append(clean)

    if not ideas:
        raise StepError(
            "Aucune idee exploitable produite. Essaie un modele texte plus gros "
            "(`ollama.text_model`) ou relance : les petits modeles sont instables."
        )

    if cfg.get("ideas.hook_pass", True):
        log.info("Passe hooks...")
        ideas = [improve_hook(cfg, client, idea) for idea in ideas]

    out = cfg.sub("ideas") / f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    write_json(out, ideas)
    write_json(cfg.workdir / "latest_ideas.json", ideas)
    remember(cfg, ideas)

    log.info("OK — %d idees dans %s", len(ideas), out)
    for idea in ideas:
        log.info("  [%s] %s  (%.0fs)", idea["angle"], idea["hook"], idea["duration"])
    return ideas
