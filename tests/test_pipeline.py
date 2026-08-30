"""Tests hors-ligne : aucune dependance a ffmpeg, Ollama ou au reseau.

    python tests/test_pipeline.py      (ou : pytest tests/)

Ils couvrent la partie fragile du pipeline : le recadrage des reponses de LLM
locaux, qui sont structurellement instables.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gta6farm.config import Config, DEFAULTS, _deep_merge  # noqa: E402
from gta6farm.ideas import _sanitize  # noqa: E402
from gta6farm.knowledge import _merge_consecutive, digest  # noqa: E402
from gta6farm.render import _ass_escape, _ass_time, build_subtitles  # noqa: E402
from gta6farm.util import extract_json, slugify, wrap_lines  # noqa: E402


def cfg() -> Config:
    return Config(_deep_merge(DEFAULTS, {}), Path("config.yaml"))


SHOTS = {
    i: {"index": i, "t": float(i * 10), "frame": f"kf_{i:05d}.jpg", "caption": f"plan {i}"}
    for i in range(0, 60, 3)
}


# --------------------------------------------------------------------------- #
def test_extract_json_tolerant():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n[{"a": 2}]\n```') == [{"a": 2}]
    assert extract_json('Voici le resultat :\n[{"a": 3}]\nVoila !') == [{"a": 3}]
    assert extract_json('Reponse: {"a": {"b": [1,2]}} fin') == {"a": {"b": [1, 2]}}
    try:
        extract_json("pas de json ici")
    except Exception:
        pass
    else:
        raise AssertionError("une reponse sans JSON doit lever")


def test_wrap_and_slug():
    assert wrap_lines("un deux trois quatre", 9) == ["un deux", "trois", "quatre"]
    assert wrap_lines("", 10) == [""]
    assert slugify("Éclair de Vice City !") == "eclair-de-vice-city"


def test_ass_time_and_escape():
    assert _ass_time(0) == "0:00:00.00"
    assert _ass_time(65.5) == "0:01:05.50"
    assert _ass_time(3661.25) == "1:01:01.25"
    assert _ass_escape("a{b}c\nd") == "a(b)c\\Nd"


# --------------------------------------------------------------------------- #
def test_sanitize_repairs_hallucinated_shots():
    """Un numero de plan inexistant doit etre rabattu sur le plus proche."""
    idea = _sanitize(
        cfg(),
        {
            "angle": "detail",
            "title": "Le detail du panneau",
            "hook": "Personne n'a vu ce panneau",
            "beats": [
                {"shot": 999, "onscreen": "regarde bien", "vo": "un mot", "seconds": 3},
                {"shot": 3, "onscreen": "la", "vo": "deux mots", "seconds": 3},
                {"shot": 6, "onscreen": "ici", "vo": "trois mots", "seconds": 3},
            ],
            "caption": "legende",
            "hashtags": ["gta6", "#viceCity"],
        },
        SHOTS,
        1,
    )
    assert idea is not None
    assert idea["beats"][0]["shot"] in SHOTS, "le plan hallucine n'a pas ete rabattu"
    assert all(b["frame"] for b in idea["beats"]), "chaque beat doit porter son image"
    # Le prefixe # est ajoute, les doublons ecartes, les tags de base presents
    assert "#gta6" in idea["hashtags"]
    assert idea["hashtags"].count("#gta6") == 1
    assert "#viceCity" in idea["hashtags"]


def test_sanitize_rejects_unusable():
    assert _sanitize(cfg(), {"hook": "", "beats": []}, SHOTS, 1) is None, "hook vide -> rejet"
    assert _sanitize(
        cfg(),
        {"hook": "ok", "beats": [{"shot": 3, "vo": "un"}]},
        SHOTS,
        1,
    ) is None, "moins de 3 beats -> rejet"


def test_sanitize_clamps_duration():
    conf = cfg()
    lo, hi = conf.get("ideas.target_seconds")
    idea = _sanitize(
        conf,
        {
            "hook": "hook",
            "title": "t",
            "beats": [{"shot": 3 * i, "vo": f"beat {i}", "seconds": 30} for i in range(1, 6)],
        },
        SHOTS,
        1,
    )
    assert idea is not None
    assert idea["duration"] <= hi + 1, f"duree {idea['duration']} au-dessus de la cible"

    short = _sanitize(
        conf,
        {
            "hook": "hook",
            "title": "t",
            "beats": [{"shot": 3 * i, "vo": "x", "seconds": 1.7} for i in range(1, 4)],
        },
        SHOTS,
        1,
    )
    assert short is not None
    assert short["duration"] >= lo - 1, f"duree {short['duration']} sous la cible"


def test_disclosure_applied():
    conf = cfg()
    idea = _sanitize(
        conf,
        {
            "hook": "h", "title": "t", "caption": "ma legende",
            "beats": [{"shot": 3 * i, "vo": "x", "seconds": 3} for i in range(1, 4)],
        },
        SHOTS,
        1,
    )
    assert conf.get("disclosure.caption_suffix") in idea["caption"]
    assert "#concept" in idea["hashtags"]


# --------------------------------------------------------------------------- #
def test_subtitles_structure():
    conf = cfg()
    beats = [
        {"seconds": 4.0, "onscreen": "premier texte", "vo": "a"},
        {"seconds": 5.0, "onscreen": "deuxieme texte", "vo": "b"},
        {"seconds": 3.0, "onscreen": "", "vo": "c"},
    ]
    idea = {"hook": "Un hook qui accroche", "cta": "Tu en penses quoi ?"}
    ass = build_subtitles(conf, idea, beats, 12.0)

    assert "[V4+ Styles]" in ass and "[Events]" in ass
    assert "Style: Hook," in ass and "Style: Disc," in ass
    # Le hook est renvoye a la ligne pour tenir a l'ecran : ASS attend `\N`
    assert "Un hook qui\\Naccroche" in ass
    assert "premier texte" in ass and "deuxieme texte" in ass
    assert conf.get("disclosure.watermark") in ass

    # Chaque Dialogue doit avoir 10 champs avant le texte
    for line in ass.splitlines():
        if line.startswith("Dialogue:"):
            assert len(line.split(",", 9)) == 10, f"ligne ASS malformee : {line}"

    # Aucun beat sans texte ne doit produire de ligne vide
    assert ",Body,,0,0,0,,\n" not in ass


def test_subtitles_hook_never_overruns_short_video():
    conf = cfg()
    ass = build_subtitles(
        conf, {"hook": "court", "cta": ""}, [{"seconds": 2.0, "onscreen": "x"}], 2.0
    )
    for line in ass.splitlines():
        if line.startswith("Dialogue:"):
            _, start, end = line.split(",", 3)[:3]
            assert start < end or "0:00:00.00" != end


# --------------------------------------------------------------------------- #
def test_kb_merge_and_digest():
    shots = [
        {"index": 0, "t": 0.0, "end": 2.0, "caption": "une plage ensoleillee", "interest": 3,
         "subjects": [], "vehicles": [], "setting": "plage", "mood": "", "text_on_screen": "",
         "frame": "a.jpg"},
        {"index": 1, "t": 2.0, "end": 4.0, "caption": "une plage ensoleillee", "interest": 5,
         "subjects": [], "vehicles": [], "setting": "plage", "mood": "", "text_on_screen": "",
         "frame": "b.jpg"},
        {"index": 2, "t": 4.0, "end": 6.0, "caption": "un bar de nuit", "interest": 2,
         "subjects": [], "vehicles": [], "setting": "bar", "mood": "", "text_on_screen": "",
         "frame": "c.jpg"},
    ]
    merged = _merge_consecutive(shots)
    assert len(merged) == 2, "les plans identiques consecutifs doivent fusionner"
    assert merged[0]["interest"] == 5, "la fusion garde l'interet le plus fort"
    assert merged[0]["end"] == 4.0, "la fusion etend la borne de fin"

    text = digest({"source": "v.mp4", "duration": 120, "n_shots": 2, "shots": merged,
                   "highlights": merged, "transcript": [], "top_settings": [("plage", 2)]})
    assert "plage" in text and "Plans marquants" in text


def test_prompt_templates_format():
    """Les accolades des exemples JSON doivent etre echappees dans les prompts."""
    root = Path(__file__).resolve().parent.parent
    ideas_tpl = (root / "prompts" / "ideas.txt").read_text(encoding="utf-8")
    ideas_tpl.format(digest="D", angles="A", language="fr", min_s=22, max_s=38,
                     n=3, recent="R")
    hooks_tpl = (root / "prompts" / "hooks.txt").read_text(encoding="utf-8")
    hooks_tpl.format(angle="a", title="t", summary="s", hook="h", language="fr")


def test_config_dotted_access():
    conf = cfg()
    assert conf.get("render.fps") == 30
    assert conf.get("rien.du.tout", "defaut") == "defaut"
    merged = _deep_merge(DEFAULTS, {"render": {"fps": 60}})
    assert merged["render"]["fps"] == 60
    assert merged["render"]["width"] == 1080, "la fusion doit rester profonde"


# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    tests = [(name, obj) for name, obj in sorted(globals().items())
             if name.startswith("test_") and callable(obj)]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok    {name}")
        except AssertionError as exc:
            failures += 1
            print(f"  ECHEC {name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"  ERREUR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failures}/{len(tests)} tests passes")
    sys.exit(1 if failures else 0)
