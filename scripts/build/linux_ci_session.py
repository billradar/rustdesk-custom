"""Display and verify a synthetic desktop through the RustDesk session."""

import subprocess
import sys
import time
from pathlib import Path

INITIAL = (33, 189, 78)
UPDATED = (198, 40, 159)


def show_desktop():
    import tkinter as tk

    root = tk.Tk()
    root.attributes("-fullscreen", True)
    root.configure(bg="#%02x%02x%02x" % INITIAL)

    def on_key(_event):
        (Path.home() / "key-received").touch()
        root.configure(bg="#%02x%02x%02x" % UPDATED)

    root.bind("<F8>", on_key)
    root.after(500, root.focus_force)
    root.mainloop()


def wait_for_frame(expected, seconds):
    from PIL import ImageGrab

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        frame = ImageGrab.grab().convert("RGB")
        matches = [
            (x, y)
            for y in range(0, frame.height, 16)
            for x in range(0, frame.width, 16)
            if max(abs(a - b) for a, b in zip(frame.getpixel((x, y)), expected)) <= 18
        ]
        if len(matches) >= 150:
            return matches[len(matches) // 2]
        time.sleep(0.5)
    raise SystemExit(f"Controller did not receive the expected desktop color {expected}")


def verify_session(marker):
    x, y = wait_for_frame(INITIAL, 50)
    print("Controller received the host desktop", flush=True)
    subprocess.run(
        ["xdotool", "mousemove", str(x), str(y), "click", "1", "sleep", "0.5", "key", "F8"],
        check=True,
    )
    wait_for_frame(UPDATED, 20)
    if not marker.is_file():
        raise SystemExit("Host did not record the test key")
    print("Host received F8 and controller displayed the changed desktop")


if __name__ == "__main__":
    if sys.argv[1] == "host":
        show_desktop()
    else:
        verify_session(Path(sys.argv[2]))
