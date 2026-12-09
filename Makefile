PYTHON ?= python3
PYTHONPATH := src

.PHONY: help install dry-run test audit lint clean

help:
	@echo "Desktop Dashboard developer targets:"
	@echo "  make install   - Run atomic installer (./install.sh)"
	@echo "  make dry-run   - Preview install actions without modifying files"
	@echo "  make test      - Run the full unittest suite"
	@echo "  make audit     - Run strict compile, import sweep, and unittest suite"
	@echo "  make clean     - Remove Python caches and build artifacts"

install:
	bash ./install.sh

dry-run:
	bash ./install.sh --dry-run

test:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m unittest discover -s tests -v

audit:
	$(PYTHON) scripts/audit.py

clean:
	find . -type d -name "__pycache__" -prune -exec rm -rf {} +
	find . -type f -name "*.py[cod]" -delete
	rm -rf build dist *.egg-info .pytest_cache .ruff_cache
