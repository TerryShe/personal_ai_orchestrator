.PHONY: help test install install-copy uninstall

SCRIPTS_DIR := skills/dual-ai-codex-orchestrator/scripts

help:
	@echo "dual-ai-codex-orchestrator"
	@echo "  make test          Run stdlib unit test suite"
	@echo "  make install       Install plugin & codex-orch CLI via symlink (git pull auto-sync)"
	@echo "  make install-copy  Install plugin & codex-orch CLI by copying files"
	@echo "  make uninstall     Remove installed plugin & CLI symlinks"

test:
	python3 -m unittest discover -s $(SCRIPTS_DIR) -p "test_*.py" -v

install:
	./install.sh --link

install-copy:
	./install.sh --copy

uninstall:
	./uninstall.sh
