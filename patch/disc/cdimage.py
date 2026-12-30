"""A CD's data track as a raw image (2352 bytes a sector), with the files on it: read, and replaced in place."""
import struct


class DiscError(Exception):
    """The disc, or a file for it, is not what the patch is made for."""


def _edc_table():
    """EDC."""
    table = []
    for i in range(256):
        for _ in range(8):
            i = i >> 1 ^ (0xd8018001 if i & 1 else 0)
        table.append(i)
    return table


## The error detection code's table.
EDC = _edc_table()
## Multiplication by 2 in the error correction's field, GF(256).
GF = [i << 1 ^ (0x11d if i & 0x80 else 0) for i in range(256)]
## The inverse of x ^ GF[x].
GB = [0] * 256
for _i in range(256):
    GB[_i ^ GF[_i]] = _i


def _parity(s, at, majors, minors, step, inc):
    """Writes one of a sector's two error correction blocks (ECMA-130, annex A), at byte at of s."""
    size = majors * minors
    for major in range(majors):
        i, a, b = (major >> 1) * step + (major & 1), 0, 0
        for _ in range(minors):
            t = s[12 + i]
            i += inc
            if i >= size:
                i -= size
            a = GF[a ^ t]
            b ^= t
        a = GB[GF[a] ^ b]
        s[at + major], s[at + major + majors] = a, a ^ b


def sector(head, data):
    """A 2352-byte mode 1 sector, with its checksums.
    @param head its first 16 bytes: sync, address and mode
    @param data up to 2048 bytes
    """
    s = bytearray(head[:16] + data.ljust(2048, b'\0') + bytes(288))
    e = 0
    for c in s[:2064]:
        e = e >> 8 ^ EDC[(e ^ c) & 255]
    s[2064:2068] = struct.pack('<I', e)
    _parity(s, 2076, 86, 24, 2, 86)
    _parity(s, 2248, 52, 43, 86, 88)
    return bytes(s)


def sectors(size):
    """How many sectors size bytes take."""
    return (size + 2047) // 2048


class DataTrack:
    """The data track and its ISO 9660 files."""

    def __init__(self, raw):
        """@param raw the track's image"""
        ## the image, with every change
        self.b = bytearray(raw)
        if not raw or len(raw) % 2352 or raw[15] != 1:
            raise DiscError('the first track is not a raw mode 1 data track')
        for n in (0, 16, 40):  # the checksum code must reproduce the disc's own sectors
            if sector(self.b[n * 2352:n * 2352 + 16], self.read(n)) != self.b[n * 2352:(n + 1) * 2352]:
                raise DiscError(f'sector {n} has a wrong checksum: a damaged or trimmed image')
        ## How many sectors it has.
        self.n = len(raw) // 2352
        ## path -> [first sector, size, sector of its directory entry, that entry's place in it]
        self.files = {}
        root = self.read(16)[156:190]
        self._walk(struct.unpack('>I', root[6:10])[0], struct.unpack('>I', root[14:18])[0], '')

    def _walk(self, lba, size, path):
        """Notes the files of the folder path, and of those in it."""
        for s in range(sectors(size)):
            d, i = self.read(lba + s), 0
            while i < 2048 and d[i]:
                e = d[i:i + d[i]]
                name = e[33:33 + e[32]]
                at, length = struct.unpack('>I', e[6:10])[0], struct.unpack('>I', e[14:18])[0]
                if name not in (b'\0', b'\1'):
                    q = path + '/' + name.decode('latin1').split(';')[0]
                    if e[25] & 2:
                        self._walk(at, length, q)
                    else:
                        self.files[q] = [at, length, lba + s, i]
                i += d[i]

    def read(self, n, count=1):
        """The data of count sectors from sector n."""
        return b''.join(bytes(self.b[(n + i) * 2352 + 16:(n + i) * 2352 + 2064]) for i in range(count))

    def write(self, n, data):
        """Writes data from sector n on, and the checksums."""
        for i in range(0, len(data), 2048):
            at = (n + i // 2048) * 2352
            self.b[at:at + 2352] = sector(self.b[at:at + 16], data[i:i + 2048])

    def data(self, path):
        """A file's content."""
        lba, size = self.files[path][:2]
        return self.read(lba, sectors(size))[:size]

    def here(self):
        """The paths of the files on this track, in their order on the disc: the others are in the audio tracks."""
        return [q for q in sorted(self.files, key=lambda q: self.files[q][0]) if self.files[q][0] < self.n and self.files[q][1]]

    def place(self, path, lba, data):
        """Writes a file and points its directory entry there.
        @param path of the file, which is on the disc already
        @param lba the sector where it goes: the caller knows that there is room
        @param data its new content
        """
        self.write(lba, data)
        _, _, sec, i = self.files[path]
        d = bytearray(self.read(sec))
        d[i + 2:i + 10] = struct.pack('<I', lba) + struct.pack('>I', lba)
        d[i + 10:i + 18] = struct.pack('<I', len(data)) + struct.pack('>I', len(data))
        self.write(sec, bytes(d))
        self.files[path][:2] = lba, len(data)

    def check_no_overlap(self):
        """Raises DiscError if a file runs into the next one."""
        spans = [(self.files[q][0], self.files[q][0] + sectors(self.files[q][1]), q) for q in self.here()]
        for a, b in zip(spans, spans[1:]):
            if a[1] > b[0] and a[:2] != b[:2]:  # two names for one file are fine
                raise DiscError(f'{a[2]} runs into {b[2]}')
