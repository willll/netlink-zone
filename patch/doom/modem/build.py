#!/usr/bin/env python3
"""Adds modem play to a disc that already has the fix patch v0.3.

Usage: build.py PATCHED.cue OUTPUT_DIR [NUMBER [ZONE LIBRARY]]

NUMBER: two digits, the game's number at the server (91). Needs sh-elf-gcc, in PATH or in the folder $SH_BIN.
ZONE LIBRARY: the disc starts with the XBAND menu. ZONE is NetLink Zone's folder, LIBRARY the folder netlink/h2h/library of
Sega's DTS CD of November 1996.
"""
import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
import ssp_patch as sp  # noqa: E402

BASE = 0x06010000
PLAYERS = 8         # as in doomnet.c
POINTERS = 141      # how many the tables below have in 0.BIN
GAME_MD5 = "2cb4b728d0586732c3f93a37180e3bca"
# pointers in 0.BIN: (address, the routine it must point to now, what replaces it)
HOOKS = [
    (0x06010010, 0x06031ED0, None),            # start of the program
    (0x06026B18, 0x06025C70, "_net_setup"),
    (0x060109E0, 0x060261B0, "_net_sync"),
    (0x0601B830, 0x060261B0, "_net_level"),
    (0x0601134C, 0x06010F38, "_net_new_game"),
    (0x06011444, 0x06010F38, "_net_new_game"),
    (0x06026B38, 0x06010F38, "_net_new_game"),
    (0x0602B148, 0x0602B4AE, "_net_scores"),
    (0x0601FC00, 0x06029AA6, "_net_status"),
    (0x06010A1C, 0x06025F4E, "_net_update"),
    (0x06010A18, 0x060251DE, "_net_pad"),
]
# tables with one entry for each of 2 players: (address, bytes, entry size, their new place)
TABLES = [
    (0x0608938C, 600, 300, "_players"),
    (0x060895F4, 8, 4, "_playeringame"),
    (0x060731BC, 8, 4, "_ticbuttons"),
    (0x0608D2A8, 8, 4, "_oldticbuttons"),
    (0x06073B64, 8, 4, "_vblsinframe"),
    (0x06073C08, 8, 4, "_bt_data"),
    (0x0608937C, 8, 4, "_psprites"),
    (0x06073FE4, 8, 4, "_cursorpos"),
    (0x06072F0C, 8, 4, "_cursorwait"),
    (0x06089D20, 20, 10, "_playerstarts"),
]
# pointers to the entry before the first, for numbers that count from 1
FROM_ONE = {0x06017A84: 0x060895F0, 0x06017A88: 0x06089260, 0x06017BA0: 0x06089D16}
# "mov #1,rN", the last player's number in a loop over the players that skips those who are not there
LAST_PLAYER = [0x06010B42, 0x06010F88, 0x060129A6, 0x0601B55A, 0x0601F482, 0x0601FA6C, 0x0601FD46, 0x0602AF60, 0x0602C486, 0x0602C55E, 0x0602C568]

# "mov #15,r0": how often a player to be born looks for a free start at random. With 8 players most may be taken.
START_TRIES = 0x06010D9E
# The game handles bytes received at the link port, but not line errors, which crash it: at start-up, and when a linked
# console is turned off. The slot of the "byte sent" interrupt, never switched on, gets them: "mov #98,r4", its handler.
SERIAL_VECTOR, SERIAL_HANDLER, SERIAL_RECEIVE = 0x06024FE0, 0x06025048, 0x06024A62


def tool(name):
    return str(Path(os.environ["SH_BIN"], name)) if "SH_BIN" in os.environ else name


def compile_net(folder, number):
    """Return (the bytes to append to 0.BIN, {symbol: address})."""
    elf, binary = folder / "net.elf", folder / "net.bin"
    subprocess.run([tool("sh-elf-gcc"), "-m2", "-mb", "-Os", "-std=gnu11", "-ffreestanding", "-nostdlib", "-Wall",
                    "-fno-toplevel-reorder", f'-DNUMBER="{number}"', "-T", HERE / "doomnet.ld",
                    HERE / "boot.s", HERE / "doomnet.c", "-o", elf, "-lgcc"], check=True)
    subprocess.run([tool("sh-elf-objcopy"), "-O", "binary", "--set-section-flags", ".net=alloc,load,contents",
                    elf, binary], check=True)
    symbols = subprocess.run([tool("sh-elf-nm"), elf], check=True, capture_output=True, text=True).stdout
    return binary.read_bytes(), {name: int(address, 16) for address, _, name in map(str.split, symbols.splitlines())}


