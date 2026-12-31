"""Doom over the modem, 2 to 8 players: the discs built by the Doom patch's modem/build.py dial 00091. Here the zone is not
between two players but the server of the game: it collects every console's buttons and sends them to all, frame by frame.

Every message ends with a checksum: 0x5A plus all its bytes, modulo 256.

    Console to zone                                     Zone to consoles
      E0 version type map skill config(4)   hello         D1 slot players delay type map skill config(4) x 8   start
      E1 epoch                              at a level    D2 epoch            everybody is there, count from 0
      EE frame check buttons(2)             every frame   DE frame mask, then for each player in the mask: buttons(2)
                                                          D3 reason           the game is over

check is a fingerprint of the players' positions: two that differ for the same frame mean that the games no longer agree.
"""
import time

from .log import log
from .rules import DOOM_DELAY, DOOM_GATHER, DOOM_LOST, HELLO_LOST
from .twocallers import DATA, PACKET

## Players in a game at most.
SLOTS = 8
## Bytes of each message from a console.
SIZES = {0xE0: 10, 0xE1: 3, 0xEE: 6}
## The game types: the maps have co-op starts for two only.
COOP, DEATHMATCH = 1, 2
## Why a game is over.
LEFT, DESYNC = 1, 2


def seal(data):
    """The message data with its checksum."""
    return bytes(data) + bytes([(0x5A + sum(data)) & 0xFF])


class Console:
    """One player's call. Datagrams are NetLink Revival's: each repeats the four chunks before it."""

    def __init__(self, sendto, addr, token, now):
        """@param sendto the relay socket's
        @param addr the UDP address of its modem side
        @param token the call's
        @param now the time
        """
        ## the relay socket's
        self.sendto = sendto
        ## the UDP address of its modem side
        self.addr = addr
        ## the call's
        self.token = token
        ## when it was last heard
        self.at = now
        ## the number of the next chunk from it
        self.rx = 0
        ## the number of the next chunk to it
        self.tx = 0
        ## the last chunks sent, newest first
        self.sent = []
        ## bytes that are no whole message yet
        self.buffer = b''
        ## its Game, once it said hello
        self.game = None
        ## its hello
        self.hello = None
        ## the level it is ready for
        self.epoch = None
        ## its frames that the others have not sent yet
        self.frames = []

    def send(self, message):
        """Sends a message, twice as the bridges do."""
        self.sent = [message + DATA + str(self.tx).encode()] + self.sent[:4]
        self.tx += 1
        for _ in 0, 1:
            self.sendto(PACKET.join(self.sent), self.addr)

    def messages(self, dgram):
        """The whole messages that a datagram completes, without their checksums."""
        for chunk in reversed(dgram.split(PACKET)[:5]):  # oldest first
            data, _, n = chunk.rpartition(DATA)
            if n.isdigit() and len(n) <= 9 and int(n) >= self.rx:
                self.rx = int(n) + 1
                self.buffer += data
        while self.buffer:
            size = SIZES.get(self.buffer[0])
            if size and len(self.buffer) < size:
                return
            if size and seal(self.buffer[:size - 1]) == self.buffer[:size]:
                message, self.buffer = self.buffer[:size - 1], self.buffer[size:]
                yield message
            else:  # noise
                self.buffer = self.buffer[1:]


