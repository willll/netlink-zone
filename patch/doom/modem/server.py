#!/usr/bin/env python3
"""Game server for Saturn Doom over the modem: collects every console's buttons and sends them to all, frame by frame.

Each console is one TCP connection that starts with "DIAL <number>\\r\\n" (Kronos and the test emulator send it).
The zone's lobby is missing here: the game starts when enough consoles are there.
Every message ends with a checksum: 0x5A plus all its bytes, modulo 256.

Console to server                                   Server to consoles
  E0 2 type map skill config(4) name(12)   hello      D1 slot players delay type map skill config(4) x 8   start
  E1 epoch                              at a level    D2 epoch            everybody is there, count from 0
  EE frame check buttons(2)             every frame   DE frame mask, then for each player in the mask: buttons(2)
                                                      D3 reason           the game is over
buttons: the lowest 3 bits, unused on the pad, tell how many 1/60 s the console's last frame took.
check: a fingerprint of the players' positions. If two consoles differ for the same frame, the game has desynchronised.
"""
import argparse
import heapq
import itertools
import random
import selectors
import socket
import time

SLOTS = 8
SIZES = {0xE0: 22, 0xE1: 3, 0xEE: 6}
LEFT, DESYNC = 1, 2


def seal(data):
    return bytes(data) + bytes([(0x5A + sum(data)) & 0xFF])


class Console:
    """One player. `send` takes bytes."""

    def __init__(self, send, name):
        self.send, self.name = send, name
        self.buffer, self.hello = b"", None
        self.epoch, self.frames = None, []

    def messages(self, data):
        self.buffer += data
        while self.buffer:
            size = SIZES.get(self.buffer[0])
            if size and len(self.buffer) < size:
                return
            if size and seal(self.buffer[:size - 1]) == self.buffer[:size]:
                yield self.buffer[:size - 1]
                self.buffer = self.buffer[size:]
            else:  # noise
                self.buffer = self.buffer[1:]


class Game:
    """The rules, without sockets or clocks."""

    def __init__(self, players=2, delay=3, log=print, clock=time.monotonic):
        self.wanted, self.delay, self.log, self.clock = players, delay, log, clock
        self.consoles, self.running, self.frame, self.total = [], False, 0, 0

    def leave(self, console, reason=LEFT):
        if console not in self.consoles:
            return
        self.consoles.remove(console)
        self.log(f"{console.name} left")
        if self.running:
            self.stop(reason)

    def stop(self, reason):
        self.report()
        for c in self.consoles:
            c.send(seal([0xD3, reason]))
            c.hello = None
        self.consoles, self.running = [], False
        self.log(f"game over after {self.total} frames")

    def report(self):
        if self.running and self.frame > 1:
            self.log("%d frames, %.1f a second" % (self.frame, (self.frame - 1) / (self.clock() - self.since or 1)))

    def receive(self, console, data):
        for m in console.messages(data):
            if m[0] == 0xE0:
                self.on_hello(console, m)
            elif console in self.consoles and self.running:
                self.on_sync(console, m) if m[0] == 0xE1 else self.on_input(console, m)

    def on_hello(self, console, m):
        if self.running or console in self.consoles:  # repeated while it waits
            return
        console.hello, console.epoch, console.frames = m, None, []
        self.consoles.append(console)
        self.log(f"{console.name} is player {len(self.consoles)} of {self.wanted}")
        if len(self.consoles) < self.wanted:
            return
        self.running, self.total = True, 0
        game = bytearray(self.consoles[0].hello[2:5])  # the first player's choice counts
        if self.wanted > 2:
            game[0] = 2  # the maps have no co-op starts for more
        configs = b"".join(c.hello[5:9] for c in self.consoles).ljust(4 * SLOTS, b"\0")
        for slot, c in enumerate(self.consoles):
            c.send(seal(bytes([0xD1, slot, self.wanted, self.delay]) + game + configs))
        self.log("game type %d, map %d, skill %d" % tuple(game))

    def on_sync(self, console, m):
        console.epoch = m[1]
        if all(c.epoch == m[1] for c in self.consoles):
            self.report()
            self.frame = 0
            for c in self.consoles:
                c.frames = []
                c.send(seal([0xD2, m[1]]))
            self.log(f"epoch {m[1]}: everybody is there")

    def on_input(self, console, m):
        console.frames.append(m[1:])
        while self.running and all(c.frames for c in self.consoles):
            inputs = [c.frames.pop(0) for c in self.consoles]
            if len({(i[0], i[1]) for i in inputs}) > 1:
                self.log(f"DESYNC at frame {self.frame}: " + ", ".join(i.hex() for i in inputs))
                self.stop(DESYNC)
                return
            bundle = seal(bytes([0xDE, self.frame & 0xFF, (1 << len(inputs)) - 1]) + b"".join(i[2:] for i in inputs))
            for c in self.consoles:
                c.send(bundle)
            if not self.frame:
                self.since = self.clock()
            self.frame += 1
            self.total += 1


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


def serve(args, game):
    """Every chunk, both ways, is held for args.lag ms plus up to args.jitter ms, and never overtakes another."""
    selector, later, order = selectors.DefaultSelector(), [], itertools.count()
    listener = socket.create_server((args.host, args.port))
    selector.register(listener, selectors.EVENT_READ)
    last_due = {}

    def hold(key, action):
        due = time.monotonic() + (args.lag + random.random() * args.jitter) / 1000
        last_due[key] = due = max(due, last_due.get(key, 0))
        heapq.heappush(later, (due, next(order), action))

    def transmit(sock, data):
        try:
            sock.sendall(data)
        except OSError:
            pass  # its reading side reports the loss

    game.log(f"port {args.port}, {args.players} players, input delay {args.delay} frames, lag {args.lag}+{args.jitter} ms")
    while True:
        while later and later[0][0] <= time.monotonic():
            heapq.heappop(later)[2]()
        for key, _ in selector.select(max(0, later[0][0] - time.monotonic()) if later else 1):
            if key.fileobj is listener:
                sock, address = listener.accept()
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                console = Console(lambda data, s=sock: hold((s, "out"), lambda: transmit(s, data)), "%s:%d" % address)
                selector.register(sock, selectors.EVENT_READ, console)
                continue
            sock, console = key.fileobj, key.data
            try:
                data = sock.recv(4096)
            except OSError:
                data = b""
            if data:
                hold((sock, "in"), lambda c=console, d=data: game.receive(c, d))
            else:
                selector.unregister(sock)
                hold((sock, "in"), lambda c=console, s=sock: (game.leave(c), s.close(), last_due.pop((s, "in"), 0),
                                                              last_due.pop((s, "out"), 0)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this computer only)")
    parser.add_argument("--port", type=int, default=2391)
    parser.add_argument("--players", type=int, default=2, choices=range(1, SLOTS + 1),
                        help="consoles in a game; more than 2 always play deathmatch")
    parser.add_argument("--delay", type=int, default=3, choices=range(0, 13), help="input delay in frames")
    parser.add_argument("--lag", type=float, default=0, help="test: ms added each way")
    parser.add_argument("--jitter", type=float, default=0, help="test: random ms added on top")
    options = parser.parse_args()
    serve(options, Game(options.players, options.delay, log))