def patch_game(game, code, symbols):
    if hashlib.md5(game).hexdigest() != GAME_MD5:
        raise sp.PatchError("0.BIN is not the one of the fix patch v0.3")
    game = bytearray(game)
    for address, old, name in HOOKS:
        at = address - BASE
        assert struct.unpack_from(">I", game, at)[0] == old, hex(address)
        struct.pack_into(">I", game, at, symbols[name] if name else BASE + len(game))
    moved = 0
    for at in range(0, len(game) - 3, 4):
        value = struct.unpack_from(">I", game, at)[0]
        for old, size, entry, name in TABLES:
            if old <= value < old + size or (FROM_ONE.get(BASE + at) == value and value == old - entry):
                struct.pack_into(">I", game, at, value - old + symbols[name])
                moved += 1
    assert moved == POINTERS, moved
    for address in LAST_PLAYER:
        at = address - BASE
        assert game[at] >> 4 == 0xE and game[at + 1] == 1, hex(address)
        game[at + 1] = PLAYERS - 1
    at = START_TRIES - BASE
    assert game[at:at + 2] == b"\xE0\x0F"
    game[at + 1] = 127
    at = SERIAL_VECTOR - BASE
    assert game[at:at + 2] == b"\xE4\x62"
    game[at + 1] = 96
    struct.pack_into(">I", game, SERIAL_HANDLER - BASE, SERIAL_RECEIVE)
    return bytes(game + code)


# XBAND's loader: the address of its modem check, where that is called from, and where its memory ends
LOADER, LOADER_CHECK, LOADER_CALL, LOADER_END = 0x00280000, 0x002801EC, 0x002801D4, 0x0028B410


def compile_at(source, at):
    """Return (machine code of the C file, address of its _start) for the address at."""
    with tempfile.TemporaryDirectory() as folder:
        elf, binary = Path(folder, "code.elf"), Path(folder, "code.bin")
        subprocess.run([tool("sh-elf-gcc"), "-m2", "-mb", "-Os", "-std=gnu11", "-ffreestanding", "-nostdlib", "-Wall",
                        "-fno-toplevel-reorder", f"-Wl,-Ttext={at:#x}", HERE / source, "-o", elf], check=True)
        subprocess.run([tool("sh-elf-objcopy"), "-O", "binary", "-j", ".text", elf, binary], check=True)
        symbols = subprocess.run([tool("sh-elf-nm"), elf], check=True, capture_output=True, text=True).stdout
        start = next(int(line.split()[0], 16) for line in symbols.splitlines() if line.split()[-1] in ("_start", "__start"))
        return binary.read_bytes(), start


def patch_loader(loader):
    """The loader with a real check for a modem."""
    code, start = compile_at("xband_check.c", LOADER_END)
    loader = bytearray(loader.ljust(LOADER_END - LOADER, b"\0") + code)
    at = LOADER_CALL - LOADER
    assert struct.unpack_from(">I", loader, at)[0] == LOADER_CHECK and len(loader) <= 0x10000
    struct.pack_into(">I", loader, at, start)
    return bytes(loader)


def to_lobby(program, texts):
    """XBAND.BIN and DRAMDB.BIN with Challenge calling Doom's lobby, and starting Doom once connected."""
    base = 0x06006000
    # The zone's patch: its look for RING, its answer to that, the pointers to both, and how long it waits, in 1/60 s.
    look, answer, look_at, answer_at, wait_at = 0x06096780, 0x0602A3FC, 0x06028AB0, 0x06028AB4, 0x0602A3D6
    high = 0x0602A498                        # from answer up to here nothing is reached any more
    word = lambda at: struct.unpack_from(">I", program, at - base)[0]
    assert word(look_at) == look and word(answer_at) == answer and program[wait_at - base:wait_at - base + 2] == b"\x70\x80"
    uses = [at for at in range(base, base + len(program) - 3, 2) if answer <= word(at) < high]
    # the pointer, the call to a number after "mp", and in the look and the answer themselves
    assert uses == [answer_at, 0x06029FC0, 0x0602A424, 0x060967D4], [hex(at) for at in uses]
    code, start = compile_at("xband_lobby.c", answer)
    assert len(code) <= high - answer, len(code)
    program = bytearray(program)
    program[answer - base:answer - base + len(code)] = code
    # XBAND does not notice NO CARRIER: after 90 seconds the player can try again (the bridge gives up after 65)
    struct.pack_into(">H", program, wait_at - base, 90 * 60)
    struct.pack_into(">I", program, look_at - base, start)
    old = b"\0Are you sure you want to register with XBAND? ^2\0"
    assert texts.count(old) == 1
    return bytes(program), texts.replace(old, b"\0Go to the Doom lobby?".ljust(len(old), b"\0"))


