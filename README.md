# GTA-VI-farm

Chaîne de production autonome : **une vidéo longue → des shorts verticaux prêts
à poster**, avec hooks, sous-titres incrustés, légendes et hashtags.

Tout tourne **en local**. Aucune image, aucune frame, aucune seconde de vidéo
n'est envoyée à une API payante.

---

## Le principe

Une vidéo de 30 minutes, c'est ~54 000 images. Les analyser une par une avec un
modèle distant coûterait des centaines d'euros et prendrait des heures.

Ici, la vidéo est **écrasée en texte** avant que quoi que ce soit d'intelligent
ne la regarde :

```
video 30 min  ──ffmpeg──▶  ~300 images clés     (1 par changement de plan)
                           + piste audio
                              │
                              ├─▶ modèle vision local (Ollama)  ──▶ descriptions
                              └─▶ Whisper local                 ──▶ transcription
                                            │
                                            ▼
                                   kb.json / kb.md
                              (~3 000 tokens, tout le contenu de la vidéo)
                                            │
                              modèle texte local (Ollama)
                                            ▼
                            concepts de shorts + hooks + légendes
                                            │
                                        ffmpeg
                                            ▼
                              shorts 1080×1920 sous-titrés
                                            │
                          ┌─────────────────┼─────────────────┐
                       email             TikTok            Instagram
```

Le seul fichier qu'un humain (ou un assistant distant) a besoin de lire, c'est
`workspace/kb.md`. Quelques milliers de tokens pour 30 minutes de vidéo.

---

## Installation

```bash
git clone <ce-depot> && cd GTA-VI-farm
bash scripts/install.sh
```

Le script installe ffmpeg, crée le virtualenv, tire les modèles Ollama et
génère `config.yaml` + `.env`.

