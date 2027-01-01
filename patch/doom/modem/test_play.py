#!/usr/bin/env python3
"""Plays a game between headless emulated Saturns (two, or more with --players) and checks that all stay identical.

Usage: test_play.py EMULATOR DISC.cue BIOS_DIR [--mode coop|deathmatch] [--seconds 30] [--delay 3] [--lag 0] [--jitter 0]

EMULATOR is Mednafen with mednafen-modem.patch. BIOS_DIR holds sega_101.bin.
"""
import argparse
import os
import random
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import server

KEYS = {k: 1 << i for i, k in enumerate(["z", "y", "x", "rs", "up", "down", "left", "right", "b", "c", "a", "start"])}
KEYS["ls"] = 1 << 15
PLAYERS_AT, OLD_PLAYERS = 0x6010B90, 0x608938C   # the game's pointer to its table of players; where that was at first
NETGAME, GAMETIC, SELF, FAILED = 0x60791F0, 0x60746D8, 0x604A418, 0x606558C
PAUSED, MAP, LAST_LEVEL = 0x6072EB0, 0x60746D4, 0x608CD88
STARTTYPE, STARTMAP, VBLS = 0x604A30C, 0x604A308, 0x6066E00


NAMES = ["one", "two", "three", "four", "five", "six", "seven", "eight"]


def start_zone(args, lines):
    """NetLink Zone in place of server.py, with its emulator_modem.py between it and each console, as in a real call."""
    run = lambda *a: subprocess.Popen([sys.executable, "-u", *map(str, a)], cwd=args.zone, stdout=lines, stderr=lines)
    http = args.port + 10
    return [run("netlink_zone.py", "--ip", "127.0.0.1", "--http-port", http, "--irc-port", http + 1, "--relay-port",
                http + 2, "--control-port", 0)] + [
            run("emulator_modem.py", "--port", args.port + 20 + i, "--zone", f"http://127.0.0.1:{http}", "--peer",
                f"10.0.0.{i + 1}") for i in range(args.players)]


class Game(server.Game):
    """The last players may be bots, which press random buttons: that takes no emulator."""
    bots, idle = 0, False

    def on_hello(self, console, m):
        super().on_hello(console, m)
        if not self.running and len(self.consoles) == self.wanted - self.bots:
            for i in range(self.bots):
                super().on_hello(server.Console(lambda data: None, f"bot {i + 1}"), m)

    def on_sync(self, console, m):
        for c in self.consoles[self.wanted - self.bots:]:
            c.epoch = m[1]
        super().on_sync(console, m)

    def on_input(self, console, m):
        if console is self.consoles[0]:
            for c in self.consoles[self.wanted - self.bots:]:
                if self.total % 8 == 0 or self.idle:
                    # up or down, a turn or a step aside, fire or use
                    c.keys = 0 if self.idle else (random.choice([0x1000, 0x1000, 0x2000]) | random.choice([0x4000, 0x8000, 0x80, 0x08])
                                                  | random.choice([0x0100, 0x0200, 0x0400]))
                c.frames.append(bytes([m[1], m[2], c.keys >> 8, c.keys & 0xF8 | m[4] & 7]))
        super().on_input(console, m)


