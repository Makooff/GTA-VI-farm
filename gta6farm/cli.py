"""Point d'entree : python -m gta6farm <commande>."""

from __future__ import annotations

import argparse
import sys

from .config import load_config
from .util import LOG, StepError, setup_logging

COMMANDS = """
Etapes (dans l'ordre) :
  doctor     verifie ffmpeg, Ollama, modeles, source, livraison
  ingest     video -> images cles + audio            (une fois par video)
  analyze    images cles -> descriptions (Ollama)    (une fois par video)
  transcribe audio -> texte (Whisper local)          (une fois par video)
  kb         fusionne tout en kb.json / kb.md        (une fois par video)
  ideas      kb -> concepts de shorts + hooks        (a chaque run)
  render     concepts -> .mp4 verticaux              (a chaque run)
  deliver    envoie par email / TikTok / Instagram   (a chaque run)

Raccourcis :
  prepare    ingest + analyze + transcribe + kb
  daily      ideas + render + deliver
  all        prepare + daily
"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gta6farm",
        description="Pipeline local : video longue -> shorts verticaux -> publication.",
        epilog=COMMANDS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "command",
        choices=[
            "doctor", "ingest", "analyze", "transcribe", "kb",
            "ideas", "render", "deliver", "prepare", "daily", "all",
        ],
    )
    parser.add_argument("-c", "--config", default=None, help="chemin de config.yaml")
    parser.add_argument("-n", "--count", type=int, default=None,
                        help="nombre de shorts a generer (surcharge ideas.per_run)")
    parser.add_argument("-f", "--force", action="store_true",
                        help="recalcule les etapes deja faites")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def _prepare(cfg, force: bool) -> None:
    from . import ingest as ingest_mod
    from . import knowledge, transcribe as transcribe_mod, vision

    ingest_mod.ingest(cfg, force=force)
    vision.analyze(cfg, force=force)
    transcribe_mod.transcribe(cfg, force=force)
    knowledge.build(cfg)


def _daily(cfg, count: int | None) -> None:
    from . import ideas as ideas_mod
    from . import render as render_mod
    from .deliver import deliver as deliver_mod

    generated = ideas_mod.generate(cfg, n=count)
    rendered = render_mod.render_all(cfg, generated)
    deliver_mod(cfg, rendered)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    setup_logging(args.verbose)

    try:
        cfg = load_config(args.config)
        command = args.command

        if command == "doctor":
            from .doctor import run_doctor

            return run_doctor(cfg)

        if command == "ingest":
            from .ingest import ingest

            ingest(cfg, force=args.force)
        elif command == "analyze":
            from .vision import analyze

            analyze(cfg, force=args.force)
        elif command == "transcribe":
            from .transcribe import transcribe

            transcribe(cfg, force=args.force)
        elif command == "kb":
            from .knowledge import build

            build(cfg)
        elif command == "ideas":
            from .ideas import generate

            generate(cfg, n=args.count)
        elif command == "render":
            from .render import render_all

            render_all(cfg)
        elif command == "deliver":
            from .deliver import deliver
            from .util import read_json

            deliver(cfg, read_json(cfg.workdir / "latest_rendered.json"))
        elif command == "prepare":
            _prepare(cfg, args.force)
        elif command == "daily":
            _daily(cfg, args.count)
        elif command == "all":
            _prepare(cfg, args.force)
            _daily(cfg, args.count)

    except StepError as exc:
        LOG.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        LOG.warning("Interrompu. Les etapes terminees sont conservees dans workspace/.")
        return 130

    return 0


if __name__ == "__main__":
    sys.exit(main())
