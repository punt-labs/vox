.PHONY: help test test-e2e test-call-e2e verify-call lint type docs check check-oo update-oo check-coupling update-coupling check-suppressions update-suppressions check-layers update-layers check-design check-design-rings design-rings check-goal check-comments check-docstrings build-api-docs report format build install clean depot metrics coverage coverage-compare prfaq clean-tex zspec zspec-test

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

PYTEST_WORKERS ?= 4
export PYTEST_WORKERS

test: ## Run the default tier in parallel
	uv run pytest -n $(PYTEST_WORKERS)

.PHONY: native-lock native-deps test-native test-native-hosts
native-lock: ## Refresh the native client lockfile intentionally
	npm --prefix native install --package-lock-only --ignore-scripts --no-audit --no-fund

native-deps: ## Prepare local marker oracle and locked native dependencies
	uv run --locked python --version
	npm --prefix native ci --ignore-scripts --no-audit --no-fund

test-native: ## Type-check and exercise native status against private peers
	npm --prefix native test

test-native-hosts: test-native ## Exercise installed hosts in disposable macOS sandboxes
	node --test native/test/hosts.mjs

.PHONY: test-push test-changed hooks
test-push: ## Run all local credential-free tiers in parallel
	uv run pytest -n $(PYTEST_WORKERS) -m "not integration and not sdk and not e2e and not roundtrip and not quarantine"

test-changed: ## Run default-tier tests importing staged Python modules (or REF)
	uv run python tools/test_changed.py $(if $(REF),--ref "$(REF)")

hooks: ## Install the repository's local quality gates
	git config core.hooksPath .githooks

.PHONY: test-playback-capture test-playback-capture-live
test-playback-capture: ## Real daemon to PulseAudio monitor to Whisper
	uv run --group roundtrip pytest tests/roundtrip/test_playback_capture.py -m "playback and not integration" -s --log-cli-level=INFO

test-playback-capture-live: ## Credentialed daemon playback capture
	uv run --group roundtrip pytest tests/roundtrip/test_playback_capture.py -m "playback and integration" -s --log-cli-level=INFO

.PHONY: test-roundtrip test-roundtrip-live test-roundtrip-auth test-roundtrip-say
.PHONY: test-agent test-levels test-levels-live
test-roundtrip: ## Offline real espeak-ng to CPU Whisper intelligibility check
	uv run --group roundtrip pytest tests/roundtrip -m "roundtrip and not integration and not agent and not quarantine" -s --log-cli-level=INFO

test-roundtrip-live: ## Credentialed TTS to Scribe/Whisper matrix
	uv run --group roundtrip pytest tests/roundtrip/test_live.py -m "roundtrip and integration and not quarantine" -s --log-cli-level=INFO

test-roundtrip-auth: ## Live cloud credential rejection (no valid keys needed)
	uv run --group roundtrip pytest tests/roundtrip/test_live_auth.py -m "integration and not quarantine"

test-roundtrip-say: ## Real macOS Say to CPU Whisper intelligibility check
	uv run --group roundtrip pytest tests/roundtrip/test_say_roundtrip.py -m "roundtrip and integration and not quarantine" -s --log-cli-level=INFO

test-agent: ## Headless Claude Code to vox plugin to CPU Whisper
	uv run --group roundtrip pytest tests/roundtrip -m "agent and not quarantine" -s --log-cli-level=INFO

test-levels: ## Chime and synthetic-track loudness, silence, track-change checks (ffmpeg, mpv)
	uv run pytest tests/levels -m "levels and not integration" -s --log-cli-level=INFO

test-levels-live: ## Live ElevenLabs music loudness, silence, track change, chime headroom
	uv run pytest tests/levels -m "levels and integration" -s --log-cli-level=INFO

test-e2e: ## Packaging e2e -- drive the INSTALLED `vox` binary and `vox mcp` server (run `make install` first)
	uv run pytest tests/e2e -v -m "e2e and not quarantine"

