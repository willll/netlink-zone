# What runs on the Saturn: the program that the lobby's Wait and Dial links send, and patched SegaNet discs.
#   make                       build saturn_wait/saturn_wait.bin (needs an SH-2 compiler)
#   make check                 build it again and compare with the one in the repository
#   make disc IN=.. LIBRARY=.. OUT=.. GAME=83
#   make test
CROSS ?= sh2eb-elf-
PYTHON ?= python3
CFLAGS = -m2 -mb -Os -Wall -ffreestanding -fno-builtin -nostdlib -fno-toplevel-reorder
SRC = saturn_wait/saturn_wait.c saturn_wait/saturn_wait.ld
.PHONY: all check disc test clean

all: saturn_wait/saturn_wait.bin

saturn_wait/saturn_wait.bin: build/saturn_wait.bin
	cp $< $@

build/saturn_wait.bin: $(SRC)
	mkdir -p build
	$(CROSS)gcc $(CFLAGS) -T saturn_wait/saturn_wait.ld -Wl,--no-warn-rwx-segments -o build/saturn_wait.elf saturn_wait/saturn_wait.c
	$(CROSS)objcopy -O binary build/saturn_wait.elf $@

check: build/saturn_wait.bin
	cmp $< saturn_wait/saturn_wait.bin && echo "same as in the repository"

disc:
	@test -n "$(IN)" -a -n "$(LIBRARY)" -a -n "$(OUT)" -a -n "$(GAME)" || { echo "needs IN, LIBRARY, OUT and GAME: see README.md"; exit 1; }
	$(PYTHON) disc/patch_disc.py "$(IN)" "$(LIBRARY)" "$(OUT)" "$(GAME)"

test:
	cd disc && $(PYTHON) -m unittest

clean:
	rm -rf build
