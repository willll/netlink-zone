# make help
PYTHON ?= python3
TESTS = test-zone test-emulator test-patch test-doom
.PHONY: help run test $(TESTS) patch docs clean

help:
	@echo "make run ARGS='--ip 192.168.1.50 --http-port 8080'   start the zone"
	@echo "make -j test                                         all tests, side by side"
	@echo "make patch                                           the Saturn program; discs: see patch/README.md"
	@echo "make docs                                            code documentation, into build/docs/html"

run:
	$(PYTHON) netlink_zone.py $(ARGS)

test: $(TESTS)

test-zone:
	$(PYTHON) -m unittest test_netlink_zone

test-emulator:  # uses TCP 65432 and UDP 20001-20002: fails while an emulator waits for a call
	$(PYTHON) -m unittest test_emulator_modem

test-patch:
	$(MAKE) -C patch test

test-doom:  # needs genisoimage
	cd patch/doom/tools && $(PYTHON) test_ssp_patch.py

patch:
	$(MAKE) -C patch

docs:
	mkdir -p build
	doxygen Doxyfile
	@echo "open build/docs/html/index.html"

clean:
	rm -rf build
	$(MAKE) -C patch clean
