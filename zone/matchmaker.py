"""Decides what a dialed number means, and which two calls play each other."""
import time

from .chat import ChatRooms
from .log import log
from .rules import AUTO, CODE, DOOM, GAME, HELLO_LOST, RING_MAX, TWO_CALLERS_GAME, WAIT_GAME
from .tables import Calls
from .twocallers import TwoCallers


class Matchmaker:
    """The way of a call: dial() gives it a token, hello() brings two tokens together once their modems are connected."""

    def __init__(self, state):
        """@param state the zone's State"""
        ## the zone's State
        self.state = state

    def dial(self, player, number, key=''):
        """What a call to number is. A game is:
        - an open game ID;
        - from a player with a game pending, anything but a phone number (7 digits or more): whatever the game's dial box
          holds, even nothing or an old `#a*b*c*d#` code;
        - a short number from a player who was just in the chat (_chat_game);
        - 000xx, from a disc that takes any name (_auto_call), or `#nxx#`, from one patched by the DreamPi community.

        0 is a Saturn that waits, if it got the Wait program or plays another game than WAIT_GAME (from a disc patched to
        call 0). So is `#0xx#`, which meets a caller of `#nxx#`, n not 0. The same player dialing again is the game redialing,
        or a second player behind the same address: hello() tells them apart.
        @param player who dials
        @param number what was dialed
        @param key the bridge's, if Players knows it
        @return its relay token, or None for an ordinary call: the browser dials its full phone number
        """
        now, members = time.time(), ()
        if AUTO.fullmatch(number):
            return self._auto_call(player, number, now, key)
        s = self.state
        games, chatted = s.games, s.visitors.chatted
        with s.lock:
            s.prune(now)
            phone = number.isdigit() and len(number) >= 7
            game = (games.open[games.pending[player][0]]['game'] if player in games.pending else
                    chatted.get(player, ('',))[0][1:])
            waits = number in ('0', '00') and (player in games.waiting or game not in ('', WAIT_GAME))
            code = CODE.fullmatch(number)
            if code:
                waits = code[1] == '0'
            elif waits:
                if player in games.waiting:
                    games.waiting[player] = now
                if player in chatted:
                    chatted[player] = (*chatted[player][:2], now)
            if number not in games.open and not phone and player in games.pending:
                number = games.pending[player][0]
            elif code:
                number, members = self._code_game(player, 'code-' + code[2], now, waits)
            elif number not in games.open and not phone and number.isdigit() and (waits or number not in ('0', '00')):
                number, members = self._chat_game(player, now, waits)  # not a direct call's code: that one is meant
            g = games.open.get(number)
            if not g or not games.free(g, player, now):
                return None
            calls = g['calls'].setdefault(player, [])
            if len(calls) >= 4:
                s.calls.tokens.pop(calls.pop(0), None)
            token = s.calls.add(number, player, now, waits)
            calls.append(token)
        ChatRooms.announce(members, '#' + g['game'],
                           f'{g["nick"]} is waiting: leave the chat with Dial to play (game {number})' if waits else
                           f'{g["nick"]} is dialing: leave the chat with Wait to play (game {number})')
        return token

    def hello(self, token, addr):
        """A HELLO on the relay.
        @param token the call's
        @param addr the UDP address it came from
        @return the opponent's address once both sides of the game are there, or None
        """
        now, s = time.time(), self.state
        with s.lock:
            c = s.calls.tokens.get(token)
            if not c:  # a HELLO repeated after the match still gets its MATCH
                return s.relays.pairs[addr][0] if addr in s.relays.pairs else None
            s.relays.drop(addr)  # a new call from the address of an old one
            if not c['addr']:
                c['since'] = now
            c['addr'], c['at'] = addr, now
            other = self._opponent(token, c, now)
            if not other:
                return None
            self._match(c, other, now)
            return other['addr']

    def doom(self, token):
        """Whether token is that of a Doom call. It is used up then."""
        tokens = self.state.calls.tokens
        with self.state.lock:
            return tokens.get(token, {}).get('id') == DOOM and bool(tokens.pop(token))

    def waits(self, token):
        """Whether the call's game waits for a ring."""
        with self.state.lock:
            return self.state.calls.tokens.get(token, {}).get('waits', False)

    def to_ring(self, token):
        """On a call's first HELLO: the addresses from its game's chat room, last heard first, where a player may wait."""
        s = self.state
        with s.lock:
            c = s.calls.tokens.get(token)
            g = c and s.games.open.get(c['id'])
            if not g or c.get('rung') or c['waits']:
                return []
            c['rung'] = True
            room = sorted((-t, ip) for ip, (key, _, t) in s.visitors.chatted.items() if key == '#' + g['game'])
            rival = s.games.rival(c['player'])
            return [ip for _, ip in room if (ip == rival if rival else ip != c['player'])][:RING_MAX]

    def answer(self, token, player=None):
        """Whether the call token still waits for an opponent; given the player who answers it, that player's token."""
        now, s = time.time(), self.state
        with s.lock:
            c = s.calls.tokens.get(token)
            if not c or now - c['at'] > HELLO_LOST:
                return None
            if not player:
                return token
            g = s.games.open.get(c['id'])
            if not g or set(g['calls']) - {c['player']}:
                return None  # closed, or somebody dialed it meanwhile
            t = s.calls.add(c['id'], player, now, True)
            g['calls'][player] = [t]
            return t

    def _auto_call(self, player, number, now, key):
        """The token of a call to 000xx (xx: the game). Every caller waits on the line for the ring, until hello() pairs
        two of them; Doom's calls play with the zone, which takes them at once."""
        s = self.state
        with s.lock:
            s.prune(now)
            for t in [t for t, c in s.calls.tokens.items() if c['player'] == player and AUTO.fullmatch(c['id'])][:-3]:
                del s.calls.tokens[t]
            return s.calls.add(number, player, now, number != DOOM, key)

    # -- lock held

    def _ringing(self, now, wanted):
        """The IDs of the games with a call on the line that wanted(call) accepts."""
        return {c['id'] for c in self.state.calls.tokens.values() if wanted(c) and Calls.on_line(c, now)}

    def _chat_game(self, player, now, waits=False):
        """player presses Dial after chatting: (game ID, chat clients to tell). The game of someone from the same
        room who is on the line or has opened one, else a new one; None if player wasn't in a game's room.
        One who waits only joins a caller: two who wait would both be player 2. After a race, only the same two meet.
        shortcut: else pairs whoever dials first; to choose, open a game's page in the lobby."""
        s = self.state
        chatted, rival = s.visitors.chatted, s.games.rival(player)
        room = chatted.get(player, ('',))[0]
        game = room[1:]
        if room[:1] != '#' or not GAME.fullmatch(game):
            return None, ()
        ringing = self._ringing(now, lambda c: c['player'] != player and not (waits and c['waits']))
        here = [(gid, g) for gid, g in s.games.open.items()
                if g['game'] == game and chatted.get(g['by'], ('',))[0] == room and s.games.free(g, player, now) and
                (g['by'] in (player, rival) or not rival and g['by'] not in s.games.rivals)]
        for gid, g in here:
            if gid in ringing and (len(g['calls']) < 2 or player in g['calls']):
                return gid, ()
        for gid, g in here:  # opened but not dialed yet, or player's own from its last try
            if not set(g['calls']) - ({player} if g['by'] == player else set()):
                return gid, ()
        gid, members = s.open_game(player, game)
        if gid:
            log(f'GAME {player} opened {game} game {gid} from the chat')
        return gid, members

    def _code_game(self, player, game, now, waits):
        """The same for a disc patched to dial a code: with whoever dialed it in the other role, no lobby needed."""
        ringing = self._ringing(now, lambda c: c['waits'] != waits)
        here = [(gid, g) for gid, g in self.state.games.open.items() if g['game'] == game]
        for gid, g in here:
            if gid in ringing and len(g['calls']) < 2:
                return gid, ()
        for gid, g in here:
            if g['by'] == player and not set(g['calls']) - {player}:
                return gid, ()
        return self.state.open_game(player, game)

    def _opponent(self, token, c, now):
        """The call that call c, with this token, plays: of those that take any name, who waits longest and is not meant
        for somebody else; of a game's, who was heard last."""
        # A call says HELLO every second: one gone quiet was hung up. From the same player, only one still heard
        # since this one began: an older one is what it redialed. Two bridge keys are two Saturns in one home.
        calls, players = self.state.calls.tokens, self.state.players
        live = [o for t, o in calls.items() if t != token and o['id'] == c['id'] and o['addr'] and
                o['addr'] != c['addr'] and now - o['at'] <= HELLO_LOST and
                (o['player'] != c['player'] or o['at'] >= c['since'] or c['key'] and o['key'] and c['key'] != o['key'])]
        if AUTO.fullmatch(c['id']):
            live = [o for o in live if players.agree(c, o) and not players.claimed(c, o, calls.values(), now)]
            return min(live, key=lambda o: o['since'], default=None)
        return max(live, key=lambda o: o['at'], default=None)

    def _match(self, c, other, now):
        """Connects two calls: from now on the relay forwards between them, and their tokens are used up."""
        s = self.state
        addr, to, auto = c['addr'], other['addr'], AUTO.fullmatch(c['id'])
        game = 'code-' + c['id'][3:] if auto else s.games.open.get(c['id'], {}).get('game', '?')
        call = {'id': c['id'], 'game': game, 'at': now, 'bytes': {addr: 0, to: 0}}
        if auto:  # who came last calls, the other is rung
            call['caller'], call['keys'] = addr, (c['key'], other['key'])
        if game == TWO_CALLERS_GAME and not (c['waits'] or other['waits']):
            call['two'] = TwoCallers(addr, to)
        p, q = c['player'], other['player']
        if p != q and game != '?' and not game.startswith('code-'):  # a code needs no memory
            for one, two in ((p, q), (q, p)):
                s.games.rivals[one] = (two, now)
                s.visitors.chatted[one] = ('#' + game, s.nick_of(one), now)
        s.relays.connect(addr, to, call, now)
        for t in [t for t, o in s.calls.tokens.items() if (o is c or o is other if auto else o['id'] == c['id'])]:
            s.games.pending.pop(s.calls.tokens.pop(t)['player'], None)
        s.games.open.pop(c['id'], None)  # matched: the ID is used up
        log(f'RELAY game {c["id"]}: {addr[0]}:{addr[1]} <-> {to[0]}:{to[1]}')
