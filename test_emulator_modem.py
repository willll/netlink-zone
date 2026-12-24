"""python3 -m unittest -v test_emulator_modem   (uses local ports 65432, 20001 and 20002)"""
import socket
import threading
import time
import unittest

import emulator_modem as em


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
        self.assertEqual(host_emu.recv(64), b'RING\r\nCONNECT\r\n')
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


def ports_free(timeout=3):
    end = time.time() + timeout
    while time.time() < end:
        try:
            for port in (20001, 20002):
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                    u.bind(('', port))
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError('UDP 20001/20002 still in use')


class Host(unittest.TestCase):
    def test_ring_the_emulator(self):
        """The player opened a race: an opponent's call rings the emulator's answering port and is tunneled."""
        answer = socket.create_server(('127.0.0.1', 0))
        a = type('Args', (), {'zone': 'zone', 'peer': '192.168.168.2', 'answer_port': answer.getsockname()[1]})
        asked = []
        real_ask = em.ask_zone
        # the race stays open until the helper reports the call
        em.ask_zone = lambda zone, player, what='dial': asked.append(what) or (None if 'done' in asked else '0')
        try:
            threading.Thread(target=em.host, args=(a,), daemon=True).start()
            caller_emu, caller_modem = socket.socketpair()
            threading.Timer(8, em.race, args=(caller_modem, '#127*0*0*1#')).start()  # past a still-open check
            answer.settimeout(15)
            game, _ = answer.accept()  # the ring
            game.settimeout(10)
            caller_emu.settimeout(10)
            caller_emu.sendall(b'from the caller')
            self.assertEqual(game.recv(64), b'from the caller')
            game.sendall(b'from the waiting game')
            self.assertEqual(caller_emu.recv(64), b'from the waiting game')
            self.assertEqual(asked[0], 'wait')
            self.assertIn('done', asked)
            game.close()
            caller_emu.close()
            ports_free()  # both calls end within a select round: the next test binds the same ports
        finally:
            em.ask_zone = real_ask
            answer.close()


if __name__ == '__main__':
    unittest.main()
