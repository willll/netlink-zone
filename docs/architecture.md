# How the server is built

`netlink_zone.py` reads the options and starts the servers. The parts are in `zone/`; `make docs` makes a page for each
class and function.

```
 bridge / browser          chat client            game datagrams        who runs the zone
        |                       |                        |                      |
     web.py                  irc.py                  relay.py              control.py       protocols
   (pages.py,                   |                 (twocallers.py,               |
   programs.py)                 |                     ppp.py)                   |
        |                       |                        |                      |
        +------ lobby.py -------+---- matchmaker.py -----+------- Desk ---------+           decisions
                      |                    |                        |
                      +------- tables.py (chat.py, relays.py) ------+                       memory, one lock
```

| Module | Its one job |
|---|---|
| `rules.py` | what names and numbers may look like, limits |
| `tables.py` | what is remembered: `Visitors`, `Games`, `Calls`, `Players`, together in `State` |
| `chat.py`, `relays.py` | the chat's rooms; which UDP address talks to which |
| `matchmaker.py` | what a dialed number means, and which two calls play each other |
| `lobby.py` | what the pages do: `GameLobby` (players known by address), `PlayerLobby` (by their bridge's key) |
| `web.py`, `irc.py`, `relay.py`, `control.py` | one protocol each |
| `pages.py`, `programs.py` | the HTML; what the lobby's links send a Saturn |
| `doom.py` | the lobby and the server of Doom's games, for the calls to `00091`; only the relay's thread uses it, so without the lock |
| `twocallers.py`, `ppp.py` | the experiment for two players who both dial |
| `server.py` | `Hub`: the only place that chooses and connects the parts |

## Rules

- **The lock.** All tables share `State.lock`, because one decision often needs several of them. The tables in `tables.py` never
  take it: who uses them holds it. In `chat.py` and `relays.py` that is true of the methods below "lock held", the others take
  it themselves. Nothing sends, or calls another part, with the lock held, except for the log.
- **Dependencies point down.** Protocols know the parts they use through the hub; decisions know the tables; the tables know
  nobody. `matchmaker.py` can be tested without a socket.
- **No global state** but the log.
- **A new page of the lobby** is a `page_...` method and a line in `Lobby.PAGES`. **A new chat command** is a `do_...` method.
  **A new button** of the control page is a line in `ControlSite.actions`. **A new SegaNet game** is a line in `rules.TITLES`
  and a page in `docs/seganet`, named after its title.

## What a call goes through

1. The bridge asks `GET /netlink/dial?number=...`: `Matchmaker.dial()` finds or opens the game and returns a token.
2. The bridge sends `HELLO <token>` by UDP every second: `Matchmaker.hello()` looks for the opponent.
3. With both there, their addresses go into the `RelayTable`, the tokens are used up, and each side gets `MATCH`, or
   `MATCH CALL` if it must be the caller.
4. `Relay.forward()` passes every datagram to the other side until both have been silent for a minute.
