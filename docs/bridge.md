# Preparing the bridge

The bridge, [ESP-SaturnModem-bridge](https://github.com/willll/ESP-SaturnModem-bridge), stands in for the phone line: it answers the
Saturn's modem and takes the call to the zone over Wi-Fi. Each Saturn needs one of its own. Once prepared, it works for every
game here: nothing has to be changed from one disc to the next.

## What you need

- **A bridge that is built and flashed**, see its [quick start](https://github.com/willll/ESP-SaturnModem-bridge#quick-start). Use its
  latest version: Doom and the SegaNet games need one of 30 December 2026 or later, and the name from the Saturn's memory one of
  1 January 2027. Don't go by the build date on its **Bridge** tab, which can be older than the firmware: once step 2 is done, a
  **Lobby** link on the **Call** tab means 30 December 2026 or later.
- **The Saturn's modem**, Japanese (14,400) or US (28,800): the bridge takes both, with the same settings.
- **The zone's address**, from who runs it, such as `http://192.168.1.50` or `http://192.168.1.50:8080`. To run your own, see
  [deploy.md](deploy.md).

## 1. Put it on your Wi-Fi

Once, from a phone or a PC:

1. Power the bridge. While its green LED is off, join the Wi-Fi network **SaturnBridge-Setup**, with the password shown in the
   bridge's console.
2. The setup page opens by itself. If not, open `http://192.168.4.1`.
3. Type your network's name and password (2.4 GHz only), and press **Save and restart**. The green LED lights once it is connected.

## 2. Give it the zone's address

1. On the same network, open the bridge's own page: `http://` and its address, which your router's device list or the bridge's
   console shows. Log in: any user name, with the setup password, unless you chose others in `data/config.json`.
2. Open the **Bridge** tab.
3. In **NetLink Zone server**, type the zone's address. `https` does not work.
4. **Your name in the zone's lobby** is optional: 1 to 16 letters, digits, `-` or `_`. Left empty, the lobby of the US discs takes
   the User Login in the Saturn's memory. Doom and the SegaNet games use the name you choose on the Saturn.
5. Press **Save and restart**. It takes a few seconds, and cuts a call in progress.

Or in `data/config.json`, before `pio run -t uploadfs`, which replaces **all** the settings on the board, Wi-Fi included:

```json
"netlink_zone": "http://192.168.1.50:8080",
"player": ""
```

There is nothing else to set: with that address, the bridge also sends the US discs' `www.sega.com` to the zone. Nor is there a port
to open on your router, unless the zone runs at your home and others play from outside ([deploy.md](deploy.md)).

## 3. Check it

1. On the **Bridge** tab, **Modem** says `connected`, and **NetLink Zone** shows the address you typed.
2. On the **Call** tab, **Lobby** has a link, *See who is there, pick an opponent*. Open it: the zone's page must appear.
3. Plug the Saturn's modem into the USB modem with the phone cord, **never into a real phone line**, and dial from the game. The
   yellow LED lights when the bridge answers, and the **Log** tab shows:

| Disc | In the bridge's log |
|---|---|
| Doom | `Saturn dialed 00091`, then `NetLink Zone: 00091 is a game` |
| SegaNet games | the same, with `000` and the game's [number](../README.md#supported-games) |
| US NetLink discs, the browser | the phone number set on the Saturn, and `is not a game`: that is right, it is an internet call |

## If it does not work

| You see | Look at |
|---|---|
| `SaturnBridge-Setup` comes back after a minute | the Wi-Fi name or password is wrong, or the network is 5 GHz only or too far |
| `Modem`: `not found` | the USB modem's cable, and the bridge's own charger: the PC's cable does not power the modem |
| no **NetLink Zone** line, or no **Lobby** link | the address was not saved: type it again, step 2. With the line but no link, the firmware is too old: update it |
| the Lobby link does not open | the zone is not running, or the address or port is wrong |
| no `Saturn dialed` line | the phone cord, or the modem in the Saturn's cartridge slot |
| `00091 is not a game`, or another `000` number | the zone did not answer, or it is too old to know this game |
| `is a game`, but no opponent | [debug.md](debug.md#two-calls-that-never-meet) |
