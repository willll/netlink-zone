# Patching Puzzle Bobble 3 for the modem

Makes a copy of your Japanese SegaNet disc that plays over the Japanese or the US modem, by way of the zone, under any player
name. Tried on two real Saturns, one with the Japanese modem and one with the US modem: no data was lost, and a second call paired them again.

## Your disc

| | |
|---|---|
| Product number, version | GS-7113, V1.005 |
| Date in the disc's header | 9 July 1997 |
| Tracks | 16 |
| MD5 of track 1, 2352 bytes a sector | `249f9e028652bf784570cfd5ed4f3edb` |
| Number at the zone | 82 |

With the same MD5, it is the disc this was tried with. Another one may work too: the program checks what it needs, and says so if not.

## Patch it

You need Python 3.9 or later, 313 MB of room, **an image of your own original disc** (a raw `.cue` with its `.bin` files, or a
`.zip` of them) and **Sega's developer library**, the folder `netlink/h2h/library` of the Sega DTS CD of November 1996. Neither
is in this repository. In the folder `patch`, with your own paths:

```sh
make disc GAME=82 IN="$HOME/discs/Puzzle Bobble 3 for SegaNet (Japan).zip" \
          LIBRARY="$HOME/dts/netlink/h2h/library" OUT="$HOME/discs/Puzzle Bobble 3 for SegaNet (Japan) - any name"
```

Without `make`:

```sh
python3 disc/patch_disc.py "$HOME/discs/Puzzle Bobble 3 for SegaNet (Japan).zip" \
        "$HOME/dts/netlink/h2h/library" "$HOME/discs/Puzzle Bobble 3 for SegaNet (Japan) - any name" 82
```

Or with [Docker](../../patch/README.md#with-docker) alone, without Python or `make`:

```sh
./docker.sh "$HOME/discs/Puzzle Bobble 3 for SegaNet (Japan).zip" \
            "$HOME/dts/netlink/h2h/library" "$HOME/discs/Puzzle Bobble 3 for SegaNet (Japan) - any name" 82
```

It only reads the original, takes a few seconds, and ends with `done:` and the name of the new `.cue`. Copy the new folder to your
optical drive emulator, or write its `.cue` to a CD-R in disc-at-once mode. The copy contains the game and Sega's files: it is for
you, not for publishing.

## Prepare the bridge

Once, for all games. Every player needs a modem and an [ESP-SaturnModem-bridge](https://github.com/willll/ESP-SaturnModem-bridge)
that is on their Wi-Fi. Then:

1. Open the bridge's page, `http://` and its address on your network, and its **Bridge** tab.
2. In **NetLink Zone server**, type the zone's address, such as `http://192.168.1.50:8080`, and press **Save and restart**.
3. On the **Call** tab, the **Lobby** link must open the zone's page.

When this disc dials, the bridge's **Log** tab shows `NetLink Zone: 00082 is a game`. [All the steps](../bridge.md), from the
Wi-Fi to what to do if it does not work.

## Play

Every player needs a copy patched with the number 82, and [a bridge that is prepared](#prepare-the-bridge).

1. Start the disc and wait for the XBAND logo: it takes longer than the plain game. Press a button.
2. Choose a player and type any name.
3. Choose **Challenge**, then **Yes**. The disc dials `00082` and waits for somebody with the same game: the first two meet.
   After 2 minutes without an opponent, choose Challenge again.

To play one particular person, both pick each other first, with the Lobby link on the page of your bridge. "MISSING LOCAL VALUE!"
on the screen with both names is normal.

To play without the modem, hold **START** while the disc starts, until the game appears (tried in
an emulator).

## Good to know

- Delay slows this game down early: between two emulators it ran at full speed with 100 ms each way, and at about half speed with 160 ms.

## Source code

The patch is in this repository, in [`patch/disc`](../../patch/disc), the same for all ten SegaNet games:

- [`patch_disc.py`](../../patch/disc/patch_disc.py): the program you run; finds where the files fit, and writes the copy
- [`xband.py`](../../patch/disc/xband.py): the changes to Sega's network files
- [`cdimage.py`](../../patch/disc/cdimage.py): reads and writes the disc image
- [`docker.sh`](../../patch/docker.sh): runs it in Docker
- [`test_patch_disc.py`](../../patch/disc/test_patch_disc.py): the tests

[What is changed](../../patch/README.md#what-is-changed) explains it. Sega's own files are not in there.

## If it does not work

See the [list of messages and causes](../../patch/README.md#if-it-does-not-work).
