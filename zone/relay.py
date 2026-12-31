"""The game relay: every datagram of a game goes through the zone, so players never reach each other directly."""
import select
import socket
import threading
import time

from .doom import Doom
from .log import log

## NetLink Revival's TCP port of a waiting player.
WAIT_TCP = 65432
## Its UDP port.
WAIT_UDP = 20001
## The UDP port of who calls it.
CALL_UDP = 20002


def ring(matchmaker, token, host, relay_addr):
    """Rings the player waiting at host (the game's Wait, on an emulator) for the call token, as a NetLink Revival caller
    would, and once it answers carries its datagrams to and from the relay, where it is the call's opponent.
    shortcut: the caller's port is fixed, so one such game at a time; more need an address of this host for each.
    @param matchmaker the zone's Matchmaker
    @param token the caller's
    @param host the address to ring
    @param relay_addr the relay's own
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as r:
        try:
            with socket.create_connection((host, WAIT_TCP), 3) as c:
                u.bind(('', CALL_UDP))
                c.sendall(b'readyip')
                log(f'RING {host}')
                c.settimeout(0.5)
                got = None
                while got is None and matchmaker.answer(token):
                    try:
                        got = c.recv(16)
                    except socket.timeout:
                        pass
            mine = matchmaker.answer(token, host) if got == b'g2gip' else None
            if not mine:
                return log(f'RING {host}: no answer')
            log(f'RING {host}: answered')
            r.connect(relay_addr)
            r.send(b'HELLO ' + mine.encode())
            heard = {u: time.time(), r: time.time()}
            while time.time() - min(heard.values()) < 30:  # as the bridge: a side silent that long is gone
                for s in select.select([u, r], [], [], 1)[0]:
                    data, addr = s.recvfrom(2048)
                    if s is r:
                        heard[r] = time.time()
                        if data != b'MATCH':
                            u.sendto(data, (host, WAIT_UDP))
                    elif addr[0] == host:
                        heard[u] = time.time()
                        r.send(data)
        except OSError as e:
            if not isinstance(e, (ConnectionRefusedError, socket.timeout)):  # those: nobody waits there
                log(f'RING {host}: {e}')


class Relay:
    """`HELLO <token>` pairs the two calls of a game, then each datagram goes to the other side."""

    def __init__(self, sock, matchmaker, table):
        """@param sock the bound UDP socket
        @param matchmaker the zone's Matchmaker
        @param table its RelayTable
        """
        ## the UDP socket
        self.sock = sock
        ## the zone's Matchmaker
        self.matchmaker = matchmaker
        ## its RelayTable
        self.table = table
        ## the Doom calls
        self.doom = Doom(sock.sendto)

    def run(self):
        """Handles datagrams until the socket is closed."""
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except OSError:
                if self.sock.fileno() < 0:
                    return  # closed
                continue
            try:
                if data.startswith(b'HELLO '):
                    self.hello(data[6:].decode('ascii', 'replace').strip(), addr)
                else:
                    self.forward(data, addr)
            except OSError:  # one datagram that can't be sent must not end every game
                pass
            except Exception as e:  # nor what a player sends
                log(f'RELAY {addr[0]}: {type(e).__name__}, call ended')
                self.table.end_call('%s:%d' % addr)
                self.doom.drop(addr, 'ended')

    def hello(self, token, addr):
        """A call's modem side at addr says it is there."""
        if self.matchmaker.doom(token):
            self.doom.join(addr, token)
        if self.doom.has(addr, token):  # also if its MATCH got lost
            self.sock.sendto(b'MATCH', addr)
            return
        if self.matchmaker.hello(token, addr):
            self.sock.sendto(b'MATCH CALL' if self.table.is_caller(addr) else b'MATCH', addr)
            return
        for host in self.matchmaker.to_ring(token):
            threading.Thread(target=ring, args=(self.matchmaker, token, host, ('127.0.0.1', self.sock.getsockname()[1])),
                             daemon=True).start()

    def forward(self, data, addr):
        """A datagram of a game, from addr."""
        if self.doom.feed(addr, data):
            return
        to = self.table.relay_to(addr, len(data))
        two = to and self.table.two_callers(addr)
        for dest, d in two.feed(addr, data) if two else [(to, data)] if to else ():
            self.sock.sendto(d, dest)
