<div align="center">

<a href="https://s0vie.online/retro-rewind-coop"><img src="https://s0vie.online/picz/rr_edit0r_v2.5/og.jpg" alt="Retro Rewind co-op mod :: RR_edit0r" width="100%"></a>

# RR_edit0r

**save editor + mod hub for *Retro Rewind: Video Store Simulator*, now with co-op**

`root@s0vie:~/code/RR_edit0r # ./play --co-op`

[![version](https://img.shields.io/badge/RR__edit0r-v2.5.2-ff2fd6?style=flat-square&labelColor=0e0b16)](https://s0vie.online/retro-rewind-coop)
[![windows](https://img.shields.io/badge/windows-10%20%2F%2011-35f2ff?style=flat-square&labelColor=0e0b16)](#get_ittxt)
[![players](https://img.shields.io/badge/co--op-up%20to%204%20players-46ff7a?style=flat-square&labelColor=0e0b16)](#how_to_playtxt)
[![license](https://img.shields.io/badge/license-PolyForm%20Noncommercial-ffb22e?style=flat-square&labelColor=0e0b16)](LICENSE)

**[▶ download on s0vie.online](https://s0vie.online/retro-rewind-coop)** &nbsp;·&nbsp; [how to host or join](#how_to_playtxt) &nbsp;·&nbsp; [credits](#creditsmd)

</div>

> [!IMPORTANT]
> **====> ALL USERS MUST OWN THE STEAM VERSION OF THE GAME <====**

---

### `RR_COOP.sys`  ::  play together

open your video store to your steam friends, or walk into theirs. pick a save, press **HOST**, send an invite.
RR_edit0r backs your save up + sets the mod up for you.

<div align="center">
<img src="https://s0vie.online/picz/rr_edit0r_v2.5/02_coop.png" alt="the PLAY CO-OP window" width="85%">
</div>

### `shared_store.cfg`  ::  one store, everyone in it

the store is the host's. everyone in it works the same shelves, the same customers and the same day.

| | |
|---|---|
| **what's shared** | the host's save, money, day, clock, customers, shelves + tapes. the host decides when the day ends. |
| **what you do** | handle tapes, work the till, order movies, expand + decorate, run the snack machines and the repair desk. |
| **who you are** | make your own character (body, skin, hair, clothes, height) or play as one of the store's regulars. your friends see it. |
| **keys in the store** | `F4` your character &nbsp; `F6` connection check &nbsp; `Esc` pause menu, with "Back to the store" if you get stuck |

---

### `RR_edit0r.exe`  ::  it's a save editor too

RR_edit0r started as a Retro Rewind save editor. everything from v2.0 is still in there.

<div align="center">
<img src="https://s0vie.online/picz/rr_edit0r_v2.5/01_main.png" alt="RR_edit0r's main window" width="85%">
</div>

| tab | |
|---|---|
| **▶ edit** | set your money + level, skip to any day of the season. |
| **✦ lights** | recolor the store live while you play, or sync it to your music. |
| **▣ tv** | put your own video on the in-game tv's public channel. |
| **⚙ mods** | UE4SS in one click, drag + drop .pak and lua mods. |
| **◀◀ rewind** | every edit backs the save up first. go back to any of them. |
| **⌕ inspect** | look through every field in a save, read-only. |
| **▶ play solo / ☺ play co-op** | start the plain game, or open the co-op window. |

---

### `how_to_play.txt`

everyone needs **RR_edit0r v2.5.1** or newer. unzip it, run `RR_edit0r.exe`, it finds the game through steam by itself.

<table>
<tr><th align="left"><code>host.sh</code> :: host your store</th><th align="left"><code>visit.sh</code> :: visit a friend</th></tr>
<tr valign="top"><td>

1. close the game, then press **PLAY CO-OP** in the editor.
2. pick one of your five save slots, or pick the save in the game.
3. press **HOST MY STORE**. it backs the save up, starts the game, loads the save + opens the store.
4. send your friends a steam invite from the same window. only steam friends are let in.

</td><td>

1. close the game, then press **PLAY CO-OP** in the editor.
2. press **REFRESH** to see which friends have their store open.
3. pick one + press **JOIN**. the game starts and takes you there.
4. not in the list? type their steam ID, or an address on the same network / a VPN like tailscale.

</td></tr>
</table>

### `read_me_first.txt`  ::  before you start

- **the game:** everyone needs their own copy of Retro Rewind: Video Store Simulator on steam, on the same game version.
- **the editor:** everyone needs v2.5.1 or newer. it keeps the co-op mod on the same version for all of you. keep it open while you play, minimized is fine. closing it ends your session.
- **nothing else:** no .NET and no port forwarding over steam. the mod loader (UE4SS) gets downloaded from its official github if you don't have it.
- **your saves:** the save you host is backed up first. visitors don't need a save, and theirs aren't touched.
- **other mods:** they're left alone. if you pick a friend from the list and your .pak mods don't match, the editor shows you the difference before you join.
- text chat doesn't work in co-op. use steam or discord.
- this is an early version. if something acts up, tell me in the guestbook on [s0vie.online](https://s0vie.online/retro-rewind-coop) or open an issue here.

---

### `get_it.txt`

**[download RR_edit0r v2.5.2 (.zip, 39.5 MB)](https://s0vie.online/retro-rewind-coop)** from s0vie.online. windows 10 / 11, unzip + run, nothing to install.

```
RR_edit0r.exe  SHA-256  86bbd5185997f30a5810f0527b36d0a63367267bf942596636dd2f2fdae46c56
```

> [!NOTE]
> windows or your antivirus may warn you: the .exe is unsigned (a certificate costs money every year) and it's a python app packed into one file, which some scanners don't like. the site has the virustotal scan. this repo is the full source, so you can also build it yourself.

### `build.sh`  ::  from source

python 3.11 + PySide6 (Qt 6), packed with PyInstaller.

```bat
py -3.11 -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py                                   & rem run it from source
pyinstaller RetroRewindSaveEditor.spec --distpath dist\v2.5.2
```

the exe lands in `dist\v2.5.2\RetroRewindSaveEditor.exe` (the release renames it `RR_edit0r.exe`).
PyInstaller builds aren't byte-for-byte reproducible, so a self-built exe works the same but has its own SHA-256.
tests (no game, steam or site needed): `py -3.11 tests\test_coop.py` and `py -3.11 tests\test_update.py`.

<details>
<summary><code>files.tree</code> :: what's where</summary>

| file | what it is |
|---|---|
| `app.py` | entry point (`--saves-dir`, `--no-boot`, `--join <steam id>`, internal `--steam-agent`) |
| `save_editor.py` | save reading / writing (UE5 GVAS `.sav`): money, level, season day; backups + rewind |
| `save_inspector.py` | read-only scanner that lists every field in a save |
| `mod_manager.py` | installs / enables / disables mods; downloads UE4SS on request |
| `video_tools.py` | the TV tab: yt-dlp / ffmpeg wrappers; downloads them on request |
| `light_link.py` | the LIGHTS tab: talks to the in-game Lua mod; reads Windows audio peak meters |
| `coop_link.py` | PLAY CO-OP: installs the co-op mod, asks it to host / join, reads its status |
| `coop_update.py` | PLAY CO-OP: fetches newer versions of the co-op mod, signed by s0vie |
| `coop_steam.py` | PLAY CO-OP: the Steam helper process (friends, invites, tunnel for the game's traffic) |
| `ui/` | the PySide6 interface (`coop_window.py` = the PLAY CO-OP window) |
| `assets/rr_lights/` | RRLights, the in-game Lua mod (UE4SS) behind the LIGHTS tab |
| `assets/rr_coop/` | the co-op mod, its license and credits |
| `assets/` (rest) | icons and images |
| `tests/` | PLAY CO-OP and co-op mod update tests |
| `RetroRewindSaveEditor.spec`, `version_info.txt` | PyInstaller build recipe + the exe's version info |

</details>

<details>
<summary><code>what_it_touches.log</code> :: what it does on your PC</summary>

nothing runs in the background, except PLAY CO-OP's steam helper during a session. no telemetry, no analytics. the co-op mod updates by itself; the editor doesn't, PLAY CO-OP only says when a newer one is out.

**network.** only when you press the button for it:
- ⚙ MODS → GET UE4SS (INSTALL LIGHT MOD and PLAY CO-OP get it by themselves when it's missing): `github.com/UE4SS-RE/RE-UE4SS` release `UE4SS_v3.0.1-1212-gd4aebbf0.zip`, refused unless it matches a hard-coded size + SHA-256.
- ▣ TV → GET VIDEO TOOLS: `yt-dlp.exe` from `github.com/yt-dlp/yt-dlp` and ffmpeg from `github.com/BtbN/FFmpeg-Builds`, each checked against the SHA-256 list published in the same release. ▣ TV → GET runs yt-dlp on the link you pasted.
- PLAY CO-OP, when its window opens: asks `s0vie.online/code/rrcoop/latest.json` whether there's a newer co-op mod. it's only used if it carries s0vie's Ed25519 signature and matches its size + SHA-256.
- PLAY CO-OP: a second copy of the editor (`--steam-agent`) talks to the steam client that's already running, through the game's own `steam_api64.dll`. it reads which friends are in the game, shows them you're hosting along with the names of your mods, sends the invites you click, and carries the game's traffic through steam. only steam friends are let in. while you host, the game also listens on UDP port 27015.

**programs it starts.** `tasklist` (is the game running?), `ffmpeg.exe` / `yt-dlp.exe` (TV tab), the game through `steam://rungameid/3552140`, its own exe as the steam helper, and Explorer for the "open folder" buttons.

**registry.** read-only: steam's install path, to find the game.

**files it writes.**
- your saves, only when you edit one and only while the game is closed. the slot is copied to `Player_SaveN_pre<Edit>_<timestamp>.sav` first; the last 10 copies per slot are kept. the save you host is backed up the same way.
- the game folder, only when you install or enable something: `Content\Paks\~mods\`, `Binaries\Win64\` (UE4SS + lua mods, the co-op mod and its `RewindTogether.*` files), and the public TV channel's video (the original is kept and can be put back).
- `%LOCALAPPDATA%\s0vie\RetroReEdit0r\`: settings, the mod library, the video library, downloaded tools and co-op mod versions.

**the LIGHTS mod.** only recolors lights and the ceiling fixtures' glow, and puts them back when switched off. it talks to the editor through two text files in its own folder. no network.

</details>

---

### `credits.md`

| | |
|---|---|
| **the co-op mod** | **[Geckomacabre](https://github.com/Geckomacabre)**. it's a modified version of their **[Rewind Together](https://github.com/Geckomacabre/RewindTogether)**, and nearly all of the mod's code is theirs. go give it a star. |
| **RR_edit0r + PLAY CO-OP** | **s0vie**. the editor, the host / join window, the automatic setup + save backups, and the steam connection (a python version of Rewind Together's launcher). |
| **research + testing** | **s0vie**. before moving to Rewind Together I built my own co-op prototype, and traced how the game runs its customers, register, phone calls, requests, fees + rentals to do it. that prototype isn't in this repo. |
| **UE4SS** | the [RE-UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) team (MIT), downloaded on request, not included. |

> Required Notice: Copyright (c) 2026 Geckomacabre (https://github.com/Geckomacabre/RewindTogether)

### `license.txt`

[PolyForm Noncommercial 1.0.0](LICENSE): free to use, change + share, **never to sell**. if somebody charged you for this, get your money back.
the co-op mod keeps its own license + credits in [`assets/rr_coop/`](assets/rr_coop). this isn't affiliated with or endorsed by Rewind Together's author, so please don't report bugs from here to them.

<div align="center">

---

made by **[s0vie](https://s0vie.online)** · shout out to the game devs &lt;3

<sub>a fan project, not affiliated with the makers of Retro Rewind. Retro Rewind belongs to its developers, and nothing from the game is in this repo.</sub>

<a href="https://s0vie.online"><img src="https://s0viesweb.neocities.org/picz/rgb_sovie.gif" alt="s0vie.online" width="176"></a>

</div>
