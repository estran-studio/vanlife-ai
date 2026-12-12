# Quality gates. `make check` is the single entry point — it is what must pass
# before any commit, and what CI runs. No exceptions, no partial runs.
#
# Green means: the code lints, types check, every implemented behaviour is
# tested, and the scoring engine has not regressed against ground truth.

PY      := .venv/bin/python
PKG     := packages/data-pipeline
UV      ?= uv

.DEFAULT_GOAL := help
.PHONY: help setup check lint types test spec eval eval-update fmt clean web-dev publish-data

help:  ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS=":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

setup:  ## Create .venv and install the pipeline with dev dependencies
	$(UV) venv .venv --python 3.10
	$(UV) pip install --python $(PY) -e "$(PKG)[dev]"

check: lint types test eval  ## The gate. Everything must pass before a commit.
	@echo "\033[32m✓ check passed\033[0m"

lint:  ## Ruff — real errors, imports, modernisation
	@cd $(PKG) && ../../$(PY) -m ruff check --output-format=concise .

types:  ## Mypy strict, over the typed set in pyproject.toml
	@cd $(PKG) && ../../$(PY) -m mypy

test:  ## The implemented suite (spec tests excluded)
	@cd $(PKG) && ../../$(PY) -m pytest

spec:  ## Executable spec for unbuilt behaviour — red until the milestone lands
	@cd $(PKG) && ../../$(PY) -m pytest -m spec || true
	@echo "\n  ^ these are the milestone's definition of done, not failures."

eval:  ## Metric gate: recall against ground truth must not regress
	@cd $(PKG) && ../../$(PY) -m vanlife_pipeline.evaluation

eval-update:  ## Record current metrics as the new baseline (read eval/README.md first)
	@cd $(PKG) && ../../$(PY) -m vanlife_pipeline.evaluation --update

fmt:  ## Apply the safe automatic fixes
	@cd $(PKG) && ../../$(PY) -m ruff check --fix .

web-dev:  ## Boot the SvelteKit app
	npm --prefix apps/web run dev

clean:  ## Remove caches (never touches raw/ or output/)
	find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf $(PKG)/.pytest_cache $(PKG)/.mypy_cache $(PKG)/.ruff_cache

publish-data:  ## Upload apps/web/static/data to R2 (served at vanlife.estran.studio/data/*)
	./scripts/publish-data.sh