verify-call: ## Place a real scripted call through the installed voxd and judge it (spends credits, plays audio)
	uv run python tools/verify_call.py

test-call-e2e: ## Voice-call e2e -- a real voxd against a fake ElevenLabs agent on loopback, no credentials
	uv run pytest tests/e2e_call -m call_e2e -q

lint: check-comments check-docstrings ## Lint and format check (Python + shell)
	uv run ruff check .
	uv run ruff format --check .
	shellcheck -x plugin/hooks/*.sh scripts/*.sh install.sh .githooks/pre-commit .githooks/pre-push
	bash scripts/check-plugin-surface.sh
	uv run python scripts/check-logging-sources.py

check-comments: ## Reject commented-out code and tracker references in Python prose
	uv run ruff check --select ERA001 .
	uv run python tools/check_python_docs.py comments src tests tools scripts

check-docstrings: ## Check public Python docstrings and documented argument names
	uv run ruff check --select D,D401 --ignore D105,D107,D417 src/
	uv run python tools/check_python_docs.py docstrings src/

build-api-docs: ## Build and verify the generated Python API reference
	uv run --group docs mkdocs build --strict
	uv run python tools/check_python_docs.py api .tmp/api-site/objects.inv

type: ## Type check with mypy and pyright
	uv run mypy src/ tests/
	uv run mypy tools/
	uv run mypy scripts/
	uv run pyright src/ tests/ tools/ scripts/

# Keep this pin equal to the cli2 version bundled by the markdownlint-cli2-action
# tag in .github/workflows/docs.yml.
MARKDOWNLINT_CLI := markdownlint-cli2@0.24.0

docs: ## Lint markdown files (matches CI docs job)
	npx --yes $(MARKDOWNLINT_CLI) "**/*.md"

# Base-comparison flags injected by CI (e.g. --base-ref <merge-base> --require-base).
# Empty locally, where the tools default base to `git merge-base origin/main HEAD`.
OO_BASE ?=
COUPLING_BASE ?=
SUPPRESSION_BASE ?=
LAYERS_BASE ?=
DESIGN_BASE ?= --base-ref origin/main
# A plain assignment: an environment variable cannot weaken the gate to `diff`;
# only a command-line `make check-design DESIGN_VERB=diff` can.
DESIGN_VERB = check
# A TOML file whose layer table check-design uses instead of the configured
# one.  CI sets it to the base commit's pyproject.toml for a pull request
# labelled `layers-policy-change`: a reviewed policy change would otherwise turn
# imports already on main into layer-import findings, which check-layers guards.
# The swap replaces the whole layer table, so every design rule that depends on
# it is judged under the base table, not the PR's; check-goal, with zero
# headroom, is the backstop.  A plain assignment, so only the command line or
# the CI step can set it.
DESIGN_LAYERS =
# The four rings across components in oo-ratchet's fixed form.  The per-cell
# tables in pyproject.toml turn off the domain-io and thick-entry checks; this
# table keeps them.
RINGS = .punt-labs/oo-ratchet/rings.toml
GOAL_BASE ?=

check: lint type docs build-api-docs test check-oo check-coupling check-suppressions check-layers check-design check-design-rings check-goal ## Run all quality gates

.PHONY: handoff-runtime handoff-runtime-npm-cache
handoff-runtime: ## Install the pinned offline runtime for Ethos handoff checks
	./scripts/install-handoff-runtime.sh

handoff-runtime-npm-cache:
	npx --yes --package=$(MARKDOWNLINT_CLI) -- node --version

check-oo: ## OO ratchet — must improve over baseline, never regress
	uv run oo-ratchet oo check src/punt_vox/ $(OO_BASE)

update-oo: ## Update OO baseline after improvements (stage .punt-labs/oo-ratchet/oo-baseline.json and .punt-labs/oo-ratchet/oo-audit.jsonl)
	uv run oo-ratchet oo update src/punt_vox/ $(OO_BASE)

