"""Self-check of the game rules: python3 test_server.py"""
from server import Console, Game, seal

HELLO = [0xE0, 2, 2, 5, 1]


def play(players):
    out, game = [[] for _ in range(players)], Game(players, 3, lambda text: None)
    consoles = [Console(out[i].append, str(i)) for i in range(players)]
    for i, c in enumerate(consoles):
        game.receive(c, b"DIAL 00091\r\n" + seal(HELLO + [0, 0, 0, i, *[0] * 12]))
        game.receive(c, seal(HELLO + [0, 0, 0, i, *[0] * 12]))  # repeated: must not count twice
    return out, game, consoles


for players in (2, 4, 8):
    out, game, consoles = play(players)
    for i in range(players):
        start = out[i].pop()
        assert start[:7] == bytes([0xD1, i, players, 3, 2, 5, 1]) and len(start) == 40
        assert start[7:11] == bytes(4) and start[11:15] == bytes([0, 0, 0, 1])
    for i, c in enumerate(consoles):
        assert not out[0]
        game.receive(c, seal([0xE1, 1]))
    assert all(o.pop() == seal([0xD2, 1]) for o in out)
    for i, c in enumerate(consoles):
        assert not out[0]
        m = seal([0xEE, 0, 7, 0x10, i])
        game.receive(c, m[:3])  # split anywhere
        game.receive(c, m[3:])
    bundle = seal(bytes([0xDE, 0, (1 << players) - 1]) + b"".join(bytes([0x10, i]) for i in range(players)))
    assert all(o.pop() == bundle for o in out)

# frames of an unfinished level are dropped at the next one
out, game, consoles = play(2)
for c in consoles:
    game.receive(c, seal([0xE1, 1]))
game.receive(consoles[0], seal([0xEE, 0, 7, 0, 0]))
for c in consoles:
    game.receive(c, seal([0xE1, 2]))
assert not consoles[0].frames
# different positions on the same frame end the game
for i, c in enumerate(consoles):
    game.receive(c, seal([0xEE, 0, i, 0, 0]))
assert out[0][-1] == out[1][-1] == seal([0xD3, 2]) and not game.running
print("OK")
