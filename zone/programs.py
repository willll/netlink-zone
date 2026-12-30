"""The programs the lobby's links send a real Saturn; patch/saturn_wait has their source."""
from pathlib import Path

## The browser on the game discs runs what comes with this type.
PROGRAM_TYPE = 'application/x-planetweb-app-segasaturn'
## The Wait link's. Made for Daytona's disc and its browser; Duke's, Bomberman's and Rally's run it unchanged, so every
## lobby offers it.
WAIT_PROGRAM = (Path(__file__).parents[1] / 'patch' / 'saturn_wait' / 'saturn_wait.bin').read_bytes()


def dial_program(wait):
    """The Dial link's, made from the Wait link's: launch code 7 in place of 8, and no call to 0. What stays is the modem's
    error correction, off in the game."""
    for old in (b'\x08Ric', b'DT0\r\0'):
        if wait.count(old) != 1:
            raise ValueError('saturn_wait.bin is not what dial_program() expects')
    return wait.replace(b'\x08Ric', b'\x07Ric').replace(b'DT0\r\0', b'\r\0\0\0\0')


## The Dial link's.
DIAL_PROGRAM = dial_program(WAIT_PROGRAM)