check-coupling: ## Coupling ratchet — merge-base scoped, must not regress
	uv run oo-ratchet coupling check src/punt_vox/ $(COUPLING_BASE)

update-coupling: ## Update coupling baseline (stage .punt-labs/oo-ratchet/coupling-baseline.json and .punt-labs/oo-ratchet/coupling-audit.jsonl)
	uv run oo-ratchet coupling update src/punt_vox/ $(COUPLING_BASE)

check-suppressions: ## Suppression ratchet — base-commit scoped, count must not increase
	uv run oo-ratchet suppressions check src/punt_vox/ $(SUPPRESSION_BASE)

update-suppressions: ## Update suppression baseline
	uv run oo-ratchet suppressions update src/punt_vox/

check-layers: ## Layers ratchet — forbidden imports may only shrink (merge-base scoped via LAYERS_BASE)
	uv run oo-ratchet layers check src/punt_vox/ $(LAYERS_BASE)

update-layers: ## Update the layers baseline after removing a forbidden import (stage .punt-labs/oo-ratchet/layers-baseline.json and .punt-labs/oo-ratchet/layers-audit.jsonl)
	uv run oo-ratchet layers update src/punt_vox/

check-design: ## Design gate — a change may not add a gate-capable finding (DESIGN_VERB=diff only reports)
	uv run oo-ratchet design $(DESIGN_VERB) src/punt_vox/ $(DESIGN_BASE) $(if $(DESIGN_LAYERS),--layers "$(DESIGN_LAYERS)")

check-design-rings: ## Design gate on the four-ring table — thick-entry and the other ring rules stay gated
	uv run oo-ratchet design check src/punt_vox/ $(DESIGN_BASE) --layers $(RINGS)

design-rings: ## Report the four-ring findings (domain-io, thick-entry); never part of check
	uv run oo-ratchet design list src/punt_vox/ --layers $(RINGS)

check-goal: ## Goal targets — each check at or under its allowance; warns when a change loosened one
	uv run oo-ratchet goal show src/punt_vox/ $(GOAL_BASE)