def xband_files(zone, library, number, ip):
    """Return ({name: content} for the disc's root folder, {folder: {name: content}} for XBAND's own)."""
    sys.path.insert(0, str(Path(zone, "patch", "disc")))
    import xband
    theirs = xband.read_library(library)
    read = lambda name: Path(library, name).read_bytes()
    name16 = lambda *names: b"".join(n.encode().ljust(16, b"\0") for n in names)
    boot = read("ip.bin")
    root = {
        "0": patch_loader(theirs["loader.bin"]),
        "FLD_KNL.BIN": read("fld_knl.bin"),
        "XBMAP.BIN": struct.pack(">I", 1) + name16("DOOM", "DOOMINFO", "GAMEINFO.BIN") + bytes(16),
        "DOOMIP.BIN": ip[:0x1800],
        # XBAND's start-up block, with Doom's name and regions
        "ip.bin": (ip[:0xE0] + boot[0xE0:0x100] + ip[0x100:0xF00] + boot[0xEE0:0xF00]).ljust(16 * sp.DATA, b"\0"),
    }
    info = struct.pack(">II", 0x00010000 + int(number), 1) + b"DOOM".ljust(64, b"\0") + b"FIX PATCH, 2-8 PLAYERS".ljust(128, b"\0")
    program, texts = to_lobby(xband.patch_program(theirs["xband.bin"]), xband.patch_modem_texts(theirs["dramdb.bin"], number))
    folders = {
        "XBAND": {"XBAND.BIN": program, "DRAMDB.BIN": texts, "XBAND.DAT": theirs["xband.dat"]},
        "DOOMINFO": {"GAMEINFO.BIN": info + name16("DOOMIP.BIN", "XBLIBNET.BIN", "XBLIBNET.BIN") + bytes(40),
                     "XBLIBNET.BIN": theirs["xblibus.bin"]},
        "DOOM": {},
    }
    return root, folders


def pack_folders(folders):
    """All folders as one file: a sector for each folder's list, then the files. write_folders() fills in the lists."""
    files = [data for folder in folders.values() for data in folder.values()]
    return bytes(sp.DATA * len(folders)) + b"".join(d + bytes(-len(d) % sp.DATA) for d in files)


def write_folders(path, folders):
    """Makes the packed file on the disc image the folders it holds; DOOM lists the game's own files a second time."""
    with open(path, "r+b") as f:
        image = bytearray(f.read(33000 * sp.RAW))
        pvd = sp.read_data(image, 16, sp.DATA)
        lba, size = (sp.get_both(pvd, 156 + o) for o in (2, 10))
        root = sp.parse_directory(sp.read_data(image, lba, size))
        here = {}

        def add(records, name, at, length, folder=False):
            record = sp.add_record(records, name)
            if folder:
                full = name.encode() + bytes(1 - len(name) % 2)
                record[32:] = bytes([len(name)]) + full + bytes(record[33 + record[32] + 1 - record[32] % 2:])
                record[0], record[25] = len(record), 2
            sp.set_both(record, 2, at)
            sp.set_both(record, 10, length)

        packed = sp.find(root, "XBAND")
        start = sp.get_both(packed, 2)
        root.remove(packed)
        ours = {"0", "FLD_KNL.BIN", "XBMAP.BIN", "DOOMIP.BIN"}
        game = [bytearray(r) for r in root if sp.plain_name(r) not in ours]
        at = start + len(folders)
        for n, (folder, files) in enumerate(folders.items()):
            records = here[start + n] = game if folder == "DOOM" else [bytearray(r) for r in root[:2]] + [bytearray(sp.find(root, "0.BIN"))]
            sp.set_both(records[0], 2, start + n)
            for name, data in files.items():
                add(records, name, at, len(data))
                at += sp.sectors(len(data))
            if folder != "DOOM":
                records.remove(sp.find(records, "0.BIN"))   # was there only as add_record's model
            add(root, folder, start + n, sp.DATA, True)
        here[lba] = root
        for at, records in here.items():
            sp.write_data(image, at, sp.pack_directory(records, sp.DATA))
        f.seek(0)
        f.write(image)


def main(cue, out, number="91", zone=None, library=None):
    if len(number) != 2 or not number.isdigit():
        raise sp.PatchError("the number must be two digits")
    cue = Path(cue)
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        code, symbols = compile_net(folder, number)
        first = next(line for line in cue.read_text("utf-8", "surrogateescape").splitlines() if "FILE" in line)
        with open(cue.parent / first.split('"')[1], "rb") as f:
            image = f.read(1000 * sp.RAW)
        root = sp.parse_directory(sp.read_data(image, *(sp.get_both(sp.read_data(image, 16, 2048), 156 + o) for o in (2, 10))))
        record = sp.find(root, "0.BIN")
        game = patch_game(sp.read_data(image, sp.get_both(record, 2), sp.get_both(record, 10)), code, symbols)
        root, folders = {}, {}
        if zone:
            root, folders = xband_files(zone, library, number, sp.read_data(image, 0, 16 * sp.DATA))
            root["XBAND"] = pack_folders(folders)
        with zipfile.ZipFile(folder / "net.SSP", "w") as z:
            for name, data in {"0.BIN": game, **root}.items():
                z.writestr(name if name == "ip.bin" else name + "._NEW", data)
        sp.patch_image(cue, folder / "net.SSP", out)
        if zone:
            # shortcut: the path table does not list the new folders, no Saturn program reads it; a PC may need it
            write_folders(Path(out, first.split('"')[1]), folders)
    print(f"Network code: {len(code)} bytes, at {symbols['_net_start']:#x}-{symbols['_net_end']:#x}")
    return symbols


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4, 6):
        sys.exit(__doc__)
    try:
        main(*sys.argv[1:])
    except (sp.PatchError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Error: {error}")
