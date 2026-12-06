PYTHON ?= python3
MODEL ?= qwen3:1.7b
EMBEDDING_MODEL ?= nomic-embed-text
BIELIK_1_5B_MODEL ?= SpeakLeash/bielik-1.5b-v3.0-instruct:Q8_0
BIELIK_4_5B_MODEL ?= SpeakLeash/bielik-4.5b-v3.0-instruct:Q8_0
BIELIK_MINITRON_7B_MODEL ?= SpeakLeash/bielik-minitron-7B-v3.0-instruct:Q4_K_M
PLLuM_8B_MODEL ?= PRIHLOP/PLLuM:8b
PLLuM_TOOLS_MODEL ?= antoniprzybylik/pllum:12b
VENV_DIR ?= .venv
DIST_DIR ?= dist
MAP_OSM_EXTRACT ?= data/osm/tmp4ea66br1.osm.gz
UI_PORT ?= 8000
VENV_PYTHON := $(VENV_DIR)/bin/python

.PHONY: install-deps setup build model \
	model-bielik-1.5b model-bielik-4.5b model-bielik-minitron-7b \
	model-pllum model-pllum-tools sync-gov map test ui

install-deps:
	PYTHON="$(PYTHON)" bash scripts/install-dependencies.sh
	PYTHON="$(PYTHON)" VENV_DIR="$(VENV_DIR)" bash scripts/setup.sh

setup:
	PYTHON="$(PYTHON)" VENV_DIR="$(VENV_DIR)" bash scripts/setup.sh

build: setup
	$(VENV_PYTHON) -m pip wheel --no-deps --wheel-dir "$(DIST_DIR)" .

model:
	bash scripts/download-model.sh "$(MODEL)" "$(EMBEDDING_MODEL)"

model-bielik-1.5b: MODEL := $(BIELIK_1_5B_MODEL)
model-bielik-1.5b: model

model-bielik-4.5b: MODEL := $(BIELIK_4_5B_MODEL)
model-bielik-4.5b: model

model-bielik-minitron-7b: MODEL := $(BIELIK_MINITRON_7B_MODEL)
model-bielik-minitron-7b: model

model-pllum: MODEL := $(PLLuM_8B_MODEL)
model-pllum: model

model-pllum-tools: MODEL := $(PLLuM_TOOLS_MODEL)
model-pllum-tools: model

sync-gov: setup
	$(VENV_PYTHON) -m trinitite sync-gov

map: setup
	$(VENV_PYTHON) -m pip install -r requirements-map.txt
	OSM_INPUT="$(MAP_OSM_EXTRACT)" bash scripts/build_offline_map.sh
	$(VENV_PYTHON) -m trinitite.osm_map --extract "$(MAP_OSM_EXTRACT)"

test:
	$(VENV_PYTHON) -m pip install -r requirements-map.txt
	$(VENV_PYTHON) -m unittest discover -s tests -v

ui:
	TRINITITE_MODEL="$(MODEL)" $(VENV_PYTHON) -m trinitite.ui_server --port "$(UI_PORT)"
