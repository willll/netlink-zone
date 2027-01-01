# What runs on the Saturn

- `saturn_wait/`: the small program that the lobby's Wait and Dial links send a console. **It needs no patched disc.** For the US
  NetLink discs.
- `disc/`: makes a patched copy of an original Japanese SegaNet disc.
- `doom/`: makes a Japanese Doom disc play over the modem, see [its guide](../docs/doom.md).

## Which games need a patched disc?

| Game | Disc | Number | Tried |
|---|---|---|---|
| Daytona USA CCE, Sega Rally, Duke Nukem 3D, Saturn Bomberman, Virtual On (US NetLink) | the original | | see the [README](../README.md) |
| [Virtua Fighter Remix (Japan, SegaNet)](../docs/seganet/virtua-fighter-remix.md) | patched | 81 | two emulators |
| [Puzzle Bobble 3 for SegaNet](../docs/seganet/puzzle-bobble-3.md) | patched | 82 | real Saturns, Japanese and US modem |
| [Daytona USA Circuit Edition (Japan)](../docs/seganet/daytona-usa-circuit-edition.md) | patched | 83 | two emulators |
| [DecAthlete for SegaNet](../docs/seganet/decathlete.md) | patched | 84 | two emulators |
| [Virtual On for SegaNet](../docs/seganet/virtual-on.md) | patched | 85 | two emulators |
| [Puyo Puyo Sun for SegaNet](../docs/seganet/puyo-puyo-sun.md) | patched | 86 | two emulators |
| [Saturn Bomberman (Japan, SegaNet)](../docs/seganet/saturn-bomberman.md) | patched | 87 | two emulators |
| [Sega Rally Championship Plus (Japan)](../docs/seganet/sega-rally-championship-plus.md) | patched | 88 | two emulators |
| [Sega Worldwide Soccer '98 (Japan)](../docs/seganet/sega-worldwide-soccer-98.md) | patched | 89 | two emulators, up to the kick-off |
| [Shadows of the Tusk](../docs/seganet/shadows-of-the-tusk.md) | patched | 90 | two emulators, up to the players' names |
| Doom (Japan) | patched another way, see [its guide](../docs/doom.md) | 91 | real Saturns, Japanese and US modem |

Each game's page has its disc's details and the commands for it.

In emulators, no match was played to its end. Sega Touring Car has no XBAND files on its disc, so this patch can't work.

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

or without make: `python3 disc/patch_disc.py <.cue or .zip> <library> <new folder> 86`. `GAME` is the number in the table: only
discs with the same number meet. It takes under a minute, reads the original without changing it, and never writes into a folder
that exists. Before it writes anything it reads the patched track again as a console would, and checks that every file of the
game itself is unchanged.

Write the new `.cue` to a CD-R in disc-at-once mode, or copy the folder to your optical drive emulator, as you do with other
backups. The copy contains Sega's files: it is for you, not for publishing.

### Playing

The console needs a bridge with `netlink_zone` set. In the game's XBAND menu, choose any name, then Challenge. The disc dials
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
