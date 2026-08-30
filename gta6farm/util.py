"""Utilitaires partages : logging, sous-processus, JSON tolerant, chemins."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Sequence

LOG = logging.getLogger("gta6farm")


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    # requests/urllib3 sont bavards en DEBUG
    logging.getLogger("urllib3").setLevel(logging.WARNING)


class StepError(RuntimeError):
    """Erreur metier attendue : affichee proprement, sans traceback."""


# --------------------------------------------------------------------------- #
# Sous-processus
# --------------------------------------------------------------------------- #
def run(
    cmd: Sequence[str],
    *,
    check: bool = True,
    capture: bool = True,
    timeout: int | None = None,
) -> subprocess.CompletedProcess:
    """Lance une commande. Leve StepError avec le stderr en cas d'echec."""
    LOG.debug("$ %s", " ".join(str(c) for c in cmd))
    proc = subprocess.run(
        [str(c) for c in cmd],
        capture_output=capture,
        text=True,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = "\n".join(tail[-15:]) if tail else "(pas de sortie)"
        raise StepError(f"Echec de `{cmd[0]}` (code {proc.returncode}):\n{detail}")
    return proc


def have(binary: str) -> bool:
    return shutil.which(binary) is not None


def require(binary: str, hint: str = "") -> None:
    if not have(binary):
        msg = f"`{binary}` est introuvable dans le PATH."
        if hint:
            msg += f" {hint}"
        raise StepError(msg)


# --------------------------------------------------------------------------- #
# ffprobe helpers
# --------------------------------------------------------------------------- #
def media_duration(path: Path | str) -> float:
    """Duree d'un fichier media en secondes."""
    proc = run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1",
            str(path),
        ]
    )
    try:
        return float(proc.stdout.strip().splitlines()[0])
    except (ValueError, IndexError) as exc:
        raise StepError(f"Duree illisible pour {path}") from exc


def lavfi_escape(path: Path | str) -> str:
    """Echappe un chemin pour l'inserer dans un graphe de filtres ffmpeg."""
    out = str(Path(path).resolve())
    for char in ("\\", ":", "'", ",", "[", "]", ";"):
        out = out.replace(char, "\\" + char)
    return out


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #
def read_json(path: Path | str, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        if default is not None:
            return default
        raise StepError(f"Fichier manquant : {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def write_json(path: Path | str, data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_jsonl(path: Path | str) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                LOG.warning("Ligne JSONL illisible ignoree dans %s", p.name)
    return rows


def append_jsonl(path: Path | str, row: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _balanced_fragments(text: str, max_starts: int = 40) -> list[str]:
    """Fragments `{...}` / `[...]` equilibres, dans l'ordre d'apparition.

    On repart de chaque delimiteur ouvrant plutot que de decouper entre le
    premier ouvrant et le dernier fermant : sur `Voici {"a": [1,2]} fin`, la
    methode naive renvoyait `[1,2]` au lieu de l'objet englobant.
    """
    fragments: list[str] = []
    starts = 0
    for i, char in enumerate(text):
        if char not in "{[":
            continue
        starts += 1
        if starts > max_starts:
            break
        depth = 0
        in_string = False
        escaped = False
        for j in range(i, len(text)):
            current = text[j]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
                continue
            if current == '"':
                in_string = True
            elif current in "{[":
                depth += 1
            elif current in "}]":
                depth -= 1
                if depth == 0:
                    fragments.append(text[i : j + 1])
                    break
    return fragments


def extract_json(text: str) -> Any:
    """Recupere le premier objet/tableau JSON d'une reponse LLM bavarde.

    Les petits modeles locaux enrobent volontiers leur JSON de prose ou de
    balises markdown ; on essaie plusieurs strategies avant d'abandonner.
    """
    if not text or not text.strip():
        raise StepError("Reponse LLM vide.")

    candidates: list[str] = []
    for chunk in _FENCE.findall(text) + [text]:
        chunk = chunk.strip()
        if chunk:
            candidates.append(chunk)
            candidates.extend(_balanced_fragments(chunk))

    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            continue

    raise StepError(
        "Impossible d'extraire du JSON de la reponse du modele.\n"
        f"Debut de la reponse : {text[:300]}"
    )


# --------------------------------------------------------------------------- #
# Texte
# --------------------------------------------------------------------------- #
def slugify(text: str, maxlen: int = 60) -> str:
    norm = unicodedata.normalize("NFKD", text or "")
    norm = norm.encode("ascii", "ignore").decode("ascii").lower()
    norm = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return (norm or "sans-titre")[:maxlen].strip("-")


def hhmmss(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def wrap_lines(text: str, width: int) -> list[str]:
    """Retour a la ligne mot a mot, sans couper les mots (sauf mot trop long)."""
    words = (text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def estimate_speech_seconds(text: str, wps: float = 2.7) -> float:
    """Estimation grossiere de la duree de lecture (mots par seconde)."""
    words = len((text or "").split())
    return max(1.2, words / max(0.5, wps))


def dedupe_keep_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out
