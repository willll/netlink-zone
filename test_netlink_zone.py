"""python3 -m unittest -v   (starts both servers on free local ports)"""
import io
import socket
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout

import netlink_zone as nz

SATURN_UA = 'Mozilla/2.0 (compatible; PlanetWeb/1.114 Rally; SEGA Saturn; TV; 640,480)'


class Zone(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self._redirect = redirect_stdout(self.out)
        self._redirect.__enter__()
        self.hub = nz.Hub(['#daytona'], max_per_ip=3)
        self.web, self.irc, self.relay = nz.start('10.0.0.5', 0, 0, self.hub, host='127.0.0.1', relay_port=0)
        self.socks = []

    def tearDown(self):
        for s in self.socks:
            s.close()
        for s in (self.web, self.irc):
            s.shutdown()
            s.server_close()
        self.relay.close()
        self._redirect.__exit__(None, None, None)

    def get(self, path):
        r = urllib.request.Request(f'http://127.0.0.1:{self.web.server_address[1]}{path}',
                                   headers={'Host': 'www.sega.com', 'User-Agent': SATURN_UA})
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

    def test_lobby_pages(self):
        code, page = self.get('/netlink/lobby/daytona/index.html')
        self.assertEqual(code, 200)
        self.assertIn(f'pwchat://10.0.0.5:{self.irc.server_address[1]}"', page)
        self.assertIn('HREF="test.html"', page)
        self.assertEqual(self.get('/netlink/lobby/rally/')[0], 200)
        code, page = self.get('/netlink/lobby/daytona/test.html')
        self.assertIn('mpathlaunch="7"', page)
        self.assertIn('pwchat://#daytona', page)
        self.assertIn('/netlink/lobby/daytona/index.html', self.get('/')[1])  # a page that names no game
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
        self.assertIsNone(self.hub.dial('10.0.0.9', gid))  # a third player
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
        self.assertEqual(self.get(f'/netlink/dial?number={gid}'), (404, ''))  # matched: the ID is used up
        # whoever opened a game's page needn't type its ID: a short number, or none, is that game
        code, page = self.get('/netlink/lobby/daytona/create')  # from 127.0.0.1, as the zone sees this test
        gid = page.split('Game ID: ')[1][:4]
        self.assertEqual(self.get('/netlink/dial?number=1111111&ip=127.0.0.1')[0], 404)  # the browser's ISP
        self.assertEqual(self.get('/netlink/dial?number=1&ip=127.0.0.1')[0], 200)
        self.assertEqual(self.get('/netlink/dial?number=%231*2*3*4%23&ip=127.0.0.1')[0], 200)  # an old code
        self.assertEqual(self.get('/netlink/dial?number=&ip=10.0.0.4')[0], 404)  # no page opened: no game
        self.get(f'/netlink/lobby/daytona/join?id={gid}')
        self.assertEqual(self.hub.pending['127.0.0.1'][0], gid)
        self.assertIsNotNone(self.hub.dial('10.0.0.4', gid))  # typed: works without the page
                # a player dialing again replaces its own call, it doesn't fill the game
        gid = self.hub.create_game('10.0.0.7', 'daytona')
        t1 = self.hub.dial('10.0.0.7', gid)
        t2 = self.hub.dial('10.0.0.7', gid)
        self.assertNotEqual(t1, t2)
        self.assertEqual(self.hub.open_games('daytona'), [(gid, 'a player')])
        self.assertIsNone(self.hub.hello(t1, ('10.0.0.7', 1)))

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
        self.hub.last_game.clear()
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


if __name__ == '__main__':
    unittest.main()
