"""python3 -m unittest -v   (starts both servers on free local ports)"""
import base64
import html
import io
import json
import os
import random
import re
import socket
import struct
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from contextlib import redirect_stdout

from zone import control, doom, irc, pages, ppp, programs, rules, server, twocallers, web
from zone import relay as zone_relay

SATURN_UA = 'Mozilla/2.0 (compatible; PlanetWeb/1.114 Rally; SEGA Saturn; TV; 640,480)'


class Zone(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self._redirect = redirect_stdout(self.out)
        self._redirect.__enter__()
        self.hub = server.Hub(['#daytona'], max_per_ip=3)
        self.web, self.irc, self.relay = server.start('10.0.0.5', 0, 0, self.hub, host='127.0.0.1', relay_port=0)
        self.socks = []

    def tearDown(self):
        for s in self.socks:
            s.close()
        for s in (self.web, self.irc):
            s.shutdown()
            s.server_close()
        self.relay.close()
        self._redirect.__exit__(None, None, None)

    def get(self, path, browser=SATURN_UA):
        r = urllib.request.Request(f'http://127.0.0.1:{self.web.server_address[1]}{path}',
                                   headers={'Host': 'www.sega.com', 'User-Agent': browser})
        try:
            with urllib.request.urlopen(r) as f:
                return f.status, f.read().decode()
        except urllib.error.HTTPError as e:
            e.close()
            return e.code, ''

    def connect(self):
        s = socket.create_connection(self.irc.server_address)
        s.settimeout(0.3)
        self.socks.append(s)
        return s

    def read(self, s):
        time.sleep(0.15)
        out = b''
        try:
            while chunk := s.recv(65536):
                out += chunk
        except socket.timeout:
            pass
        return out.decode('latin1')

    def login(self, nick, pw='secret-pw'):
        # what the PlanetWeb browser sends, in its order
        s = self.connect()
        s.sendall(f'PASS {pw}\r\nNICK {nick}\r\nUSER {nick} saturn netlink :{nick}\r\n'.encode())
        return s, self.read(s)

    def test_pictures_without_the_disc(self):
        """A PC may not open file://: it gets the zone's pictures, or none."""
        path = '/netlink/lobby/daytona/index.html'
        with unittest.mock.patch.object(web, 'PICTURES', {'zone': b'GIF89a'}):
            page = self.get(path, 'Mozilla/5.0')[1]
            self.assertIn('<IMG SRC="/netlink/pictures/zone.gif" WIDTH=324', page)
            self.assertEqual(page.count('<IMG'), 1)
            self.assertEqual(self.get(path)[1].count('<IMG SRC="file://'), 5)  # a Saturn
            self.assertEqual(self.get('/netlink/pictures/zone.gif', 'Mozilla/5.0'), (200, 'GIF89a'))
            for bad in 'home_b.gif', 'zone', '../zone/web.py', '':
                self.assertEqual(self.get('/netlink/pictures/' + bad, 'Mozilla/5.0')[0], 404)
        with unittest.mock.patch.object(web, 'PICTURES', {}):
            page = self.get(path, 'Mozilla/5.0')[1]
            self.assertNotIn('<IMG', page)
            self.assertIn('<TD ALIGN=CENTER>NetLink Zone', page)

    def test_lobby_pages(self):
        code, page = self.get('/netlink/lobby/daytona/index.html')
        self.assertEqual(code, 200)
        self.assertIn(f'pwchat://10.0.0.5:{self.irc.server_address[1]}"', page)
        self.assertIn('HREF="test.html"', page)
        self.assertIn('SRC="file://zone.gif"', page)  # from the player's disc
        self.assertEqual(self.get('/netlink/lobby/rally/')[0], 200)
        code, page = self.get('/netlink/lobby/daytona/test.html')
        self.assertIn('mpathlaunch="7"', page)
        self.assertIn('pwchat://#daytona', page)
        self.assertIn('/netlink/lobby/daytona/index.html">Daytona USA: Championship Circuit Edition</A>', self.get('/')[1])  # names no game
        self.assertIn('Nobody is in the lobby right now', self.get('/')[1])  # Doom's
        self.assertIn('NetLink Zone: Daytona USA: Championship', self.get('/netlink/lobby/daytona/index.html')[1])
        for bad in ('/netlink/lobby/<b>/', '/netlink/lobby/daytona/x.html', '/etc/passwd'):
            self.assertEqual(self.get(bad)[0], 404, bad)
        self.assertIn(SATURN_UA, self.out.getvalue())

    def test_game(self):
        a, _ = self.login('alice')
        a.sendall(b'JOIN #daytona\r\n')
        self.read(a)
        code, page = self.get('/netlink/lobby/daytona/create')  # the lobby page's "Open a game"
        gid = page.split('Game ID: ')[1][:4]
        self.assertTrue(gid.isdigit() and gid[0] != '0', gid)
        self.assertIn('mpathlaunch="7"', page)
        self.assertIn(f'opened game {gid}', self.read(a))
        self.assertIn(f'join?id={gid}', self.get('/netlink/lobby/daytona/index.html')[1])
        self.assertIn(f'Game ID: {gid}', self.get(f'/netlink/lobby/daytona/join?id={gid}')[1])
        self.assertIn('That game is gone', self.get('/netlink/lobby/daytona/join?id=0000')[1])
        self.assertEqual(self.get('/netlink/dial?number=1111111'), (404, ''))  # the ISP: an ordinary call
        self.assertEqual(self.get('/netlink/dial?ip=10.0.0.3'), (404, ''))  # no number, no page opened
        # alice's bridge dials the ID, then an emulator on this host (its helper names its player)
        code, r1 = self.get(f'/netlink/dial?number={gid}')
        self.assertEqual((code, r1.split()[:2]), (200, ['relay', str(self.relay.getsockname()[1])]))
        code, r2 = self.get(f'/netlink/dial?number={gid}&ip=192.168.168.2')
        self.assertEqual(code, 200)
        self.assertNotIn(f'join?id={gid}', self.get('/netlink/lobby/daytona/index.html')[1])  # full
        self.assertIsNone(self.hub.matchmaker.dial('10.0.0.9', gid))  # a third player
        # the relay: nothing passes before the match, then everything both ways
        relay = ('127.0.0.1', self.relay.getsockname()[1])
        u1, u2 = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
        for u in (u1, u2):
            u.bind(('127.0.0.1', 0))
            u.settimeout(2)
            self.socks.append(u)
        u1.sendto(b'HELLO ' + r1.split()[2].encode(), relay)
        u1.sendto(b'early', relay)
        u2.sendto(b'HELLO ' + r2.split()[2].encode(), relay)
        self.assertEqual(u2.recv(64), b'MATCH')
        u1.sendto(b'HELLO ' + r1.split()[2].encode(), relay)  # u1 asks again, as it does every second
        self.assertEqual(u1.recv(64), b'MATCH')
        u1.sendto(b'from 1', relay)
        self.assertEqual(u2.recv(64), b'from 1')
        u2.sendto(b'from 2', relay)
        self.assertEqual(u1.recv(64), b'from 2')
        self.assertEqual(self.get(f'/netlink/dial?number={gid}&ip=10.0.0.9'), (404, ''))  # matched: the ID is used up
        # whoever opened a game's page needn't type its ID: a short number, or none, is that game
        code, page = self.get('/netlink/lobby/daytona/create')  # from 127.0.0.1, as the zone sees this test
        gid = page.split('Game ID: ')[1][:4]
        self.assertEqual(self.get('/netlink/dial?number=1111111&ip=127.0.0.1')[0], 404)  # the browser's ISP
        self.assertEqual(self.get('/netlink/dial?number=1&ip=127.0.0.1')[0], 200)
        self.assertEqual(self.get('/netlink/dial?number=%231*2*3*4%23&ip=127.0.0.1')[0], 200)  # an old code
        self.assertEqual(self.get('/netlink/dial?number=&ip=10.0.0.4')[0], 404)  # no page opened: no game
        self.get(f'/netlink/lobby/daytona/join?id={gid}')
        self.assertEqual(self.hub.state.games.pending['127.0.0.1'][0], gid)
        self.assertIsNotNone(self.hub.matchmaker.dial('10.0.0.4', gid))  # typed: works without the page
                # a player dialing again replaces its own call, it doesn't fill the game
        gid = self.hub.lobby.create_game('10.0.0.7', 'daytona')
        t1 = self.hub.matchmaker.dial('10.0.0.7', gid)
        t2 = self.hub.matchmaker.dial('10.0.0.7', gid)
        self.assertNotEqual(t1, t2)
        self.assertEqual(self.hub.lobby.open_games('daytona'), [(gid, 'a player', 'calls', 0)])
        self.assertIsNone(self.hub.matchmaker.hello(t1, ('10.0.0.7', 1)))

    def test_dial_from_the_chat(self):
        dial, hub = self.hub.matchmaker.dial, self.hub
        game = lambda token: hub.state.calls.tokens[token]['id']
        self.assertIsNone(dial('127.0.0.1', '9839'))  # never chatted: an ordinary call
        a, _ = self.login('alice')
        w, _ = self.login('watcher')
        a.sendall(b'JOIN #daytona\r\nQUIT\r\n')
        w.sendall(b'JOIN #daytona\r\n')
        self.read(w)
        hub.state.visitors.chatted['127.0.0.1'] = ('#daytona', 'alice', time.time())  # watcher shares her address
        for n in ('18007798852', '0', '00', '#1*2*3*4#', ''):  # the ISP, direct calls, no number
            self.assertIsNone(dial('127.0.0.1', n))
        t1 = dial('127.0.0.1', '9839')  # an old ID in the dial box
        gid = game(t1)
        self.assertIn(f'alice is dialing: leave the chat with Wait to play (game {gid})', self.read(w))
        self.assertIsNone(dial('10.0.0.9', '9839'))  # somebody who wasn't in the chat
        hub.state.visitors.chatted['10.0.0.2'] = ('#daytona', 'bob', time.time())
        hub.state.visitors.chatted['10.0.0.3'] = ('#rally', 'carol', time.time())
        hub.state.visitors.chatted['10.0.0.4'] = ('#daytona', 'dave', time.time() - rules.GAME_OPEN - 1)
        self.assertNotEqual(game(dial('10.0.0.3', '5')), gid)  # another game's room
        self.assertIsNone(dial('10.0.0.4', '5'))  # chatted too long ago
        t2 = dial('10.0.0.2', '1234')
        self.assertEqual(game(t2), gid)
        self.assertIsNone(hub.matchmaker.hello(t1, ('127.0.0.1', 1)))
        self.assertEqual(hub.matchmaker.hello(t2, ('10.0.0.2', 1)), ('127.0.0.1', 1))

    def test_dial_from_the_chat_after_a_miss(self):
        dial, hub = self.hub.matchmaker.dial, self.hub
        game = lambda token: hub.state.calls.tokens[token]['id']
        for n in '234':
            hub.state.visitors.chatted['10.0.0.' + n] = ('#daytona', 'p' + n, time.time())
        t = dial('10.0.0.2', '1')
        self.assertEqual(game(dial('10.0.0.2', '1')), game(t))  # redials: its own game again
        for c in hub.state.calls.tokens.values():
            c['at'] -= rules.ANSWER_TIME + 1  # 2 hung up long ago
        t3 = dial('10.0.0.3', '1')
        self.assertNotEqual(game(t3), game(t))
        self.assertEqual(game(dial('10.0.0.2', '1')), game(t3))  # 2 redials: meets 3, who is on the line
        self.assertNotEqual(game(dial('10.0.0.4', '1')), game(t3))  # a third player: a game of its own
        # a game opened in the lobby by someone in the room, not dialed yet
        hub.state.games.open.clear(), hub.state.calls.tokens.clear()
        gid = hub.lobby.create_game('10.0.0.2', 'daytona')
        hub.lobby.expect('10.0.0.2', gid)
        self.assertEqual([game(dial('10.0.0.' + n, '1')) for n in '32'], [gid, gid])

    def test_chat_after_opening_another_game(self):
        """Seen on real Saturns: one opened a rally game, then chatted in #daytona and dialed."""
        for game, meets in (('rally', False), ('daytona', True)):
            gid = self.get(f'/netlink/lobby/{game}/create')[1].split('Game ID: ')[1][:4]
            self.get('/netlink/lobby/daytona/index.html')
            a, _ = self.login('alice')
            a.sendall(b'JOIN (null)\r\nQUIT\r\n')
            self.read(a)
            self.hub.state.visitors.chatted['10.0.0.2'] = ('#daytona', 'bob', time.time())
            t1, t2 = self.hub.matchmaker.dial('127.0.0.1', '9839'), self.hub.matchmaker.dial('10.0.0.2', '9839')
            self.assertEqual(self.hub.state.calls.tokens[t1]['id'], self.hub.state.calls.tokens[t2]['id'])
            self.assertEqual(self.hub.state.calls.tokens[t1]['id'] == gid, meets)  # the lobby game only if it is this room's
            self.hub.state.games.open.clear(), self.hub.state.calls.tokens.clear()

    def ring_setup(self):
        """A caller from the chat room, and an emulator of the same room waiting on this host."""
        srv = socket.create_server(('127.0.0.1', 0))
        srv.settimeout(3)
        peer, call, probe = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(3))
        for u in (peer, call, probe):
            u.bind(('127.0.0.1', 0))
            u.settimeout(3)
        old = zone_relay.WAIT_TCP, zone_relay.WAIT_UDP, zone_relay.CALL_UDP
        self.addCleanup(lambda: [setattr(zone_relay, k, v) for k, v in zip(('WAIT_TCP', 'WAIT_UDP', 'CALL_UDP'), old)])
        zone_relay.WAIT_TCP, zone_relay.WAIT_UDP, zone_relay.CALL_UDP = srv.getsockname()[1], peer.getsockname()[1], probe.getsockname()[1]
        probe.close()
        self.socks += [srv, peer, call]
        now = time.time()
        self.hub.state.visitors.chatted = {'10.0.0.2': ('#daytona', 'bob', now), '127.0.0.1': ('#daytona', 'kronos', now)}
        relay, token = ('127.0.0.1', self.relay.getsockname()[1]), self.hub.matchmaker.dial('10.0.0.2', '9839')
        return srv, peer, call, lambda: call.sendto(b'HELLO ' + token.encode(), relay), relay

    def test_ring_a_waiting_player(self):
        srv, peer, call, hello, relay = self.ring_setup()
        hello()
        c, _ = srv.accept()
        with c:
            c.settimeout(3)
            self.assertEqual(c.recv(16), b'readyip')
            for _ in range(3):  # it rings for a while; the caller keeps asking, and is not rung for twice
                time.sleep(0.6)
                hello()
            srv.settimeout(0.2)
            self.assertRaises(socket.timeout, srv.accept)
            c.sendall(b'g2gip')
        time.sleep(0.3)
        hello()
        self.assertEqual(call.recv(64), b'MATCH')
        call.sendto(b'from the caller', relay)
        self.assertEqual(peer.recvfrom(64), (b'from the caller', ('127.0.0.1', zone_relay.CALL_UDP)))
        peer.sendto(b'from kronos', ('127.0.0.1', zone_relay.CALL_UDP))
        self.assertEqual(call.recv(64), b'from kronos')

    def test_wait_on_a_saturn(self):
        relay = ('127.0.0.1', self.relay.getsockname()[1])
        self.assertIsNone(self.hub.matchmaker.dial('127.0.0.1', '0'))  # a direct call's code, until the Wait link is used
        with urllib.request.urlopen(f'http://127.0.0.1:{self.web.server_address[1]}/netlink/lobby/daytona/wait') as r:
            self.assertEqual((r.headers['Content-Type'], r.read()), (programs.PROGRAM_TYPE, programs.WAIT_PROGRAM))
        for page in ('index.html', 'create'):  # every game has the same links
            for game in ('duke', 'bomber', 'rally', 'any-other-name'):
                self.assertRegex(self.get(f'/netlink/lobby/{game}/{page}')[1], r'<A HREF="wait(\?id=\d{4})?">')
        with urllib.request.urlopen(f'http://127.0.0.1:{self.web.server_address[1]}/netlink/lobby/duke/wait') as r:
            self.assertEqual(r.read(), programs.WAIT_PROGRAM)
        self.assertTrue(self.hub.matchmaker.waits(self.hub.matchmaker.dial('127.0.0.1', '0')))
        self.hub.state.games.open.clear(), self.hub.state.calls.tokens.clear(), self.hub.state.visitors.chatted.clear(), self.hub.state.games.waiting.clear()
        self.hub.lobby.wait('127.0.0.1', 'daytona')
        self.assertTrue(len(programs.WAIT_PROGRAM) % 4 == 0 and b'\\N3DT0\r\0' in programs.WAIT_PROGRAM)
        code, answer = self.get('/netlink/dial?number=0')
        self.assertRegex(answer, r'^relay \d+ [0-9a-f]{16} ring$')
        # A second one who waits gets its own game, and a caller from the chat finds one that waits.
        self.hub.lobby.wait('3.3.3.3', 'daytona')
        other = self.hub.matchmaker.dial('3.3.3.3', '00')
        mine = answer.split()[2]
        self.assertNotEqual(self.hub.state.calls.tokens[mine]['id'], self.hub.state.calls.tokens[other]['id'])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as a, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as b:
            for u in (a, b):
                u.settimeout(3)
            a.sendto(b'HELLO ' + mine.encode(), relay)
            time.sleep(0.2)
            self.hub.state.visitors.chatted['4.4.4.4'] = ('#daytona', 'dan', time.time())
            self.hub.desk.close_game(self.hub.state.calls.tokens[other]['id'])
            caller = self.hub.matchmaker.dial('4.4.4.4', '9839')
            self.assertEqual(self.hub.state.calls.tokens[caller]['id'], self.hub.state.calls.tokens[mine]['id'])
            b.sendto(b'HELLO ' + caller.encode(), relay)
            self.assertEqual(b.recv(64), b'MATCH')
            a.sendto(b'HELLO ' + mine.encode(), relay)
            self.assertEqual(a.recv(64), b'MATCH')
            b.sendto(b'from the caller', relay)
            self.assertEqual(a.recv(64), b'from the caller')
            self.assertIsNone(self.hub.relays.two_callers(b.getsockname()))
        # The caller first: the one who waits joins it.
        self.hub.lobby.visit('4.4.4.4', 'daytona')  # not a rematch
        caller = self.hub.matchmaker.dial('4.4.4.4', '9839')
        self.assertFalse(self.hub.matchmaker.waits(caller))
        self.assertEqual(self.hub.state.calls.tokens[self.hub.matchmaker.dial('3.3.3.3', '0')]['id'], self.hub.state.calls.tokens[caller]['id'])

    def test_dial_on_a_saturn(self):
        # DIAL_PROGRAM is WAIT_PROGRAM but for the launch code and the call to 0
        self.assertEqual(len(programs.DIAL_PROGRAM), len(programs.WAIT_PROGRAM))
        self.assertEqual(sum(a != b for a, b in zip(programs.DIAL_PROGRAM, programs.WAIT_PROGRAM)), 5)
        self.assertTrue(b'\\N3\r\0' in programs.DIAL_PROGRAM and b'\x07Ric' in programs.DIAL_PROGRAM)
        self.hub.lobby.wait('3.3.3.3', 'daytona')
        waiter = self.hub.matchmaker.dial('3.3.3.3', '0')
        self.hub.lobby.wait('127.0.0.1', 'daytona')  # it waited before: the Dial link ends that
        with urllib.request.urlopen(f'http://127.0.0.1:{self.web.server_address[1]}/netlink/lobby/daytona/dial') as r:
            self.assertEqual((r.headers['Content-Type'], r.read()), (programs.PROGRAM_TYPE, programs.DIAL_PROGRAM))
        self.assertIsNone(self.hub.matchmaker.dial('127.0.0.1', '0'))
        code, answer = self.get('/netlink/dial?number=7')  # without having been in the chat
        self.assertRegex(answer, r'^relay \d+ [0-9a-f]{16}$')
        self.assertEqual(self.hub.state.calls.tokens[answer.split()[2]]['id'], self.hub.state.calls.tokens[waiter]['id'])

    def test_rematch(self):
        """Two pairs race; after it, each game's own menu finds the same opponent, whoever comes first."""
        hub, now = self.hub, time.time()
        a, b, c, d = ('10.0.1.%d' % n for n in range(1, 5))
        game = lambda token: hub.state.calls.tokens[token]['id']
        def race(waiter, caller):
            t1, t2 = hub.matchmaker.dial(waiter, '0'), hub.matchmaker.dial(caller, '7')
            self.assertEqual(game(t1), game(t2))
            hub.matchmaker.hello(t1, (waiter, 1)), self.assertTrue(hub.matchmaker.hello(t2, (caller, 1)))
        for w, x in ((a, b), (c, d)):
            hub.lobby.wait(w, 'daytona'), hub.lobby.wait(x, 'daytona', waits=False)
            race(w, x)
        for p in (a, b, c, d):  # a race longer than GAME_OPEN
            hub.state.visitors.chatted[p] = (*hub.state.visitors.chatted[p][:2], now - rules.GAME_OPEN - 60)
        ta, tc = hub.matchmaker.dial(a, '0'), hub.matchmaker.dial(c, '0')
        td = hub.matchmaker.dial(d, '7194')
        self.assertEqual((game(td), game(ta) != game(tc)), (game(tc), True))
        hub.lobby.wait('10.0.1.9', 'daytona', waits=False)
        t9 = hub.matchmaker.dial('10.0.1.9', '7')
        self.assertNotIn(game(t9), (game(ta), game(tc)))  # a stranger takes neither
        hub.desk.close_game(game(ta))
        tb = hub.matchmaker.dial(b, '7')  # the caller first: not to 9, who is on the line too
        self.assertEqual(game(hub.matchmaker.dial(a, '0')), game(tb))
        self.assertEqual(hub.matchmaker.to_ring(tb), [a])
        hub.desk.close_game(game(tb))
        hub.lobby.visit(b, 'daytona')  # b goes back to the web pages: a is free as well
        ta = hub.matchmaker.dial(a, '0')
        self.assertFalse({a, b} & set(hub.state.games.rivals))
        self.assertEqual(game(ta), game(t9))  # and meets the stranger, who is still on the line

    def test_wait_in_the_other_games(self):
        """Their discs, patched to call 0 to wait, need no Wait link: the lobby page or the chat tells the game."""
        hub, me, port = self.hub, '127.0.0.1', 0
        for game in ('rally', 'bomber', 'duke', 'virtualon'):
            gid = self.get(f'/netlink/lobby/{game}/create')[1].split('Game ID: ')[1][:4]
            hub.lobby.expect('10.0.2.2', gid)  # who joined it on the lobby page
            for again in (False, True):  # then a rematch from the games' own menus
                code, body = self.get(f'/netlink/dial?number=0&ip={me}')
                self.assertTrue(code == 200 and body.split()[3:] == ['ring'], body)
                w, c = body.split()[2], hub.matchmaker.dial('10.0.2.2', '1')
                self.assertEqual((hub.state.calls.tokens[w]['id'], hub.matchmaker.waits(c)), (hub.state.calls.tokens[c]['id'], False))
                self.assertEqual(hub.state.calls.tokens[w]['id'] == gid, not again)
                port += 1
                self.assertIsNone(hub.matchmaker.hello(w, (me, port)))
                self.assertEqual(hub.matchmaker.hello(c, ('10.0.2.2', port)), (me, port))
            hub.lobby.visit(me, game)
        hub.state.visitors.chatted = {'10.0.2.3': ('#duke', 'eve', time.time()), '10.0.2.4': ('#daytona', 'fay', time.time())}
        self.assertTrue(hub.matchmaker.waits(hub.matchmaker.dial('10.0.2.3', '0')))
        self.assertIsNone(hub.matchmaker.dial('10.0.2.4', '0'))  # Daytona: only after its Wait link

    def test_codes_of_patched_discs(self):
        """Japanese SegaNet games: no lobby, no browser. #0xx# waits for a caller of #nxx#."""
        hub, n = self.hub, [0]

        def call(ip, code):
            code_, body = self.get(f'/netlink/dial?number={code.replace("#", "%23")}&ip={ip}')
            self.assertEqual(code_, 200)
            return ip, body.split()[2], body.endswith(' ring')

        def meet(first, second):
            (a, ta, wa), (b, tb, wb) = first, second
            self.assertNotEqual(wa, wb)
            n[0] += 1
            self.assertIsNone(hub.matchmaker.hello(ta, (a, n[0])))
            n[0] += 1
            self.assertEqual(hub.matchmaker.hello(tb, (b, n[0])), (a, n[0] - 1))

        w = call('127.0.0.1', '#012#')
        game = lambda c: hub.state.calls.tokens[c[1]]['id']
        self.assertTrue(w[2])
        self.assertNotEqual(game(call('10.0.3.4', '#113#')), game(w))  # another game
        self.assertNotEqual(game(call('10.0.3.5', '#012#')), game(w))  # two who wait
        meet(w, call('10.0.3.2', '#112#'))
        c = call('10.0.3.2', '#112#')  # who dials first doesn't matter, and nobody is tied to its last opponent
        self.assertEqual(game(c), next(g for g, v in hub.state.games.open.items() if v['by'] == '10.0.3.5'))
        hub.state.games.open.clear(), hub.state.calls.tokens.clear()
        c = call('10.0.3.2', '#112#')
        self.assertNotEqual(game(call('10.0.3.6', '#112#')), game(c))  # two who dial
        meet(c, call('10.0.3.7', '#012#'))
        hub.state.games.open.clear(), hub.state.calls.tokens.clear()  # 10.0.3.6 still calls
        (ip, tw, _), (_, tc, _) = call('10.0.3.8', '#012#'), call('10.0.3.8', '#112#')  # two Saturns behind one address
        self.assertIsNone(hub.matchmaker.hello(tw, (ip, 91)))
        self.assertIsNone(hub.matchmaker.hello(tc, (ip, 92)))  # until 91 is heard again: it could be this Saturn's last call
        self.assertEqual(hub.matchmaker.hello(tw, (ip, 91)), (ip, 92))
        self.assertEqual((hub.state.games.rivals, hub.state.visitors.chatted), ({}, {}))
        for bad in ('#12#', '#1234#', '#1*2*3*4#', '#١١١#'):
            self.assertIsNone(hub.matchmaker.dial('10.0.3.9', bad))

    def test_discs_that_take_any_name(self):
        """000xx: everybody dials the same; the zone pairs any number of players and tells one of each pair to call."""
        hub, port, relay = self.hub, [100], ('127.0.0.1', self.relay.getsockname()[1])

        def call(ip, number='00081'):
            code, body = self.get(f'/netlink/dial?number={number}&ip={ip}')
            self.assertTrue(code == 200 and body.split(' ', 3)[3] == 'ring', body)
            port[0] += 1
            return body.split()[2], (ip, port[0])

        a, gone, c, other = call('10.0.4.1'), call('10.0.4.2'), call('10.0.4.4'), call('10.0.4.3', '00082')
        self.assertIsNone(hub.matchmaker.hello(*a))
        self.assertIsNone(hub.matchmaker.hello(*other))  # another game
        self.assertEqual(hub.matchmaker.hello(*c), a[1])  # the one in between never came: no matter
        self.assertEqual((hub.matchmaker.hello(*a), hub.relays.is_caller(a[1]), hub.relays.is_caller(c[1])), (c[1], False, True))
        waiting = [call(f'10.0.4.{n}') for n in (5, 6)]
        for n, w in enumerate(waiting):
            self.assertEqual(hub.matchmaker.hello(*w), waiting[0][1] if n else None)
        d, e, f = call('10.0.4.7'), call('10.0.4.7'), call('10.0.4.7')  # Saturns behind one address, or one that redials
        self.assertIsNone(hub.matchmaker.hello(*d))
        self.assertIsNone(hub.matchmaker.hello(*e))
        self.assertEqual(hub.matchmaker.hello(*d), e[1])
        self.assertIsNone(hub.matchmaker.hello(*f))
        for _ in range(9):
            call('10.0.4.8')
        self.assertEqual(sum(t['player'] == '10.0.4.8' for t in hub.state.calls.tokens.values()), 4)
        self.assertEqual((hub.state.games.open, hub.state.games.rivals, hub.state.visitors.chatted), ({}, {}, {}))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u1, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u2:
            u1.settimeout(3), u2.settimeout(3)
            t1, t2 = call('127.0.0.1', '00083')[0].encode(), call('10.0.4.9', '00083')[0].encode()
            u1.sendto(b'HELLO ' + t1, relay)
            time.sleep(.2)
            u2.sendto(b'HELLO ' + t2, relay)
            self.assertEqual(u2.recv(64), b'MATCH CALL')
            u1.sendto(b'HELLO ' + t1, relay)
            self.assertEqual(u1.recv(64), b'MATCH')

    def test_doom(self):
        """00091: the zone is the lobby and the server of the game, for 2 to 8 players."""
        now, out = [1000.0], {}
        d = doom.Doom(lambda data, addr: out.setdefault(addr, []).append(data), lambda: now[0])
        seq, screens = {}, {}

        def say(n, *message):  # each datagram twice, with the ones before
            chunks = seq.setdefault(n, [])
            chunks.append(doom.seal(message) + doom.DATA + str(len(chunks)).encode())
            for _ in 0, 1:
                self.assertTrue(d.feed(('10.0.5.1', n), doom.PACKET.join(chunks[:-6:-1])))

        def heard(n):  # the messages since the last time, but for the lobby's lines, which go to the screen
            got = []
            for g in out.pop(('10.0.5.1', n), [])[::2]:
                g = g.split(doom.PACKET)[0].rpartition(doom.DATA)[0]
                self.assertLessEqual(len(g), 128)  # what the bridges take
                while g[:1] == b'\xd4':
                    self.assertEqual(doom.seal(g[:34]), g[:35])
                    screens.setdefault(n, {})[g[1]] = g[2:34].decode()
                    g = g[35:]
                if g:
                    self.assertEqual(doom.seal(g[:-1]), g)
                    got.append(g[:-1])
            return got

        def key(n, button=0):
            say(n, 0xE2, button >> 8, button & 255)

        def screen(n):  # what the player sees once the last change has arrived
            for _ in range(8):
                key(n)
                self.assertEqual(heard(n), [])
            return '\n'.join(screens[n][row].rstrip() for row in range(doom.ROWS))

        def enter(n, name=b'', kind=doom.DEATHMATCH, level=5):
            d.join(('10.0.5.1', n), 'token')
            seq.pop(n, None)
            say(n, 0xE0, 2, kind, level, 2, 0, 0, 0, n, *name.ljust(12, b'\0'))

        self.assertFalse(d.feed(('9.9.9.9', 1), b'x'))
        eight = range(100, 108)
        for n in eight:
            enter(n, b'Ann\0junk' if n == 100 else b'B\xffb<dataSpli' if n == 101 else b'')
        self.assertIn('8 CONNECTED', screen(107))
        self.assertIn('  ANN           FREE\n  B B<DATASPLI  FREE\n  PLAYER 1      FREE\n  PLAYER 2', screen(107))
        key(100, doom.A)  # creates a game
        self.assertIn('WAITING FOR PLAYERS', screen(100))
        key(100, doom.START)  # alone: nothing
        self.assertIn("  ANN          1/2 DEATH MAP 5\n", screen(101))
        for n in 101, 102:
            key(n, doom.DOWN)
            self.assertIn("+ ANN          1/2", screen(n))
        key(101, doom.A)
        key(102, doom.A)  # too late
        self.assertIn("ANN'S GAME", screen(101))
        self.assertIn('ANN STARTS THE GAME', screen(101))
        self.assertIn('  ANN           IN ANN\n  B B<DATASPLI  IN ANN\n', screen(102))
        self.assertNotIn('MAP', screen(102))
        key(101, doom.RIGHT)  # only the one who created it changes it
        key(100, doom.LEFT)  # not less than are in
        self.assertIn('+ PLAYERS     2', screen(100))
        for _ in range(9):
            key(100, doom.RIGHT)
        self.assertIn('2 OF 8 PLAYERS ARE IN\n\n  1 ANN\n  2 B B<DATASPLI\n  3 ...', screen(101))
        for button in doom.DOWN, doom.RIGHT:
            key(100, button)
        self.assertIn('  PLAYERS     2\n+ MODE        COOPERATIVE\n', screen(100))  # the maps have places for two
        for button in doom.UP, *[doom.RIGHT] * 6:
            key(100, button)
        self.assertIn('+ PLAYERS     8\n  MODE        DEATHMATCH\n', screen(100))
        for button in doom.DOWN, doom.DOWN, doom.PAGE_LEFT, doom.LEFT, doom.DOWN, doom.RIGHT, doom.RIGHT:
            key(100, button)
        self.assertIn('LEVEL       53\n+ DIFFICULTY  ULTRA VIOLENCE\n  START THE GAME', screen(100))
        for n in eight[2:]:
            key(n, doom.DOWN)
            key(n, doom.C)
        self.assertIn('8 OF 8 PLAYERS ARE IN', screen(107))
        names = ['ANN', 'B B<DATASPLI'] + [f'PLAYER {i}' for i in range(1, 7)]
        self.assertEqual(d.status(), ([(names, 'deathmatch', 53, 8, False)], []))
        for n in eight:
            heard(n)
        key(100, doom.START)
        starts = [[bytes([0xD1, slot, 8, rules.DOOM_DELAY, 2, 53, 3]) + bytes(b for i in eight for b in (0, 0, 0, i))]
                  for slot in range(8)]
        self.assertEqual([heard(n) for n in eight], starts)
        key(103)  # did not get it
        self.assertEqual(heard(103), starts[3])
        for n in eight:
            self.assertEqual(heard(100), [])
            say(n, 0xE1, 1)
        self.assertEqual([heard(n) for n in eight], [[b'\xd2\x01']] * 8)
        for n in eight:
            self.assertEqual(heard(100), [])
            say(n, 0xEE, 0, 7, 0x10, n)
        self.assertEqual([heard(n) for n in eight], [[b'\xde\0\xff' + bytes(b for i in eight for b in (0x10, i))]] * 8)

        enter(200, b'COO', doom.COOP)  # meanwhile others go on in the lobby
        enter(201, b'DEE', 0, 99)
        self.assertIn('ANN           PLAYING', screen(201))
        self.assertEqual(d.status(), ([(names, 'deathmatch', 53, 8, True)], ['COO', 'DEE']))
        page = pages.games_page(['#duke'], *d.status())
        self.assertIn("<LI>ANN's game, deathmatch, level 53: <B>playing now</B> (ANN, B B&lt;DATASPLI, PLAYER 1,", page)
        self.assertIn('<LI>In the lobby: COO, DEE\n', page)
        self.assertIn('docs/doom.md">how to patch the disc</A>', page)
        self.assertIn('AND 2 MORE', screen(201))
        key(200, doom.A)
        for button in doom.DOWN, doom.A:
            key(201, button)
        self.assertIn('MODE        COOPERATIVE', screen(201))
        key(200, doom.B)  # its creator closes it
        self.assertIn('+ CREATE A GAME\n\n', screen(201))
        key(201, doom.A)
        self.assertIn('LEVEL       59', screen(201))
        key(201, doom.DOWN)
        key(201, doom.RIGHT)
        for button in doom.DOWN, doom.A:
            key(200, button)
        key(200, doom.B)  # leaves
        self.assertIn('1 OF 2', screen(201))
        key(200, doom.DOWN)
        key(200, doom.A)
        heard(200), heard(201)
        key(201, doom.START)
        self.assertEqual(d.status()[0][1], (['DEE', 'COO'], 'co-op', 59, 2, True))  # its creator first, who called last
        self.assertEqual([heard(n)[0][:7] for n in (201, 200)], [bytes([0xD1, i, 2, rules.DOOM_DELAY, 1, 59, 2]) for i in (0, 1)])
        for n, check in (200, 1), (201, 2):  # the games no longer agree
            say(n, 0xE1, 1)
        for n, check in (200, 1), (201, 2):
            say(n, 0xEE, 0, check, 0, 0)
        self.assertEqual([heard(n)[-1] for n in (200, 201)], [b'\xd3\x02'] * 2)

        enter(60, b'EVE')
        key(60, doom.B)  # hangs up
        self.assertEqual(heard(60)[-1], b'\xd3\x01')
        for _ in range(rules.DOOM_LOST + 2):  # player 100 stays on the line, 101 to 107 don't
            d.feed(('10.0.5.1', 100), b'PING_SHIRO')
            self.assertEqual(out[('10.0.5.1', 100)].count(b'PONG_SHIRO'), 1)
            out.pop(('10.0.5.1', 100))
            now[0] += 1
        self.assertEqual(list(d.consoles), [('10.0.5.1', 100)])
        enter(90)
        d.join(('10.0.5.1', 91), 'token')
        say(91, 0xE0, 1, *[2] * 19)  # another version
        self.assertIsNone(d.consoles['10.0.5.1', 91].hello)
        self.assertIn('1 CONNECTED', screen(90))

    def test_lobby_on_a_pc_and_reload(self):
        saturn = self.get('/netlink/lobby/bomber/index.html')[1]
        pc = self.get('/netlink/lobby/bomber/index.html', browser='Mozilla/5.0 (X11; Linux)')[1]
        for page in saturn, pc:
            self.assertIn('<META HTTP-EQUIV="REFRESH" CONTENT="30; URL=/netlink/lobby/bomber/index.html?auto=1">', page)
            self.assertIn('<A HREF="quick">', page)
        self.assertIn('<A HREF="file://netlink.htm">', saturn)
        self.assertIn('<A HREF="wait">', saturn)
        self.assertIn('<A HREF="/">', pc)
        self.assertNotRegex(pc, r'<A HREF="(file|pwchat|wait|dial)')
        # Quick Link: opens a game, then shows the same one instead of a second
        gid = re.search(r'Game ID: (\d{4})', self.get('/netlink/lobby/quicktest/quick')[1])[1]
        self.assertIn(f'Game ID: {gid}', self.get('/netlink/lobby/quicktest/quick')[1])
        # a page that loads itself again does not end the rematches
        rivals = self.hub.state.games.rivals
        rivals['127.0.0.1'] = ('10.9.9.9', time.time())
        self.get('/netlink/lobby/duke/index.html?auto=1')
        self.assertIn('127.0.0.1', rivals)
        self.get('/netlink/lobby/duke/index.html')
        self.assertNotIn('127.0.0.1', rivals)
        # no name typed: the one the Saturn gave the chat
        self.assertIn('The others see you as "a player"', saturn)
        self.hub.lobby.chats('127.0.0.1', '#duke', 'carol')
        self.assertIn('You are <B>carol</B>', self.get('/netlink/lobby/duke/index.html')[1])

    def test_name_from_the_saturns_login(self):
        name = lambda: self.hub.lobby.name_of('127.0.0.1')
        login = lambda n: self.get('/netlink/login?name=' + n)[0]
        self.assertEqual((login('rob'), name()), (200, 'rob'))
        self.assertIn('You are <B>rob</B>', self.get('/netlink/lobby/duke/index.html')[1])
        self.assertEqual((login('kim'), name()), (200, 'kim'))  # changed on the Saturn
        self.assertEqual((login('a%20b'), login(''), name()), (404, 404, 'kim'))
        self.hub.lobby.visit('10.0.0.8', 'duke', 'Ann')
        self.assertEqual((login('ann'), name()), (404, 'kim'))  # somebody else's
        self.get('/netlink/lobby/duke/name?n=typed')
        self.assertEqual((login('kim'), login('rob'), name()), (200, 200, 'typed'))

    def test_each_seganet_game_has_its_guide(self):
        page = pages.games_page([])
        for number, title in rules.TITLES.items():
            if number != rules.DOOM[3:]:
                address = pages.SEGANET_GUIDES[title]
                self.assertIn(f'<A HREF="{address}">{html.escape(title)}</A>', page)
                guide = os.path.join(os.path.dirname(os.path.abspath(__file__)), address.split('/main/')[1])
                with open(guide, encoding='utf-8') as f:
                    self.assertIn(f'make disc GAME={number} ', f.read())

    def test_doom_call(self):
        """From the dialed number to the game, over the relay's socket."""
        relay = ('127.0.0.1', self.relay.getsockname()[1])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as a, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as b:
            for n, u in enumerate((a, b)):
                u.settimeout(3)
                code, body = self.get('/netlink/dial?number=00091')
                self.assertRegex(body, r'^relay \d+ [0-9a-f]{16}$')  # no ring: Doom dials, and waits for CONNECT
                for _ in 0, 1:  # the first MATCH may get lost
                    u.sendto(b'HELLO ' + body.split()[2].encode(), relay)
                    self.assertEqual(u.recv(64), b'MATCH')
                u.sendto(doom.seal([0xE0, 2, 1, 1, 0, 0, 0, 0, n, *bytes(12)]) + doom.DATA + b'0', relay)
                self.assertEqual(u.recv(999)[:2], b'\xd4\0')
            for n, u, button in (1, a, doom.A), (1, b, doom.DOWN), (2, b, doom.A), (2, a, doom.START):
                u.sendto(doom.seal([0xE2, button >> 8, button & 255]) + doom.DATA + str(n).encode(), relay)
                time.sleep(.1)
            for u, start in (a, b'\xd1\0\x02'), (b, b'\xd1\x01\x02'):
                while not u.recv(999).startswith(start):
                    pass
            hello = doom.seal([0xE0, 2, 1, 1, 0, 0, 0, 0, 0, *bytes(12)])  # a quits: both are in the lobby again, and play again
            a.sendto(hello + doom.DATA + b'3', relay)
            while b.recv(999)[:2] != b'\xd3\x01':
                pass
            b.sendto(hello + doom.DATA + b'3', relay)
            for n, u, button in (4, a, doom.A), (4, b, doom.DOWN), (5, b, doom.A), (5, a, doom.START):
                time.sleep(.1)
                u.sendto(doom.seal([0xE2, button >> 8, button & 255]) + doom.DATA + str(n).encode(), relay)
            for u, start in (a, b'\xd1\0\x02'), (b, b'\xd1\x01\x02'):
                while not u.recv(999).startswith(start):
                    pass
            a.sendto(doom.seal([0xE3, 2, 4]) + doom.DATA + b'6', relay)  # a has an error: b hears at once, both go on
            while b.recv(999)[:2] != b'\xd3\x01':
                pass
            for n, u, button in (7, a, doom.A), (7, b, doom.DOWN), (8, b, doom.A), (8, a, doom.START):
                if n == 7:
                    u.sendto(hello + doom.DATA + b'%d' % n, relay)
                time.sleep(.1)
                u.sendto(doom.seal([0xE2, button >> 8, button & 255]) + doom.DATA + b'%d' % (n + 2), relay)
            for u, start in (a, b'\xd1\0\x02'), (b, b'\xd1\x01\x02'):
                while not u.recv(999).startswith(start):
                    pass
            u1 = self.hub.matchmaker.dial('10.0.5.9', '00081')  # another game from the same port
            a.sendto(b'HELLO ' + u1.encode(), relay)
            time.sleep(.2)
            self.assertNotIn(a.getsockname(), [c for c in self.hub.relays.pairs])
            b.recv(999)  # the start again
            self.assertEqual(b.recv(99)[:2], b'\xd3\x01')

    def test_lobby_of_any_name_discs(self):
        """Players see each other, and one who picked an opponent meets only that one; without a pick, anyone."""
        hub, port = self.hub, [200]
        keys = {n: f'{i:016x}' for i, n in enumerate(('Anna', 'Marc', 'Tom', 'Lea'), 1)}

        def call(name, ip, number='00082'):
            code, body = self.get(f'/netlink/dial?number={number}&ip={ip}&name={name}&key={keys[name]}')
            self.assertEqual(code, 200)
            port[0] += 1
            return body.split()[2], (ip, port[0])

        def pick(name, whom):
            who = next((o['id'] for o in hub.players.rows() if o['name'] == whom), '')
            r = urllib.request.Request(f'http://127.0.0.1:{self.web.server_address[1]}/netlink/players?key={keys[name]}&pick={who}',
                                       data=b'')
            with urllib.request.urlopen(r) as f:
                return f.read().decode()

        self.assertIn('Nobody is here', self.get('/netlink/players')[1])
        for n in ('Anna', 'Marc'):
            self.assertIn('not calling yet', self.get(f'/netlink/players?key={keys[n]}&name={n}')[1])
        self.assertIn('You only play <b>Marc</b>', pick('Anna', 'Marc'))
        self.assertIn('Anna <b>picked you</b>', self.get(f'/netlink/players?key={keys["Marc"]}')[1])
        tom, anna = call('Tom', '10.0.5.3'), call('Anna', '10.0.5.1')
        self.assertIsNone(hub.matchmaker.hello(*tom))
        self.assertIsNone(hub.matchmaker.hello(*anna))  # not Tom
        self.assertIsNone(hub.matchmaker.hello(*tom))
        seen = self.get('/netlink/players')[1]
        self.assertIn('waiting for Puzzle Bobble 3', seen)
        self.assertNotIn('<button', seen)  # no key: only a look
        for secret in (*keys.values(), '10.0.5.'):
            self.assertNotIn(secret, seen)
            self.assertNotIn(secret, self.get(f'/netlink/players?key={"f" * 16}')[1])
        pick('Marc', 'Anna')
        marc = call('Marc', '10.0.5.1')  # two Saturns in one home
        self.assertEqual(hub.matchmaker.hello(*marc), anna[1])
        self.assertEqual(hub.matchmaker.hello(*anna), marc[1])
        self.assertEqual({o['name']: o['state'] for o in hub.players.rows() if o['name'] != 'Player'},
                         {'Tom': 'waits', 'Anna': 'plays', 'Marc': 'plays'})
        again = call('Tom', '10.0.5.3')
        self.assertIsNone(hub.matchmaker.hello(*again))  # the same Saturn never meets itself
        lea = call('Lea', '10.0.5.4')
        pick('Lea', 'Marc')
        self.assertIsNone(hub.matchmaker.hello(*lea))
        self.assertIn('You play anyone', pick('Lea', 'nobody'))  # changed on the line
        self.assertIn(hub.matchmaker.hello(*lea), (tom[1], again[1]))
        # Tom waits for anyone, Anna picked Marc, Marc nobody: Marc is Anna's, if she comes in time
        hub.state.calls.tokens.clear(), hub.state.relays.pairs.clear()
        pick('Marc', ''), pick('Lea', '')
        tom, anna = call('Tom', '10.0.5.3'), call('Anna', '10.0.5.1')  # Anna's modem still connects
        marc = call('Marc', '10.0.5.2')
        self.assertIsNone(hub.matchmaker.hello(*tom))
        self.assertIsNone(hub.matchmaker.hello(*marc))
        self.assertIsNone(hub.matchmaker.hello(*tom))
        self.assertEqual(hub.matchmaker.hello(*anna), marc[1])
        anna, marc = call('Anna', '10.0.5.1'), call('Marc', '10.0.5.2')
        self.assertIsNone(hub.matchmaker.hello(*marc))
        hub.state.calls.tokens[marc[0]]['since'] -= rules.ANSWER_TIME + 1
        self.assertEqual(hub.matchmaker.hello(*marc), tom[1])
        with hub.state.lock:
            for p in hub.state.players.known.values():
                if p['name'] == 'Marc':
                    p['at'] -= rules.PLAYER_KEPT + 1  # gone for good: who picked him takes anyone
        hub.players.rows()
        self.assertEqual({p['pick'] for p in hub.state.players.known.values()}, {''})
        for i in range(20):
            hub.players.seen(f'{i + 99:016x}', '<b>', '10.0.6.6')
        self.assertEqual(sum(p['ip'] == '10.0.6.6' for p in hub.state.players.known.values()), rules.PLAYERS_PER_IP)
        self.assertNotIn(keys['Anna'], self.out.getvalue())

    def test_choose_an_opponent(self):
        """The Dial link of a game's page calls that game, not the first one waiting."""
        for n in '56':
            self.hub.lobby.wait('10.0.1.' + n, 'daytona')
            token = self.hub.matchmaker.dial('10.0.1.' + n, '0')
        gid = self.hub.state.calls.tokens[token]['id']
        self.assertEqual(len(self.hub.lobby.open_games('daytona')), 2)
        page = self.get(f'/netlink/lobby/daytona/join?id={gid}')[1]
        self.assertLess(page.index(f'HREF="dial?id={gid}"'), page.index('xs028000'))
        self.assertNotIn('HREF="wait', page)  # that player waits already
        web = f'http://127.0.0.1:{self.web.server_address[1]}/netlink/lobby/daytona/'
        with urllib.request.urlopen(f'{web}dial?id={gid}') as r:
            self.assertEqual(r.read(), programs.DIAL_PROGRAM)
        self.assertEqual(self.hub.state.calls.tokens[self.hub.matchmaker.dial('127.0.0.1', '7')]['id'], gid)
        self.get('/netlink/lobby/daytona/join?id=' + next(g for g in self.hub.state.games.open if g != gid))
        urllib.request.urlopen(web + 'dial').close()  # the lobby's own link forgets the page opened before
        self.assertNotIn('127.0.0.1', self.hub.state.games.pending)

    def test_two_want_the_same_opponent(self):
        hub, join = self.hub, lambda g: self.get(f'/netlink/lobby/duke/join?id={g}')[1]
        hub.lobby.wait('10.0.1.5', 'duke')
        gid = hub.state.calls.tokens[hub.matchmaker.dial('10.0.1.5', '0')]['id']
        self.assertIn('who waits for your call', join(gid))
        self.assertTrue(hub.lobby.take('10.0.1.6', 'duke', gid))  # another caller picks Dial first
        self.assertNotIn(gid, self.get('/netlink/lobby/duke/index.html')[1])
        other = hub.lobby.create_game('10.0.1.8', 'duke')
        self.assertTrue(hub.lobby.take('10.0.1.6', 'duke', other))
        self.assertIn(gid, self.get('/netlink/lobby/duke/index.html')[1])  # it holds one game at a time
        self.assertTrue(hub.lobby.take('10.0.1.6', 'duke', gid))
        self.assertIn('another player took it', join(gid))
        code, page = self.get(f'/netlink/lobby/duke/dial?id={gid}')  # from the page opened before: no program
        self.assertIn('just took that game', page)
        self.assertIsNone(hub.matchmaker.dial('127.0.0.1', gid))
        self.assertTrue(hub.lobby.take('10.0.1.5', 'duke', gid))  # who opened it is never locked out
        self.assertEqual(hub.state.calls.tokens[hub.matchmaker.dial('10.0.1.6', '7')]['id'], gid)
        self.assertFalse(hub.lobby.take('127.0.0.1', 'duke', gid))
        hub.state.games.open[gid]['calls'].pop('10.0.1.6')
        hub.state.games.open[gid]['held'] = ('10.0.1.6', time.time() - rules.HOLD - 1)  # it never dialed
        self.assertIn(f'dial?id={gid}', join(gid))
        self.assertFalse(hub.lobby.take('127.0.0.1', 'daytona', gid))
        self.assertFalse(hub.lobby.take('127.0.0.1', 'duke', 'x'))

    def test_names(self):
        hub, lobby = self.hub, lambda q='index.html': self.get('/netlink/lobby/duke/' + q)[1]
        hub.lobby.create_game('10.0.1.9', 'duke')
        hub.lobby.wait('10.0.1.7', 'duke')
        t = hub.matchmaker.dial('10.0.1.7', '0')
        self.assertEqual(hub.lobby.visit('10.0.1.7', 'duke', 'Bob'), '')  # a name given late reaches the open game
        page = lobby()
        self.assertIn('>Play Bob</A>: <B>waits now</B>', page)
        self.assertLess(page.index('Play Bob'), page.index('>Play a player</A>: not on the line yet'))
        hub.state.calls.tokens[t]['since'] -= 185
        self.assertIn('<B>waits now for 3 min</B>', lobby())
        hub.state.calls.tokens[t].update(addr=('10.0.1.7', 1), at=time.time() - rules.HELLO_LOST - 1)  # hung up
        self.assertIn('>Play Bob</A>: not on the line yet', lobby())
        self.assertIn('Another player has that name', lobby('name?n=bOB'))
        for bad in ('a%20b', '%3Cb%3E', 'x' * 17, '%C3%A9'):
            self.assertIn('Use 1 to 16 letters', lobby('name?n=' + bad))
        self.assertNotIn('127.0.0.1', hub.state.visitors.names)
        self.assertIn('You are <B>will_2</B>', lobby('name?n=will_2'))
        self.assertIn('VALUE="will_2"', lobby('name'))  # the form
        self.assertIn('VALUE="will_2"', lobby('name?n='))
        gid = hub.lobby.create_game('127.0.0.1', 'duke')
        self.assertEqual(hub.state.games.open[gid]['nick'], 'will_2')
        hub.state.visitors.names['10.0.1.7'] = ('Bob', time.time() - rules.NAME_KEPT - 1)
        self.assertIn('You are <B>Bob</B>', lobby('name?n=Bob'))  # free again

    def callers(self):
        """Two Daytona callers matched by the zone: their addresses and TwoCallers."""
        a, b = ('1.1.1.1', 1000), ('2.2.2.2', 2000)
        gid = self.hub.lobby.create_game(a[0], 'daytona')
        self.hub.matchmaker.hello(self.hub.matchmaker.dial(a[0], gid), a)
        self.hub.matchmaker.hello(self.hub.matchmaker.dial(b[0], gid), b)
        return a, b, self.hub.relays.two_callers(a)

    def test_only_two_daytona_callers_are_translated(self):
        a, b, two = self.callers()
        self.assertIsNotNone(two)
        self.assertIs(two, self.hub.relays.two_callers(b))
        gid = self.hub.lobby.create_game(a[0], 'segarally')
        self.hub.matchmaker.hello(self.hub.matchmaker.dial(a[0], gid), a)
        self.hub.matchmaker.hello(self.hub.matchmaker.dial(b[0], gid), b)
        self.assertEqual(self.hub.relays.relay_to(a), b)
        self.assertIsNone(self.hub.relays.two_callers(a))
        t = self.hub.matchmaker.dial(a[0], self.hub.lobby.create_game(a[0], 'daytona'))  # answered by a waiting player
        self.hub.matchmaker.hello(t, a)
        self.hub.matchmaker.hello(self.hub.matchmaker.answer(t, b[0]), b)
        self.assertEqual(self.hub.relays.relay_to(a), b)
        self.assertIsNone(self.hub.relays.two_callers(a))

    def test_two_callers(self):
        a, b, two = self.callers()
        sent, got = {a: 0, b: 0}, {a: b'', b: b''}
        heard = {a: 0, b: 0}

        def say(who, data):
            """Modem bytes from one player; got collects what each receives."""
            out = two.feed(who, data + twocallers.DATA + str(sent[who]).encode())
            sent[who] += 1
            for to, d in out:
                pay, _, n = d.split(twocallers.PACKET)[0].rpartition(twocallers.DATA)
                if int(n) == heard[to]:
                    heard[to] += 1
                    got[to] += pay

        def frames(who):
            f = [ppp.unstuff(x) for x in got[who].split(b'\x7e') if x]
            got[who] = b''
            for x in f:
                self.assertEqual(ppp.fcs16(x), 0xf0b8)
            return [x[:-2] for x in f]

        def tcp(port, seq, ack, flags, data=b''):
            p = bytearray(ppp.ip_packet(3000, seq, ack, flags, data))
            p[12:16], p[16:20], p[20:22] = ppp.CALLER, ppp.WAITER, struct.pack('>H', port)
            return ppp.stuff(b'\x21' + p)

        # each asks for the caller's address; the other must hear the waiter's, and its answer come back right
        say(a, ppp.stuff(b'\x80\x21\x01\x01\x00\x0a\x03\x06' + ppp.CALLER))
        self.assertEqual(frames(b), [b'\x80\x21\x01\x01\x00\x0a\x03\x06' + ppp.WAITER])
        say(b, ppp.stuff(b'\x80\x21\x02\x01\x00\x0a\x03\x06' + ppp.WAITER))
        self.assertEqual(frames(a), [b'\x80\x21\x02\x01\x00\x0a\x03\x06' + ppp.CALLER])

        # the first connection, as recorded from a caller; the answer is what a real waiting game sent
        w = ppp.words
        fields = [w(0x50, 0xffffffff)[:4], b'\xff' * 8 + w(200) + bytes(64), b"I'm a new player!\0\0\0", b'\0\xad\xbe\xef',
                  w(0x4b8), w(0x12345678), b'', b'', b'']
        blob = w(4, 1) + b''.join(w(len(f)) + f for f in fields)
        rest = w(0x4b8, 4, 0, 0, 0, 0, 0xffffffff, 0, 0x12345678, 0x12345678, 0)
        stream = w(1) + w(0x29a, 0x10006) + w(len(blob)) + blob + rest
        fields[3], fields[4] = b'MISSING OPPONENT VALUE!\0', bytes(4)
        blob = w(4, 1) + b''.join(w(len(f)) + f for f in fields)
        answer = w(1) + w(0x29a, 0x10006) + w(len(blob)) + blob + w(0, 0, 0, 0x12345678, 0x12345678)
        reply = {a: b'', b: b''}
        for who in (a, b):
            say(who, tcp(1024, 5000, 0, 2))
            p = frames(who)[0][1:]
            self.assertEqual(struct.unpack('>HHIIB', p[20:33]) + (p[33],), (3000, 1024, 1000, 5001, 0x50, 0x12))
            self.assertEqual((ppp.csum(p[:20]), p[12:16]), (0, ppp.WAITER))
            say(who, tcp(1024, 5001, 1001, 0x10))
        for k in range(0, len(stream), 32):
            for who in (a, b):
                say(who, tcp(1024, 5001 + k, 1001 + len(reply[who]), 0x18, stream[k:k + 32]))
                for to in (a, b):
                    for p in frames(to):
                        if p[1:][33] & 1:
                            self.assertEqual(reply[to], answer)
                        reply[to] += p[1:][40:]
        self.assertEqual(reply, {a: answer, b: answer})

        # the second connection: each SYN is the answer to the other's
        say(a, tcp(1025, 7000, 0, 2))
        self.assertEqual(got[b], b'')
        say(b, tcp(1026, 9000, 0, 2))
        for who, port, seq, ack in ((a, 1025, 9000, 7001), (b, 1026, 7000, 9001)):
            p = next(p[1:] for p in frames(who) if p[1:][22:24] == struct.pack('>H', port))
            self.assertEqual(struct.unpack('>HHIIB', p[20:33]) + (p[33],), (3000, port, seq, ack, 0x50, 0x12))
        say(a, tcp(1025, 7001, 9001, 0x18, b'x'))
        p = next(p[1:] for p in frames(b) if p[1:][22:24] == struct.pack('>H', 1026))
        self.assertEqual((struct.unpack('>HHII', p[20:32]), p[40:]), ((3000, 1026, 7001, 9001), b'x'))

        # the race program: untouched, flag bytes included; and a repeated datagram is not delivered twice
        say(a, b'a' * 16)
        got[b] = b''
        race = bytes.fromhex('0000800000020000 8b7e')
        say(a, race)
        sent[a] -= 1
        say(a, race)
        self.assertEqual(got[b], race)

    def test_two_callers_take_any_datagram(self):
        r = random.Random(1)
        for _ in range(300):
            a, b, two = self.callers()
            for n in range(12):
                p = bytearray(ppp.ip_packet(1024, 5, 5, r.choice((2, 16, 17, 24)), bytes(r.randrange(40))))
                p[20:24] = p[22:24] + p[20:22]
                for _ in range(r.randrange(4)):
                    p[r.randrange(len(p))] = r.choice((0, 1, 2, 0x45, 0x50, 0xff))
                p = r.choice((b'\x21', b'\x80\x21', b'\xff\x03\x00\x21')) + p
                d = ppp.stuff(p[:r.choice((len(p), r.randrange(len(p) + 1)))])
                two.feed(r.choice((a, b)), d + twocallers.DATA + r.choice((str(n), '999999999', '', 'x')).encode())
        a, b, two = self.callers()
        d = b'\x7e'.join([ppp.stuff(b'\xc0\x21')[1:-1]] * 200) + b'\x7e'
        self.assertLess(sum(len(x) for _, x in two.feed(a, d + twocallers.DATA + b'0')), 20 * len(d))  # no packet flood

    def test_ring_stops_when_the_caller_hangs_up(self):
        srv, _, _, hello, _ = self.ring_setup()
        hello()
        c, _ = srv.accept()
        with c:
            c.settimeout(3)
            self.assertEqual(c.recv(16), b'readyip')
            for t in self.hub.state.calls.tokens.values():
                t['at'] -= rules.HELLO_LOST + 1  # quiet since
            self.assertEqual(c.recv(16), b'')  # hung up
        self.assertFalse(self.hub.state.relays.pairs)
        self.hub.state.visitors.chatted = {'10.0.0.2': ('#daytona', 'bob', time.time()), '127.0.0.1': ('#rally', 'x', time.time())}
        self.assertEqual(self.hub.matchmaker.to_ring(self.hub.matchmaker.dial('10.0.0.2', '9839')), [])  # another room: not rung

    def test_two_players_behind_one_address(self):
        gid = self.hub.lobby.create_game('10.0.0.7', 'daytona')
        t1, t2 = self.hub.matchmaker.dial('10.0.0.7', gid), self.hub.matchmaker.dial('10.0.0.7', gid)
        a1, a2 = ('10.0.0.7', 1), ('10.0.0.7', 2)
        self.assertIsNone(self.hub.matchmaker.hello(t1, a1))
        time.sleep(0.01)
        self.assertIsNone(self.hub.matchmaker.hello(t2, a2))  # t1 may be the call this one redials...
        time.sleep(0.01)
        self.assertEqual(self.hub.matchmaker.hello(t1, a1), a2)  # ...but it is still there
        self.assertEqual(self.hub.matchmaker.hello(t2, a2), a1)
        # a real redial: the first call is never heard again, and doesn't play against the second
        gid = self.hub.lobby.create_game('10.0.0.8', 'daytona')
        old, new = self.hub.matchmaker.dial('10.0.0.8', gid), self.hub.matchmaker.dial('10.0.0.8', gid)
        self.hub.matchmaker.hello(old, ('10.0.0.8', 1))
        for _ in range(3):
            time.sleep(0.01)
            self.assertIsNone(self.hub.matchmaker.hello(new, ('10.0.0.8', 2)))
        # an opponent gets the live call; one gone quiet is no opponent
        self.assertEqual(self.hub.matchmaker.hello(self.hub.matchmaker.dial('10.0.0.9', gid), ('10.0.0.9', 1)), ('10.0.0.8', 2))
        gid = self.hub.lobby.create_game('10.0.0.8', 'daytona')
        gone = self.hub.matchmaker.dial('10.0.0.8', gid)
        self.hub.matchmaker.hello(gone, ('10.0.0.8', 3))
        self.hub.state.calls.tokens[gone]['at'] -= rules.HELLO_LOST + 1
        self.assertIsNone(self.hub.matchmaker.hello(self.hub.matchmaker.dial('10.0.0.9', gid), ('10.0.0.9', 2)))

    def test_open_games_are_limited(self):
        ids = [self.hub.lobby.create_game('10.0.0.7', 'daytona') for _ in range(rules.GAMES_PER_IP + 1)]
        self.assertEqual([i for i, *_ in self.hub.lobby.open_games('daytona')], ids[1:])  # the oldest made room
        for i in ids[1:]:
            self.hub.matchmaker.dial('10.0.0.7', i)
        self.assertIsNone(self.hub.lobby.create_game('10.0.0.7', 'daytona'))  # never one that was dialed
        n = 0
        while self.hub.lobby.create_game(f'10.1.0.{n}', 'daytona'):
            n += 1
        self.assertEqual(len(self.hub.state.games.open), rules.MAX_GAMES)
        self.assertIn('Too many open games', self.get('/netlink/lobby/daytona/create')[1])

    def test_relay_survives_a_failed_send(self):
        relay = ('127.0.0.1', self.relay.getsockname()[1])
        a, b = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
        for u in (a, b):
            u.bind(('127.0.0.1', 0))
            u.settimeout(2)
            self.socks.append(u)
        call = {'id': '1', 'game': 'x', 'at': 0, 'bytes': {a.getsockname(): 0}}
        self.hub.state.relays.pairs[a.getsockname()] = [('127.0.0.1', 0), time.time(), call]  # port 0: sendto fails
        a.sendto(b'x', relay)
        time.sleep(0.1)
        self.hub.state.relays.pairs[a.getsockname()] = [b.getsockname(), time.time(), call]
        a.sendto(b'y', relay)
        self.assertEqual(b.recv(64), b'y')

    def test_relay_survives_a_bug(self):
        """An error in one player's datagram ends that call, not everybody's."""
        relay = self.relay.getsockname()
        with unittest.mock.patch.object(self.hub.matchmaker, 'hello', side_effect=KeyError('x')), \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.sendto(b'HELLO x', relay)
            time.sleep(0.2)
        self.assertIn('KeyError, call ended', self.out.getvalue())
        a, b = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
        self.socks += [a, b]
        for u, ip in ((a, '10.0.0.2'), (b, '10.0.0.3')):
            u.settimeout(2)
            u.sendto(b'HELLO ' + self.hub.matchmaker.dial(ip, '00081').encode(), relay)
            time.sleep(0.1)
        self.assertEqual(b.recv(64), b'MATCH CALL')

    def test_old_visitors_are_forgotten(self):
        self.hub.lobby.visit('10.0.0.8', 'duke')
        self.assertEqual(self.hub.lobby.room_of('10.0.0.8'), '#duke')
        self.hub.state.visitors.last_game['10.0.0.8'] = ('duke', time.time() - rules.NAME_KEPT - 1)
        self.hub.lobby.visit('10.0.0.9', 'duke')
        self.assertNotIn('10.0.0.8', self.hub.state.visitors.last_game)

    def test_dial_program(self):
        self.assertEqual(len(programs.DIAL_PROGRAM), len(programs.WAIT_PROGRAM))
        with self.assertRaises(ValueError):
            programs.dial_program(b'another build')

    def test_silent_web_clients(self):
        self.web.RequestHandlerClass.timeout = 1
        silent = [socket.create_connection(self.web.server_address) for _ in range(web.WEB_PER_IP + 5)]
        self.socks += silent
        time.sleep(0.2)
        self.assertEqual(sum(self.web.busy.values()), web.WEB_PER_IP)
        time.sleep(1.3)
        self.assertFalse(self.web.busy)
        self.assertEqual(self.get('/')[0], 200)

    def test_chat_limits(self):
        a, _ = self.login('alice')
        b, _ = self.login('bob')
        a.sendall(b'JOIN ' + b','.join(b'#r%d' % i for i in range(irc.MAX_ROOMS + 3)) + b'\r\n')
        self.assertEqual(self.read(a).count(' 405 alice #r'), 3)
        a.sendall(b'PRIVMSG bob,BOB,bob,bob :once\r\n')
        self.assertLessEqual(self.read(b).count(':once'), 2)
        a.sendall(b'PRIVMSG bob :flood\r\n' * 100)
        time.sleep(1)
        self.assertLess(self.read(b).count(':flood'), irc.BURST + 5)

    def test_no_line_injection(self):
        a, _ = self.login('alice')
        b, _ = self.login('bob')
        b.sendall(b'PRIVMSG alice :hi\r:Zone!zone@netlink PRIVMSG alice :fake\0\r\n')
        self.assertEqual(self.read(a), ':bob!bob@netlink PRIVMSG alice :hi:Zone!zone@netlink PRIVMSG alice :fake\r\n')

    def test_client_that_stops_reading(self):
        for nick in ('alice', 'bob'):
            self.login(nick)[0].sendall(b'JOIN #daytona\r\n')
        carol, _ = self.login('carol')
        carol.sendall(b'JOIN #daytona\r\n')
        self.read(carol)
        alice = self.hub.chat.nicks['alice']
        start = time.time()
        while 'alice' in self.hub.chat.nicks and time.time() - start < 10:  # she reads nothing
            alice.send('x' * 500)
        self.assertNotIn('alice', self.hub.chat.nicks)
        self.assertLess(time.time() - start, 5)
        self.assertIn(':alice!alice@netlink QUIT', self.read(carol))
        self.socks[1].sendall(b'PRIVMSG #daytona :still here\r\n')
        self.assertIn(':still here', self.read(carol))

    def test_long_reply_to_a_slow_reader(self):
        for i in range(3 * irc.OUT_LINES):
            self.hub.chat.rooms[f'#r{i}'] = {'name': f'#r{i}', 'members': set(), 'topic': 'x' * 400}
        a, _ = self.login('alice')
        a.sendall(b'LIST\r\n')
        time.sleep(1)
        got = b''
        a.settimeout(3)
        while b':End of /LIST' not in got:
            got += a.recv(65536)
        self.assertEqual(got.count(b' 322 alice #r'), 3 * irc.OUT_LINES)  # waited for, not dropped

    def test_login_list_join_chat(self):
        a, ra = self.login('alice')
        self.assertIn(' 001 alice ', ra)
        self.assertIn(':alice MODE alice :+i', ra)  # the browser waits for this
        self.assertNotIn('secret-pw', self.out.getvalue())
        self.assertIn('PASS ***', self.out.getvalue())

        a.sendall(b'LIST\r\n')
        ra = self.read(a)
        self.assertIn(' 322 alice #daytona 0 :', ra)
        self.assertIn(' 323 alice :End of /LIST', ra)

        b, _ = self.login('bob')
        a.sendall(b'JOIN #daytona\r\n')
        self.read(a)  # before bob joins: a JOIN is only announced to who is already in the room
        b.sendall(b'JOIN #daytona\r\nNAMES #daytona\r\n')
        ra, rb = self.read(a), self.read(b)
        self.assertIn(':bob!bob@netlink JOIN #daytona', ra)
        self.assertIn(' 353 bob = #daytona :alice bob', rb)
        self.assertIn(' 366 bob #daytona :End of /NAMES list', rb)

        a.sendall(b'PRIVMSG #daytona :race? dial #10*0*0*5#\r\nPRIVMSG bob :psst\r\n')
        rb = self.read(b)
        self.assertIn(':alice!alice@netlink PRIVMSG #daytona :race? dial #10*0*0*5#', rb)
        self.assertIn(':alice!alice@netlink PRIVMSG bob :psst', rb)
        self.assertNotIn('PRIVMSG', self.read(a))  # no echo to the sender
        self.assertNotIn('race?', self.out.getvalue())  # chat is not logged without --verbose

        b.sendall(b'PING :x\r\nNICK robert\r\n')
        rb = self.read(b)
        self.assertIn('PONG netlink.zone :x', rb)
        self.assertIn(':bob!bob@netlink NICK :robert', self.read(a))
        a.sendall(b'QUIT :bye\r\n')
        self.assertIn(':alice!alice@netlink QUIT :Quit', self.read(b))
        b.sendall(b'LIST\r\n')
        self.assertIn(' 322 robert #daytona 1 :', self.read(b))

    def test_login_without_a_user_name(self):
        s = self.connect()
        s.sendall(b'PASS x\r\nNICK carol\r\nUSER  192.168.167.2 192.168.1.10 :carol\r\nJOIN #daytona\r\n')
        out = self.read(s)
        self.assertIn(':carol MODE carol :+i', out)
        self.assertIn(':carol!saturn@netlink JOIN #daytona', out)

    def test_null_join_goes_to_the_lobby_room(self):
        # The PlanetWeb browser sends JOIN (null) when its link names no room: it lands in the room of the lobby
        # page it last loaded from that address, else in the first room.
        self.get('/netlink/lobby/rally/index.html')
        a, _ = self.login('alice')
        a.sendall(b'JOIN (null)\r\n')
        ra = self.read(a)
        self.assertIn(':alice!alice@netlink JOIN #rally', ra)
        self.assertIn(' 353 alice = #rally :alice', ra)
        a.sendall(b'NAMES  \r\n')  # what the browser asks next, with no room
        ra = self.read(a)
        self.assertIn(' 353 alice = #rally :alice', ra)
        self.assertIn(' 366 alice #rally :End of /NAMES list', ra)
        c, _ = self.login('carol')
        c.sendall(b'JOIN #rally\r\n')
        self.read(c)
        a.sendall(b'PRIVMSG   :hi\r\n')  # what the browser sends: no room name
        self.assertIn(':alice!alice@netlink PRIVMSG #rally :hi', self.read(c))
        self.hub.state.visitors.last_game.clear()
        b, _ = self.login('bob')
        b.sendall(b'JOIN (null)\r\n')
        self.assertIn(':bob!bob@netlink JOIN #daytona', self.read(b))

    def test_rooms_come_and_go(self):
        a, _ = self.login('alice')
        a.sendall(b'JOIN #side,bad room\r\nLIST\r\n')
        ra = self.read(a)
        self.assertIn(' 322 alice #side 1 :', ra)
        self.assertIn(' 403 alice bad :No such channel', ra)
        a.sendall(b'PART #side\r\nLIST\r\nPRIVMSG #side :x\r\n')
        ra = self.read(a)
        self.assertNotIn('#side 1', ra.split('PART')[1])
        self.assertIn(' 404 alice #side :', ra)
        self.assertIn('#daytona 0', ra)  # permanent rooms stay when empty

    def test_refusals(self):
        s = self.connect()
        s.sendall(b'JOIN #daytona\r\nNICK 9bad\r\n')
        r = self.read(s)
        self.assertIn(' 451 * :You have not registered', r)
        self.assertIn(' 432 * 9bad :Erroneous nickname', r)
        a, _ = self.login('alice')
        b, rb = self.login('ALICE')  # nicks are case-insensitive
        self.assertIn(' 433 * ALICE :Nickname is already in use', rb)
        self.assertNotIn(' 001 ', rb)
        b.sendall(b'NICK alice2\r\n')
        self.assertIn(' 001 alice2 ', self.read(b))
        c = self.connect()  # 4th connection from this address
        self.assertIn('ERROR :Too many connections', self.read(c))
        a.sendall(b'X' * 5000 + b'\r\nPING :still-here\r\n')  # overlong line is dropped, the client keeps going
        self.assertIn(':still-here', self.read(a))

    def control(self, path, method='GET', password='', server_password='', host=None, **headers):
        if not hasattr(self, 'ctl'):
            self.ctl = control.start_control('127.0.0.1', 0, self.hub, self.web, {'Chat': 'TCP 1'}, server_password)
            self.addCleanup(self.ctl.server_close)
            self.addCleanup(self.ctl.shutdown)
        port = self.ctl.server_address[1]
        h = {'Host': host or f'127.0.0.1:{port}', **headers}
        if password:
            h['Authorization'] = 'Basic ' + base64.b64encode(f'me:{password}'.encode()).decode()
        r = urllib.request.Request(f'http://127.0.0.1:{port}{path}', method=method, headers=h)
        try:
            with urllib.request.urlopen(r) as f:
                return f.status, f.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def status(self):
        return json.loads(self.control('/status')[1])

    def test_control_shows_and_ends_everything(self):
        go = {'X-Zone-Control': '1'}
        bob, _ = self.login('bob')
        bob.sendall(b'JOIN #daytona\r\n')
        self.read(bob)
        gid = self.hub.lobby.create_game('1.1.1.1', 'daytona')
        ta = self.hub.matchmaker.dial('1.1.1.1', gid)
        self.hub.matchmaker.hello(ta, ('1.1.1.1', 1000))
        s = self.status()
        self.assertEqual([(c['nick'], c['rooms']) for c in s['chat']], [('bob', ['#daytona'])])
        self.assertEqual([(g['id'], g['dialed']) for g in s['games']],
                         [(gid, [{'player': '1.1.1.1', 'waiting': True}])])
        self.assertEqual(s['calls'], [])
        self.assertNotIn('secret-pw', json.dumps(s))
        self.assertNotIn(ta, json.dumps(s))  # a token lets anyone take the player's place

        self.hub.matchmaker.hello(self.hub.matchmaker.dial('2.2.2.2', gid), ('2.2.2.2', 2000))
        self.assertEqual(self.hub.relays.relay_to(('1.1.1.1', 1000), 70), ('2.2.2.2', 2000))
        s = self.status()
        self.assertEqual(s['games'], [])
        self.assertEqual(s['calls'][0]['game'], 'daytona')
        self.assertEqual({p['addr']: p['bytes'] for p in s['calls'][0]['sides']}, {'1.1.1.1:1000': 70, '2.2.2.2:2000': 0})
        self.assertEqual(self.control('/end?id=2.2.2.2:2000', 'POST', **go)[0], 200)
        self.assertIsNone(self.hub.relays.relay_to(('1.1.1.1', 1000), 70))
        self.assertEqual(self.control('/end?id=2.2.2.2:2000', 'POST', **go)[0], 404)

        gid = self.hub.lobby.create_game('1.1.1.1', 'daytona')
        token = self.hub.matchmaker.dial('1.1.1.1', gid)
        self.assertEqual(self.control(f'/close?id={gid}', 'POST', **go)[0], 200)
        self.assertIsNone(self.hub.matchmaker.dial('3.3.3.3', gid))
        self.assertIsNone(self.hub.matchmaker.hello(token, ('1.1.1.1', 1000)))

        self.assertEqual(self.control('/kick?id=' + s['chat'][0]['peer'], 'POST', **go)[0], 200)
        time.sleep(0.3)
        self.assertEqual(self.status()['chat'], [])

    def test_control_is_private(self):
        gid = self.hub.lobby.create_game('1.1.1.1', 'daytona')
        self.assertEqual(self.control('/')[0], 200)
        self.assertEqual(self.control('/status', host='evil.example:8090')[0], 403)  # DNS rebinding
        self.assertEqual(self.control(f'/close?id={gid}', 'POST')[0], 403)  # another site's form
        self.assertEqual(len(self.status()['games']), 1)
        self.assertEqual(self.get('/status')[0], 404)  # not on the public port
        with self.assertRaises(ValueError):
            control.start_control('0.0.0.0', 0, self.hub, self.web, {})

    def test_control_password(self):
        self.assertEqual(self.control('/status', server_password='pa:ss')[0], 401)
        self.assertEqual(self.control('/status', password='pa')[0], 401)
        self.assertEqual(self.control('/status', Authorization='Basic *')[0], 401)
        self.assertEqual(self.control('/', password='pa:ss', host='192.168.1.10:8090')[0], 200)


if __name__ == '__main__':
    unittest.main()
