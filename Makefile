PY ?= python
VENV := .venv/bin

.PHONY: help install doctor prepare daily all ingest analyze transcribe kb ideas render deliver clean clean-out

help:
	@echo "make install     installe ffmpeg, le venv, les modeles Ollama"
	@echo "make doctor      verifie que tout est pret"
	@echo "make prepare     analyse la video source (une fois par video)"
	@echo "make daily       genere + rend + livre les shorts du jour"
	@echo "make all         prepare + daily"
	@echo "make clean-out   vide workspace/out et workspace/jobs"
	@echo "make clean       vide tout le workspace (reanalyse complete)"

install:
	bash scripts/install.sh

doctor:
	$(PY) -m gta6farm doctor

ingest:
	$(PY) -m gta6farm ingest

analyze:
	$(PY) -m gta6farm analyze

transcribe:
	$(PY) -m gta6farm transcribe

kb:
	$(PY) -m gta6farm kb

prepare:
	$(PY) -m gta6farm prepare

ideas:
	$(PY) -m gta6farm ideas

render:
	$(PY) -m gta6farm render

deliver:
	$(PY) -m gta6farm deliver

daily:
	$(PY) -m gta6farm daily

all:
	$(PY) -m gta6farm all

clean-out:
	rm -rf workspace/out workspace/jobs

clean:
	rm -rf workspace
