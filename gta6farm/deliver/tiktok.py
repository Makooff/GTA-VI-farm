"""Publication TikTok via la Content Posting API.

Deux modes :
  inbox  — le short arrive dans les brouillons de l'app TikTok, tu valides
           depuis ton telephone. Scope `video.upload`. Marche des l'inscription
           developpeur, sans audit.
  direct — publication automatique. Scope `video.publish` + audit de l'app par
           TikTok. Tant que l'app n'est pas auditee, seul `SELF_ONLY` passe.

Doc : https://developers.tiktok.com/doc/content-posting-api-get-started
"""

from __future__ import annotations

import logging
import math
import os
import time
from pathlib import Path

import requests

from ..config import Config
from ..util import StepError

log = logging.getLogger("gta6farm.deliver.tiktok")

API = "https://open.tiktokapis.com/v2"
CHUNK = 10 * 1024 * 1024  # 10 Mo : dans la fourchette 5-64 Mo imposee par TikTok


def _token() -> str:
    token = (os.environ.get("TIKTOK_ACCESS_TOKEN") or "").strip()
    if not token:
        raise StepError(
            "TIKTOK_ACCESS_TOKEN manquant. Cree une app sur "
            "https://developers.tiktok.com/ puis renseigne le jeton dans .env."
        )
    return token


def _post(path: str, token: str, payload: dict) -> dict:
    resp = requests.post(
        f"{API}{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json=payload,
        timeout=60,
    )
    try:
        body = resp.json()
    except ValueError:
        raise StepError(f"Reponse TikTok illisible ({resp.status_code}) : {resp.text[:300]}")

    error = body.get("error") or {}
    if error.get("code") not in (None, "ok"):
        raise StepError(
            f"TikTok a refuse ({error.get('code')}) : {error.get('message')}. "
            f"log_id={error.get('log_id')}"
        )
    if resp.status_code >= 400:
        raise StepError(f"TikTok HTTP {resp.status_code} : {resp.text[:300]}")
    return body.get("data") or {}


def _chunk_plan(size: int) -> tuple[int, int]:
    """(taille de chunk, nombre de chunks) conforme aux contraintes TikTok."""
    if size <= 5 * 1024 * 1024:
        return size, 1
    count = max(1, math.floor(size / CHUNK))
    return CHUNK, count


def _upload(upload_url: str, video: Path) -> None:
    size = video.stat().st_size
    chunk_size, count = _chunk_plan(size)

    with video.open("rb") as fh:
        for i in range(count):
            start = i * chunk_size
            # Le dernier chunk absorbe le reste du fichier.
            end = size - 1 if i == count - 1 else start + chunk_size - 1
            fh.seek(start)
            data = fh.read(end - start + 1)
            resp = requests.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {start}-{end}/{size}",
                },
                data=data,
                timeout=600,
            )
            if resp.status_code not in (200, 201, 206):
                raise StepError(
                    f"Envoi du chunk {i + 1}/{count} refuse "
                    f"({resp.status_code}) : {resp.text[:200]}"
                )
            log.info("  chunk %d/%d envoye", i + 1, count)


def _wait(token: str, publish_id: str, timeout: int = 300) -> str:
    deadline = time.time() + timeout
    status = "PROCESSING"
    while time.time() < deadline:
        data = _post("/post/publish/status/fetch/", token, {"publish_id": publish_id})
        status = data.get("status", "UNKNOWN")
        if status in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
            return status
        if status == "FAILED":
            raise StepError(
                f"TikTok a echoue au traitement : {data.get('fail_reason', 'raison inconnue')}"
            )
        time.sleep(5)
    log.warning("Statut TikTok encore `%s` apres %ds", status, timeout)
    return status


def publish(cfg: Config, idea: dict) -> dict:
    video = Path(idea.get("video", ""))
    if not video.exists():
        raise StepError(f"Fichier introuvable : {video}")

    token = _token()
    size = video.stat().st_size
    chunk_size, count = _chunk_plan(size)
    source_info = {
        "source": "FILE_UPLOAD",
        "video_size": size,
        "chunk_size": chunk_size,
        "total_chunk_count": count,
    }

    mode = (cfg.get("deliver.tiktok.mode") or "inbox").lower()
    caption = idea.get("caption", "")
    tags = " ".join(idea.get("hashtags") or [])
    title = f"{caption}\n{tags}".strip()[:2200]

    if mode == "direct":
        endpoint = "/post/publish/video/init/"
        payload = {
            "post_info": {
                "title": title,
                "privacy_level": cfg.get("deliver.tiktok.privacy", "SELF_ONLY"),
                "disable_comment": False,
                "disable_duet": False,
                "disable_stitch": False,
                "video_cover_timestamp_ms": 800,
            },
            "source_info": source_info,
        }
    else:
        endpoint = "/post/publish/inbox/video/init/"
        payload = {"source_info": source_info}

    log.info("Init TikTok (%s) pour %s...", mode, video.name)
    data = _post(endpoint, token, payload)
    publish_id = data.get("publish_id")
    upload_url = data.get("upload_url")
    if not publish_id or not upload_url:
        raise StepError(f"Reponse d'init incomplete : {data}")

    _upload(upload_url, video)
    status = _wait(token, publish_id)

    log.info("TikTok : %s -> %s", video.name, status)
    return {"publish_id": publish_id, "status": status, "mode": mode}


def publish_all(cfg: Config, rendered: list[dict]) -> list[dict]:
    results = []
    for idea in rendered:
        try:
            results.append({"id": idea["id"], **publish(cfg, idea)})
        except StepError as exc:
            log.error("TikTok en echec pour %s : %s", idea.get("id"), exc)
            results.append({"id": idea.get("id"), "error": str(exc)})
        time.sleep(2)
    return results
