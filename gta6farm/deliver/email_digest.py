"""Livraison par email : les .mp4 en pieces jointes + legendes pretes a coller.

C'est le mode le plus robuste : aucune API a faire valider, ca marche des ce
soir. Tu recois, tu relis, tu postes.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import smtplib
from email.message import EmailMessage
from html import escape
from pathlib import Path

from ..config import Config
from ..util import StepError

log = logging.getLogger("gta6farm.deliver.email")


def _env(name: str, required: bool = True) -> str:
    value = (os.environ.get(name) or "").strip()
    if required and not value:
        raise StepError(
            f"Variable d'environnement `{name}` manquante. "
            "Copie .env.example en .env, remplis-le, puis : set -a; source .env; set +a"
        )
    return value


def _text_block(idea: dict) -> str:
    tags = " ".join(idea.get("hashtags") or [])
    lines = [
        f"HOOK      : {idea['hook']}",
        f"ANGLE     : {idea.get('angle', '?')}   ·   DUREE : {idea.get('duration', 0):.0f}s",
        f"FICHIER   : {Path(idea.get('video', '')).name}",
        "",
        "LEGENDE",
        idea.get("caption", ""),
        "",
        f"HASHTAGS  : {tags}",
    ]
    if idea.get("pinned_comment"):
        lines += ["", f"COMMENTAIRE A EPINGLER : {idea['pinned_comment']}"]
    if idea.get("hook_variants"):
        variants = " | ".join(
            f"{v['hook']} ({v.get('score', '?')}/10)" for v in idea["hook_variants"][:3]
        )
        lines += ["", f"AUTRES HOOKS : {variants}"]
    return "\n".join(lines)


def _html_block(idea: dict) -> str:
    tags = escape(" ".join(idea.get("hashtags") or []))
    pinned = idea.get("pinned_comment") or ""
    pinned_html = (
        f'<p style="margin:8px 0 0"><strong>Commentaire a epingler :</strong> '
        f"{escape(pinned)}</p>" if pinned else ""
    )
    return f"""
<div style="border:1px solid #e3e3e3;border-radius:10px;padding:16px;margin:0 0 18px">
  <div style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#8a8a8a">
    {escape(idea.get('angle', '?'))} · {idea.get('duration', 0):.0f}s
  </div>
  <h2 style="margin:6px 0 12px;font-size:20px;line-height:1.3">{escape(idea['hook'])}</h2>
  <p style="margin:0 0 10px;white-space:pre-wrap">{escape(idea.get('caption', ''))}</p>
  <p style="margin:0 0 8px;color:#2b6cb0">{tags}</p>
  {pinned_html}
  <p style="margin:10px 0 0;font-size:12px;color:#8a8a8a">
    Fichier : {escape(Path(idea.get('video', '')).name)}
  </p>
</div>"""


def send(cfg: Config, rendered: list[dict]) -> dict:
    to_addr = (cfg.get("deliver.email.to") or "").strip()
    if not to_addr:
        raise StepError("`deliver.email.to` n'est pas renseigne dans config.yaml.")

    host = _env("SMTP_HOST")
    port = int(os.environ.get("SMTP_PORT") or 587)
    user = _env("SMTP_USER")
    password = _env("SMTP_PASS")
    from_addr = (cfg.get("deliver.email.from") or "").strip() or user

    today = dt.date.today().isoformat()
    subject = str(cfg.get("deliver.email.subject", "GTA VI farm — {n} shorts du {date}"))
    subject = subject.replace("{n}", str(len(rendered))).replace("{date}", today)

    # On decide quoi joindre AVANT de composer le corps, pour pouvoir y
    # mentionner les fichiers trop lourds.
    limit_bytes = int(cfg.get("deliver.email.max_attachment_mb", 20)) * 1024 * 1024
    to_attach: list[Path] = []
    skipped: list[str] = []
    for idea in rendered:
        video = Path(idea.get("video", ""))
        if not video.exists():
            continue
        if video.stat().st_size > limit_bytes:
            skipped.append(video.name)
        else:
            to_attach.append(video)

    note_text, note_html = "", ""
    if skipped:
        log.warning("Trop volumineux pour l'email : %s", ", ".join(skipped))
        listing = "\n".join(f"- {name}" for name in skipped)
        note_text = (
            "\n\nNON JOINTS (trop lourds), disponibles dans workspace/out/ :\n" + listing
        )
        note_html = (
            '<p style="color:#b45309"><strong>Non joints (trop lourds)</strong>, '
            "a recuperer dans <code>workspace/out/</code> : "
            + escape(", ".join(skipped))
            + "</p>"
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr

    msg.set_content(
        f"{len(rendered)} short(s) prets — {today}\n\n"
        + ("\n\n" + "-" * 60 + "\n\n").join(_text_block(i) for i in rendered)
        + note_text
    )
    msg.add_alternative(
        f"""<html><body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;
color:#1a1a1a;max-width:640px;margin:0 auto;padding:20px">
<h1 style="font-size:22px;margin:0 0 4px">{len(rendered)} short(s) prets</h1>
<p style="color:#8a8a8a;margin:0 0 22px">{today}</p>
{''.join(_html_block(i) for i in rendered)}
{note_html}
</body></html>""",
        subtype="html",
    )

    for video in to_attach:
        msg.add_attachment(
            video.read_bytes(), maintype="video", subtype="mp4", filename=video.name
        )
    attached = len(to_attach)

    log.info("Envoi a %s via %s:%d (%d piece(s) jointe(s))...", to_addr, host, port, attached)
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=120) as server:
                server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=120) as server:
                if cfg.get("deliver.email.starttls", True):
                    server.starttls()
                server.login(user, password)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise StepError(
            "SMTP a refuse les identifiants. Sur Gmail il faut un mot de passe "
            "d'application (https://myaccount.google.com/apppasswords), "
            f"pas le mot de passe du compte. Detail : {exc}"
        ) from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise StepError(f"Envoi SMTP en echec : {exc}") from exc

    log.info("Email envoye.")
    return {"to": to_addr, "attached": attached, "skipped": skipped}