class Game:
    """Consoles that wait for each other, then play together."""

    def __init__(self, kind):
        """@param kind COOP or DEATHMATCH"""
        ## COOP or DEATHMATCH
        self.kind = kind
        ## its players
        self.consoles = []
        ## whether it has started
        self.running = False
        ## when the last player came
        self.joined = 0
        ## frames since it started
        self.total = 0

    def full(self):
        """Whether nobody else can join."""
        return self.running or len(self.consoles) == (2 if self.kind == COOP else SLOTS)

    def start(self):
        """Tells every console who it is; the first player's choice of level and skill counts."""
        self.running = True
        first = self.consoles[0].hello
        configs = b''.join(c.hello[5:9] for c in self.consoles).ljust(4 * SLOTS, b'\0')
        for slot, c in enumerate(self.consoles):
            c.send(seal(bytes([0xD1, slot, len(self.consoles), DOOM_DELAY]) + first[2:5] + configs))
        log(f'DOOM {len(self.consoles)} players start {"co-op" if self.kind == COOP else "deathmatch"} on level {first[3]}: ' +
            ', '.join('%s:%d' % c.addr for c in self.consoles))

    def stop(self, why, reason=LEFT):
        """Ends it for everybody."""
        for c in self.consoles:
            if self.running:
                c.send(seal([0xD3, reason]))
            c.game = None
        if self.running:
            log(f'DOOM game over after {self.total} frames: {why}')
        self.consoles, self.running = [], False

    def leave(self, console, why):
        """console is gone: a game that has started can't go on without it."""
        self.consoles.remove(console)
        console.game = None
        if self.running:
            self.stop('%s:%d %s' % (*console.addr, why))

    def message(self, console, m):
        """A sealed message of a game that has started."""
        if m[0] == 0xE1:
            console.epoch = m[1]
            if all(c.epoch == m[1] for c in self.consoles):
                for c in self.consoles:
                    c.frames = []
                    c.send(seal([0xD2, m[1]]))
                log(f'DOOM epoch {m[1]}: everybody is there')
            return
        console.frames.append(m[1:])
        if len(console.frames) > 64:  # the game never gets that far ahead
            return self.leave(console, 'sends too much')
        while self.running and all(c.frames for c in self.consoles):
            inputs = [c.frames.pop(0) for c in self.consoles]
            if len({i[:2] for i in inputs}) > 1:
                return self.stop('DESYNC ' + ', '.join(i.hex() for i in inputs), DESYNC)
            bundle = seal(bytes([0xDE, inputs[0][0], (1 << len(inputs)) - 1]) + b''.join(i[2:] for i in inputs))
            for c in self.consoles:
                c.send(bundle)
            self.total += 1


class Doom:
    """All Doom calls. Used by the relay's thread only."""

    def __init__(self, sendto, clock=time.time):
        """@param sendto the relay socket's
        @param clock tells the time
        """
        ## the relay socket's
        self.sendto = sendto
        ## tells the time
        self.clock = clock
        ## UDP address -> Console
        self.consoles = {}

    def join(self, addr, token):
        """The call token, from addr, has reached the zone."""
        self.prune()
        self.drop(addr, 'called again')
        self.consoles[addr] = Console(self.sendto, addr, token, self.clock())

    def has(self, addr, token):
        """Whether addr is on the call token. Another token there is another game's: the Doom call is over."""
        if addr in self.consoles and self.consoles[addr].token != token:
            self.drop(addr, 'called again')
        return addr in self.consoles

    def drop(self, addr, why):
        """Forgets the call from addr, if there is one."""
        c = self.consoles.pop(addr, None)
        if c and c.game:
            c.game.leave(c, why)

    def prune(self):
        """Forgets the calls that went quiet: a modem side says PING every second."""
        for addr, c in list(self.consoles.items()):
            if self.clock() - c.at > DOOM_LOST:
                self.drop(addr, 'hung up')

    def feed(self, addr, dgram):
        """A datagram from addr. False if that is no Doom call."""
        c = self.consoles.get(addr)
        if not c:
            return False
        c.at = self.clock()
        if dgram == b'PING_SHIRO':
            self.sendto(b'PONG_SHIRO', addr)
            self.prune()
        elif DATA in dgram:
            for m in c.messages(dgram):
                if m[0] == 0xE0:
                    self.hello(c, m)
                elif c.game and c.game.running:
                    c.game.message(c, m)
        return True

    def hello(self, c, m):
        """A console wants to play. It repeats that every 3 seconds until its game starts, so this is also where a game
        finds out that it waited long enough."""
        now = self.clock()
        _, version, kind, level, skill = m[:5]
        if version != 1 or kind not in (COOP, DEATHMATCH) or not 1 <= level <= 59 or skill > 4 or c.game and c.game.running:
            return
        if not c.game:
            waiting = (o.game for o in self.consoles.values() if o.game and o.game.kind == kind and not o.game.full())
            c.game, c.hello, c.epoch, c.frames = next(waiting, None) or Game(kind), m, None, []
            c.game.consoles.append(c)
            c.game.joined = now
            log(f'DOOM {c.addr[0]}:{c.addr[1]} waits as player {len(c.game.consoles)}')
        g = c.game
        for o in [o for o in g.consoles if now - o.at > HELLO_LOST]:  # hung up meanwhile
            self.drop(o.addr, 'hung up')
        if g.full() or len(g.consoles) > 1 and now - g.joined >= DOOM_GATHER:
            g.start()
