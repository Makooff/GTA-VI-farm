"""Client minimal pour l'API HTTP d'Ollama (100 % local, zero token API)."""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any

import requests

from .util import StepError

LOG = logging.getLogger("gta6farm.ollama")


class Ollama:
    def __init__(
        self,
        host: str = "http://localhost:11434",
        timeout: int = 300,
        num_ctx: int = 8192,
    ):
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.num_ctx = num_ctx

    # -- introspection ----------------------------------------------------- #
    def ping(self) -> bool:
        try:
            requests.get(f"{self.host}/api/tags", timeout=5).raise_for_status()
            return True
        except requests.RequestException:
            return False

    def models(self) -> list[str]:
        try:
            resp = requests.get(f"{self.host}/api/tags", timeout=10)
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise StepError(
                f"Ollama injoignable sur {self.host}. Lance-le avec `ollama serve`."
            ) from exc
        return [m.get("name", "") for m in resp.json().get("models", [])]

    def has_model(self, name: str) -> bool:
        """Tolere l'absence du tag :latest dans la config."""
        available = self.models()
        if name in available:
            return True
        base = name.split(":")[0]
        return any(m.split(":")[0] == base for m in available)

    # -- inference --------------------------------------------------------- #
    def _post(self, endpoint: str, payload: dict) -> dict:
        try:
            resp = requests.post(
                f"{self.host}/api/{endpoint}", json=payload, timeout=self.timeout
            )
        except requests.Timeout as exc:
            raise StepError(
                f"Ollama n'a pas repondu en {self.timeout}s "
                f"(modele {payload.get('model')}). Augmente `ollama.timeout` "
                "ou prends un modele plus petit."
            ) from exc
        except requests.RequestException as exc:
            raise StepError(f"Ollama injoignable sur {self.host} : {exc}") from exc

        if resp.status_code == 404:
            raise StepError(
                f"Modele `{payload.get('model')}` absent. "
                f"Installe-le : ollama pull {payload.get('model')}"
            )
        if resp.status_code >= 400:
            raise StepError(f"Ollama a repondu {resp.status_code} : {resp.text[:400]}")
        return resp.json()

    def _options(self, temperature: float | None, extra: dict | None = None) -> dict:
        opts: dict[str, Any] = {"num_ctx": self.num_ctx}
        if temperature is not None:
            opts["temperature"] = temperature
        opts.update(extra or {})
        return opts

    def generate(
        self,
        model: str,
        prompt: str,
        images: list[Path] | None = None,
        *,
        system: str | None = None,
        temperature: float | None = None,
        json_mode: bool = False,
    ) -> str:
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": self._options(temperature),
        }
        if system:
            payload["system"] = system
        if json_mode:
            payload["format"] = "json"
        if images:
            payload["images"] = [
                base64.b64encode(Path(p).read_bytes()).decode("ascii") for p in images
            ]
        return self._post("generate", payload).get("response", "")

    def chat(
        self,
        model: str,
        messages: list[dict],
        *,
        temperature: float | None = None,
        json_mode: bool = False,
    ) -> str:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": self._options(temperature),
        }
        if json_mode:
            payload["format"] = "json"
        return self._post("chat", payload).get("message", {}).get("content", "")


def from_config(cfg) -> Ollama:
    return Ollama(
        host=cfg.get("ollama.host", "http://localhost:11434"),
        timeout=int(cfg.get("ollama.timeout", 300)),
        num_ctx=int(cfg.get("ollama.num_ctx", 8192)),
    )
