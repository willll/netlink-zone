#!/usr/bin/env python3
"""New players go through the disc's XBAND menu to the lobby, then play Doom, on headless emulated Saturns.

Usage: test_xband.py EMULATOR DISC.cue BIOS_DIR ZONE [--port 27000] [--mode coop|deathmatch] [--players 2] [--shots FOLDER] [--back]

From the menu to the zone's lobby, where the first creates the game. As test_play.py. ZONE is NetLink Zone's folder. Takes about 3 minutes.
"""
import argparse
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

import test_play as t

XBAND_CODE, XBAND_FRAMES = 0x0601EE5C, 0x060B7898   # in xband.bin: a piece of code, and its frame counter


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("emulator", "disc", "bios", "zone"):
        parser.add_argument(name)
    parser.add_argument("--port", type=int, default=27000)
    parser.add_argument("--mode", choices=["coop", "deathmatch"], default="coop")
    parser.add_argument("--shots")
    parser.add_argument("--players", type=int, default=2)
    parser.add_argument("--back", action="store_true", help="also: after the game B in the lobby leads back to XBAND, and there again")
    args = parser.parse_args()
    args.cable = None
    if args.players > 2:
        args.mode = "deathmatch"
    folder, saturns, servers = Path(tempfile.mkdtemp()), [], []

    def shots(name):
        for s in saturns if args.shots else ():
            s.shot(f"{args.shots}/{args.port}-{name}-{s.name}.ppm")

    def frames(seconds):
        ends, limit = [s.read(XBAND_FRAMES) + seconds * 60 for s in saturns], time.time() + 8 * seconds + 3
        while any(s.read(XBAND_FRAMES) < e for s, e in zip(saturns, ends)) and time.time() < limit:
            time.sleep(0.01)

    def key(name, wait):
        for s in saturns:
            s.press(name)
        frames(0.15)
        for s in saturns:
            s.press()
        frames(wait)

    try:
        with open(folder / "zone", "w") as lines:
            servers = t.start_zone(args, lines)
            time.sleep(1)
            for name in t.NAMES[:args.players]:
                saturns.append(t.Saturn(args, folder, args.port, name))
                saturns[-1].press()                       # START held would start Doom at once
        t.until(lambda: all(s.read(XBAND_CODE) == 0xD0154408 and s.read(XBAND_FRAMES) > 500 for s in saturns), 60, "no XBAND menu")
        frames(3)
        shots("title")
        key("start", 3)
        key("c", 3)                                       # the first of the four players, a new one
        for _ in range(4):
            key("down", 1.5)                              # to OK
        for wait in 3, 3, 3:                              # the name, the face, the player
            key("c", wait)
        shots("menu")
        key("c", 2)                                       # Challenge
        shots("question")
        key("left", 1)                                    # Yes
        key("c", 1)
        called = time.time()
        t.until(lambda: all(s.read(0x06010010) in (0x60728B0, 0x6031ED0) for s in saturns), 150, "XBAND does not start Doom")
        print(f"Doom started after {time.time() - called:.0f} s")
        t.until(lambda: all(s.read(t.VBLS) > 200 for s in saturns), 40, "Doom does not run")
        want = {"coop": 1, "deathmatch": 2}[args.mode]    # nobody presses a button before the lobby
        t.lobby(saturns, folder / "zone", *["down", "right"] * (want == 1))
        shots("lobby")
        assert (folder / "zone").read_text().count("in the lobby: NEW PLAYER") == args.players, "the names from XBAND"
        t.tap(saturns[:1], "start")
        t.until(lambda: all(s.read(t.NETGAME) == want and all(map(s.position, range(args.players))) for s in saturns), 60, "no game")
        time.sleep(6)
        for _ in range(12):
            for s in saturns:
                s.press(random.choice(["up", "down"]), random.choice(["left", "right", "a"]))
            t.wait_frames(saturns, 0.7)
        shots("game")
        log = (folder / "zone").read_text()
        assert "DESYNC" not in log, "the zone's log"
        assert log.count("dials '00091'") == args.players, "Doom did not take over XBAND's call"
        assert f"DOOM {args.players} players start" in log, "another number of players"
        assert all(s.read(t.FAILED) == 0 and s.read(t.GAMETIC) > 60 for s in saturns), "the game stopped"
        if args.back:
            said = lambda text: (folder / "zone").read_text().count(text)
            for s in saturns:
                s.press()
            t.wait_frames(saturns, 1.5)
            t.hold(saturns[:1], "start", lambda: all(s.read(t.PAUSED) == 1 for s in saturns), "pause")
            before = said("everybody is there")
            t.hold(saturns[:1], "a", lambda: said("everybody is there") > before, "options screen")
            t.tap(saturns[:1], "down", hold=0.4, wait=1.5)        # Main Menu
            t.tap(saturns[:1], "c", hold=0.4)
            t.until(lambda: said("is in the lobby") == 2 * len(saturns), 60, "not back in the lobby")
            t.wait_frames(saturns, 1.5)
            t.tap(saturns, "b")
            t.until(lambda: all(s.read(XBAND_CODE) == 0xD0154408 and 500 < s.read(XBAND_FRAMES) < 9999 for s in saturns), 90, "no XBAND menu again")
            frames(3)
            key("start", 3)
            key("c", 3)                                   # the player made before
            key("c", 2)
            shots("again")
            key("left", 1)
            key("c", 1)
            t.until(lambda: said("is in the lobby") == 3 * len(saturns), 150, "not in the lobby again")
        print("OK")
    except BaseException:
        shots("failed")
        print("\n".join(line for line in (folder / "zone").read_text().splitlines() if "HTTP" not in line)[-2500:])
        for s in saturns:
            print(s.name, "frame", s.read(XBAND_FRAMES), "- bytes lost:", (s.folder / "log").read_text("latin1").count("byte lost"))
        raise
    finally:
        for s in saturns if args.shots else ():
            shutil.copy(s.folder / "log", f"{args.shots}/{args.port}-{s.name}.log")
        for process in [s.process for s in saturns] + servers:
            process.kill()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
