.PHONY: build-bridge sync test doctor listen repl

UV ?= /Users/neloy/.local/bin/uv
SWIFTC ?= /usr/bin/swiftc
VENV_BIN ?= .venv/bin

build-bridge:
	mkdir -p bin
	$(SWIFTC) -O -swift-version 5 -module-cache-path /tmp/swift-module-cache macos/MacBridge/*.swift -o bin/mac_bridge

sync:
	$(UV) sync --python 3.12 --extra dev

test: build-bridge
	$(VENV_BIN)/pytest -v -k "not e2e"

doctor: build-bridge
	$(VENV_BIN)/skydive doctor

listen: build-bridge
	$(VENV_BIN)/skydive listen

repl: build-bridge
	$(VENV_BIN)/skydive repl
