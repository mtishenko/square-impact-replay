"""Square Golf impact camera -> slow-motion replay.

Runs as a thread inside replay_server.py (or a mat display feed). Over USB (adb) it keeps a small helper (square/sqcam.sh) running in the
Square's RAM. After each shot that helper saves the Square's own camera frames around impact to /tmp/sqcam;
this module pulls the newest clip, brightens it, and hands it to the viewer as JPEG frames.
Nothing on the Square is changed permanently: after a power cycle the helper is gone until this pushes it again.
If the Square isn't plugged in over USB this just waits quietly.
"""
import base64, io, os, subprocess, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
ADB = os.path.join(HERE, "platform-tools", "adb.exe")
if not os.path.exists(ADB):
    import shutil
    ADB = shutil.which("adb") or ADB
SCRIPT = os.path.join(HERE, "square", "sqcam.sh")
REMOTE = "/tmp/sqcam"
W, H = 320, 240
FRAME = W * H
KEEP_DIR = os.path.join(HERE, "replays")   # the last few clips are kept here as GIFs
KEEP = 20
import hashlib
SCRIPT_MD5 = hashlib.md5(open(SCRIPT, "rb").read()).hexdigest() if os.path.exists(SCRIPT) else "-"
# The helper calls into the Square's shot program at fixed memory addresses, so it only runs on firmware it was
# worked out on (checked by the MD5 of the running shot program). Set SQCAM_FORCE=1 to try anyway.
KNOWN_FIRMWARE = {
    "18872ebdb0472af842011f85c3777725": "Square Golf Home Edition, shot program (myhm3dot) built Aug 3 2026",
}
FORCE = os.environ.get("SQCAM_FORCE") == "1"
_fw_warned = None
NOWIN = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW


def adb(*args, timeout=20):
    r = subprocess.run([ADB, *args], capture_output=True, timeout=timeout, creationflags=NOWIN)
    return r.stdout.decode("utf-8", "replace")


def sh(cmd, timeout=20):
    return adb("shell", cmd, timeout=timeout)


def device_ready():
    return "\tdevice" in adb("devices", timeout=10)


def ensure_helper(log):
    """Push and start the helper on the Square if it isn't running. Returns True when it's running."""
    out = sh("pidof myhm3dot >/dev/null && echo SHOT; P=$(cat /tmp/sqcam/watch.pid 2>/dev/null) && kill -0 $P 2>/dev/null && echo WATCH")
    if "SHOT" not in out:
        return False                      # shot program not up yet (still booting)
    global _fw_warned
    fw = (sh("md5sum /proc/$(pidof myhm3dot)/exe").split() or ["?"])[0]
    if fw not in KNOWN_FIRMWARE and not FORCE:
        if _fw_warned != fw:
            _fw_warned = fw
            log(f"square cam: unknown Square firmware (shot program md5 {fw}); impact replay not started. "
                "The memory addresses may differ on this firmware. Set SQCAM_FORCE=1 to try anyway.")
        return False
    if "WATCH" in out:
        if SCRIPT_MD5 in sh(f"md5sum {REMOTE}/sqcam.sh"):
            return True
        log("square cam helper is out of date, restarting it")
    sh(f"mkdir -p {REMOTE}")
    adb("push", SCRIPT, f"{REMOTE}/sqcam.sh")
    sh(f"chmod 755 {REMOTE}/sqcam.sh; /bin/sh {REMOTE}/sqcam.sh stop; sleep 1; start-stop-daemon -S -b -m -p {REMOTE}/watch.pid -x /bin/sh -- {REMOTE}/sqcam.sh watch")
    time.sleep(1)
    ok = "WATCH" in sh("P=$(cat /tmp/sqcam/watch.pid 2>/dev/null) && kill -0 $P 2>/dev/null && echo WATCH")
    log(f"square cam helper {'started' if ok else 'FAILED to start'}")
    return ok


