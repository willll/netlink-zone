#!/usr/bin/env python3
"""Makes a copy of an original Japanese SegaNet disc that takes any modem and any player name, and plays through NetLink Zone.

The original is only read. The copy contains Sega's files: for your own use, not for publishing. See patch/README.md.
"""
import argparse
import os
import re
import shutil
import struct
import sys
import zipfile
from contextlib import closing

import xband
from cdimage import DataTrack, DiscError, sectors

## The start-up programs' names, one to a disc.
STARTERS = '/0', '/0.BIN', '/00EXEC.EXE'
## An address the Japanese start-up program uses, to ask the modem which one it is.
MODEM_CHECK = struct.pack('>I', 0x25885029)


class FolderSource:
    """A disc image in a folder."""

    def __init__(self, cue):
        """@param cue path of its .cue file"""
        ## where
        self.folder = os.path.dirname(cue)
        ## its name
        self.cue = os.path.basename(cue)

    def open(self, name):
        """The file name, to read bytes from."""
        return open(os.path.join(self.folder, name), 'rb')

    def close(self):
        """Nothing is open."""


class ZipSource:
    """A disc image in a .zip."""

    def __init__(self, path):
        """@param path of the .zip"""
        ## open until close()
        self.zip = zipfile.ZipFile(path)
        ## its name
        self.cue = next((n for n in self.zip.namelist() if n.lower().endswith('.cue')), None)
        if not self.cue:
            raise DiscError(f'no .cue in {path}')

    def open(self, name):
        """The file name, to read bytes from."""
        return self.zip.open(name)

    def close(self):
        """Closes the .zip."""
        self.zip.close()


def patch(track, library, number):
    """Puts the US files in the place of the Japanese ones.
    @param track the disc's DataTrack, changed
    @param library xband.read_library()
    @param number the game's, 2 digits
    """
    program, texts, data = '/XBAND/XBAND.BIN', '/XBAND/DRAMDB.BIN', '/XBAND/XBAND.DAT'
    starter = next((q for q in STARTERS if q in track.files), None)
    net = next((q for q in track.files if q.endswith('/XBLIBNET.BIN')), None)
    if not starter or not net or not {program, texts, data} <= set(track.files):
        raise DiscError('no XBAND files on this disc: not a SegaNet game this patch knows')
    if MODEM_CHECK not in track.data(starter):
        raise DiscError('no modem ID check in the start-up program: patched already?')
    if track.data(data) != library['xband.dat']:
        raise DiscError('XBAND.DAT differs from the US build')
    order = track.here()
    ours = {starter, program, texts, data, net}
    was = {q: track.data(q) for q in order if q not in ours}
    new = {program: xband.patch_program(library['xband.bin']), texts: xband.patch_modem_texts(library['dramdb.bin'], number),
           data: library['xband.dat'], net: library['xblibus.bin'], starter: library['loader.bin']}
    for q, lba in layout(track, order, (program, texts, data), net, new).items():
        track.place(q, lba, new[q])
    if sectors(len(new[starter])) > sectors(track.files[starter][1]):
        raise DiscError('the start-up program does not fit')
    track.place(starter, track.files[starter][0], new[starter])
    check = DataTrack(bytes(track.b))  # as a console would read it
    check.check_no_overlap()
    for q, c in {**was, **new}.items():
        if check.data(q) != c:
            raise DiscError(f'{q} is damaged: a bug in this program')


def layout(track, order, three, net, new):
    """Where the files go: {path: sector}. The US ones are 5 sectors longer than the Japanese. The library next to them makes
    room, and goes after the last file; or they are the last files themselves.
    @param track the disc
    @param order its files as they follow each other
    @param three the paths that lie side by side
    @param net the library's path
    @param new {path: new content}
    """
    first = min(order.index(q) for q in three)
    row = order[first:first + 3]  # not in the same order on every disc
    if set(row) != set(three):
        raise DiscError('the XBAND files are not side by side')
    end = max(track.files[q][0] + sectors(track.files[q][1]) for q in order)
    if end + 8 > track.n or any(track.read(end, 8)):
        raise DiscError('no free room after the last file')
    start, at, last = track.files[row[0]][0], track.files[net][0], first + 3 == len(order)
    room_end = end + 8 if last else track.files[order[first + 3]][0]
    if not last and order[first + 3] == net:
        room_end, at = at + sectors(track.files[net][1]), end
    elif first and order[first - 1] == net:
        start, at = at, end
    where = {net: at}
    for q in row:
        where[q] = start
        start += sectors(len(new[q]))
    if start > room_end or at == end and at + sectors(len(new[net])) > end + 8:
        raise DiscError('the US files do not fit')
    return where


def copy_disc(source, library, out, number):
    """Writes the patched copy.
    @param source a FolderSource or ZipSource: anything with cue, open(name) and close()
    @param library xband.read_library()
    @param out the folder to make
    @param number the game's, 2 digits
    @return the path of its .cue
    """
    with source.open(source.cue) as f:
        cue = f.read()
    bins = re.findall(rb'FILE "([^"]+)"', cue)
    bins = [b.decode() for b in bins]
    if not bins or any('/' in n or '\\' in n for n in bins + [source.cue]):
        raise DiscError('the .cue names no files, or files in other folders')
    if os.path.exists(out):
        raise DiscError(f'{out} exists already')
    with source.open(bins[0]) as f:
        track = DataTrack(f.read())
    patch(track, library, number)
    os.makedirs(out)
    with open(os.path.join(out, bins[0]), 'wb') as f:
        f.write(track.b)
    for name in bins[1:]:
        with source.open(name) as i, open(os.path.join(out, name), 'wb') as o:
            shutil.copyfileobj(i, o, 1 << 20)
    with open(os.path.join(out, source.cue), 'wb') as f:
        f.write(cue)
    return os.path.join(out, source.cue)


def main():
    """The command line."""
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('source', help='the original disc image: a .cue, or a .zip with one')
    p.add_argument('library', help="the folder netlink/h2h/library of Sega's DTS CD of November 1996")
    p.add_argument('out', help='the folder to make for the copy')
    p.add_argument('number', help="the game's number, 2 digits: see patch/README.md")
    a = p.parse_args()
    if not re.fullmatch(r'\d\d', a.number, re.A):
        p.error("the game's number has 2 digits")
    try:
        with closing((ZipSource if a.source.lower().endswith('.zip') else FolderSource)(a.source)) as source:
            print('done:', copy_disc(source, xband.read_library(a.library), a.out, a.number))
    except (DiscError, OSError, zipfile.BadZipFile) as e:
        sys.exit(f'patch_disc: {e}')


if __name__ == '__main__':
    main()
