"""python3 -m unittest -v, in this folder. Needs none of Sega's files: the disc and the library are made up here."""
import io
import os
import struct
import tempfile
import unittest
import zipfile
from unittest import mock

import patch_disc
import xband
from cdimage import DataTrack, DiscError, sector, sectors

HEAD = b'\0' + b'\xff' * 10 + b'\0' + b'\0\2\0\1'


def entry(name, lba, size, folder=False):
    e = bytearray(33) + name + bytes(1 - len(name) % 2)
    e[0], e[25], e[32] = len(e), 2 * folder, len(name)
    e[2:10] = struct.pack('<I', lba) + struct.pack('>I', lba)
    e[10:18] = struct.pack('<I', size) + struct.pack('>I', size)
    return bytes(e)


def disc(order):
    """A small data track with these files of /XBAND, in this order, then a game's file, and room behind."""
    size = {'XBAND.BIN': 9000, 'DRAMDB.BIN': 5000, 'XBAND.DAT': 3000, 'XBLIBNET.BIN': 60000}
    lba, data, xb = 20, {}, b''
    for name in order:
        data[lba] = LIB['xband.dat'] if name == 'XBAND.DAT' else name[:3].encode() * (size[name] // 3)
        xb += entry(name.encode() + b';1', lba, len(data[lba]))
        lba += sectors(len(data[lba]))
    data[lba], data[lba + 2] = b'game' * 900, b'start' + patch_disc.MODEM_CHECK + bytes(3000)
    root = entry(b'\0', 18, 2048, True) + entry(b'\1', 18, 2048, True) + entry(b'0.BIN;1', lba + 2, len(data[lba + 2])) + \
        entry(b'GAME;1', lba, 3600) + entry(b'XBAND', 19, 2048, True)
    data.update({16: bytes(156) + entry(b'\0', 18, 2048, True), 18: root, 19: xb})
    raw = bytearray(sector(HEAD, b'') * 100)
    for at, d in data.items():
        for i in range(0, len(d), 2048):
            n = at + i // 2048
            raw[n * 2352:n * 2352 + 2352] = sector(HEAD, d[i:i + 2048])
    return bytes(raw)


LIB = {'loader.bin': b'loader' * 300, 'xband.bin': b'x' * 11000, 'dramdb.bin': b'd' * 7000, 'xband.dat': b'dat' * 1000,
       'xblibus.bin': b'lib' * 5000}


@mock.patch.object(xband, 'patch_program', lambda x: x)
@mock.patch.object(xband, 'patch_modem_texts', lambda db, number: db)
class Disc(unittest.TestCase):
    def test_files_replaced_and_the_game_untouched(self):
        for order in (('XBAND.BIN', 'DRAMDB.BIN', 'XBAND.DAT', 'XBLIBNET.BIN'),
                      ('XBLIBNET.BIN', 'DRAMDB.BIN', 'XBAND.BIN', 'XBAND.DAT')):
            t = DataTrack(disc(order))
            patch_disc.patch(t, LIB, '83')
            t = DataTrack(bytes(t.b))
            for path, name in (('/XBAND/XBAND.BIN', 'xband.bin'), ('/XBAND/DRAMDB.BIN', 'dramdb.bin'), ('/0.BIN', 'loader.bin'),
                               ('/XBAND/XBAND.DAT', 'xband.dat'), ('/XBAND/XBLIBNET.BIN', 'xblibus.bin')):
                self.assertEqual(t.data(path), LIB[name], (order, path))
            self.assertEqual(t.data('/GAME'), b'game' * 900)
            with self.assertRaisesRegex(DiscError, 'patched already'):
                patch_disc.patch(t, LIB, '83')

    def test_refuses_what_it_does_not_know(self):
        order = ('XBAND.BIN', 'DRAMDB.BIN', 'XBAND.DAT', 'XBLIBNET.BIN')
        with self.assertRaisesRegex(DiscError, 'do not fit'):
            patch_disc.patch(DataTrack(disc(order)), {**LIB, 'xband.bin': bytes(90000)}, '83')
        with self.assertRaisesRegex(DiscError, 'side by side'):
            patch_disc.patch(DataTrack(disc((order[0], order[3], order[1], order[2]))), LIB, '83')
        with self.assertRaisesRegex(DiscError, 'mode 1'):
            DataTrack(bytes(2048 * 50))
        bad = bytearray(disc(order))
        bad[16 * 2352 + 100] ^= 1
        with self.assertRaisesRegex(DiscError, 'checksum'):
            DataTrack(bytes(bad))

    def test_copy(self):
        """From a .zip or a folder; the original stays as it was, and nothing is overwritten."""
        cue = b'FILE "a (Track 1).bin" BINARY\r\nFILE "a (Track 2).bin" BINARY\r\n'
        raw = disc(('XBAND.BIN', 'DRAMDB.BIN', 'XBAND.DAT', 'XBLIBNET.BIN'))
        files = {'a.cue': cue, 'a (Track 1).bin': raw, 'a (Track 2).bin': b'audio' * 1000}
        with tempfile.TemporaryDirectory() as d:
            for n, c in files.items():
                with open(os.path.join(d, n), 'wb') as f:
                    f.write(c)
            with zipfile.ZipFile(os.path.join(d, 'a.zip'), 'w') as z:
                for n, c in files.items():
                    z.writestr(n, c)
            made = []
            for source in (patch_disc.FolderSource(os.path.join(d, 'a.cue')), patch_disc.ZipSource(os.path.join(d, 'a.zip'))):
                out = os.path.join(d, f'out{len(made)}')
                patch_disc.copy_disc(source, LIB, out, '83')
                with self.assertRaisesRegex(DiscError, 'exists already'):
                    patch_disc.copy_disc(source, LIB, out, '83')
                source.close()
                made.append({n: open(os.path.join(out, n), 'rb').read() for n in os.listdir(out)})
            self.assertEqual(made[0], made[1])
            self.assertEqual({n: made[0][n] == c for n, c in files.items()},
                             {'a.cue': True, 'a (Track 1).bin': False, 'a (Track 2).bin': True})
            self.assertEqual(open(os.path.join(d, 'a (Track 1).bin'), 'rb').read(), raw)
            source = mock.Mock(cue='b.cue', open=lambda name: io.BytesIO(b'FILE "../x.bin" BINARY'))
            with self.assertRaisesRegex(DiscError, 'other folders'):
                patch_disc.copy_disc(source, LIB, os.path.join(d, 'no'), '83')


class Xband(unittest.TestCase):
    def test_library_must_be_the_known_one(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(DiscError, 'loader.bin is not in'):
                xband.read_library(d)
            open(os.path.join(d, 'LOADER.BIN'), 'wb').close()
            with self.assertRaisesRegex(DiscError, 'not the version'):
                xband.read_library(d)

    def test_assemble(self):
        # mov.l from the pool: the displacement counts from the instruction's address + 4, rounded down to a multiple of 4
        self.assertEqual(xband.assemble(0x1000, '1>0 0009 2>1 0009', [1, 2], b'x').hex(),
                         'd1010009d2010009' + '0000000100000002' + '78')

    def test_modem_texts(self):
        db = bytearray(0x5000)
        for at in (0x2000, 0x2100, 0x2200, 0x2300, 0x30e4):
            db[at:at + 50] = b'AT &D0&Q6'.ljust(49, b'1') + b'\r'
        db[0x3f44:0x3f50], db[0x3f88:0x3f94] = b'calls....\x64..', b'waits....\x65..'
        out = xband.patch_modem_texts(bytes(db), '86')
        self.assertEqual(len(out), len(db))
        self.assertEqual(out[0x3f44:0x3f50], b'waits....\x64..')
        self.assertIn(b'\\N3DT00086\r\0', out)
        self.assertIn(xband.CALL + b'\0', out)


if __name__ == '__main__':
    unittest.main()
