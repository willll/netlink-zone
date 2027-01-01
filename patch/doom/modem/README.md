# Saturn Doom over the modem

To patch a disc, follow [the guide](https://github.com/willll/netlink-zone/blob/main/docs/doom.md). This is how it works and how
it is tested.

It builds on fafling's [Doom fix patch v0.3](https://segaxtreme.net/resources/doom-fix-patch.287/), which is free: neither that
patch nor discs made with it may be sold.

Up to 8 players, each with a Saturn and a modem, play through a server: 2 in Doom's cooperative or deathmatch mode,
3 to 8 in deathmatch. The link cable still works for 2 players, from the same disc.

Played on two real Saturns, one with the Japanese and one with the US modem, together with an emulated one (2027-01-01, disc
v18). The link cable and more than 3 players: emulated only, and with 8 players most were bots of the server.

## Playing through NetLink Zone

The disc dials `00091`, which NetLink Zone (`zone/doom.py` there) knows: run the zone, and the ESP-SaturnModem-bridge or
`emulator_modem.py` carries the call as for its other games. Everybody arrives in the lobby:

- It lists the players who are connected and the games that are open.
- **Create a game** (A): choose the number of players (2 to 8), the mode, the level and the difficulty with the pad. The
  others can join as soon as it exists, and it can still be changed meanwhile. Cooperative is for 2 players.
- **Join a game**: put the cursor on it and press A.
- The player who created it presses START, once at least 2 are in. Doom then starts for everybody in the game.
- B goes back: it leaves or closes the game, and in the lobby itself it ends the call.

The zone draws the lobby, the console only shows it: a change there needs no new disc. Discs and zones from before the
lobby don't work with those after it. `server.py` here follows the same protocol without the zone and the lobby, for
tests with bots and artificial lag; a change to the protocol must be made in both.

## The XBAND menu

`build.py` can put Sega's XBAND menu in front of Doom:

```sh
python3 build.py "fixed/Doom (JP).cue" doom-modem 91 /path/to/netlink-zone "/path/to/Sega DTS CD/netlink/h2h/library"
```

- **With a modem** the disc starts with XBAND. Choose a player (type a name of your own: the lobby shows it), set the
  options, then Challenge and Yes: XBAND calls the lobby ("Waiting for Call"), then Doom starts on the open line and shows the
  lobby, without a button pressed. Without a connection in 90 seconds XBAND finds no "worthy opponent": Challenge again.
- **With START held** while the disc starts, or **without a modem**, Doom starts at once: alone, link cable, or the lobby
  through Cooperative or Deathmatch, where players have a number for a name.

XBAND makes the call because Doom's own dialing never connected a Japanese modem on a real Saturn, for a reason not known.
So B in the lobby, or a lost line, starts the disc again, with XBAND's menu: Challenge calls again. Started without XBAND,
Doom dials by itself, and B only hangs up.

After a game everybody is back in the lobby on the same call: START, A (options), Main Menu ends it for all players. Only
the player who paused can choose there; START ends the pause for anybody. The final scores come first, for 10
seconds or until a button. In a deathmatch the status bar shows your frags in place of the weapons' numbers. All players
need discs of the same version. Who loses another player gets there after a NET ERROR message. The zone's log says why a console stopped: `DATA LOST`,
`FRAME LOST` or `NO DATA`, with the serial port's errors (2: the console was too slow; 4, 8: damaged on the way).

XBAND is Sega's developer build of 1996, patched by NetLink Zone's `patch/disc/xband.py`. `xband_check.c` gives its loader a
check for a modem, which that build lacks. The disc holds Sega's files: for your own use, not for publishing.

## Try it with two emulators, without the zone

1. Build the disc from an image that already has the fix patch v0.3 (needs `sh-elf-gcc`):

   ```sh
   SH_BIN=/path/to/toolchain/bin python3 build.py "fixed/Doom (JP).cue" doom-modem
   ```

2. Build Mednafen with the modem cartridge: apply `mednafen-modem.patch` to
   [mednafenSSDev](https://github.com/willll/mednafenSSDev) at commit `fddf30f` with `patch -p1`.
3. Start the server: `python3 server.py`, with `--players 8` (or 3 to 7) for more than two
4. Start the emulators, each with its own `MEDNAFEN_HOME`:

   ```sh
   NLMODEM=127.0.0.1:2391 MEDNAFEN_HOME=~/saturn1 mednafen "doom-modem/Doom (JP).cue"
   ```

5. On both: hold START while the disc starts if it has the XBAND menu; main menu, Game Mode "Cooperative" or "Deathmatch", START. The first console to connect chooses the game,
   level and difficulty; with more than 2 players it is always deathmatch. The game starts when everybody is there.

## The connect screen

Its last line says how far the modem is: `MODEM ON`, `MODEM FOUND`, `OK` (awake), `DIALING 14400 A`, then the modem's own
answer, such as `CONNECT 14400`, `NO DIALTONE` or `NO CARRIER`. `USING CABLE` without L pressed means that no modem
was found. The number after DIALING is the port's speed: 14400 for the Japanese modem, 28800 for the US one. `A` is a call as
Daytona USA's browser makes it, `B` one as XBAND does (without the modems' error correction, at the lowest transmit level).
After a failed call it dials again by itself, up to 6 times, once the bridge is ready for it (about 80 seconds): each
time at the other speed, and after two calls the other way. Meanwhile it shows `E009 050S I00017`: the modem's reason
(Rockwell's S86: 4 lost the carrier, 5 no error correction, 9 no common protocol), the seconds it took and its interrupts.
On the real cartridge, each access to a modem register needs a write to `0x2582503D` after it.

## Link cable

Without a modem the game uses the link cable by itself. With one, press L on the connect screen, on both consoles.
In the emulator: `LINKCABLE=2501:2502` for one console and `LINKCABLE=2502:2501` for the other.

The original game goes black after the logos if a linked console is off, and crashes when one is turned off: it has no
handler for line errors on the link port. `build.py` adds it. With it, the disc also starts on a real Saturn where it went
black before (Fenrir, NetLink plugged in); single player works there.

## More than 2 players

45 of the 59 levels have fewer than 8 deathmatch starts. With 3 or more players, the game adds places where items lie
and a player has room, up to 10 starts.

## Input delay

`server.py --delay N`: buttons act N frames after they are pressed (3 by default; the game draws about 20 to 30 a second). A longer
delay hides more lag but feels slower. In tests on level 1, 3 frames hid about 80 ms of
lag there and back, and 6 frames about 170 ms. `--lag` and `--jitter` add artificial lag, in ms each way, for tests.

## Files

| File | |
|---|---|
| `doomnet.c`, `boot.s`, `doomnet.ld` | The code added to the game, at `0x06006800` |
| `build.py` | Adds it to a disc |
| `server.py` | The server; its first lines describe the protocol |
| `mednafen-modem.patch` | A NetLink cartridge and a link cable for Mednafen, plus scripted input and screenshots for the tests. Under Mednafen's licence, the GPL version 2 |
| `../tools/ssp_patch.py` | Applies the fix patch's `.SSP` file, as Sega Saturn Patcher does; `test_ssp_patch.py` checks it (needs `genisoimage`) |
| `xband_lobby.c` | Once XBAND has called the lobby, it starts Doom |
| `xband_check.c` | The XBAND loader's check for a modem |
| `test_xband.py` | Check: new players from the XBAND menu through the lobby into a game |
| `test_three.py` | Check: pause and options screen with three players |
| `test_server.py`, `test_play.py` | Checks: the server's rules, and whole games between emulated Saturns, with `--bots` to fill up or `--zone FOLDER` through NetLink Zone |

Do not publish the built disc: it contains the game.
