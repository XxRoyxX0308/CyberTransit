# CyberTransit convenience targets.
# On Windows, run the equivalent `python -m cybertransit.cli ...` commands directly.

.PHONY: install lab serve serve-defended replay board verify test snapshot clean

install:
	pip install -r requirements.txt

lab:
	python -m cybertransit.cli lab

serve:
	python -m cybertransit.cli serve

serve-defended:
	python -m cybertransit.cli serve --defended

replay:
	python -m cybertransit.cli replay

board:
	python -m cybertransit.cli board

verify:
	python -m cybertransit.cli verify

test:
	pytest

snapshot:
	python scripts/generate_snapshot.py

fetch:
	python scripts/fetch_snapshot.py

clean:
	rm -f security.log
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