class Saturn:
    def __init__(self, args, folder, port, name):
        self.folder, self.name = folder / name, name
        (self.folder / "firmware").mkdir(parents=True)
        for bios in Path(args.bios).glob("*.bin"):
            shutil.copy(bios, self.folder / "firmware")
        self.press("start")                       # held while the disc starts: past the XBAND menu, if the disc has one
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", MEDNAFEN_HOME=str(self.folder),
                   PADFILE=str(self.folder / "pad"), SHOTFILE=str(self.folder / "shot"))
        if args.cable:
            env["LINKCABLE"] = f"{port}:{port + 1}" if name == "one" else f"{port + 1}:{port}"
        if args.cable != "nomodem":
            env["NLMODEM"] = f"127.0.0.1:{port + (20 + NAMES.index(name) if args.zone else 0)}"
        self.process = subprocess.Popen(
            [args.emulator, "-video.driver", "softfb", "-sound", "0", "-ss.region_autodetect", "0",
             "-ss.region_default", "jp", args.disc],
            env=env, stdout=open(self.folder / "log", "w"), stderr=subprocess.STDOUT)
        symbols = subprocess.run(["nm", "-C", args.emulator], capture_output=True, text=True).stdout
        high, low, video = (next(int(s.split()[0], 16) for s in symbols.splitlines() if s.endswith(f"MDFN_IEN_SS::{x}"))
                            for x in ("WorkRAMH", "WorkRAML", "VDP2::VRAM"))
        time.sleep(1)
        with open(f"/proc/{self.process.pid}/maps") as maps:
            base = next(int(m.split("-")[0], 16) for m in maps if Path(args.emulator).name in m)
        self.high, self.low, self.video, self.memory = base + high, base + low, base + video, open(f"/proc/{self.process.pid}/mem", "r+b", 0)

    def press(self, *keys):
        tmp = self.folder / "pad.tmp"
        tmp.write_bytes(struct.pack("<H", sum(KEYS[k] for k in keys)))
        tmp.rename(self.folder / "pad")

    def at(self, address):
        if address >> 20 == 0x25E:
            return self.video + (address & 0xFFFFF)
        return (self.high if address >> 24 == 6 else self.low) + (address & 0xFFFFF)

    def read(self, address, count=1):
        self.memory.seek(self.at(address))
        half = struct.unpack(f"<{2 * count}H", self.memory.read(4 * count))
        words = [half[i] << 16 | half[i + 1] for i in range(0, 2 * count, 2)]
        return words if count > 1 else words[0]

    def write(self, address, *words):
        self.memory.seek(self.at(address))
        self.memory.write(struct.pack(f"<{2 * len(words)}H", *(h for w in words for h in (w >> 16, w & 0xFFFF))))

    def shot(self, path):
        source = self.folder / "shot"
        (self.folder / "shot.req").touch()
        for _ in range(50):
            time.sleep(0.05)
            if source.exists():
                shutil.move(source, path)
                return

    def position(self, player):
        thing = self.read(self.read(PLAYERS_AT) + 300 * player)
        return self.read(thing, 2) if thing >> 20 in (0x60, 0x2) else None   # big levels: in the low memory


def wait_frames(saturns, seconds):
    """Waits in the consoles' own time, so that a busy computer changes nothing."""
    ends, limit = [s.read(VBLS) + int(seconds * 60) for s in saturns], time.time() + 10 * seconds + 5
    while any(s.read(VBLS) < end for s, end in zip(saturns, ends)) and time.time() < limit:
        time.sleep(0.01)


def tap(saturns, *keys, hold=0.12, wait=0.35):
    for s in saturns:
        s.press(*keys)
    wait_frames(saturns, hold)
    for s in saturns:
        s.press()
    wait_frames(saturns, wait)


def until(test, seconds, what):
    end = time.time() + seconds
    while not test():
        if time.time() > end:
            raise SystemExit(f"FAILED: {what}")
        time.sleep(0.05)


def choose(saturn, want):
    """To the main menu, and there to the kind of game. START leads from the logos and the title to the menu, but in
    the menu it starts a game; "right" is for the menu only, as it leads from the title to the demo."""
    saturn.write(LAST_LEVEL, 0)                   # the menu sets it when it opens
    for _ in range(90):
        if saturn.read(LAST_LEVEL):
            break
        tap([saturn], "start", hold=0.1, wait=0.5)
    wait_frames([saturn], 1.5)
    for _ in range(20):
        if saturn.read(STARTTYPE) == want:
            return
        tap([saturn], "right", hold=0.15)


def lobby(saturns, log, *setup, game=1):
    """In the zone's lobby: the first creates a game, presses the buttons `setup` to set it up, and starts it once all are in.
    game: how many games they have created with this one."""
    said = lambda text: log.read_text().count(text)
    until(lambda: said("is in the lobby") == game * len(saturns), 150, "not everybody is in the lobby")
    wait_frames(saturns, 1.5)
    tap(saturns[:1], "a")
    until(lambda: said("creates a game") == game, 5, "no game created")
    for key in ["right"] * (len(saturns) - 2) + list(setup):
        tap(saturns[:1], key)
    for n, s in enumerate(saturns[1:], 1):
        tap([s], "down")
        tap([s], "c")
        until(lambda: said("joins") == n + (game - 1) * (len(saturns) - 1), 5, "a player can't join")
    wait_frames(saturns, 1.5)


def hold(saturns, key, test, what):
    """Holds a button until the game has reacted: with a slow computer or a long input delay that takes a while."""
    for s in saturns:
        s.press(key)
    until(test, 40, what)
    for s in saturns:
        s.press()
    wait_frames(saturns, 1.5)                     # the release has to arrive too


