# Planification avec systemd

Alternative a cron, avec rattrapage automatique si la machine etait eteinte.

```bash
# Remplace `user` par ton nom d'utilisateur Linux
sudo cp gta6farm.service /etc/systemd/system/gta6farm@.service
sudo cp gta6farm.timer   /etc/systemd/system/gta6farm@.timer

sudo systemctl daemon-reload
sudo systemctl enable --now gta6farm@user.timer

# Verifier
systemctl list-timers gta6farm@user.timer
journalctl -u gta6farm@user.service -f

# Lancer une fois immediatement, sans attendre 9h
sudo systemctl start gta6farm@user.service
```

## Variante cron

```bash
crontab -e
```

```cron
0 9 * * *  /home/user/GTA-VI-farm/scripts/run_daily.sh >> /tmp/gta6farm.log 2>&1
```

Cron ne charge pas ton `.bashrc` : `run_daily.sh` s'occupe deja de sourcer
`.venv` et `.env`, et de demarrer `ollama serve` s'il ne tourne pas.
Si `ollama` n'est pas dans le PATH de cron, ajoute en haut du crontab :

```cron
PATH=/usr/local/bin:/usr/bin:/bin:/home/user/.local/bin
```
