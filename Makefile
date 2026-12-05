PYTHON ?= python3
MODEL ?= llama3.2:1b
VENV_DIR ?= .venv
DIST_DIR ?= dist
VENV_PYTHON := $(VENV_DIR)/bin/python

.PHONY: install-deps setup build model test ui

install-deps:
	bash scripts/install-dependencies.sh
	VENV_DIR="$(VENV_DIR)" bash scripts/setup.sh

setup:
	VENV_DIR="$(VENV_DIR)" bash scripts/setup.sh

build: setup
	$(VENV_PYTHON) -m pip wheel --no-deps --wheel-dir "$(DIST_DIR)" .

model:
	bash scripts/download-model.sh "$(MODEL)"

test:
	$(VENV_PYTHON) -m unittest discover -s tests -v

ui:
	$(VENV_PYTHON) -m trinitite.ui_server