def on_unpause(saturns, *code):
    """Runs this code on the very frame the pause ends, on all consoles: there it can't make them differ."""
    for s in saturns:
        s.write(0x600C000, *code)
        s.write(0x601F5A8, 0x0600C000)            # instead of a routine that the game calls there


def death(both, everybody, game, shots):
    """Player 1 kills the last player, who is then born again."""
    last = everybody[-1]
    entry = lambda s, p: s.read(PLAYERS_AT) + 300 * p
    paused = lambda n: lambda: all(s.read(PAUSED) == n for s in both)
    for s in both:
        s.press()
    wait_frames(both, 1.5)
    hold(both[1:2], "start", paused(1), "pause before the kill")
    frags = [s.read(entry(s, 0) + 100) for s in both]
    # P_DamageMobj(last, player 1, player 1, 508)
    on_unpause(both, 0x4F22D406, 0x6442D506, 0x65526653, 0xE77F4708, 0xD004400B, 0x00094F26, 0x000B0009,
               entry(both[0], last), entry(both[0], 0), 0x060160C4)
    hold(both[1:2], "start", paused(0), "end of the pause with the kill")
    until(lambda: all(s.read(entry(s, last) + 4) == 1 for s in both), 20, "the kill")
    assert [s.read(entry(s, 0) + 100) for s in both] == [n + 1 for n in frags], "the frag does not count"
    shots("death")
    game.idle = False                             # a bot presses its buttons, a console this one
    end = time.time() + 40
    while not all(s.read(entry(s, last) + 4) == 0 for s in both):
        assert time.time() < end, "not born again"
        tap([s for s in both if s.read(SELF) == last], "a", hold=0.3)   # "use" in the default controls
    game.idle = True
    wait_frames(both, 1.5)


def screens(both, everybody, log, shots, cable):
    """Pause, options, the end of a level and the next one: each has its own loop in the game."""
    epochs = lambda: log.read_text().count("everybody is there")
    paused = lambda: all(s.read(PAUSED) == 1 for s in both)
    for s in both:
        s.press()
    wait_frames(both, 1.5)
    hold(both[:1], "start", paused, "pause")
    before = epochs()
    tics = [s.read(GAMETIC) for s in both]        # each loop counts from 0
    hold(both[:1], "a", lambda: all(s.read(GAMETIC) < t for s, t in zip(both, tics)), "options screen")
    shots("options")
    if cable:
        tap(both[:1], "start", hold=1, wait=1.5)
    else:
        hold(both[:1], "start", lambda: epochs() == before + 2, "back from the options screen")
    assert paused(), "back from the options screen"
    on_unpause(both, 0xD102E202, 0x2122000B, 0x00090009, 0x06072E6C)   # gameaction = 2: the level ends
    for s in both:
        s.write(0x6089384, 2)                     # the next level
    hold(both[:1], "start", lambda: not any(s.read(PAUSED) for s in both), "end of the pause")
    wait_frames(both, 4)
    shots("score")
    end = time.time() + 100
    while not all(s.read(MAP) == 2 for s in both):
        assert time.time() < end, "no second level"
        tap(both[:1], "a", hold=0.5, wait=1)
    until(lambda: all(s.position(p) and s.position(p)[0] for s in both for p in everybody), 60, "no players")
    until(lambda: all(5 < s.read(GAMETIC) for s in both), 60, "the second level does not run")
    wait_frames(both, 4)
    shots("level2")
    print("second level reached by all")


def again(both, log, shots, players):
    """Out of the game by the options' main menu: all are back in the lobby, on the same call, and play another game. Then one
    console is lost: the others are back there too."""
    said = lambda text: log.read_text().count(text)
    for s in both:
        s.press()
    wait_frames(both, 1.5)
    hold(both[:1], "start", lambda: all(s.read(PAUSED) == 1 for s in both), "pause")
    before = said("everybody is there")
    hold(both[:1], "a", lambda: said("everybody is there") > before, "options screen")
    tap(both[:1], "down", hold=0.4, wait=1.5)     # to Main Menu
    tap(both[:1], "c", hold=0.4)
    wait_frames(both, 6)
    shots("final")
    # the final scores: a line for each player, 3 rows apart
    lines = lambda s: [s.read(0x25E34000 + 128 * (4 + 3 * i) + 2 * 3) != 0 for i in range(8)]
    for s in both:
        assert lines(s) == [i < players for i in range(8)], f"final scores: {lines(s)}"
    lobby(both, log, game=2)
    tap(both[:1], "start")
    until(lambda: said("players start") == 2, 10, "no second game")
    before = said("everybody is there")
    until(lambda: said("everybody is there") >= before + 2, 60, "the second game does not start")
    until(lambda: all(s.read(NETGAME) and s.read(GAMETIC) > 30 for s in both), 60, "the second game does not run")
    wait_frames(both, 4)
    shots("again")
    assert not any(s.read(PAUSED) for s in both), "the second game is paused"
    both[0].process.kill()
    both[0].shot = lambda path: None
    until(lambda: said("is in the lobby") == 3 * len(both) - 1, 90, "the others are not back in the lobby")
    wait_frames(both[1:], 2)
    shots("back")
    assert said("dials '00091'") == len(both), "a console called again"
    print("back in the lobby and played again, on the same call")


