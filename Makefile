# Release build and install for Muse for Linux.
#
#   make install    build a version-stamped tree, install the `muse` command
#   make release    build the tree into dist/release/ only (no install)
#   make clean      remove dist/
#
# One command per release: `make install`. It builds the tree with muse-tui's own
# release builder (muse-tui/cmd/release), which also builds and VERIFIES the core
# artifact beside the binary, then installs the whole tree under
# $(PREFIX)/share/muse and links $(PREFIX)/bin/muse at its binary.
#
# The binary is version-stamped with -ldflags, so `muse --version` names the
# version and the commit it was built from. VERSION is the newest v* tag, or the
# default in muse-tui/main.go when there is no tag; COMMIT is the short HEAD,
# with -dirty appended when tracked files have uncommitted changes.
#
# Why a tree and not a lone binary: the app resolves its core from <exedir>/core,
# and exedir is the symlink's TARGET (muse-tui/main.go exeDir resolves symlinks).
# A lone binary in ~/.local/bin would look for ~/.local/bin/core; the tree puts
# the core where the resolver looks for it.
SHELL := /bin/sh

PREFIX ?= $(HOME)/.local
DIST   ?= dist/release

VERSION ?= $(patsubst v%,%,$(shell git describe --tags --abbrev=0 --match 'v*' 2>/dev/null))
ifeq ($(strip $(VERSION)),)
VERSION := 0.1.0
endif

COMMIT ?= $(shell git rev-parse --short=8 HEAD 2>/dev/null || echo unknown)
ifneq ($(strip $(shell git status --porcelain --untracked-files=no 2>/dev/null | head -1)),)
COMMIT := $(COMMIT)-dirty
endif

# The release builder hands this string to `go build` for the TUI binary.
LDFLAGS := -X main.Version=$(VERSION) -X main.Commit=$(COMMIT)

.PHONY: release install clean
.NOTPARALLEL:

release:
	@echo "building muse $(VERSION) ($(COMMIT))"
# Empty first: the builder adds a core version directory and never removes the
# previous one, so building into an existing DIST would ship every past core with
# the install and report a size that is not this release.
	rm -rf $(DIST)
	cd muse-tui && go run ./cmd/release -out ../$(DIST) -ldflags '$(LDFLAGS)'

# Install REPLACES $(PREFIX)/share/muse. The build and its verification gate run
# first (release is a prerequisite), so the destructive step only happens after a
# tree exists that verified under the runtime interpreter.
install: release
	install -d $(PREFIX)/share $(PREFIX)/bin
	rm -rf $(PREFIX)/share/muse
	cp -a $(DIST) $(PREFIX)/share/muse
	ln -sfn $(PREFIX)/share/muse/muse-tui $(PREFIX)/bin/muse
	@echo "installed: $(PREFIX)/bin/muse -> $(PREFIX)/share/muse/muse-tui"
	@$(PREFIX)/bin/muse --version

clean:
	rm -rf dist