report: ## Full diagnostics (OO score + all checks, no fail-fast)
	-uv run oo-ratchet oo show src/punt_vox/ --per-file
	-uv run oo-ratchet design list src/punt_vox/
	-uv run mypy src/ tests/
	-uv run ruff format --check src/ tests/
	-uv run ruff check --preview --select PLR6301,PLR0913,UP035,UP040,UP007,N,I,SIM,PLC1901,S101 src/ tests/
	-uv run pyright src/ tests/
	-shellcheck -x plugin/hooks/*.sh scripts/*.sh install.sh
	-bash scripts/check-plugin-surface.sh
	-uv run pytest
	@echo "Report complete."

format: ## Auto-format code
	uv run ruff format .
	uv run ruff check --fix .

build: ## Build wheel and sdist
	rm -rf dist/
	uv build
	uvx twine check dist/*

install: build ## Build and install locally
	# The [call] extra (sounddevice, PortAudio) must ship in every standard
	# install -- a bare `uv tool install dist/*.whl` silently produces a
	# `vox` binary without the microphone capture dependency.
	# `dist/*.whl[call]` as one unquoted token does NOT
	# work: the shell's glob engine treats the trailing `[call]` as part of
	# the pathname pattern (a bracket expression), which matches no real
	# file and the whole thing fails to expand. The glob is expanded first,
	# in isolation, via command substitution; the extra is appended to the
	# already-expanded literal path.
	# The wheel asks for a range of punt-lux versions; --with holds uv to the
	# version or commit in uv.lock, the one the tests ran with.
	lux="$$(uv run --no-project python tools/locked_requirement.py punt-lux)" && \
		uv tool install --force --with "$$lux" "$$(echo dist/*.whl)[call]"

clean: ## Remove build artifacts
	rm -rf dist/ .tmp/

DEPOT := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))../.depot

depot: build ## Build and copy wheel to local depot
	@mkdir -p $(DEPOT)
	@cp dist/*.whl $(DEPOT)/
	@echo "depot: $$(ls dist/*.whl | xargs -n1 basename) -> $(DEPOT)/"

metrics: ## Run ABC complexity metrics on src/
	uv run python tools/run_metrics.py

coverage: install ## Measure line and branch coverage across all credential-free tiers
	uv run python tools/run_coverage.py

COVERAGE_BASE ?=

coverage-compare: ## Publish coverage and enforce the 95% line and branch floor
	uv run python tools/compare_coverage.py coverage.json $(if $(COVERAGE_BASE),--base "$(COVERAGE_BASE)")

# LaTeX intermediate files to remove after compilation
LATEX_ARTIFACTS = *.aux *.log *.out *.bbl *.bcf *.blg *.run.xml *.fls \
                  *.fdb_latexmk *.synctex.gz *.toc

TEX_FILES = prfaq.tex

prfaq: ## Compile .tex to .pdf and clean artifacts
	@for f in $(TEX_FILES); do \
	  echo "Compiling $$f ..."; \
	  dir=$$(dirname "$$f"); base=$$(basename "$$f" .tex); \
	  pdflatex -interaction=nonstopmode -output-directory="$$dir" "$$f" > /dev/null 2>&1; \
	  if [ -f "$$dir/$$base.bib" ] && command -v biber > /dev/null 2>&1; then \
	    (cd "$$dir" && biber "$$base") > /dev/null 2>&1 || true; \
	    pdflatex -interaction=nonstopmode -output-directory="$$dir" "$$f" > /dev/null 2>&1; \
	  fi; \
	  pdflatex -interaction=nonstopmode -output-directory="$$dir" "$$f" > /dev/null 2>&1; \
	  if [ -f "$$dir/$$base.pdf" ]; then \
	    echo "  $$dir/$$base.pdf"; \
	  else \
	    echo "Error: $$f failed to compile" >&2; exit 1; \
	  fi; \
	done
	@rm -f $(LATEX_ARTIFACTS)

clean-tex: ## Remove LaTeX intermediate files
	@rm -f $(LATEX_ARTIFACTS)

# Z specification targets. On demand only: ProB model checking is slow, so it is
# a one-off run by hand (make zspec-test) and never part of make check, CI or a
# hook. tests/test_model_check_on_demand.py holds that line.
PROBCLI ?= $(HOME)/Applications/ProB/probcli
ZSPEC = docs/z-spec/vox-notify.tex

zspec: ## Type-check and compile Z spec
	fuzz -t $(ZSPEC)
	cd docs/z-spec && pdflatex -interaction=nonstopmode vox-notify.tex > vox-notify.log 2>&1
	cd docs/z-spec && pdflatex -interaction=nonstopmode vox-notify.tex >> vox-notify.log 2>&1
	@if [ -f docs/z-spec/vox-notify.pdf ]; then \
		echo "  docs/z-spec/vox-notify.pdf"; \
	else \
		echo "Error: docs/z-spec/vox-notify.pdf was not produced; see docs/z-spec/vox-notify.log for details." >&2; \
		exit 1; \
	fi

zspec-test: zspec ## Animate and model-check Z spec with ProB
	@if [ ! -x "$$(command -v probcli 2>/dev/null || echo "$(PROBCLI)")" ] && [ ! -x "$(PROBCLI)" ]; then \
		echo "Error: probcli not found. Set PROBCLI or install ProB." >&2; \
		exit 1; \
	fi
	$(PROBCLI) $(ZSPEC) -init
	$(PROBCLI) $(ZSPEC) -animate 20
	$(PROBCLI) $(ZSPEC) -cbc_assertions
	$(PROBCLI) $(ZSPEC) -cbc_deadlock
	$(PROBCLI) $(ZSPEC) -model_check \
		-p DEFAULT_SETSIZE 2 \
		-p MAX_INITIALISATIONS 100 \
		-p MAX_OPERATIONS 1000 \
		-p TIME_OUT 30000
