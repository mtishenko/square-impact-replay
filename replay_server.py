"""Square Golf Home Edition: slow-motion impact replay.

Run this with the Square plugged into the PC by USB:   python replay_server.py
It keeps the capture helper running on the Square (see square_cam.py), and after every shot sends the clip to
viewer.html (opened in your browser automatically) over a local WebSocket on ws://127.0.0.1:8765.
Clips are also saved as GIFs in replays/.

Options:  --no-browser   don't open the viewer
          --port N       WebSocket port (default 8765; change it in viewer.html too)
"""
import asyncio, json, os, sys, time, webbrowser
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "lib"), HERE]     # optional bundled packages first
import websockets
import square_cam

PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8765
clients = set()
loop = None
last_clip = None
status = "Waiting for the Square on USB..."


def send_all(obj):
    msg = json.dumps(obj)
    for ws in list(clients):
        asyncio.run_coroutine_threadsafe(ws.send(msg), loop)


def broadcast(obj):          # called by square_cam with {"Replay": clip}
    global last_clip
    if "Replay" in obj:
        last_clip = obj
    send_all(obj)


def log(msg):
    global status
    print(time.strftime("%H:%M:%S"), msg, flush=True)
    if msg.startswith("replay "):
        status = "Ready. Last clip " + time.strftime("%H:%M:%S")
    elif "helper started" in msg:
        status = "Square connected. Hit a shot!"
    else:
        status = msg
    send_all({"Status": status})


async def handler(ws):
    clients.add(ws)
    await ws.send(json.dumps({"Status": status}))
    if last_clip:                                     # a viewer opened late still gets the last shot
        await ws.send(json.dumps({"Replay": dict(last_clip["Replay"], old=True)}))
    try:
        await ws.wait_closed()
    finally:
        clients.discard(ws)


async def main():
    global loop
    loop = asyncio.get_running_loop()
    async with websockets.serve(handler, "127.0.0.1", PORT, max_size=None):
        log(f"replay server on ws://127.0.0.1:{PORT} (adb: {square_cam.ADB})")
        square_cam.start(broadcast, log)
        if "--no-browser" not in sys.argv:
            webbrowser.open(Path(HERE, "viewer.html").as_uri())
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
