# Patching Doom for the modem

Makes a copy of your Japanese Doom disc for 2 to 8 players over the modem, by way of the zone. The same copy still plays alone and
with the link cable. Every player needs a copy made from the same version of the patch.

## What you need

1. **An image of your own original disc**, *Doom* for the Japanese Saturn: a raw `.cue` with its `.img` or `.bin` (2352 bytes a
   sector). Not an `.iso`: it has no music tracks.
2. **The [fix patch v0.3](https://segaxtreme.net/resources/doom-fix-patch.287/)** by fafling, free at SegaXtreme: the modem patch
   builds on it. It may not be sold, nor may discs made with it. Of its files, only the `.SSP` is needed.
3. **This repository**: the modem patch is in `patch/doom`.
4. **Sega's developer library**: the folder `netlink/h2h/library` of the Sega DTS CD of November 1996, as for the
   [SegaNet games](../patch/README.md#patching-a-disc). The XBAND menu, which dials, comes from there.
5. **Python** 3.9 or later (tried with 3.12 and 3.14).
6. **GCC 14.4.0 for the SH-2**, one of these ways. 14.3.0 makes the very same disc; other versions were not tried.
   - [saturn-docker](https://github.com/willll/saturn-docker), a whole development environment for the Saturn in a Docker image:
     nothing to build, and its tag `gcc_14.4.0` has the right version.
   - [Saturn-SDK-GCC-SH2](https://github.com/willll/Saturn-SDK-GCC-SH2), to build the compiler alone. Set
     `PROGRAM_PREFIX=sh-elf-` first: the patch looks for `sh-elf-gcc`, `sh-elf-objcopy` and `sh-elf-nm`.
7. 2 GB of room, and 3 GB more for the Docker image.

None of Sega's files and no game are in this repository, and none may be added.

## Patch it

### With Docker, in one go

With [Docker](../patch/README.md#with-docker) you need neither Python nor the compiler. In this repository's folder `patch`, with your
own paths: the disc, Sega's library, the new folder, Doom's number, the fix patch.

```sh
./docker.sh "$HOME/discs/Doom (JP)/Doom (JP).cue" "$HOME/dts/netlink/h2h/library" "$HOME/discs/doom-modem" 91 \
            "$HOME/discs/fix patch/Doom (Japan) fix patch v0.3.SSP"
```

It does the three steps below. The new folder has `Doom modem.cue` and `Doom modem.bin`, for emulators and real Saturns.

### Step by step

On Linux, in this repository's folder `patch/doom`. The paths are examples. Neither step changes the image it reads, or writes
into a folder that exists, and each takes a few seconds.

**1. The fix patch:**

```sh
python3 tools/ssp_patch.py "$HOME/discs/Doom (JP)/Doom (JP).cue" \
    "$HOME/discs/fix patch/Doom (Japan) fix patch v0.3.SSP" "$HOME/discs/doom-fixed"
```

On Windows, the `SegaSaturnPatcher.exe` that comes with the fix patch does the same: its `README.txt` tells how.

**2. The modem patch.** `SH_BIN` is the folder of the compiler's programs; leave it out if they are in your `PATH`. `91` is Doom's
number at the zone: leave it.

```sh
SH_BIN="$HOME/toolchain/bin" python3 modem/build.py "$HOME/discs/doom-fixed/Doom (JP).cue" "$HOME/discs/doom-modem" 91 \
    ../.. "$HOME/dts/netlink/h2h/library"
```

It ends with `Done:`, the name of the new `.cue` and the size of the network code. This disc works in emulators.

**3. For a real Saturn**, name the image `.bin` and write the track numbers with two digits, as on the copies that were tried:

```sh
cd "$HOME/discs/doom-modem"
mv "Doom (JP).img" "Doom modem.bin"
sed -E 's/"Doom \(JP\)\.img"/"Doom modem.bin"/; s/(TRACK|INDEX) ([0-9]) /\1 0\2 /' "Doom (JP).cue" > "Doom modem.cue"
```

Take the new `.cue` for each build: the music's place on the disc changes with the size of the patch. Copy `Doom modem.cue` and
`Doom modem.bin` to your optical drive emulator (tried with a Fenrir), or write the `.cue` to a CD-R in disc-at-once mode (not
tried). The copy contains the game and Sega's files: it is for you, not for publishing.

## Prepare the bridge

Once, for all games. Every player needs a modem and an [ESP-SaturnModem-bridge](https://github.com/willll/ESP-SaturnModem-bridge)
that is on their Wi-Fi. Then:

1. Open the bridge's page, `http://` and its address on your network, and its **Bridge** tab.
2. In **NetLink Zone server**, type the zone's address, such as `http://192.168.1.50:8080`, and press **Save and restart**.
3. On the **Call** tab, the **Lobby** link must open the zone's page.

When this disc dials, the bridge's **Log** tab shows `NetLink Zone: 00091 is a game`. [All the steps](bridge.md), from the
Wi-Fi to what to do if it does not work.

## Play

Every player needs [a bridge that is prepared](#prepare-the-bridge). Tried with the Japanese modem and the US one.

1. Start the disc: the XBAND menu comes first. Choose a player and type a name, which the others will see.
2. Choose **Challenge**, then **Yes**. Doom starts by itself and shows the lobby.
3. Press **A** to create a game, and set the number of players, the mode, the level and the difficulty. Or put the cursor on a
   game of somebody else and press **A** to join it. Cooperative is for 2 players.
4. Who created the game presses **START** once the others are in.
5. To end a game: **START**, **A**, **Main Menu**, **C**. Everybody sees the scores, and is back in the lobby on the same call.
   **B** in the lobby hangs up.

To play alone or with the link cable, hold **START** while the disc starts.

## Source code

The modem patch is in this repository, in [`patch/doom`](../patch/doom):

- [`modem/build.py`](../patch/doom/modem/build.py): the program you run; compiles the code and puts it on the disc
- [`docker.sh`](../patch/docker.sh): does all steps in Docker
- [`modem/doomnet.c`](../patch/doom/modem/doomnet.c): what runs on the Saturn: the modem, the lobby, the game between 2 to 8 players
- [`modem/xband_lobby.c`](../patch/doom/modem/xband_lobby.c) and [`modem/xband_check.c`](../patch/doom/modem/xband_check.c): the changes
  to the XBAND menu
- [`tools/ssp_patch.py`](../patch/doom/tools/ssp_patch.py): applies the fix patch

The server's side is [`zone/doom.py`](../zone/doom.py). [How it works, and its tests](../patch/doom/modem/README.md). The fix patch
is fafling's own work, at [SegaXtreme](https://segaxtreme.net/resources/doom-fix-patch.287/).

## If it does not work

| The program says | Meaning |
|---|---|
| `track 1 is ..., only MODE1/2352 is supported`, or `is not made of 2352-byte sectors` | read the disc again as a raw image |
| `wrong game version?` | not the original Japanese disc, or already patched |
| `0.BIN is not the one of the fix patch v0.3` | step 1 is missing, or another version of the fix patch |
| `already exists` | delete the folder of the last try, or name another one |
| `No such file or directory: 'sh-elf-gcc'` | set `SH_BIN` to the compiler's folder `bin`; are its programs called `sh2eb-elf-...`? Build it again with `PROGRAM_PREFIX=sh-elf-` |

| On the Saturn | Look at |
|---|---|
| Doom starts without the XBAND menu | no modem was found, or START was held: check the cartridge's contacts |
| XBAND finds no opponent | no connection in 90 seconds: does the zone's log show `CALL ... dials '00091'`? See [debug.md](debug.md) |
| the game stops with NET ERROR | the line below it says why, and so does the zone's log (`DOOM ... stopped`) |
| the game stops as soon as somebody pauses | copies of different versions: make them all again |
