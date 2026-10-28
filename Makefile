# Obsidian Surveillance -- Phase 0 reference implementation
# Standard library only; no install step, no network.

PY ?= python3

.PHONY: help test validate rules replay demo calibrate store seed-demo report triage ingest ingest-demo serve clean

help:
	@echo "make test      run the behavioural test suite"
	@echo "make validate  check the rule and site configuration for dead / unsafe rules"
	@echo "make rules     list the rules in force, with legal basis and notes"
	@echo "make replay    run the demo scenario through the engine"
	@echo "make store     replay into a SQLite event store and verify its audit chain"
	@echo "make calibrate solve the example camera calibration"
	@echo "make seed-demo seed a SYNTHETIC pilot week into out/pilot.db"
	@echo "make report    write out/report.md from the pilot store"
	@echo "make triage    export dismissals to out/triage/ (routed annotation queue)"
	@echo "make ingest    validate the shipped observation-stream sample"
	@echo "make ingest-demo  generate a full stream and run it through the engine"
	@echo "make demo      regenerate demo/index.html"
	@echo "make serve     serve demo/ at http://0.0.0.0:8000"

test:
	$(PY) -m unittest discover -s tests -v

validate:
	$(PY) tools/obsidian.py validate

rules:
	$(PY) tools/obsidian.py rules

replay:
	$(PY) tools/obsidian.py replay

demo:
	$(PY) tools/build_demo.py

calibrate:
	$(PY) tools/calibrate.py config/cameras/calibration-example.csv

STORE ?= out/pilot.db

store:
	$(PY) tools/obsidian.py replay --store out/events.db
	$(PY) tools/obsidian.py store out/events.db

seed-demo:
	$(PY) tools/seed_pilot.py $(STORE)

report: $(STORE)
	$(PY) tools/report.py $(STORE) --out out/report.md

ingest:
	$(PY) tools/ingest.py validate examples/observations-sample.jsonl

ingest-demo:
	$(PY) tools/ingest.py sample --frames 0 --out out/observations.jsonl
	$(PY) tools/ingest.py run out/observations.jsonl --store out/ingest.db

triage: $(STORE)
	$(PY) tools/triage.py $(STORE) export --out out/triage

$(STORE):
	@echo "no store at $(STORE) -- run 'make seed-demo' first (synthetic data)"
	@exit 2

serve:
	$(PY) -m http.server 8000 --bind 0.0.0.0 --directory demo

clean:
	rm -rf __pycache__ engine/__pycache__ tests/__pycache__ tools/__pycache__ out
