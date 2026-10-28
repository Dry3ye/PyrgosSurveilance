# Obsidian Surveillance -- Phase 0 reference implementation
# Standard library only; no install step, no network.

PY ?= python3

.PHONY: help test validate rules replay demo calibrate store serve clean

help:
	@echo "make test      run the behavioural test suite"
	@echo "make validate  check the rule and site configuration for dead / unsafe rules"
	@echo "make rules     list the rules in force, with legal basis and notes"
	@echo "make replay    run the demo scenario through the engine"
	@echo "make store     replay into a SQLite event store and verify its audit chain"
	@echo "make calibrate solve the example camera calibration"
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

store:
	$(PY) tools/obsidian.py replay --store out/events.db
	$(PY) tools/obsidian.py store out/events.db

serve:
	$(PY) -m http.server 8000 --bind 0.0.0.0 --directory demo

clean:
	rm -rf __pycache__ engine/__pycache__ tests/__pycache__ tools/__pycache__ out