def dropout(both, shots):
    both[0].process.kill()
    until(lambda: all(s.read(FAILED) == 1 for s in both[1:]), 90, "a console did not notice")   # the cable: 300 frames' time
    time.sleep(4)
    shots("dropped")
    print("the others ended the game by themselves")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("emulator")
    parser.add_argument("disc")
    parser.add_argument("bios")
    parser.add_argument("--mode", choices=["coop", "deathmatch"], default="coop")
    for name, default in (("seconds", 30), ("delay", 3), ("lag", 0), ("jitter", 0), ("port", 2391), ("seed", 1), ("players", 2)):
        parser.add_argument(f"--{name}", type=int, default=default)
    parser.add_argument("--bots", type=int, default=0, help="how many of the players are bots of the server")
    parser.add_argument("--map", type=int, help="the level to start on")
    parser.add_argument("--zone", help="folder of NetLink Zone: play through it instead of server.py (no bots, no lag)")
    parser.add_argument("--shots", help="folder for screenshots")
    parser.add_argument("--cable", choices=["nomodem", "L"],
                        help="play over the link cable: without modems, or with them by pressing L")
    parser.add_argument("--sweep", help="also: measure the speed at these lags, such as 0,50,100")
    parser.add_argument("--full", action="store_true", help="also: pause, options, next level, one console lost")
    parser.add_argument("--again", action="store_true", help="with --zone, also: back to the lobby and a second game")
    args = parser.parse_args()
    random.seed(args.seed)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))  # so that the emulators are closed
    folder = Path(tempfile.mkdtemp(prefix="doomnet"))
    log = folder / "server.log"
    args.host = "127.0.0.1"
    lines = open(log, "w", buffering=1)
    game = Game(args.players, args.delay, lambda text: lines.write(time.strftime("%H:%M:%S ") + text + "\n"))
    game.bots = args.bots
    helpers = start_zone(args, lines) if args.zone else []
    if not args.zone:
        threading.Thread(target=server.serve, args=(args, game), daemon=True).start()
    saturns = []

    def shots(label):
        if args.shots:
            for s in saturns:
                s.shot(Path(args.shots) / f"{args.port}-{label}-{s.name}.ppm")

    try:
        saturns += [Saturn(args, folder, args.port, name) for name in NAMES[:args.players - args.bots]]
        everybody = range(args.players)
        both = saturns
        # 0.BIN is loaded and has copied the network code
        until(lambda: all(s.read(0x6010010) in (0x60728B0, 0x6031ED0) for s in both), 60, "the disc does not start")
        for s in both:
            s.press()
        time.sleep(1)
        want = {"coop": 1, "deathmatch": 2}[args.mode]
        with ThreadPoolExecutor() as pool:
            list(pool.map(lambda s: choose(s, want), both))
        shots("menu")
        until(lambda: all(s.read(STARTTYPE) == want for s in both), 1, "the menu's game type")
        if args.map:
            for s in both:
                s.write(STARTMAP, args.map)
        if args.cable == "L":
            tap(both, "start", wait=0)            # both at once: L must come before the call is answered
        else:
            for s in both:
                tap([s], "start")
                time.sleep(1.5)
        if args.cable == "L":
            wait_frames(both, 0.3)
            shots("choice")
            for s in both:                        # one after the other: the game's handshake needs a first
                tap([s], "ls", wait=0.5)
        shots("connect")
        for n in range(4 if args.shots else 0):
            wait_frames(both, 1.5)
            saturns[0].shot(f"{args.shots}/{args.port}-connect{n}.ppm")
        if args.zone and not args.cable:
            lobby(both, log)
            shots("lobby")
            tap(both[:1], "start")
        until(lambda: all(s.read(NETGAME) == want and all(map(s.position, everybody)) for s in both), 60, "no link game")
        time.sleep(6)                             # the level loads
        playing = lambda s: all(s.position(p) and s.position(p)[0] for p in everybody)
        until(lambda: all(playing(s) for s in both), 60, "the level does not start")
        tics = [s.read(GAMETIC) for s in both]
        until(lambda: all(s.read(GAMETIC) not in (t, 0) for s, t in zip(both, tics)), 30, "the level does not run")
        until(lambda: all(s.read(s.read(PLAYERS_AT) + 300 * p + 4) == 0 for s in both for p in everybody), 30,
              "a player was not born")
        tics = [s.read(GAMETIC) for s in both]
        ids = [s.read(SELF) for s in both]
        print("in game; the consoles are players", ids)
        assert sorted(ids) == list(everybody)[:len(both)]
        marked = both[0].read(PLAYERS_AT) != OLD_PLAYERS
        for s in both if marked else []:          # nothing may use the old table any more
            s.write(OLD_PLAYERS, *[0xDEADBEEF] * 150)
        first = [both[0].position(p) for p in everybody]
        whole = [[(v ^ 1 << 31) >> 16 for v in f] for f in first]
        assert all(max(abs(a[0] - b[0]), abs(a[1] - b[1])) >= 30 for i, a in enumerate(whole) for b in whole[:i]), \
            f"players born inside each other: {whole}"
        print("map", both[0].read(MAP), "- deathmatch starts:", (both[0].read(0x6079230) - 0x6073FF4) // 10)
        t0, v0, moved, same = time.time(), both[0].read(VBLS), [False] * args.players, 0
        frames0 = log.read_text()
        while time.time() - t0 < args.seconds:
            for s in both:
                # never opposite directions: a real pad can't, and the game takes them for a missing pad
                s.press(random.choice(["up", "up", "down"]), random.choice(["left", "right", "ls", "rs"]),
                        random.choice(["a", "b", "c"]))
            time.sleep(0.25)
            assert all(s.read(NETGAME) == want and s.process.poll() is None for s in both), "a console left the game"
            now = [s.read(GAMETIC) for s in both]
            assert all(playing(s) for s in both) and all(n >= t for n, t in zip(now, tics)), "the level started again"
            tics = now
            for p in everybody:
                moved[p] |= both[0].position(p) != first[p]
        shots("game")
        print("players moved:", moved, "- places on console one:", [both[0].position(p) for p in everybody])
        assert all(moved)
        game.idle = True
        for s in both:
            s.press()
        tics = [s.read(GAMETIC) for s in both]
        until(lambda: all(s.read(GAMETIC) > t + 10 for s, t in zip(both, tics)), 30, "the game froze")
        wait_frames(both, 3)                      # everybody stands still: the consoles must agree
        assert all([both[0].position(p) for p in everybody] == [s.position(p) for p in everybody] for s in both), "the consoles differ"
        assert not marked or all(s.read(OLD_PLAYERS, 150) == [0xDEADBEEF] * 150 for s in both), "the old table is in use"
        for args.lag in map(int, args.sweep.split(",") if args.sweep else []):
            wait_frames(both, 1.5)
            t, v, n = time.time(), both[0].read(VBLS), game.frame
            for _ in range(40):
                both[_ % len(both)].press(random.choice(["up", "left", "right", "down"]))
                time.sleep(0.2)
            t, v, n = time.time() - t, both[0].read(VBLS) - v, game.frame - n
            print(f"lag {2 * args.lag} ms there and back, delay {args.delay}: {n / t:.1f} frames a second"
                  f" (emulator at {v / t / 0.6:.0f}% speed)", flush=True)
        if args.again:
            again(both, log, shots, args.players)
        if args.full:
            if args.mode == "deathmatch":
                death(both, everybody, game, shots)
            screens(both, everybody, log, shots, args.cable)
            both[0].shot = lambda path: None
            dropout(both, shots)
    finally:
        for s in saturns:
            s.process.send_signal(signal.SIGKILL)
        for h in helpers:
            h.kill()
        time.sleep(1 + args.lag / 500)
        text = log.read_text()
        lost = sum((s.folder / "log").read_text(errors="replace").count("byte lost") for s in saturns)
        shutil.rmtree(folder)
        print("server:\n  " + text.strip().replace("\n", "\n  "))
    assert not lost, f"the game listened too late: {lost} bytes lost"
    assert "DESYNC" not in text, "the consoles differ"
    # with L, a call may just have been answered, but no level may start there
    assert ("epoch" in text) != bool(args.cable), "played over the wrong line"
    print("OK")


if __name__ == "__main__":
    main()
