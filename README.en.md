<div align="center">

[Tiếng Việt](README.md) · **English** · [中文](README.zh.md)

# NTA-Agent

**An auto-play assistant for _Ninety Thousand Acres_: it builds, expands territory, re-forges gear and assembles armies, all controlled from a browser dashboard.**

[![Download latest](https://img.shields.io/github/v/release/Relieq/NTA-Agent?label=Download&style=for-the-badge)](https://github.com/Relieq/NTA-Agent/releases/latest)
![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D6?style=for-the-badge&logo=windows)
![RAM](https://img.shields.io/badge/RAM-~0.5%20GB-2ea44f?style=for-the-badge)

<img src="docs/images/overview.png" alt="The Overview page" width="900">

</div>

The agent talks **directly to the game server** instead of tapping the screen, so it is light and you don't need the
emulator open day to day. Before attacking a cell it simulates the battle on the game's own engine, and attacks only when
the loss is within your limit (default: lose no troops at all).

> ⚠ **Risk:** using a bot may break the game's terms of service and get your **account banned**. Use it at your own risk.
>
> ⚠ **One session per account:** while the agent runs, the game on your emulator or phone is logged out, and vice versa.
> Press **Dừng** (Stop) before playing yourself.

_The dashboard is in Vietnamese; this page gives each button's Vietnamese name with its meaning. The pictures use sample
data: the names, UIDs, coordinates and messages belong to no real player._

## Contents

1. [What the agent does, what you decide](#who-decides)
2. [Installation](#installation)
3. [First setup: 7 steps](#setup)
4. [First run](#first-run)
5. [Page by page](#pages)
6. [Daily use](#daily-use)
7. [Several accounts on one PC](#accounts)
8. [Settings, updates, data](#settings)
9. [Troubleshooting](#troubleshooting)
10. [For developers](#developers)

---

<a id="who-decides"></a>
## What the agent does, what you decide

| The agent does | You decide |
|---|---|
| Upgrades buildings in your order, and storage when goods are about to go to waste | The build order and what to skip |
| Takes cells around your territory, gathers a group for hard ones | Which armies farm, their battle order, the loss you accept |
| Recruits, revives, tops up armies, levels soldiers | Which armies to level, and up to what level |
| Re-forges gear until it meets your minimums | The minimums, the iron budget, what to smelt |
| Opens chests, claims task rewards and free gifts | Heroes, policies and unlock choices |
| Warns about enemies, full storage and lossy battles | Dig paths, where forts and resource buildings go |
| | Messages, mail and every market trade |

The agent never spends ingots, watches ads, trades or sends messages by itself.

---

<a id="installation"></a>
## Installation

**You need:**

- Windows 10 or 11.
- **LDPlayer 14** or **LDPlayer 9**, from ldplayer.net. Use LDPlayer 14 for several accounts.
- **Ninety Thousand Acres** installed in LDPlayer.
- (Optional) an OpenAI API key, only for giving orders in plain language on the [Ra lệnh](#orders) page.

**Steps:**

1. Download **`NTA-Agent-<version>-full.zip`** from the [Releases page](https://github.com/Relieq/NTA-Agent/releases/latest).
2. Unzip it into a folder **you can write to**, e.g. `D:\NTA-Agent\`, not `C:\Program Files`.
3. Run **`NTA-Agent.exe`**. Your browser opens the dashboard at `http://127.0.0.1:8787`.
   - Windows SmartScreen blocks it: **More info → Run anyway** (the app isn't code-signed).
   - Your antivirus blocks it: use **`NTA-Agent.bat`**, which does exactly the same.
4. On first launch the dashboard opens the **Cài đặt** (Settings) page. Continue with the 7 steps below.

No need to install Python or Node: they ship with the app.

---

<a id="setup"></a>
## First setup: 7 steps

<img src="docs/images/setup.png" alt="The first-setup card with all 7 steps passed" width="560">

Open LDPlayer, log in to the game once, then go to **Cài đặt → Thiết lập lần đầu** and press **Chạy tất cả các bước** (Run all
steps). A failed step shows how to fix it; then press **Chạy lại** (Run again). **Bật** (Start) stays locked until all 7 pass.

1. **Find ADB.** The app finds LDPlayer's `adb.exe`. Otherwise enter its path in Settings, e.g.
   `C:\LDPlayer\LDPlayer14\adb.exe`.
2. **Connect the emulator.**
   - **LDPlayer 14:** **stop** the emulator, set `"basicSettings.adbDebug": 1` in `LDPlayer14\vms\config\leidian0.config`, save, start it again.
   - **LDPlayer 9:** **LDPlayer settings → Other → ADB debugging**, choose **Open local connection**.
   - With several instances, enter the device (e.g. `emulator-5554`) in Settings.
3. **Root.** **LDPlayer settings → Other → Root permission = On**, save and restart LDPlayer. Root is used to read the game's device id
   and login token, read-only.
4. **Game version.** Checks that the installed game is the version the app supports. If the game just updated you may press **Bỏ qua**
   (Skip, at your own risk) or wait for an app update.
5. **Game data.** The app ships **no** game data. It takes the APK **from your own emulator** and extracts the protocol, data tables and
   battle engine into your data folder; the decryption key is found in that copy automatically. Takes 10–30 s, with the agent stopped.
6. **Device id.** Reads the id the game logs in with. If it fails, open the game once up to the main screen, then retry.
7. **Login token.** In LDPlayer open the game and **log in**, then **close the game completely** and run this step with the agent stopped.

---

<a id="first-run"></a>
## First run

Do these four things before leaving the agent alone:

1. **Quân đội (Armies):** tick **Nhóm farm** (farm group) for the armies the agent may use, 5 at most. Use the arrows to put the shield army,
   or whichever should enter battle first, on top. Press **Lưu thay đổi** (Save).
2. **Xây dựng (Buildings):** tick and order the buildings to upgrade.
3. Press **Bật** (Start) at the top. The status turns to **Đang chạy** (Running). The game on the emulator logging out is normal; you can
   close LDPlayer.
4. **Tổng quan (Overview):** see what each army is doing, and the **Chờ bạn quyết định** (Waiting for you) card. Policies and unlock choices
   always wait for you.

At the top, **Tạm dừng** (Pause) stays logged in and watches without sending commands; **Dừng** (Stop) logs out so you can play. **Nền tối**
switches to the dark theme.

---

<a id="pages"></a>
## Page by page

### Tổng quan (Overview)

The big line says the most important thing going on. Below it: resources (gain per hour, time until full), what each army is doing, the build
queue, choices waiting for you, warnings and recent events.

It also shows how many rich cells the agent is **saving**, by resource and level. See [Stamina and saved cells](#stamina).

### Quân đội (Armies)

<img src="docs/images/armies.png" alt="Armies page: farm group, battle order, leveling" width="900">

- **Nhóm farm** (farm group): the armies used to take land. An army that can win alone goes alone; otherwise the group **gathers** on the
  adjacent cell with the best side to enter from, then attacks together.
- **Thứ tự vào trận** (battle order): drag or use the arrows. The first army enters battle first.
- **Army name:** click it to see each soldier.
- **Nâng cấp lính** (leveling) costs EXP books and food. Two ways:
  - _Direct:_ the army goes home and stays in the training ground until done.
  - _Through a spare army:_ the agent proposes one and you confirm. It levels at the city, then meets the main army on an adjacent cell and
    **swaps soldiers of the same type**, so the main army keeps farming. Only as many soldiers as the farm group lacks are leveled.
- **Giữ biên** (hold the border): the agent takes empty cells next to enemy troops or land first.

The agent also recruits, revives and tops up armies. Renaming, building a group and swapping soldiers are done on the [Ra lệnh](#orders) page.

<a id="stamina"></a>
#### Stamina and saved cells

Stamina only pays for a cell's **chest**. At 0 stamina the agent still expands, just without chests. So:

- Out of stamina, the rich cells (level 3 and up) it can win are **saved** for the 50 stamina that comes back at 06:00 server time (UTC+8).
  A richer cell replaces the poorest one on the list.
- When stamina is only just enough for the rich cells, level 1–2 cells wait, at most 6 hours a day.
- Free matches have unlimited stamina, so nothing is saved.

Land within 6 cells of a player's city still **under protection** is left alone until the protection ends.

### Lãnh thổ (Territory)

<img src="docs/images/territory.png" alt="Territory map with a level 3 food cell selected" width="900">

Green is your land, blue your main city, red other players' land. Yellow-framed cells are rich land not taken yet. Letters show the land type and level: **L** food, **G** wood,
**Đ** stone (L3 = level 3 food). Orange circles are suggested fort spots.

Scroll to zoom, drag to move, and click a cell for what you can do there:

- **Xây Cứ Điểm ở đây** (build a fort): on any empty cell of yours, border cells included.
- **Farm, sawmill or quarry** (Nông Trại, Xưởng Cưa, Mỏ Đá): on food, wood or stone land **from level 2**. Short of resources, the agent saves up;
  short of a storage level, it upgrades that first.
- **Cancel a build:** click the cell under construction.

Expansion reaches for the richest land first. Being surrounded by allies is not a dead end: cells touching an ally's land can be attacked too.

#### Dig along a path you draw

<img src="docs/images/dig.png" alt="A 14-cell dig path with two proposed forts" width="900">

1. Press **Vẽ đường dig** (Draw), hold the left button and **drag over the cells**, starting on your land or on a cell touching an ally's land.
   Drag back to erase; hold Shift or use the right button to move the map.
2. Press **Đánh giá đường** (Evaluate). The agent checks every cell: terrain, other players' land, distance to enemies, cells it can't win and
   their loss, time, stamina. This **sends nothing to the game**, so redraw and re-evaluate freely.
3. Press **Xác nhận đường** (Confirm the path). The agent proposes a fort about every 7 cells; click cells on the path to add or remove one.
4. Press **Xác nhận kế hoạch dig** (Confirm the plan). The farm group follows **exactly your path, in your order**. At a cell it can't win, or that
   someone else took, it waits and tells you; it never detours.

Rather not draw? Click a far cell and choose **Gợi ý đường tới đây** (Suggest a path), then edit it if needed.

### Xây dựng (Buildings)

<img src="docs/images/build.png" alt="Buildings page: build order and queue" width="900">

- **Thứ tự xây** (build order): only ticked buildings are upgraded, from the top down. Drag or use the arrows.
- **Warehouse and granary** stand outside the order. The agent upgrades them only when resources and chests are really about to go to waste, or
  when something costs more than they hold. A card shows which conditions are met.
- **Hủy** (Cancel): a building you cancelled is left alone until you press **Cho nâng lại** (Allow again).

### Trang bị (Equipment)

<img src="docs/images/forge.png" alt="Equipment page: setting a re-forge goal" width="900">

1. Press **Đặt mục tiêu** (Set a goal) on an item and choose the effect you want.
2. Enter the minimum. The possible range is shown right below, e.g. 150 to 180%.
3. Set the **iron budget** and press **Rèn lại món này** (Re-forge). The agent stops when the goal is met or the budget is used up.

Special cases:

- **Giáp Minh Quang and Đao Bách Tích** gain 1% per re-forge, 50 times at most, so you set the **number of re-forges** instead.
- **Exclusive gear:** a line that meets its minimum is **locked**, then fixators (their own budget) re-forge the other line.
- **Dung luyện** (smelting): you choose the secondary items, preview and confirm. The agent never smelts by itself.
- **Newly unlocked items** are crafted first; re-forging pauses while resources are saved for them.

### Tướng (Heroes)

<img src="docs/images/heroes.png" alt="Heroes page: the hero slots" width="900">

Every hero slot and each hero's card: the soldier type it takes over, bonus HP and attack, skills. You can:

- **Pick a hero** for an empty slot. The game doesn't allow changing it later, so the page asks first.
- **Turn a soldier into the hero:** choose an idle army without a hero, then the soldier.

A fallen hero shows when it can return.

<a id="orders"></a>
### Ra lệnh (Orders, needs an OpenAI key)

<img src="docs/images/chat.png" alt="Orders page: a strike group waiting for confirmation" width="900">

Write in plain language. Orders that touch your troops (build a group, swap, dismiss, rename) show a proposal and run only
after **you press Xác nhận** (Confirm). Tactic changes, such as the accepted loss, apply **at once**. Examples:

| You write | The agent does |
|---|---|
| _Create 5 armies: 1 heavy-shield and 4 crossbow, named Đội 1 to Đội 5_ | Pulls soldiers from mixed armies, recruits the rest, names them |
| _Swap 1 hunter from Đội 3 with the archer at the end of Đội 5_ | Calls both armies to one cell, then swaps |
| _Dismiss the 2 lowest-level soldiers of Đội 1_ | Shows exactly which soldiers would be lost and waits |
| _Rename D1 to Reserve_ | Renames it once the army is idle |
| _Allow up to 3% losses when taking cells_ | Changes the accepted loss, at once |

Army names must match real ones; otherwise the agent asks instead of guessing.

### Trò chuyện (Chat)

<img src="docs/images/talk.png" alt="Chat page with the alliance channel" width="900">

Alliance chat (sub-channels too), friends and private messages, with unread counts. Open a private chat by name or UID. Only what you type is sent:
neither the agent nor the brain reads or sends messages. **Tắt** next to the alliance makes the agent ignore alliance messages.

The game's limits still apply: 120 characters (accented letters count as 2), and a 30-second pause after sending too fast. No world chat.

### Hộp thư and Chợ (Mailbox and market)

- **Mailbox:** read, claim gifts, delete. It warns how much would be lost when storage lacks room. Gifts that let you choose a hero must be
  claimed in the game.
- **Market:** buy, sell, take an offer down, trade with the system, give resources. You press and confirm everything; a gift shows the receiver's
  name and UID first. Needs a Free Market or an Alliance Market; ranked zones have none.

### Cố vấn and Nhật ký (Advisor and log)

<img src="docs/images/advisor.png" alt="Advisor page: recommendations and warnings" width="900">

The **advisor** warns about nearby enemies, forecasts full storage and suggests fort spots. Every battle that lost troops is recorded and simulated
again to learn which army should go first. The **log** lists everything the agent did.

### Rewards claimed for you

- **Guide tasks:** as soon as they are met. A reward of only food, wood and stone that doesn't fit in storage waits, one hour at most.
- **Lucky wheel:** 10 free spins a day.
- The shop's **free gold and war token**, when their cooldown ends.
- **Newbie pack:** each due day, if you own one.

The schedule is on the Overview page, in the **Phần thưởng và nhiệm vụ** card.

---

<a id="daily-use"></a>
## Daily use

### Do I need LDPlayer running?

**No.** Each login returns a new token that the agent saves for next time, so restarting the agent or the PC doesn't need LDPlayer. You need it only here:

| Situation | What to do |
|---|---|
| First setup | Do the [7 steps](#setup). |
| **The token breaks**, usually after you played the game yourself | The agent **opens LDPlayer by itself**, fetches a new token and closes it again. An emulator you are using is left alone. If that fails it shows **Dừng vì lỗi** (stopped by an error): open LDPlayer, log in, close the game completely, re-run step 7, press **Bật**. To stop it opening LDPlayer, untick **Tự bật giả lập khi cần token** in Settings. |

### When the game updates

No emulator needed. Stop the agent, then **Cài đặt → Dữ liệu game → Cập nhật dữ liệu game**: the app downloads the APK from the official page, checks
it, extracts the data again and backs up the old one. The dashboard checks every 6 hours and tells you.

### Restarts

- **The whole app:** **Ứng dụng → Khởi động lại ứng dụng** at the top, then press **Bật** for each agent.
- **The PC:** nothing starts by itself. Run `NTA-Agent.exe` and press **Bật**.
- **Closing only the browser:** the agent keeps running.

### How much RAM does it use?

Measured on Windows 11 with one account:

| Component | RAM |
|---|---|
| Battle simulator (Node, runs the game's battle engine) | ~380 MB |
| Agent (Python) | ~45 MB |
| Dashboard (Python) | ~40 MB |
| **Total** | **~0.5 GB** |
| _LDPlayer, when open_ | _~1.7 GB, not needed day to day_ |

---

<a id="accounts"></a>
## Several accounts on one PC

<img src="docs/images/accounts.png" alt="The accounts card in Settings" width="560">

One dashboard runs several accounts on one LDPlayer 14 VM. Each lives in its own **Android profile** (up to 4) with its own agent, settings and log.

1. In LDPlayer: Android Settings → System → Multiple users, add a profile. Install the game there from the Play Store and log in to the second
   account.
2. On the dashboard: **Cài đặt → Tài khoản → Tìm tài khoản** (Find) **→ Thêm** (Add). Choices are copied from account 1, except the army selection.
3. Pick the account at the top left (its in-game name and UID are shown) and press **Bật**.

Good to know:

- **Mở game** (Open game) opens the game of the account shown, so you don't switch profiles yourself.
- **Moving from another PC:** **Xuất dữ liệu** (Export) there, **Nhập dữ liệu** (Import) here. The file has no login token or messages. Run each
  account's agent on one PC only.
- **Logged in elsewhere:** that account's agent stops until you press Start; the other keeps running.
- **One account banned by the game:** every agent stops and you decide whether to start the other again.
- An agent that needs LDPlayer while you have the other account's game open waits for you to close it.

---

<a id="settings"></a>
## Settings, updates, data

### The Settings page

| Setting | Meaning |
|---|---|
| Khóa OpenAI (OpenAI key) | Optional, for the Orders page. Billed to your OpenAI account. **Kiểm tra khóa OpenAI** tests it for free. |
| Bộ não tự chạy (brain runs by itself) | Off by default: you pay only when you write on the Orders page. On: the agent calls OpenAI every few minutes for advice and lessons. |
| Mô hình, call limit | Pick from your OpenAI account's list (default `gpt-4o-mini`), and the most calls per session. |
| Giữ máy không ngủ (keep the PC awake) | The screen can still turn off. It can't prevent sleep from closing the lid or pressing the power button. |
| adb.exe path, ADB device | Only if the app can't detect them. |
| Khóa XXTEA (XXTEA key) | Leave empty: the app finds it in your copy of the game. |

Keys are **encrypted with your Windows account**: a copied file is unreadable on another PC, and the page never shows a key in full.

### App updates

- A bar at the top announces a new version. Press **Cập nhật** (Update): the agent stops, the app downloads and checks the update, then restarts in
  about a minute. Your data and settings are kept.
- If the new version fails to start, the app **rolls back** by itself. To roll back yourself: **Cài đặt → Quay về bản trước** (the last 2 are kept).

### Where your data lives

Everything of yours is in `%LOCALAPPDATA%\NTA-Agent\`:

| Name | Content |
|---|---|
| `settings.json` | Settings, encrypted keys |
| `token.txt` | The game login token. **Never send it to anyone.** |
| `gamedata\` | Data extracted from your APK |
| `run\` | Agent state and logs (`agent.log`, `errors.jsonl`) |
| `accounts\` | Token, state and logs of added accounts |
| `backups\` | Previous app versions |

**Uninstall:** delete the app folder and the folder above.

---

<a id="troubleshooting"></a>
## Troubleshooting

| Symptom | Fix |
|---|---|
| The browser doesn't open | Open `http://127.0.0.1:8787` yourself. If the port is busy the app moves to 8788, 8789… |
| **Bật** can't be pressed | Open Settings and run the steps that haven't passed. |
| The agent shows **Dừng vì lỗi** | Press **Xem lỗi** (View error) in the red box. Token errors: see [Daily use](#daily-use). |
| The game on the emulator got logged out | Expected: the agent and the game share one session. |
| Territory isn't growing | 0 stamina does **not** stop expansion. Usually every adjacent cell exceeds the accepted loss, or the armies are busy. Check the advisor and the log. |
| Out of stamina, the agent skips rich cells | Expected: they are being [saved](#stamina). |
| The agent gives up gathering midway | Something changed, e.g. an army lost soldiers or someone took the cell. The Overview page says why. |
| No button to build a farm, sawmill or quarry | Level 1 land can't take one; level 2 and up only. |
| A renamed army keeps its old name | The game renames only idle armies; the agent retries when it is back. |
| Swapping says there is no such army | Type the name as shown on the Armies page. |
| Update says `being used by another process` | Close Explorer, terminal or editor windows open in the NTA-Agent folder, press **Dừng** and retry. `run\updater.log` names the file in use. |
| Step 5 can't find the key | The game may have changed how it stores it: tell whoever shared the app, or enter **Khóa XXTEA** in Settings. |

---

<a id="developers"></a>
## For developers

Python 3.12 (venv `.venv`); the battle simulator runs on Node ≥ 18. Architecture and roadmap: `docs/ROADMAP.md`; operating notes: `CLAUDE.md`.

```bash
.venv/Scripts/python.exe -m pytest -q                         # tests
.venv/Scripts/python.exe -m ruff check nta_agent tests        # lint
.venv/Scripts/python.exe tools/launch_detached.py dashboard   # run the dashboard from source
```

Building a release (commit first: only git-tracked files are packaged):

```bash
.venv/Scripts/python.exe tools/package.py --version 0.1.0 --notes "..."
# -> dist/NTA-Agent-<v>-full.zip, dist/NTA-Agent-<v>-app.zip, dist/manifest.json
gh release create v0.1.0 dist/NTA-Agent-0.1.0-full.zip dist/NTA-Agent-0.1.0-app.zip dist/manifest.json
```

`dist/` keeps only the newest build. The app updates itself from this repo's `releases/latest`: the small `app` zip when the bundled Python and Node are
unchanged, otherwise the `full` zip.
