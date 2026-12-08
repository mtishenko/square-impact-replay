# Square Golf Home Edition: slow-motion impact replay over USB

After every shot, this pulls the Square's **own high-speed camera frames** around impact over USB and plays them back in slow motion on your PC. The clip is zoomed in on the ball, so you can see the clubhead arrive and the ball leave. Underneath it shows the Square's own analysis of the strike: ball speed, launch, spin, club path, face, face-to-path, attack angle and dynamic loft, plus a plain-English read.

The replay is ready about 2 seconds after impact. It loops until your next shot, and every clip is also saved as a GIF.

<p align="center"><img src="docs/replay.gif" width="480" alt="Slow-motion replay of a shot from the Square's camera, zoomed in on the ball"></p>

![The viewer: replay paused just after impact, with the Square's shot data and a plain-English read underneath](docs/viewer.png)

*The viewer, paused one frame after the Square detected the shot. The yellow ring marks the ball. The numbers underneath are an example of the Square's own shot analysis.*

> **Unofficial.** This isn't from Square Golf. It uses a debugging connection that the Square exposes over USB.
> - **Firmware:** it only starts on firmware it has been checked against (see [Firmware check](#firmware-check)).
> - **Warranty:** use it at your own risk.

## What you need

- A **Windows PC** with **Python 3.10+** (from python.org, with "Add to PATH" ticked).
- A **USB data cable** from the Square to the PC. Some charge-only cables won't work.
- **adb** from Google's [SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools). Unzip it so that `platform-tools\adb.exe` sits inside this folder, or have `adb` on your PATH.

## Setup

1. Download this repo (Code → Download ZIP) and unzip it.
2. In that folder, open a terminal and run:
   ```
   python -m pip install -r requirements.txt
   ```
3. Put `platform-tools\` (with `adb.exe`) in the folder.
4. Turn the Square on and plug it into the PC by USB.
   - Windows should install its built-in driver by itself. The device appears as **"Tina ADB"**.
   - To check, run `platform-tools\adb devices`. It should list one device.
5. Double-click **`Start Replay.cmd`**. It starts the replay and opens `viewer.html` in your browser.
   - The status line should say *"Square connected. Hit a shot!"*.
6. Hit a shot. About 2 seconds later the slow-motion replay plays.

You can keep using GSPro or the Square app as normal while this runs. We ran it alongside GSPro.

### Viewer keys

| Key | What it does |
| --- | --- |
| **Space** | Play again |
| **P** | Pause or resume |
| **← / →** | Step one frame back or forward (the label shows frames from impact) |
| **Z** | Zoom: 1×, 1.5×, 2×, 2.5× or 3× |
| **O** | Speed: slow, slower or slowest |

Saved clips are in `replays\`. The newest 20 are kept.

## Firmware check

The capture works by calling into the Square's shot program at fixed memory addresses. Those addresses could be different on other firmware. So before starting, it checks the MD5 of the running shot program (`myhm3dot`) against firmware it's known to work on:

| Shot program MD5 | Notes |
| --- | --- |
| `18872ebdb0472af842011f85c3777725` | Square Golf Home Edition, shot program built Aug 3 2026. OpenWrt 3.5.1 / Tina Linux, kernel 4.9.191 (aarch64). Tested Dec 2026. |

If yours doesn't match, the server prints `unknown Square firmware (shot program md5 …)` and does nothing.

- You can try anyway with `set SQCAM_FORCE=1` before `python replay_server.py`.
- If the addresses are wrong, the likely worst case is that the shot program crashes. The Square restarts it automatically within a few seconds, and a power cycle fixes anything else.
- Please share your MD5 if you try it, so it can be added to the list.

## How it works

1. **USB.** The Square Home Edition runs Allwinner's Tina Linux (OpenWrt) and exposes **adb as root** over USB. That's the "Tina ADB" device: Google's vendor ID 18D1, product D002, using Windows' own WinUSB driver.
2. **Shot detection.** The Square's shot program, `myhm3dot`, logs to `/tmp/log/messages`. For every shot it writes, in order:
   - `hg_bfind_fire_detect`
   - `fstep(1) bgn(N) end(M)`: the impact window, as positions in its camera ring buffer
   - `CAM_STOP`: the camera stops, so the frames stay in memory
   - its own analysis: `Ball Speed`, `Launch Angle`, `Launch Dir`, `Spin Rate`, `Spin Axis`, `Club Path`, `Face Angle`, `Attack Angle`, `Dynamic Loft`
   - `HG_Send_ShotData` and `HG_Send_ClubData`: the data goes out to GSPro or the app
   - `CAM_START` about a second later
3. **The frames.** The camera frames sit in two 256-slot ring buffers, one per camera:
   - A global pointer at `0x43d4f0` points to the main object. The camera-0 buffer pointers are at `obj+0x1110 + 8*i`, and camera-1's at `obj+0x1910 + 8*i`.
   - Each frame is 320×240 8-bit grayscale infrared, at the start of a 77,824-byte buffer.
   - The buffers are DMA memory, so `/proc/<pid>/mem` can't read them from outside the program.
4. **The trick.** The firmware ships with **gdb**.
   - After `HG_Send_ClubData`, the shot data has already gone to GSPro. At that point `square/sqcam.sh` briefly attaches gdb to the shot program.
   - It makes the program itself call `fopen`/`fwrite`/`fclose` to write frames `bgn-20 … end+8` of camera 0 to `/tmp/sqcam/shot_N.raw`.
   - That pauses the shot program for about 0.65 s, before the camera restarts, so shots aren't missed.

   ![Six consecutive camera frames around contact, zoomed in on the ball](docs/impact-frames.png)

   *Consecutive frames from one clip, zoomed 2× on the ball. Frame 0 is where the Square detects the shot. The clubhead arrives at +1, and by +2 the ball has launched.*
5. **On the PC.** `square_cam.py`:
   - polls for new clips over adb and pulls each one (about 3.4 MB, about 0.8 s);
   - brightens the dark IR frames with one contrast curve for the whole clip;
   - finds the ball: the bright spot that's gone a few frames after impact;
   - parses the Square's analysis, and estimates club speed from ball speed and dynamic loft, because the Home Edition doesn't measure club speed.

   `replay_server.py` then sends everything to `viewer.html` over a local WebSocket.
6. **Nothing permanent.** The helper lives only in the Square's RAM (`/tmp/sqcam`).
   - A power cycle removes it, and the PC pushes and starts it again whenever the Square is plugged in.
   - Nothing on the Square's storage is changed.
   - Old clips on the Square are deleted as new ones arrive (it keeps 5).

## Files

| File | What it is |
| --- | --- |
| `Start Replay.cmd` | Double-click to run. |
| `replay_server.py` | Runs the capture, the WebSocket server for the viewer, and saves GIFs. |
| `square_cam.py` | Talks to the Square over adb, pulls and processes clips, firmware check. |
| `square/sqcam.sh` | The helper that runs on the Square: watches the log and dumps the frames with gdb. |
| `viewer.html` | The replay viewer. |

## Troubleshooting

- **"Waiting for the Square on USB…" never changes:**
  - run `platform-tools\adb devices`;
  - if it lists nothing, try another cable or USB port, and make sure the Square is on;
  - if it says `unauthorized`, unplug and replug.
- **Nothing after a shot:** look at the console window. The line `replay N frames … ready in …` means a clip was sent.
- **Don't run two adb tools at once.** For example, another USB tool for the Square with its own adb. Different adb versions fight over the connection.
- **Stop it:** close the console window. The helper on the Square keeps running until the Square is power-cycled. That's harmless: it only saves frames.
  - To stop it right away, run `platform-tools\adb shell /bin/sh /tmp/sqcam/sqcam.sh stop`.
