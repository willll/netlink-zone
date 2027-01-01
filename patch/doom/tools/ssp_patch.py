#!/usr/bin/env python3
"""Apply a Sega Saturn Patcher .SSP file to a raw CUE/BIN image.

Usage: ssp_patch.py GAME.cue PATCH.SSP OUTPUT_DIR

The source image is only read. OUTPUT_DIR must not exist yet.
"""
import bz2
import hashlib
import re
import shutil
import struct
import sys
import zipfile
from pathlib import Path

RAW, DATA = 2352, 2048
SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


class PatchError(Exception):
    pass


# --- CD-ROM Mode 1 sectors (EDC/ECC as in ECMA-130) ---

ECC_F, ECC_B, EDC = [0] * 256, [0] * 256, []
for i in range(256):
    j = (i << 1) ^ (0x11D if i & 0x80 else 0)
    ECC_F[i] = j
    ECC_B[i ^ j] = i
    for _ in range(8):
        i = (i >> 1) ^ (0xD8018001 if i & 1 else 0)
    EDC.append(i)


def add_ecc(sector, majors, minors, major_mult, minor_inc, dest):
    size = majors * minors
    for major in range(majors):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minors):
            value = sector[12 + index]
            index = (index + minor_inc) % size
            a = ECC_F[a ^ value]
            b ^= value
        a = ECC_B[ECC_F[a] ^ b]
        sector[dest + major] = a
        sector[dest + major + majors] = a ^ b


