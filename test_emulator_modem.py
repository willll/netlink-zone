"""python3 -m unittest -v test_emulator_modem   (uses local ports 65432, 20001 and 20002)"""
import io
import socket
import threading
import time
import unittest
from contextlib import redirect_stdout

import emulator_modem as em
from zone import server


class Packets(unittest.TestCase):
    def test_pack_unpack(self):
        p = em.Packer()
        pkts = [p.pack(b'chunk%d' % i) for i in range(8)]
        out, seq = em.unpack(pkts[0], 0)
        self.assertEqual((out, seq), (b'chunk0', 1))
        out, seq = em.unpack(pkts[0], seq)  # the copy sent twice
        self.assertEqual(out, b'')
        out, seq = em.unpack(pkts[3], seq)  # packets 1 and 2 lost: replayed from 3, oldest first
        self.assertEqual((out, seq), (b'chunk1chunk2chunk3', 4))
        out, seq = em.unpack(pkts[7], seq)  # 4..6 lost; 7 still carries 3..7
        self.assertEqual((out, seq), (b'chunk4chunk5chunk6chunk7', 8))


class Race(unittest.TestCase):
    def test_wait_and_call(self):
        """Two emulators on this host race each other: modem bytes cross in both directions."""
        host_emu, host_modem = socket.socketpair()
        join_emu, join_modem = socket.socketpair()
        threads = [threading.Thread(target=em.race, args=(host_modem, '0')),
                   threading.Thread(target=em.race, args=(join_modem, '#127*0*0*1#'))]
        threads[0].start()
        threading.Timer(0.5, threads[1].start).start()  # the host waits first
        host_emu.settimeout(10)
        join_emu.settimeout(10)
        time.sleep(1)  # the handshake: bytes sent before it are dropped
        host_emu.sendall(b'hello from the host')
        self.assertEqual(join_emu.recv(64), b'hello from the host')
        join_emu.sendall(b'x' * 300)  # more than one chunk
        got = b''
        while len(got) < 300:
            got += host_emu.recv(4096)
        self.assertEqual(got, b'x' * 300)
        host_emu.close()  # hanging up ends both calls: the joiner's silence timer, or here its own hang-up
        join_emu.close()
        for t in threads:
            t.join(5)
            self.assertFalse(t.is_alive())
        host_modem.close()
        join_modem.close()


class Relayed(unittest.TestCase):
    def test_two_emulators_dial_one_game(self):
        """Both players dial the game ID; the zone pairs them and relays the bytes. Others are internet calls."""
        hub = server.Hub(['#daytona'])
        with redirect_stdout(io.StringIO()):
            web, irc, relay = server.start('127.0.0.1', 0, 0, hub, host='127.0.0.1', relay_port=0)
        try:
            gid = hub.lobby.create_game('10.0.0.7', 'daytona')
            hub.lobby.expect('192.168.168.3', gid)  # player 2 opened the game page: dials with an empty box
            zone = f'http://127.0.0.1:{web.server_address[1]}'
            emus = []
            for player, number in (('192.168.168.2', gid), ('192.168.168.3', '')):
                emu, modem = socket.socketpair()
                emu.sendall(f'DIAL {number}\r\n'.encode())
                a = type('Args', (), {'zone': zone, 'peer': player})
                threading.Thread(target=em.serve, args=(modem, a), daemon=True).start()
                emu.settimeout(10)
                emus.append(emu)
            time.sleep(2.5)  # HELLOs, MATCH, then the exchanges start
            emus[0].sendall(b'from player 1')
            self.assertEqual(emus[1].recv(64), b'from player 1')
            emus[1].sendall(b'from player 2')
            self.assertEqual(emus[0].recv(64), b'from player 2')
            for e in emus:
                e.close()
            self.assertIsNone(em.ask_zone(zone, '192.168.168.2', '1111111'))  # the ISP number: PPP
        finally:
            for s in (web, irc):
                s.shutdown()
                s.server_close()
            relay.close()

    def test_read_dial(self):
        emu, modem = socket.socketpair()
        emu.sendall(b'DIAL 4821\r\n\x7e\xff')
        self.assertEqual(em.read_dial(modem), '4821')
        self.assertEqual(modem.recv(8), b'\x7e\xff')  # what follows stays for the call
        emu.sendall(b'\x7e\xff\x7d')  # an emulator that sends no number
        self.assertIsNone(em.read_dial(modem))
        self.assertEqual(modem.recv(8), b'\x7e\xff\x7d')


if __name__ == '__main__':
    unittest.main()
