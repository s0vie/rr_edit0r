# Credits and license

RR_COOP 9 is a modified version of **Rewind Together 1.9.9** by **Geckomacabre**:
https://github.com/Geckomacabre/RewindTogether

Nearly all of the code here - the mod, the native helper, the launcher, the tests - is theirs.
It is not affiliated with or endorsed by them. Please don't report RR_COOP bugs to them.

Required Notice: Copyright (c) 2026 Geckomacabre (https://github.com/Geckomacabre/RewindTogether)

License: PolyForm Noncommercial 1.0.0, see LICENSE. It applies to this modified version too:
free to use, change and share, but not for anything commercial. Anyone who gets a copy must also
get LICENSE and the notice above.

UE4SS by the UE4SS team (https://github.com/UE4SS-RE/RE-UE4SS), MIT license.
Retro Rewind belongs to its developers. This mod contains nothing from the game, and everyone
who plays needs their own copy.

## What RR_COOP changed (2026-12-18, from 1.9.9)

- Name and version shown to players; the launcher's exe is RR_COOP.exe. Internal names
  (folder Mods/RewindTogether, RewindTogether.log) are the original's, so its updates can be merged.
- Off by default: the update check (it points at the original's releases) and the Discord
  status (it uses the original's Discord application). The Discord button is gone.
- dev/run_smoke.py runs the mod's tests through Python (lupa).
- The launcher's Steam part (friends list, invites, tunnel) was rewritten in Python for PLAY CO-OP in s0vie's
  Retro Re-Edit0r (`coop_steam.py`), which comes with this mod.