def header(lba, mode):
    minutes, rest = divmod(lba + 150, 75 * 60)
    return SYNC + bytes(int(str(v), 16) for v in (minutes, rest // 75, rest % 75)) + bytes([mode])


def encode_sector(lba, data):
    sector = bytearray(header(lba, 1) + data.ljust(DATA, b"\0"))
    edc = 0
    for value in sector:
        edc = (edc >> 8) ^ EDC[(edc ^ value) & 0xFF]
    sector += struct.pack("<I", edc) + bytes(284)
    add_ecc(sector, 86, 24, 2, 86, 0x81C)
    add_ecc(sector, 52, 43, 86, 88, 0x8C8)
    return sector


def sectors(size):
    return (size + DATA - 1) // DATA


def read_data(image, lba, size):
    end = lba + sectors(size)
    if end * RAW > len(image):
        raise PatchError(f"file at sector {lba} runs past the end of the image")
    return b"".join(image[s * RAW + 16:s * RAW + 16 + DATA] for s in range(lba, end))[:size]


def write_data(image, lba, data):
    for n in range(sectors(len(data))):
        image[(lba + n) * RAW:(lba + n + 1) * RAW] = encode_sector(lba + n, data[n * DATA:(n + 1) * DATA])


# --- ISO9660 directories: each record is kept as raw bytes, so unknown fields survive ---

def get_both(buf, offset):
    return struct.unpack_from("<I", buf, offset)[0]


def set_both(buf, offset, value):
    struct.pack_into("<I", buf, offset, value)
    struct.pack_into(">I", buf, offset + 4, value)


def record_name(record):
    return record[33:33 + record[32]].decode("latin-1")


def plain_name(record):
    return record_name(record).split(";")[0].rstrip(".")  # "CDDA2.;1" -> "CDDA2"


def sort_key(name):
    base, _, ext = name.split(";")[0].partition(".")
    return base, ext


def parse_directory(data):
    records, pos = [], 0
    while pos < len(data):
        length = data[pos]
        if length == 0:  # records never cross a sector: skip to the next one
            pos = (pos // DATA + 1) * DATA
            continue
        records.append(bytearray(data[pos:pos + length]))
        pos += length
    return records


def pack_directory(records, size):
    out = bytearray()
    for record in records:
        if len(out) % DATA + len(record) >= DATA:  # like Sega's tools, never fill a sector completely
            out += bytes(-len(out) % DATA)
        out += record
    # shortcut: directories cannot grow past their sectors, relocate them if a patch ever needs it
    if len(out) > size:
        raise PatchError("a directory is too full for the new files")
    return bytes(out.ljust(size, b"\0"))


def read_tree(image, record, prefix=""):
    """Return {directory prefix: (lba, size, records)}, e.g. prefix 'SCRS\\'."""
    lba, size = get_both(record, 2), get_both(record, 10)
    records = parse_directory(read_data(image, lba, size))
    tree = {prefix: (lba, size, records)}
    for child in records[2:]:
        if child[25] & 2:
            tree.update(read_tree(image, child, prefix + record_name(child) + "\\"))
    return tree


def find(records, name):
    for record in records[2:]:
        if not record[25] & 2 and plain_name(record) == name:
            return record
    return None


def add_record(records, name):
    template = next((r for r in records[2:] if not r[25] & 2), None)
    if template is None:
        raise PatchError(f"no file to use as a model for {name}")
    old_name = record_name(template)
    system_use = template[33 + len(old_name) + (len(old_name) + 1) % 2:]
    full = (name + (";1" if ";" in old_name else "")).encode("ascii")
    record = template[:32] + bytes([len(full)]) + full + bytes((len(full) + 1) % 2) + system_use
    record += bytes(len(record) % 2)
    record[0] = len(record)
    position = next((i for i, r in enumerate(records) if i > 1 and sort_key(record_name(r)) > sort_key(name)),
                    len(records))
    records.insert(position, record)
    return record


# --- SSP contents ---

def bspatch(old, patch):
    def number(buf, pos):
        value = int.from_bytes(buf[pos:pos + 8], "little")
        return -(value & (1 << 63) - 1) if value >> 63 else value

    if patch[:8] != b"BSDIFF40":
        raise PatchError("unknown diff format")
    control_len, diff_len, new_size = (number(patch, p) for p in (8, 16, 24))
    control = bz2.decompress(patch[32:32 + control_len])
    diff = bz2.decompress(patch[32 + control_len:32 + control_len + diff_len])
    extra = bz2.decompress(patch[32 + control_len + diff_len:])
    new, old_pos, diff_pos, extra_pos = bytearray(), 0, 0, 0
    for pos in range(0, len(control), 24):
        add, copy, seek = (number(control, pos + o) for o in (0, 8, 16))
        if add < 0 or copy < 0 or old_pos < 0 or old_pos + add > len(old):
            raise PatchError("diff does not match the original file")
        new += bytes((a + b) & 0xFF for a, b in zip(old[old_pos:old_pos + add], diff[diff_pos:diff_pos + add]))
        new += extra[extra_pos:extra_pos + copy]
        old_pos += add + seek
        diff_pos += add
        extra_pos += copy
    if len(new) != new_size:
        raise PatchError("diff produced a file of the wrong size")
    return bytes(new)


def read_ssp(path):
    with zipfile.ZipFile(path) as archive:
        return {name.replace("/", "\\"): archive.read(name) for name in archive.namelist()}


def patch_track(image, track_len, ssp):
    """Patch the data track at the start of image in place. Return the number of sectors it grew by."""
    pvd = bytearray(read_data(image, 16, DATA))
    if image[15] != 1 or pvd[:6] != b"\x01CD001":
        raise PatchError("track 1 is not a raw MODE1/2352 ISO9660 track")
    if encode_sector(16, pvd) != image[16 * RAW:17 * RAW]:
        raise PatchError("sector 16 has bad error correction data: not a clean raw image")
    tree = read_tree(image, pvd[156:190])

    md5s = {}
    for line in ssp.get("CHANGES._MD5", b"").decode("ascii").split():
        name, _, md5 = line.rpartition(":")
        md5s[name] = md5.lower()

    all_records = [r for _, _, records in tree.values() for r in records]
    # CD audio tracks are listed as files located past the data track
    audio = [r for r in all_records if get_both(r, 2) >= track_len]
    end = max(get_both(r, 2) + sectors(get_both(r, 10)) for r in all_records if get_both(r, 2) < track_len)
    if end > track_len:
        raise PatchError("a file runs past the end of the data track")

    appended = bytearray()
    for entry, content in ssp.items():
        path, _, action = entry.rpartition(".")
        if entry in ("version.txt", "driveOrder.txt", "ip.bin", "CHANGES._MD5") or entry.endswith("\\"):
            continue
        if action not in ("_DEL", "_NEW", "_DFR"):
            raise PatchError(f"unsupported patch entry {entry}")
        folder, slash, name = path.rpartition("\\")
        if folder + slash not in tree:
            raise PatchError(f"directory {folder} is not on the disc: wrong game version?")
        records = tree[folder + slash][2]
        record = find(records, name)
        if record is None and action != "_NEW":
            raise PatchError(f"{path} is not on the disc: wrong game version?")
        print(f"{action[1:]} {path}")
        if action == "_DEL":
            records.remove(record)
            continue
        if action == "_DFR":
            old = read_data(image, get_both(record, 2), get_both(record, 10))
            content = bspatch(old, content)
            # the format does not say which side the checksum covers; either one proves the original is right
            if path in md5s and md5s[path] not in (hashlib.md5(old).hexdigest(), hashlib.md5(content).hexdigest()):
                raise PatchError(f"checksum mismatch on {path}: wrong game version?")
        if record is not None and sectors(len(content)) <= sectors(get_both(record, 10)):
            write_data(image, get_both(record, 2), content)
        else:
            record = add_record(records, name) if record is None else record
            set_both(record, 2, end + len(appended) // DATA)
            appended += content + bytes(-len(content) % DATA)
        set_both(record, 10, len(content))

    # New data goes after the last file; the blank sectors that end the track move after it.
    growth = len(appended) // DATA
    tail = image[end * RAW:track_len * RAW]
    for n in range(0, len(tail) if growth else 0, RAW):
        lba = end + growth + n // RAW
        if tail[n:n + 12] == SYNC:
            if tail[n + 15] == 1:
                tail[n:n + RAW] = encode_sector(lba, tail[n + 16:n + 16 + DATA])
            else:
                tail[n:n + 16] = header(lba, tail[n + 15])
    image[end * RAW:track_len * RAW] = bytes(growth * RAW) + tail
    write_data(image, end, appended)

    for record in audio:
        set_both(record, 2, get_both(record, 2) + growth)
    for lba, size, records in tree.values():
        write_data(image, lba, pack_directory(records, size))
    set_both(pvd, 80, get_both(pvd, 80) + growth)
    write_data(image, 16, pvd)
    if "ip.bin" in ssp:
        if len(ssp["ip.bin"]) != 16 * DATA:
            raise PatchError("ip.bin must be 32768 bytes")
        write_data(image, 0, ssp["ip.bin"])
    return growth


# --- cue sheet ---

def to_msf(frames):
    return f"{frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}"


def patch_image(cue_path, ssp_path, out_dir):
    cue_path, out_dir = Path(cue_path), Path(out_dir)
    if out_dir.exists():
        raise PatchError(f"{out_dir} already exists")
    lines = cue_path.read_bytes().decode("utf-8", "surrogateescape").splitlines()
    files, tracks, first_index = [], 0, None
    shifted = []  # INDEX lines of the audio tracks stored in the same file as track 1
    for n, line in enumerate(lines):
        if match := re.match(r'\s*FILE\s+(?:"(.+)"|(\S+))\s+BINARY\s*$', line, re.I):
            name = match[1] or match[2]
            if Path(name).name != name or "\\" in name:
                raise PatchError(f"cue sheet must name files in its own folder: {name}")
            files.append(cue_path.parent / name)
        elif re.match(r"\s*FILE\s", line, re.I):
            raise PatchError("only BINARY files are supported in the cue sheet")
        elif match := re.match(r"\s*TRACK\s+\d+\s+(\S+)", line, re.I):
            tracks += 1
            if tracks == 1 and match[1].upper() != "MODE1/2352":
                raise PatchError(f"track 1 is {match[1]}, only MODE1/2352 is supported")
        elif (match := re.match(r"(\s*INDEX\s+\d+\s+)(\d+):(\d+):(\d+)", line, re.I)) and len(files) == 1 and tracks > 1:
            frames = (int(match[2]) * 60 + int(match[3])) * 75 + int(match[4])
            first_index = frames if first_index is None else first_index
            shifted.append((n, match[1], frames))
    if not files or not tracks:
        raise PatchError("no track found in the cue sheet")

    image = bytearray(files[0].read_bytes())
    if len(image) % RAW:
        raise PatchError(f"{files[0].name} is not made of {RAW}-byte sectors")
    track_len = len(image) // RAW if first_index is None else first_index
    growth = patch_track(image, track_len, read_ssp(ssp_path))
    for n, prefix, frames in shifted:
        lines[n] = prefix + to_msf(frames + growth)

    out_dir.mkdir(parents=True)
    (out_dir / files[0].name).write_bytes(image)
    for source in files[1:]:
        shutil.copyfile(source, out_dir / source.name)
    # written last: a cue sheet in OUTPUT_DIR means the image is complete
    (out_dir / cue_path.name).write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8", "surrogateescape"))
    print(f"Done: {out_dir / cue_path.name} (data track grew by {growth} sectors)")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    try:
        patch_image(*sys.argv[1:])
    except (PatchError, OSError, zipfile.BadZipFile) as error:
        sys.exit(f"Error: {error}")
