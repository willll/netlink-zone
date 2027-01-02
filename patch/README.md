# What runs on the Saturn

- `saturn_wait/`: the small program that the lobby's Wait and Dial links send a console. **It needs no patched disc.** For the US
  NetLink discs.
- `disc/`: makes a patched copy of an original Japanese SegaNet disc.
- `doom/`: makes a Japanese Doom disc play over the modem, see [its guide](../docs/doom.md).

## Which games need a patched disc?

The US NetLink discs need none. The ten Japanese SegaNet discs and the Japanese Doom disc do: the
[list of supported games](../README.md#supported-games) has each game's number, how far it was tried, and a link to its page with the
commands.

## Patching a disc

You need Python 3.9 or later (tried with 3.14), about 700 MB of room, and:

1. **An image of your own original disc**: a `.cue` with its `.bin` files, raw (2352 bytes a sector), or a `.zip` of them. An
   `.iso` is not enough: it has no music tracks, and the program refuses it.
2. **Sega's developer library**: the folder `netlink/h2h/library` of the Sega DTS CD of November 1996. Its `loader.bin`,
   `xband.bin`, `dramdb.bin`, `xband.dat` and `xblibus.bin` go onto the copy. Neither they nor any game are in this
   repository, and none may be added.

```sh
cd patch
make disc IN="$HOME/discs/Puyo Puyo Sun for SegaNet (Japan).zip" LIBRARY="$HOME/dts/netlink/h2h/library" \
          OUT="$HOME/discs/Puyo Puyo Sun, any name" GAME=86
```

or without make: `python3 disc/patch_disc.py <.cue or .zip> <library> <new folder> 86`. `GAME` is the game's [number](../README.md#supported-games): only
discs with the same number meet. It takes under a minute, reads the original without changing it, and never writes into a folder
that exists. Before it writes anything it reads the patched track again as a console would, and checks that every file of the
game itself is unchanged.

Write the new `.cue` to a CD-R in disc-at-once mode, or copy the folder to your optical drive emulator, as you do with other
backups. The copy contains Sega's files: it is for you, not for publishing.

### With Docker

`docker.sh` does the same with nothing but [Docker](https://docs.docker.com/get-started/get-docker/) installed, and patches Doom too,
all steps at once:

```sh
cd patch
./docker.sh "$HOME/discs/Puyo Puyo Sun for SegaNet (Japan).zip" "$HOME/dts/netlink/h2h/library" "$HOME/discs/Puyo Puyo Sun, any name" 86
```

The order is: the original disc, Sega's library, the new folder, the game's number, and for Doom (91) the fix patch. The first time,
it downloads [saturn-docker](https://github.com/willll/saturn-docker), 3 GB on the disk. SegaNet games do with any image that has
Python: put `IMAGE=python:3-alpine` before `./docker.sh` for one of 50 MB. The container only reads your originals, and writes only
in the folder where the copy goes. In its messages, `/disc`, `/library`, `/fix` and `/out` are the folders you named. Tried on
Linux.

Without the script, in the folder `patch`, with your discs in `$HOME/discs`:

```sh
docker run --rm --user $(id -u):$(id -g) --entrypoint python3 -v "$PWD":/patch:ro -v "$HOME/discs":/discs \
    -v "$HOME/dts/netlink/h2h/library":/library:ro willll/saturn-docker:gcc_14.4.0 \
    /patch/disc/patch_disc.py "/discs/Puyo Puyo Sun for SegaNet (Japan).zip" /library "/discs/Puyo Puyo Sun, any name" 86
```

### Playing

The console needs [a bridge that is prepared](../docs/bridge.md). In the game's XBAND menu, choose any name, then Challenge. The disc dials
`000` and the number, and stays on the line until somebody else plays the same game: up to 8 minutes in the game, but the zone
gives up on a call it has not heard for 2 minutes. To play one particular person, use the Lobby link on your bridge's page.
"MISSING LOCAL VALUE!" on the screen with both names is normal: that build has no statistics to show. Hold START while the disc
starts to play without the modem, except with Virtua Fighter Remix (tried in an emulator).

### What is changed

The Japanese discs ask the modem which one it is and refuse the US one, then call a matching server that is gone. Sega's own US
developer build of the same files asks nothing and has no server, but knows only two names, one to wait and one to call.
So the copy gets the US files, with these changes (`disc/xband.py`):

- every name is allowed, and every player first waits on the line;
- the modem dials `000NN` before it waits, with error correction on, in the one setup text that both modems are known to accept;
- while waiting, the word `RING` makes the player wait for the call as before, and `DIAL` makes it the caller: the zone decides;
- the settings file has a name of its own, as the one of the US NetLink games would crash it.

`disc/cdimage.py` reads and writes the disc's data track, and `disc/patch_disc.py` finds where the files fit.

### If it does not work

| The program says | Meaning |
|---|---|
| `not a raw mode 1 data track` | an `.iso`, or an image with 2048-byte sectors: read the disc again as raw `.bin` and `.cue` |
| `wrong checksum` | a damaged image |
| `patched already?` | take the original |
| `not the version this patch is made for` | a library from another CD |
| `no XBAND files on this disc` | not a SegaNet game, or Sega Touring Car |

| On the Saturn | Look at |
|---|---|
| the modem is not found | the cartridge's contacts; does its own software find it? |
| the modem stays silent after Challenge | is it a copy made before 29 December 2026? Some set the US modem up with a shorter text, and it did not dial. Patch again |
| it dials, but nobody answers | the zone's log: `CALL ... dials '000NN'` must appear, see [debug.md](../docs/debug.md) |
| "No connection." | nobody came in time, or the line was cut |

## Building the Saturn program

Only needed after a change to its source: `saturn_wait/saturn_wait.bin` is in the repository, and the zone sends that file. It
takes an SH-2 compiler; GCC 14.3 gives the very same file.

```sh
make                      # builds saturn_wait/saturn_wait.bin; restart the zone to send it
make check                # is the file in the repository what the source gives?
make CROSS=sh-elf-        # if your compiler has another name than sh2eb-elf-gcc
```

It changes the game's menu in the console's memory, at addresses of Daytona's US disc that the other US discs share. If the menu is
not the one it knows, it leaves it alone. Its source tells how it works.

## Tests

`make test`: a disc and a library made up on the spot, none of Sega's files.
