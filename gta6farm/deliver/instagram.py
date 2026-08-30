"""Publication Instagram Reels via l'API Graph.

Contrainte importante : Instagram ne recoit PAS de fichier. Il telecharge la
video depuis une URL publique. Il faut donc exposer workspace/out/ quelque part
(S3, Cloudflare R2, un VPS, un tunnel) et renseigner `public_base_url`.

Prerequis : compte Instagram Business ou Creator lie a une Page Facebook, et un
jeton avec instagram_content_publish.
Doc : https://developers.facebook.com/docs/instagram-platform/content-publishing
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from urllib.parse import quote

import requests

from ..config import Config
from ..util import StepError

log = logging.getLogger("gta6farm.deliver.instagram")

GRAPH = "https://graph.facebook.com/v21.0"


def _creds() -> tuple[str, str]:
    user_id = (os.environ.get("IG_USER_ID") or "").strip()
    token = (os.environ.get("IG_ACCESS_TOKEN") or "").strip()
    if not user_id or not token:
        raise StepError(
            "IG_USER_ID et/ou IG_ACCESS_TOKEN manquants — voir .env.example."
        )
    return user_id, token


def _call(method: str, url: str, **kwargs) -> dict:
    resp = requests.request(method, url, timeout=120, **kwargs)
    try:
        body = resp.json()
    except ValueError:
        raise StepError(f"Reponse Instagram illisible ({resp.status_code}) : {resp.text[:300]}")
    if "error" in body:
        err = body["error"]
        raise StepError(
            f"Instagram a refuse : {err.get('message')} "
            f"(type={err.get('type')}, code={err.get('code')})"
        )
    if resp.status_code >= 400:
        raise StepError(f"Instagram HTTP {resp.status_code} : {resp.text[:300]}")
    return body


def _wait_container(container_id: str, token: str, timeout: int = 600) -> None:
    """Instagram transcode en asynchrone : il faut attendre FINISHED."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = _call(
            "GET",
            f"{GRAPH}/{container_id}",
            params={"fields": "status_code,status", "access_token": token},
        )
        status = body.get("status_code")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise StepError(f"Transcodage Instagram en erreur : {body.get('status')}")
        log.info("  container %s...", status or "EN ATTENTE")
        time.sleep(8)
    raise StepError(f"Le container {container_id} n'est pas pret apres {timeout}s.")


def publish(cfg: Config, idea: dict) -> dict:
    base = (cfg.get("deliver.instagram.public_base_url") or "").strip().rstrip("/")
    if not base:
        raise StepError(
            "`deliver.instagram.public_base_url` est vide. L'API Graph exige une "
            "URL publique du .mp4 ; heberge workspace/out/ et renseigne l'URL de base."
        )

    video = Path(idea.get("video", ""))
    if not video.exists():
        raise StepError(f"Fichier introuvable : {video}")

    user_id, token = _creds()
    video_url = f"{base}/{quote(video.name)}"
    caption = "\n\n".join(
        part for part in (idea.get("caption", ""), " ".join(idea.get("hashtags") or [])) if part
    )[:2200]

    log.info("Creation du container Reels pour %s...", video.name)
    container = _call(
        "POST",
        f"{GRAPH}/{user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true" if cfg.get("deliver.instagram.share_to_feed", True) else "false",
            "access_token": token,
        },
    )
    container_id = container.get("id")
    if not container_id:
        raise StepError(f"Pas d'identifiant de container dans la reponse : {container}")

    _wait_container(container_id, token)

    published = _call(
        "POST",
        f"{GRAPH}/{user_id}/media_publish",
        data={"creation_id": container_id, "access_token": token},
    )
    media_id = published.get("id")
    log.info("Instagram : %s publie (media_id=%s)", video.name, media_id)
    return {"container_id": container_id, "media_id": media_id, "url": video_url}


def publish_all(cfg: Config, rendered: list[dict]) -> list[dict]:
    results = []
    for idea in rendered:
        try:
            results.append({"id": idea["id"], **publish(cfg, idea)})
        except StepError as exc:
            log.error("Instagram en echec pour %s : %s", idea.get("id"), exc)
            results.append({"id": idea.get("id"), "error": str(exc)})
        time.sleep(3)
    return results
