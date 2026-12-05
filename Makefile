PYTHON ?= python3
MODEL ?= llama3.2:1b
EMBEDDING_MODEL ?= nomic-embed-text
VENV_DIR ?= .venv
DIST_DIR ?= dist
VENV_PYTHON := $(VENV_DIR)/bin/python

.PHONY: install-deps setup build model sync-gov map test ui

install-deps:
	bash scripts/install-dependencies.sh
	VENV_DIR="$(VENV_DIR)" bash scripts/setup.sh

setup:
	VENV_DIR="$(VENV_DIR)" bash scripts/setup.sh

build: setup
	$(VENV_PYTHON) -m pip wheel --no-deps --wheel-dir "$(DIST_DIR)" .

model:
	bash scripts/download-model.sh "$(MODEL)" "$(EMBEDDING_MODEL)"

sync-gov: setup
	$(VENV_PYTHON) -m trinitite sync-gov

map: setup
	$(VENV_PYTHON) -m pip install -r requirements-map.txt
	$(VENV_PYTHON) -m trinitite.osm_map

test:
	$(VENV_PYTHON) -m unittest discover -s tests -v

ui:
	$(VENV_PYTHON) -m trinitite.ui_server
