# Finding out what went wrong

Start with the zone's log: the last 200 lines are on the control page (`http://127.0.0.1:8090/`), all of them in
`journalctl -u netlink-zone` or the terminal. The bridge has its own log and state on its web page.

## A call, line by line

```
HTTP 198.51.100.7 GET '/netlink/lobby/duke/wait' ...              the player picked a link: the program is sent
CALL 198.51.100.7 dials '0': game                                 the Saturn dialed, and its bridge asked the zone
CALL 203.0.113.9 dials '1': game                                  the other player
RELAY game 4711: 203.0.113.9:40112 <-> 198.51.100.7:51870         both modems are connected: the game is on
```

What is missing says where to look:

| The log shows | Meaning | Look at |
|---|---|---|
| no `CALL` | the bridge did not ask | is `netlink_zone` set on the bridge? Did the modem dial: is it off hook in the bridge's log? Is there a dial tone? |
| `CALL ... not a game` | an internet call, or the zone knows nothing of this player | normal for the browser's phone number (7 digits or more). For a game: load the lobby page or enter the chat first, from the same address |
| two `CALL ... game`, no `RELAY` | they never met | next section |
| `RELAY`, but the game waits | both have the same role, or datagrams don't arrive | the game's bytes on the control page: do both sides send? |
| `RELAY ... , call ended` with an error's name | a bug in the zone; other games go on | report the line, and what was played |

## Two calls that never meet

- UDP 20000 is blocked. Each side sends `HELLO` once a second; on the control page, "waiting for the opponent" at a call means
  that its HELLO arrives, "connecting or gone" that it does not.
- Their numbers differ. Discs that take any name must both dial the same `000NN`.
- Each waits for somebody else. After a race, the same two are kept together for an hour: loading a lobby page ends that. In
  `/netlink/players`, a pick keeps everybody else away.
- Both picked Wait. One must Dial.
- One came too late: a caller waits 2 minutes for the other.

To see the datagrams on the server: `sudo tcpdump -ni any udp port 20000`. HELLO and MATCH are readable text.

## Freezes and slowdowns

The two games run in step, so every late or lost byte stops both.

1. Lost data: the bridges count lost blocks on their status page. A few single ones are repaired.
2. Late data: ping the zone's machine from the bridge's network for a minute, `ping -i 0.2 <address>`. Single answers above 50 ms
   are enough to be felt. A server on Wi-Fi does that: use a cable, or turn its power saving off
   (`sudo iw dev <interface> set power_save off`).
3. The phone line between Saturn and bridge: a damaged byte costs up to 1.4 s. The lobby's own Wait and Dial links turn the
   modem's error correction on, the game's own menu does not.

## Without a Saturn

Two emulators on one PC are enough for most questions, see "Emulators" in the [README](../README.md).
`sudo sh emulator_ppp.sh --trace race.log` records every byte of each game with its time: `emu>` from this emulator, `opp>`
from the opponent, `lost` for what did not arrive.

By hand, a call is two commands: ask for a token, then say HELLO and listen.

```sh
T=$(curl -s "http://<address>:<HTTP port>/netlink/dial?number=00081" | cut -d' ' -f3)
(while sleep 1; do echo -n "HELLO $T"; done) | nc -u <address> 20000
```

Run it twice, in two terminals: the calls find each other, and one side reads `MATCH CALL`, the other `MATCH`.

## The Saturn program

If the console stays black after a Wait or Dial link: the program found another disc than it knows, or crashed. Switch the
console off and on, nothing stays. `make -C patch check` shows whether `saturn_wait.bin` is what the source gives. The
program changes nothing in a game it does not recognize: the first `if` in `setint()` of `saturn_wait.c`.

## Patched discs

See "If it does not work" in [patch/README.md](../patch/README.md).

## Tests

```sh
make -j3 test                                                  # about a minute
python3 -m unittest test_netlink_zone.Zone.test_rematch        # one
```

`test_emulator_modem` uses the real ports (TCP 65432, UDP 20001 and 20002): it fails while an emulator is waiting for a call.
