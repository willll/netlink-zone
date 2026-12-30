"""The changes to Sega's own US developer build of the XBAND files. Nothing of Sega's is here: only where to change what.

The build has no modem ID check, and keeps its settings in the console's memory instead of the modem's. It has no matching
server either, only the names sp (wait) and `mp<phone number>` (call). Here every name works, and every disc calls
`000<game number>`, where NetLink Zone pairs the players and tells each who waits (RING) and who calls (DIAL).
"""
import hashlib
import os
import re
import struct

from cdimage import DiscError

## The files, from netlink/h2h/library of the Sega DTS CD of November 1996, and their SHA-256: the places below are theirs.
FILES = {
    'loader.bin': '6d4b5616df62d134260566355325a806b40699532596a0270af3039068ea142a',
    'xband.bin': '483666e2e4acdde72cead685431e610cbc592368a18d2fd5ffbfacbf93efb027',
    'dramdb.bin': '540d039b55ea7fe660b3ca4132859441d8aa71627f5f2924fa48606f96f0d0b5',
    'xband.dat': 'fb1d79abfa686bfa1d301b11876a527772b2562a8a4a8a2064441e3fcc95c121',
    'xblibus.bin': 'b72f8c4116d9d99f7a58dc97181a3432ba382cc555fe77ac537b83cad6560d0a',
}
## What a player who waits has its modem do: the text that both modems are known to dial with (../saturn_wait).
WAIT = b'AT &F0&D0&Q5&S1E0V1&C1W2L3M1s7=50s8=1\\N3DT000%s\r'
## The text of a player who calls. Not used: every disc waits on the line first.
CALL = b'AT &D0&Q5&S1E0V1&C1W2L3M1s7=50s8=1\r'
## Where the console loads xband.bin.
BASE = 0x06006000


def read_library(folder):
    """The files as they come from Sega: {name: content}. DiscError if one is missing, or another version."""
    there, out = {f.lower(): f for f in os.listdir(folder)}, {}
    for name, digest in FILES.items():
        if name not in there:
            raise DiscError(f'{name} is not in {folder}')
        with open(os.path.join(folder, there[name]), 'rb') as f:
            out[name] = f.read()
        if hashlib.sha256(out[name]).hexdigest() != digest:
            raise DiscError(f'{name} is not the version this patch is made for')
    return out


def patch_modem_texts(db, number):
    """dramdb.bin with new modem set-up texts.
    @param db the file
    @param number the game's, 2 digits
    """
    texts = [m for m in re.finditer(rb'AT &D0&Q6[^\r]*\r', db)]
    db = bytearray(db)
    db[texts[3].start():texts[3].end()] = CALL.ljust(len(texts[3].group()), b'\0')
    # The link of the player who calls (dial, be 10.0.0.1) becomes the waiting one's (be 10.0.0.2) but for its own address,
    # as nobody dials: both are on the line to the bridge already.
    own = db[0x3f4d]
    db[0x3f44:0x3f50] = db[0x3f88:0x3f94]
    db[0x3f4d] = own
    # The waiting player's text (resource 705) moves to the room of 702 and 703, unused: its own is too short.
    db[0x530:0x53c] = struct.pack('>III', 705 << 16, 0x48, 0x3070)
    db[0x3070:0x30b8] = (bytes(4) + WAIT % number.encode()).ljust(0x48, b'\0')
    return bytes(db)


def assemble(at, code, pool, text=b''):
    """SH-2 machine code.
    @param at its address, a multiple of 4
    @param code words in hex; "r>n" loads entry n of the pool, which follows the code, into register r
    @param pool 32-bit constants
    @param text bytes behind them
    """
    code = code.split()
    end = at + 2 * len(code)
    if at % 4 or end % 4:
        raise ValueError('code and pool must start at a multiple of 4')
    for n, w in enumerate(code):
        if '>' in w:
            w = '%04x' % (0xd000 | int(w[0]) << 8 | (end + 4 * int(w[2]) - (at + 2 * n & ~3) - 4) // 4)
        code[n] = bytes.fromhex(w)
    return b''.join(code) + struct.pack('>%dI' % len(pool), *pool) + text


def patch_program(x):
    """xband.bin with every name allowed, and the role from the line: RING, this player waits, or DIAL, it calls.
    @param x the file
    """
    # its settings file: the US NetLink games leave XBAND____01 and _02 in the console's memory, and "XBAND" would match
    # them all and overrun its list (crash at start-up)
    x = bytearray(x.replace(b'XBAND\0\0\0MY_COMMENT\0', b'SEGANET\0ZONE\0\0\0\0\0\0\0'))

    def put(at, new, room=None):
        """new at the address at, where there is room for so many bytes."""
        if len(new) > (room or len(new)):
            raise ValueError(f'no room at {at:#x}')
        x[at - BASE:at - BASE + len(new)] = new

    word = lambda v: struct.pack('>I', v)
    put(0x06029f60, bytes.fromhex('a0200009'))      # the name's first letter: always wait for the call
    put(0x06095970, bytes.fromhex('e001000b0009'))  # its second: always exchange names before the game
    put(0x0602a3d6, bytes.fromhex('7080'))          # wait 8 minutes, not 2
    put(0x060279ce, bytes.fromhex('a03f'))  # a caller's game gets no number to redial: none was entered, and it would crash
    # While it waits, it looks for RING: now for one of two words, and keeps which one.
    ring = 0x06096780                 # room: the text that says a demo build only knows sp and mp
    answer, which = 0x0602a3fc, 0x0602a43c  # room: the call to the number after "mp"
    dial = ring + 88
    put(0x06028ab0, word(ring))
    put(ring, assemble(ring, """2fe6 4f22 7ff4 6ef3 3>0 1e31 3>1 1e32 2>2 e1ff 2210 64e3 7404 0>3 67e3 e600 400b e502
                                600f 2008 8b04 60e2 1>4 2100 a001 e001 e000 7e0c 6fe3 4f26 000b 6ef6 0009 0009""",
                       [0x0602901c, dial, 0x060b9254, 0x06029560, which], b'DIAL\r\n\0\0No connection.\0\0'), 116)
    put(0x06096aec, word(dial + 8))   # that text's only user, no longer reached
    # Then it answers with ATA: and the second word makes this player the caller.
    put(0x06028ab4, word(answer))
    put(answer, assemble(answer, "4f22 0>0 400b 0009 600f 2008 8b07 1>1 6110 2118 8902 1>2 410b e401 e000 4f26 000b 0009",
                         [0x06029078, which, 0x0602a638]), 64)
    put(which, bytes(4))
    return bytes(x)
