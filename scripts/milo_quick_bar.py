"""
MILO Mastermind Upgrade #9 — Floating Windows Desktop Quick-Bar (HUD).

Lightweight tkinter always-on-top command bar that talks directly to
local Control Room (`http://127.0.0.1:8770/api/chat`) using the session
token in `data/control_room/session.json`.
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path


def send_quick_command(workspace_root: Path, text: str, port: int = 8770) -> str:
    sess_path = workspace_root / "data" / "control_room" / "session.json"
    token = json.loads(sess_path.read_text(encoding="utf-8")).get("token", "")
    req = urllib.request.Request(
        url=f"http://127.0.0.1:{int(port)}/api/chat",
        data=json.dumps({"text": text, "allow_ai": False}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-MILO-Token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return str((payload.get("assistant_message") or {}).get("content") or "No reply.")


def launch_hud(workspace_root: Path, port: int = 8770) -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title("MILO Quick-Bar")
    root.geometry("560x210+80+80")
    root.configure(bg="#0b1116")
    root.attributes("-topmost", True)

    entry = tk.Entry(root, bg="#131c24", fg="#f1f5f9", insertbackground="#2dd4bf", font=("Segoe UI", 11))
    entry.pack(fill="x", padx=12, pady=(12, 8))
    entry.focus_set()

    out = tk.Text(root, bg="#0e151b", fg="#cbd5e1", font=("Consolas", 9.5), height=8, wrap="word")
    out.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    def _submit(_event=None):
        q = entry.get().strip()
        if not q:
            return
        entry.delete(0, "end")
        try:
            ans = send_quick_command(workspace_root, q, port=port)
        except Exception as exc:
            ans = f"Connection issue ({exc}). Start Control Room on port {port} first."
        out.delete("1.0", "end")
        out.insert("1.0", ans)

    entry.bind("<Return>", _submit)
    root.mainloop()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--workspace", default=r"E:\MILO\dev_workspaces\_tmp_unified_dev")
    p.add_argument("--port", type=int, default=8770)
    args = p.parse_args()
    launch_hud(Path(args.workspace).resolve(), port=args.port)
