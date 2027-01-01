"""Self-check on a small synthetic disc: python3 test_ssp_patch.py (needs genisoimage)."""
import bz2
import hashlib
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

import ssp_patch as sp


def make_diff(old, new):
    """Smallest valid BSDIFF40: one block of byte differences, then extra bytes."""
    n = min(len(old), len(new))
    parts = [bz2.compress(b) for b in (struct.pack("<3q", n, len(new) - n, 0),
                                       bytes((b - a) & 255 for a, b in zip(old, new)), new[n:])]
    return b"BSDIFF40" + struct.pack("<3q", len(parts[0]), len(parts[1]), len(new)) + b"".join(parts)


def check(tmp, single_bin):
    tmp.mkdir()
    (tmp / "src/SCRS").mkdir(parents=True)
    old = {"0.BIN": b"code" * 1000, "SCRS\\A.PAL": b"a" * 10, "SCRS\\C.MAP": b"c" * 3000, "CDDA2": b"x"}
    for name, data in old.items():
        (tmp / "src" / name.replace("\\", "/")).write_bytes(data)
    subprocess.run(["genisoimage", "-quiet", "-o", tmp / "t.iso", tmp / "src"], check=True)
    iso = (tmp / "t.iso").read_bytes()
    track_len = len(iso) // sp.DATA
    image = bytearray(len(iso) // sp.DATA * sp.RAW)
    sp.write_data(image, 0, iso)
    # point CDDA2 at the audio track, as Saturn discs do
    lba, size, records = sp.read_tree(image, sp.read_data(image, 16, 2048)[156:190])[""]
    sp.set_both(sp.find(records, "CDDA2"), 2, track_len + 150)
    sp.write_data(image, lba, sp.pack_directory(records, size))

    audio = bytes(range(1, 169)) * 14 * 300
    cue = 'FILE "a.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    if single_bin:
        image += audio
        cue += f"  TRACK 02 AUDIO\n    INDEX 00 {sp.to_msf(track_len)}\n    INDEX 01 {sp.to_msf(track_len + 150)}\n"
    else:
        (tmp / "b.bin").write_bytes(audio)
        cue += 'FILE "b.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n'
    (tmp / "a.bin").write_bytes(image)
    (tmp / "a.cue").write_text(cue)

    new = {"0.BIN": b"Code" * 3000, "SCRS\\B.PTM": b"b" * 5000, "SCRS\\C.MAP": b"C" * 2500}
    ip = b"SEGA SEGASATURN ".ljust(32768, b"i")
    with zipfile.ZipFile(tmp / "p.SSP", "w") as z:
        z.writestr("ip.bin", ip)
        z.writestr("0.BIN._DFR", make_diff(old["0.BIN"], new["0.BIN"]))
        z.writestr("SCRS\\A.PAL._DEL", b"")
        z.writestr("SCRS\\B.PTM._NEW", new["SCRS\\B.PTM"])
        z.writestr("SCRS\\C.MAP._DFR", make_diff(old["SCRS\\C.MAP"], new["SCRS\\C.MAP"]))
        z.writestr("CHANGES._MD5", "0.BIN:" + hashlib.md5(new["0.BIN"]).hexdigest().upper() + "\r\n")
    sp.patch_image(tmp / "a.cue", tmp / "p.SSP", tmp / "out")

    result = (tmp / "out/a.bin").read_bytes()
    growth = 6 + 3  # 0.BIN and B.PTM no longer fit, C.MAP is rewritten in place
    tree = sp.read_tree(result, sp.read_data(result, 16, 2048)[156:190])
    files = {p + sp.plain_name(r): r for p, (_, _, rs) in tree.items() for r in rs[2:] if not r[25] & 2}
    assert list(files) == ["0.BIN", "CDDA2", "SCRS\\B.PTM", "SCRS\\C.MAP"], list(files)
    for name, data in new.items():
        assert sp.read_data(result, sp.get_both(files[name], 2), sp.get_both(files[name], 10)) == data, name
    assert sp.get_both(files["CDDA2"], 2) == track_len + 150 + growth
    assert sp.read_data(result, 0, 32768) == ip
    for s in range(track_len + growth):
        raw = result[s * sp.RAW:(s + 1) * sp.RAW]
        assert raw == sp.encode_sector(s, raw[16:2064]), s
    if single_bin:
        assert result[(track_len + growth) * sp.RAW:] == audio
        assert sp.to_msf(track_len + growth + 150) in (tmp / "out/a.cue").read_text()
    else:
        assert (tmp / "out/b.bin").read_bytes() == audio
    assert (tmp / "a.bin").read_bytes() == image  # source untouched

    with zipfile.ZipFile(tmp / "bad.SSP", "w") as z:
        z.writestr("0.BIN._DFR", make_diff(old["0.BIN"], new["0.BIN"]))
        z.writestr("CHANGES._MD5", "0.BIN:" + "0" * 32)
    try:
        sp.patch_image(tmp / "a.cue", tmp / "bad.SSP", tmp / "bad")
        raise AssertionError("bad checksum accepted")
    except sp.PatchError:
        assert not (tmp / "bad").exists()


with tempfile.TemporaryDirectory() as folder:
    check(Path(folder, "single"), True)
    check(Path(folder, "multi"), False)
print("OK")
