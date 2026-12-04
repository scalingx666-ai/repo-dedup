.PHONY: test eval build
test:
	python3 tests/test_smoke.py && python3 tests/test_pipeline.py
eval:
	python3 eval.py --n 400
build:
	python3 build_hybrid.py
