"""Doom over the modem, 2 to 8 players: the discs built by the Doom patch's modem/build.py dial 00091. Here the zone is not
between two players but the server: first of the lobby, where one creates a game and the others join it, then of the game,
where it collects every console's buttons and sends them to all, frame by frame.

Every message ends with a checksum: 0x5A plus all its bytes, modulo 256.

    Console to zone                                     Zone to consoles
      E0 2 type map skill config(4) name(12)   hello    D4 row text(32)      a line of the lobby's screen
      E2 buttons(2)   in the lobby, 7 times a second    D1 slot players delay type map skill config(4) x 8   start
      E1 epoch                              at a level    D2 epoch            everybody is there, count from 0
      E3 reason port-errors   it stopped by an error
      EE frame check buttons(2)             every frame   DE frame mask, then for each player in the mask: buttons(2)
                                                          D3 reason           the game, or the call, is over

The console only shows the lobby's lines and reports the buttons pressed: the lobby itself is all here.
check is a fingerprint of the players' positions: two that differ for the same frame mean that the games no longer agree.
"""
import time

from .log import log
from .rules import DOOM_DELAY, DOOM_LOST, HELLO_LOST, PLAYERS_PER_IP

## NetLink Revival datagram: bytes, DATA, number; newest first, with PACKET between.
DATA = b'<dataSplit>'
## See DATA.
PACKET = b'<packetSplit>'

## Players in a game at most.
SLOTS = 8
## Bytes of each message from a console.
SIZES = {0xE0: 22, 0xE1: 3, 0xE2: 4, 0xE3: 4, 0xEE: 6}
## The lobby's screen: rows, columns, and how many rows one answer changes at most. The bridges take 128 bytes at a time.
ROWS, COLUMNS, AT_ONCE = 22, 32, 3
## Buttons, as the console reports them.
RIGHT, LEFT, DOWN, UP, START, A, C, B, PAGE_RIGHT, PAGE_LEFT = (0x8000, 0x4000, 0x2000, 0x1000, 0x0800, 0x0400, 0x0200, 0x0100,
                                                                0x0080, 0x0008)
