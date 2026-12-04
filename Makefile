LUA_FILES := $(wildcard $(shell git ls-files -- '*.lua'))
SHELL_FRAGMENT_FILES := sh/aliases.sh sh/exports.sh
SHELL_SCRIPT_FILES := $(filter-out $(SHELL_FRAGMENT_FILES),$(wildcard sh/*.sh)) \
	$(wildcard sh/setup/*.sh)
VERBOSE ?= 0
LUA ?= lua

.PHONY: install update install-workbenches update-workbenches check check-lua check-shell check-python

install:
	@VERBOSE=$(VERBOSE) ./sh/setup/install.sh

update:
	@VERBOSE=$(VERBOSE) ./sh/setup/update.sh

install-workbenches:
	@VERBOSE=$(VERBOSE) ./sh/setup/workbenches.sh install

update-workbenches:
	@VERBOSE=$(VERBOSE) ./sh/setup/workbenches.sh update

check: check-lua check-shell check-python

check-lua:
	@luacheck $(LUA_FILES)
	@stylua --check $(LUA_FILES)
	@$(LUA) tests/rex_navigation.lua

check-shell:
	@bin_shell_files=""; \
	for file in bin/*; do \
		[ -f "$$file" ] || continue; \
		IFS= read -r first_line < "$$file" || continue; \
		case "$$first_line" in \
			'#!/usr/bin/env bash'|'#!/usr/bin/env sh'|'#!/bin/bash'|'#!/bin/sh') \
				bin_shell_files="$$bin_shell_files $$file" ;; \
		esac; \
	done; \
	if [ -n "$(strip $(SHELL_SCRIPT_FILES))$$bin_shell_files" ]; then \
		shellcheck $(SHELL_SCRIPT_FILES) $$bin_shell_files; \
	fi
	@shellcheck -s bash $(SHELL_FRAGMENT_FILES)

check-python:
	@PYTHONPYCACHEPREFIX=/private/tmp/dotfiles-python-cache \
		python3 -m unittest discover -s tests -p 'test_*.py'

format-lua:
	@stylua $(LUA_FILES)
