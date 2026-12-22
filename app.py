"""rr_edit0r: save editor + mod hub for retro rewind (pyside6), entry point"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys

if len(sys.argv) == 3 and sys.argv[1] == "--steam-agent":      # before anything else touches stdin / stdout
    import coop_steam
    sys.exit(coop_steam.agent_main(sys.argv[2]))

# --windowed builds have no stdout/stderr
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")


def main():
    p = argparse.ArgumentParser(description="Retro Rewind save editor")
    p.add_argument("--saves-dir", help="open this SaveGames folder directly")
    p.add_argument("--no-boot", action="store_true", help="skip the intro")
    p.add_argument("--join", metavar="STEAMID", help="visit this friend's store (co-op)")
    args, _ = p.parse_known_args()

    import coop_link
    import coop_steam
    args.join = coop_steam.parse_steam_id(args.join)
    if not coop_link.claim_single_window() and args.join:
        coop_link.hand_over_join(args.join)     # the editor that's already open takes it from here
        return

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("s0vie.retro_re_edit0r.2")
    except Exception:
        pass

    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Retro Re-Edit0r")
    win = MainWindow(args)
    win.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