## The game's levels.
LEVELS = 59
## Its names for the difficulties.
SKILLS = 'I AM A WIMP', 'NOT TOO ROUGH', 'HURT ME PLENTY', 'ULTRA VIOLENCE'
## Open games on the lobby's screen. shortcut: more are not shown; let the list scroll once that happens.
GAMES_SHOWN = 6
## Marks a line. The console's small font has no # $ * ; < > @ and shows a space for them.
CURSOR = '+ '
## The game types: the maps have co-op starts for two only.
COOP, DEATHMATCH = 1, 2
## Why a game is over.
QUIT, DESYNC = 1, 2
## Why a console stopped, as on its screen. Port errors: 2 it was too slow to fetch a byte, 4 or 8 damaged between modem and console.
ERRORS = {2: 'DATA LOST', 5: 'NO DATA', 6: 'FRAME LOST'}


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
        ## its player's name
        self.name = ''
        ## the lines on its screen
        self.screen = [None] * ROWS
        ## the next line to send again, in case one got lost
        self.again = 0
        ## the Game its cursor is on in the lobby, or None: to create one
        self.choice = None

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
    """A game that its first player created and the others joined."""

    def __init__(self, host):
        """@param host the Console of the player who creates it"""
        ## COOP or DEATHMATCH, the level, the difficulty
        self.kind, self.level, self.skill = host.hello[2:5]
        ## its most players
        self.size = 2
        ## its players, the one who created it first
        self.consoles = [host]
        ## the line that player's cursor is on
        self.line = 0
        ## whether it has started
        self.running = False
        ## the start message of each player
        self.starts = []
        ## frames since it started
        self.total = 0

    def full(self):
        """Whether nobody else can join."""
        return self.running or len(self.consoles) >= self.size

    def label(self):
        """What it is, in 16 characters at most."""
        return f'{len(self.consoles)}/{self.size} {"CO-OP" if self.kind == COOP else "DEATH"} MAP {self.level}'

    def change(self, step):
        """The player who created it changes the setting on the cursor's line."""
        if self.line == 0:
            self.size = min(max(self.size + step, 2, len(self.consoles)), SLOTS)
            if self.size > 2:
                self.kind = DEATHMATCH
        elif self.line == 1 and len(self.consoles) <= 2:
            self.kind = COOP + DEATHMATCH - self.kind
            if self.kind == COOP:
                self.size = 2
        elif self.line == 2:
            self.level = (self.level - 1 + step) % LEVELS + 1
        elif self.line == 3:
            self.skill = min(max(self.skill + step, 0), len(SKILLS) - 1)

    def page(self, console):
        """The lobby's screen for one of its players."""
        host = self.consoles[0]
        ready = len(self.consoles) > 1
        settings = [f'PLAYERS     {self.size}', f'MODE        {"COOPERATIVE" if self.kind == COOP else "DEATHMATCH"}',
                    f'LEVEL       {self.level}', f'DIFFICULTY  {SKILLS[self.skill]}']
        if console is host:
            settings.append('START THE GAME' if ready else 'WAITING FOR PLAYERS')
            help = ['UP DOWN: CHOOSE', 'LEFT RIGHT: CHANGE (L R: BY 10)', 'START: PLAY    B: CLOSE THE GAME']
        else:
            settings.append(f'{host.name} STARTS THE GAME')
            help = ['', '', 'B: LEAVE THE GAME']
        cursor = self.line if console is host else -1
        rows = [f"{host.name}'S GAME", ''] + [(CURSOR if n == cursor else '  ') + s for n, s in enumerate(settings)]
        rows += ['', f'{len(self.consoles)} OF {self.size} PLAYERS ARE IN', '']
        rows += [f'  {n + 1} {self.consoles[n].name if n < len(self.consoles) else "..."}' for n in range(self.size)]
        return rows + [''] * (ROWS - len(help) - len(rows)) + help

    def start(self):
        """Tells every console who it is."""
        self.running = True
        configs = b''.join(c.hello[5:9] for c in self.consoles).ljust(4 * SLOTS, b'\0')
        self.starts = [seal(bytes([0xD1, slot, len(self.consoles), DOOM_DELAY, self.kind, self.level, self.skill]) + configs)
                       for slot in range(len(self.consoles))]
        for c, message in zip(self.consoles, self.starts):
            c.epoch, c.frames = None, []
            c.send(message)
        log(f'DOOM {len(self.consoles)} players start {"co-op" if self.kind == COOP else "deathmatch"} on level {self.level}: ' +
            ', '.join('%s:%d' % c.addr for c in self.consoles))

    def stop(self, why, reason=QUIT):
        """Ends it for everybody. If it had not started, the others are back in the lobby."""
        for c in self.consoles:
            if self.running:
                c.send(seal([0xD3, reason]))
                c.hello = None
            c.game = None
        if self.running:
            log(f'DOOM game over after {self.total} frames: {why}')
        self.consoles, self.running = [], False

    def leave(self, console, why):
        """console is gone: a game that has started can't go on without it, nor can one without its creator."""
        host = console is self.consoles[0]
        self.consoles.remove(console)
        console.game = None
        if self.running or host:
            self.stop('%s:%d %s' % (*console.addr, why))

    def message(self, console, m):
        """A sealed message of a game that has started."""
        if m[0] == 0xE2:  # still in the lobby: the start got lost
            if console.epoch is None:
                console.send(self.starts[self.consoles.index(console)])
            return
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
    """All Doom calls. Used by the relay's thread only, but for status()."""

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
        """The call token, from addr, has reached the zone. Past PLAYERS_PER_IP from one address, it gets no answer."""
        self.prune()
        self.drop(addr, 'called again')
        if sum(ip == addr[0] for ip, _ in self.consoles) >= PLAYERS_PER_IP:
            return log(f'DOOM {addr[0]} refused: too many calls')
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

    def status(self):
        """Who is there, for the web page. Other threads call it, without a lock: so it reads copies, and changes nothing.
        @return ([(names, its creator's first, 'deathmatch' or 'co-op', level, most players, whether it runs)] for each game,
        the names of those in no game)
        """
        here = [(c.game, c.name) for c in list(self.consoles.values()) if c.hello and self.clock() - c.at <= DOOM_LOST]
        games = [([c.name for c in list(g.consoles)], 'co-op' if g.kind == COOP else 'deathmatch', g.level, g.size, g.running)
                 for g in dict.fromkeys(g for g, _ in here if g)]
        return [g for g in games if g[0]], [name for g, name in here if not g]  # a game without players has just ended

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
                elif m[0] == 0xE3:
                    log(f'DOOM {c.name} stopped: {ERRORS.get(m[1], m[1])}, port errors {m[2]}')
                    if c.game:
                        c.game.leave(c, 'had an error')
                    c.hello = None
                elif c.game and c.game.running:
                    c.game.message(c, m)
                elif m[0] == 0xE2 and c.hello:
                    self.press(c, m[1] << 8 | m[2])
                    if c.hello and not (c.game and c.game.running):
                        self.show(c)
        return True

    def hello(self, c, m):
        """A console is in the lobby. It repeats that every 3 seconds until it sees the lobby."""
        if c.game and c.game.running:  # it has quit that game, and comes back on the same call
            c.game.leave(c, 'quit')
            c.hello = None
        if m[1] != 2 or c.game:
            return
        if not c.hello:
            text = m[9:21].split(b'\0')[0].decode('latin-1').upper()
            name = ''.join(x if ' ' <= x <= '_' else ' ' for x in text).strip()
            taken = {o.name for o in self.consoles.values() if o.hello and o is not c}
            c.name = name or next(n for n in (f'PLAYER {i}' for i in range(1, len(taken) + 2)) if n not in taken)
            log(f'DOOM {c.addr[0]}:{c.addr[1]} is in the lobby: {c.name}')
        # what the game's own menu was set to is where a new game's settings begin
        c.hello = m[:2] + bytes([m[2] if m[2] in (COOP, DEATHMATCH) else DEATHMATCH, min(max(m[3], 1), LEVELS),
                                 min(m[4], len(SKILLS) - 1)]) + m[5:]
        c.screen = [None] * ROWS
        self.show(c)

    def games(self):
        """The games that a player can join."""
        hosts = (o.game for o in self.consoles.values() if o.game and o.game.consoles[0] is o)
        return [g for g in hosts if not g.full()][:GAMES_SHOWN]

    def press(self, c, keys):
        """A console in the lobby reports the buttons pressed since the last time."""
        go = keys & (A | C | START)
        step = bool(keys & DOWN) - bool(keys & UP)
        g = c.game
        if not g:
            choices = [None] + self.games()
            at = choices.index(c.choice) if c.choice in choices else 0
            if go and c.choice in choices:  # not if the game went away meanwhile
                c.game = c.choice or Game(c)
                if c.choice:
                    c.choice.consoles.append(c)
                log(f'DOOM {c.name} ' + (f"joins {c.game.consoles[0].name}'s game" if c.choice else 'creates a game'))
                c.choice = None
            elif keys & B:
                c.hello = None
                c.send(seal([0xD3, QUIT]))
            else:
                c.choice = choices[(at + step) % len(choices)]
        elif keys & B:
            g.leave(c, 'left')
        elif c is g.consoles[0]:
            g.line = (g.line + step) % 5
            change = (bool(keys & RIGHT) - bool(keys & LEFT)) or 10 * (g.line == 2) * (bool(keys & PAGE_RIGHT) - bool(keys & PAGE_LEFT))
            if change:
                g.change(change)
            if keys & START or go and g.line == 4:
                for o in [o for o in g.consoles if o is not c and self.clock() - o.at > HELLO_LOST]:  # hung up meanwhile
                    self.drop(o.addr, 'hung up')
                if len(g.consoles) > 1:
                    g.start()

    def page(self, c):
        """The lobby's screen for a player who is in no game."""
        here = [o for o in self.consoles.values() if o.hello]
        games = self.games()
        rows = [f'DOOM LOBBY{str(len(here)) + " CONNECTED":>22}', '', ('  ' if c.choice in games else CURSOR) + 'CREATE A GAME']
        rows += [f'{CURSOR if g is c.choice else "  "}{g.consoles[0].name:13}{g.label()}' for g in games]
        rows += [''] * (GAMES_SHOWN + 4 - len(rows)) + ['PLAYERS']
        # shortcut: the first 8 only; let the list scroll once there are more
        for o in here[:8]:
            what = 'FREE' if not o.game else 'PLAYING' if o.game.running else 'IN ' + o.game.consoles[0].name
            rows.append(f'  {o.name:12}  {what}')
        if len(here) > 8:
            rows.append(f'  AND {len(here) - 8} MORE')
        return rows + [''] * (ROWS - 1 - len(rows)) + ['A: CREATE OR JOIN    B: LEAVE']

    def show(self, c):
        """Sends a console the lines that changed, or one of the others again. Few at a time: its line is slow, and the
        console asks 7 times a second."""
        page = [row[:COLUMNS].ljust(COLUMNS) for row in (c.game or self).page(c)]
        rows = [n for n in range(ROWS) if page[n] != c.screen[n]][:AT_ONCE]
        if not rows:
            c.again = (c.again + 1) % ROWS
            rows = [c.again]
        c.screen = [page[n] if n in rows else old for n, old in enumerate(c.screen)]
        c.send(b''.join(seal(bytes([0xD4, n]) + page[n].encode('ascii')) for n in rows))
