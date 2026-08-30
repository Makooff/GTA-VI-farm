"""Canaux de livraison : email, TikTok, Instagram."""

from __future__ import annotations

import logging

from ..config import Config
from ..util import StepError

log = logging.getLogger("gta6farm.deliver")


def deliver(cfg: Config, rendered: list[dict]) -> dict:
    """Envoie les shorts sur tous les canaux actifs. Un canal en echec n'arrete
    pas les autres : mieux vaut recevoir l'email meme si TikTok refuse."""
    modes = cfg.get("deliver.mode") or ["email"]
    if isinstance(modes, str):
        modes = [modes]

    results: dict[str, object] = {}
    for mode in modes:
        mode = str(mode).strip().lower()
        if not cfg.get(f"deliver.{mode}.enabled", False):
            log.info("Canal `%s` desactive dans la config — ignore", mode)
            continue
        try:
            if mode == "email":
                from .email_digest import send

                results["email"] = send(cfg, rendered)
            elif mode == "tiktok":
                from .tiktok import publish_all

                results["tiktok"] = publish_all(cfg, rendered)
            elif mode == "instagram":
                from .instagram import publish_all

                results["instagram"] = publish_all(cfg, rendered)
            else:
                log.warning("Canal de livraison inconnu : %s", mode)
        except StepError as exc:
            log.error("Canal `%s` en echec : %s", mode, exc)
            results[mode] = {"error": str(exc)}

    if not results:
        log.warning("Aucun canal de livraison actif — les fichiers restent dans workspace/out/")
    return results
