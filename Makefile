.DEFAULT_GOAL := help
PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: help docs verify backend assets frontend check study

help:
	@printf '%s\n' \
	  'make docs      Check project guides and local links' \
	  'make verify    Run offline review cases and print JSON' \
	  'make backend   Run backend tests with a temporary PostgreSQL cluster' \
	  'make assets    Check repository files, deployment and restore scenarios' \
	  'make frontend  Run lint, Vitest, acceptance helpers and a production build' \
	  'make check     Run backend, assets and frontend locally' \
	  'make study STAGE=competition  Offline replay and HTML export (inputs in research/README.md)' \
	  'Setup and full CI scope: app/README.md'

docs:
	PYTEST_ADDOPTS= $(PYTHON) -m pytest -q --run-assets app/backend/tests/test_docs.py

verify:
	@$(PYTHON) app/deploy/bin/qp-verify-development

study:
	@$(PYTHON) tools/study.py

backend assets:
	$(PYTHON) tools/test_backend.py $@

frontend:
	cd app/frontend && npm run lint && npm test && npm run test:e2e && npm run build

check: backend assets frontend