def contrast_lut(frames):
    """One brightness curve for the whole clip (so it doesn't flicker): stretch 1%..99.7% and lift the shadows."""
    hist = [0] * 256
    for f in frames[:: max(1, len(frames) // 8)]:
        for i, c in enumerate(f.histogram()):
            hist[i] += c
    total = sum(hist); lo = hi = None; acc = 0
    for i, c in enumerate(hist):
        acc += c
        if lo is None and acc >= total * 0.01: lo = i
        if hi is None and acc >= total * 0.997: hi = i; break
    lo = lo or 0; hi = max(hi or 255, lo + 8)
    return [int(255 * min(1, max(0, (v - lo) / (hi - lo))) ** 0.6) for v in range(256)]


def find_ball(frames, impact):
    """Where the ball sat before impact: the bright spot that's gone a few frames after impact. (x, y) or None."""
    from PIL import ImageChops, ImageFilter
    if len(frames) < 3:
        return None
    before = frames[max(0, impact - 6)]
    after = frames[min(len(frames) - 1, impact + 10)]
    d = ImageChops.subtract(before, after).filter(ImageFilter.GaussianBlur(3))
    small = d.resize((W // 4, H // 4))
    px = small.tobytes()
    i = max(range(len(px)), key=px.__getitem__)
    if px[i] < 12:
        return None
    cx, cy = (i % (W // 4)) * 4 + 2, (i // (W // 4)) * 4 + 2
    # refine: centroid of the bright difference around the peak
    box = (max(0, cx - 16), max(0, cy - 16), min(W, cx + 16), min(H, cy + 16))
    reg = d.crop(box); peak = max(reg.tobytes()); sx = sy = n = 0
    for j, v in enumerate(reg.tobytes()):
        if v >= peak * 0.5:
            sx += j % reg.width; sy += j // reg.width; n += 1
    return [box[0] + sx / n, box[1] + sy / n] if n else [cx, cy]


NAMES = {"Ball Speed": "ballSpeed", "Launch Angle": "launch", "Launch Dir": "launchDir", "Spin Rate": "spin",
         "Spin Axis": "spinAxis", "Club Path": "path", "Face Angle": "face", "Attack Angle": "aoa", "Dynamic Loft": "loft"}


def parse_data(text):
    """The Square's own shot analysis from its log. Signs: path - = out-to-in, face + = open, aoa - = down."""
    import re
    d = {}
    for name, val in re.findall(r"([A-Z][A-Za-z ]+?)\s*:\s*(-?[\d.]+)", text or ""):
        if name.strip() in NAMES:
            d[NAMES[name.strip()]] = float(val)
    if "ballSpeed" in d:
        d["ballSpeed"] *= 2.23694                         # m/s -> mph
        if "loft" in d:   # no club speed from the Square: estimate it from a typical smash factor for this loft
            smash = min(1.50, max(1.10, 1.50 - 0.011 * (d["loft"] - 12)))
            d["clubSpeedEst"] = d["ballSpeed"] / smash
    if "face" in d and "path" in d:
        d["faceToPath"] = d["face"] - d["path"]
    return d


def build_clip(raw, meta, data_text=""):
    """raw bytes + shot_N.txt fields (+ the Square's analysis) -> replay message for the display."""
    from PIL import Image
    s, e, bgn, end = (int(meta[i]) for i in (1, 2, 3, 4))
    n = len(raw) // FRAME
    frames = [Image.frombytes("L", (W, H), raw[i * FRAME:(i + 1) * FRAME]) for i in range(n)]
    impact = (bgn - s) % 256
    lut = contrast_lut(frames)
    out = []
    for f in frames:
        b = io.BytesIO(); f.point(lut).save(b, "JPEG", quality=85)
        out.append("data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode())
    return {"frames": out, "impact": impact, "end": (end - s) % 256, "w": W, "h": H,
            "ball": find_ball(frames, impact), "data": parse_data(data_text)}


def keep(raw, meta, ball=None):
    """Save the clip as an animated GIF in replays/, zoomed in on the ball (keeps the newest KEEP)."""
    from PIL import Image
    os.makedirs(KEEP_DIR, exist_ok=True)
    frames = [Image.frombytes("L", (W, H), raw[i * FRAME:(i + 1) * FRAME]) for i in range(len(raw) // FRAME)]
    lut = contrast_lut(frames); frames = [f.point(lut) for f in frames]
    if ball:   # 2x zoom around the ball, upscaled back to 640x480
        cw, ch = W // 2, H // 2
        x0 = int(min(W - cw, max(0, ball[0] - cw / 2))); y0 = int(min(H - ch, max(0, ball[1] - ch * 0.6)))
        frames = [f.crop((x0, y0, x0 + cw, y0 + ch)).resize((W * 2, H * 2), Image.BICUBIC) for f in frames]
    k = (int(meta[3]) - int(meta[1])) % 256
    dur = [400 if k - 2 <= i <= k + 4 else 180 if k - 8 <= i <= k + 12 else 110 for i in range(len(frames))]
    frames[0].save(os.path.join(KEEP_DIR, time.strftime("shot_%Y-%m-%d_%H%M%S.gif")), save_all=True,
                   append_images=frames[1:], duration=dur, loop=0)
    old = sorted(x for x in os.listdir(KEEP_DIR) if x.endswith(".gif"))
    for x in old[:-KEEP]:
        try: os.remove(os.path.join(KEEP_DIR, x))
        except OSError: pass


def run(send, log):
    """Loop forever: keep the helper running, and send each new clip via send(dict)."""
    if not os.path.exists(ADB):
        log("square cam: adb not found, impact replay off"); return
    last = None; checked = 0; up = False
    while True:
        try:
            now = time.time()
            if not up or now - checked > 15:
                checked = now
                up = device_ready() and ensure_helper(log)
                if not up:
                    time.sleep(5); continue
            got = sh(f"N=$(cat {REMOTE}/latest 2>/dev/null) && cat {REMOTE}/shot_$N.txt 2>/dev/null && echo @@ && cat {REMOTE}/shot_$N.dat 2>/dev/null", timeout=10)
            line, _, dat = got.partition("@@")
            line = line.split()
            if len(line) < 9 or not line[0].isdigit():
                line = []                       # no clip yet (or the helper just restarted)
            key = " ".join(line[:8])
            if last is None:
                last = key                      # don't replay an old clip at start-up
            elif line and key != last:
                last = key
                t0 = time.time()
                tmp = os.path.join(tempfile.gettempdir(), "sqcam_latest.raw")
                if os.path.exists(tmp): os.remove(tmp)
                adb("pull", f"{REMOTE}/shot_{line[0]}.raw", tmp, timeout=30)
                if not os.path.exists(tmp) or os.path.getsize(tmp) < FRAME * 4:
                    log("square cam: clip pull failed"); continue
                raw = open(tmp, "rb").read()
                clip = build_clip(raw, line, dat)
                send({"Replay": clip})
                log(f"replay {len(clip['frames'])} frames, impact at {clip['impact']}, ready in {time.time() - t0:.1f}s "
                    f"(square dump {float(line[7]) - float(line[6]):.2f}s), ball at {clip['ball']}, data {clip['data']}")
                threading.Thread(target=keep, args=(raw, line, clip["ball"]), daemon=True).start()
            time.sleep(0.4)
        except Exception as ex:
            log(f"square cam error: {ex}"); up = False; time.sleep(5)


def start(send, log):
    threading.Thread(target=run, args=(send, log), daemon=True).start()


if __name__ == "__main__":       # stand-alone test: prints what would be sent
    start(lambda m: print("replay", len(m["Replay"]["frames"]), "frames, impact", m["Replay"]["impact"]), print)
    while True: time.sleep(1)