Prérequis à installer soi-même si absent : [Ollama](https://ollama.com/download).

Modèles utilisés par défaut (~12 Go au total, téléchargés une seule fois) :

| Rôle       | Modèle                 | Alternatives                            |
|------------|------------------------|-----------------------------------------|
| Vision     | `qwen2.5vl:7b`         | `llava:13b`, `llama3.2-vision:11b`      |
| Texte      | `qwen2.5:14b-instruct` | `llama3.1:8b` (moins bon), `mistral-nemo` |

Avec moins de 8 Go de VRAM, passe sur `llava:7b` + `llama3.1:8b` dans
`config.yaml`.

---

## Comment fournir la vidéo

Pas besoin de l'envoyer où que ce soit. Deux options dans `config.yaml` :

```yaml
source:
  video: "/home/toi/Videos/gta6_30min.mp4"   # fichier local
  # ou
  url: "https://www.youtube.com/watch?v=..."  # téléchargé par yt-dlp
```

Le fichier ne bouge pas de ta machine.

---

## Utilisation

```bash
source .venv/bin/activate
set -a; source .env; set +a     # charge les identifiants SMTP / API

python -m gta6farm doctor       # vérifie ffmpeg, Ollama, modèles, source, envoi
python -m gta6farm all          # analyse + génère + rend + livre
```

### Les étapes séparément

| Commande     | Rôle                                        | Fréquence          |
|--------------|---------------------------------------------|--------------------|
| `ingest`     | vidéo → images clés + audio                 | 1× par vidéo       |
| `analyze`    | images clés → descriptions (Ollama vision)  | 1× par vidéo       |
| `transcribe` | audio → texte (Whisper local)               | 1× par vidéo       |
| `kb`         | fusionne le tout en `kb.json` / `kb.md`     | 1× par vidéo       |
| `ideas`      | `kb` → concepts + hooks                     | à chaque run       |
| `render`     | concepts → `.mp4` verticaux                 | à chaque run       |
| `deliver`    | envoi email / TikTok / Instagram            | à chaque run       |

Raccourcis : `prepare` (les 4 premières), `daily` (les 3 dernières), `all`.

Chaque étape est **reprenable** : si `analyze` est coupé à la 200ᵉ image, il
repart de la 201ᵉ. `--force` recalcule tout.

### Combien de temps

Sur une machine avec GPU correct, pour 30 minutes de source :

| Étape                | Durée approximative        |
|----------------------|----------------------------|
| `ingest`             | 5–10 min (décodage complet)|
| `analyze` (300 img)  | 10–25 min                  |
| `transcribe`         | 3–8 min                    |
| `ideas` + `render`   | 2–5 min par short          |

`prepare` ne tourne qu'une fois par vidéo. Les runs quotidiens suivants ne font
que `daily`, soit quelques minutes.

---

## Automatisation

### cron

```cron
0 9 * * *  /home/toi/GTA-VI-farm/scripts/run_daily.sh >> /tmp/gta6farm.log 2>&1
```

### systemd (recommandé : rattrape les runs manqués si la machine était éteinte)

Voir [`scripts/systemd/README.md`](scripts/systemd/README.md).

`run_daily.sh` démarre `ollama serve` s'il ne tourne pas, source le venv et le
`.env`, puis enchaîne `prepare` (no-op si la vidéo est déjà analysée) et `daily`.

Pour repartir sur une nouvelle vidéo : change `source.video` dans `config.yaml`
et lance `python -m gta6farm prepare --force`.

---

## Livraison

### Email — marche tout de suite

C'est le mode par défaut, et le plus fiable : aucune API à faire valider. Tu
reçois chaque matin un mail avec les `.mp4` en pièce jointe et, pour chacun,
la légende, les hashtags et le commentaire à épingler — prêts à copier-coller.

Sur Gmail il faut un [mot de passe d'application](https://myaccount.google.com/apppasswords),
pas le mot de passe du compte.

### TikTok — deux niveaux

| Mode     | Ce que ça fait                              | Ce qu'il faut                                |
|----------|---------------------------------------------|----------------------------------------------|
| `inbox`  | dépose dans les brouillons de l'app TikTok  | scope `video.upload` — dispo dès l'inscription |
| `direct` | publie tout seul                            | scope `video.publish` + **audit de l'app par TikTok** |

Tant que l'app n'est pas auditée, `direct` ne peut publier qu'en `SELF_ONLY`
(visible de toi seul). Commence en `inbox` : le short arrive sur ton téléphone,
tu valides d'un tap. C'est 95 % de l'automatisation pour 0 % de paperasse.

### Instagram — la contrainte à connaître

L'API Graph **ne reçoit pas de fichier** : elle télécharge la vidéo depuis une
URL publique. Il faut donc exposer `workspace/out/` quelque part (S3, Cloudflare
R2, un VPS, un tunnel) et renseigner `deliver.instagram.public_base_url`.
Il faut aussi un compte Business ou Creator lié à une Page Facebook.

Si tu ne veux pas gérer d'hébergement : reste en email + TikTok `inbox`.

---

## Les réglages qui changent les vues

Dans `config.yaml` :

- **`ideas.angles`** — retire les angles qui marchent mal chez toi. `detail` et
  `debate` sont généralement les meilleurs sur du contenu jeu vidéo.
- **`ideas.hook_pass`** — deuxième passe du LLM qui réécrit et note les hooks.
  Coûte ~10 s par short, améliore nettement la rétention à 3 secondes. Les
  variantes rejetées arrivent dans l'email : elles servent à faire de l'A/B.
- **`render.fit`** — `blur` montre toute l'image (mieux pour les détails),
  `crop` remplit l'écran (plus punchy). Teste les deux.
- **`render.hook_seconds`** — au-delà de 2,5 s le hook devient un mur de texte.
- **`tts.backend`** — `piper` (local, gratuit, hors ligne) ou `edge` (voix plus
  naturelles, nécessite Internet). Une voix off augmente sensiblement le temps
  de visionnage.
- **`render.music_dir`** — dépose-y des pistes libres de droits. Ne mets pas de
  musique sous copyright : c'est le premier motif de démonétisation.

Les prompts sont dans [`prompts/`](prompts/) et sont faits pour être édités.
C'est le levier le plus direct sur la qualité du contenu.

---

## Contenu « concept », pas fausse fuite

Le générateur produit de la **théorie, du concept et du débat** — pas des fuites
inventées présentées comme réelles. Chaque short porte une mention discrète
(`disclosure.watermark`) et la légende le précise.

Ce n'est pas un bridage : les formats « le détail que personne n'a vu », « ce
qui devrait être dans le jeu », « GTA V vs GTA VI » sont exactement ceux qui
performent le mieux dans le gaming, et ils génèrent autant de commentaires. La
différence, c'est qu'ils ne t'exposent ni au signalement pour désinformation
(TikTok démonétise et supprime les comptes de fausses infos produit) ni à un
strike DMCA agressif.

Le bloc `disclosure` reste dans ta config : c'est ton compte, ton choix.

### Sur les images de Rockstar

Réutiliser des extraits d'un trailer relève du commentaire transformatif tant
que tu ajoutes une vraie valeur (analyse, montage, propos) et que tu restes sur
des extraits courts. Republier de longs passages bruts et monétisés attire les
Content ID et les retraits. Le pipeline découpe court par construction, mais
c'est à toi de garder ce cadre.

---

## Dépannage

| Symptôme | Cause probable |
|---|---|
| `Ollama injoignable` | `ollama serve` n'est pas lancé |
| `Modèle X non installé` | `ollama pull X` |
| `Aucune idée exploitable produite` | modèle texte trop petit — passe sur un 14B |
| Peu de plans détectés | source sans coupe : baisse `ingest.scene_threshold` à 0.20 |
| Trop d'images clés | monte `ingest.min_gap_seconds` ou baisse `max_keyframes` |
| Sous-titres invisibles | `render.font_name` n'existe pas — `fc-list \| grep -i dejavu` |
| Shorts sans voix | `tts.backend: none`, ou modèle piper introuvable |
| SMTP refuse le login | Gmail exige un mot de passe d'application |
| `no space left on device` | `make clean-out` vide `workspace/out` et `workspace/jobs` |

`python -m gta6farm doctor` diagnostique la plupart de ces cas avant le run.

Les fichiers intermédiaires de chaque short restent dans
`workspace/jobs/<id>/` : clips par beat, `subs.ass`, `audio.wav`, `concat.txt`.
En cas de rendu bizarre, c'est là qu'on voit ce qui a dérapé.

---

## Tests

```bash
python tests/test_pipeline.py     # ou : pytest tests/
```

Hors ligne, sans ffmpeg ni Ollama. Ils couvrent la partie réellement fragile :
le recadrage des réponses des LLM locaux (JSON malformé, numéros de plan
hallucinés, durées aberrantes) et la génération des sous-titres ASS.

---

## Structure

```
gta6farm/
  cli.py            point d'entrée, sous-commandes
  config.py         chargement YAML + valeurs par défaut
  ingest.py         ffmpeg : détection de plans, images clés, audio
  vision.py         descriptions via Ollama vision
  transcribe.py     Whisper local
  knowledge.py      fusion → kb.json / kb.md
  ideas.py          concepts de shorts + passe hooks
  render.py         assemblage ffmpeg, sous-titres ASS
  tts.py            voix off piper / edge-tts
  doctor.py         diagnostic pré-run
  deliver/          email, TikTok, Instagram
prompts/            prompts éditables
scripts/            install, run quotidien, systemd
tests/              tests hors ligne
```
