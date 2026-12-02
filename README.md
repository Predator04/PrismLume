<div align="center">

# 🎛 PrismLume

**Turn your Govee bulbs into a real light show.**
Free, local, no ads, no cloud lag, and no rate limits.

[**⬇️ Download for Windows**](https://github.com/Predator04/PrismLume/releases/latest) · [Docker](#-docker-nas--home-server) · [Changelog](CHANGELOG.md) · [Report a bug](https://github.com/Predator04/PrismLume/issues/new/choose)

![PrismLume dashboard: a roofline, porch and tree of bulbs lit in a Synthwave show](screenshots/dashboard.png)

</div>

PrismLume controls Govee Wi-Fi bulbs (such as the H6008) **directly over your home network**. Commands never go through Govee's cloud, so shows run instantly with no 10-commands-a-minute limit. You lay your bulbs out on screen where they really are, and the shows use that layout: ripples spread across your yard, a beam sweeps edge to edge, a sleigh flies over your roof.

It runs on a Windows PC (a small tray app) or a home server/NAS (Docker), and you control it from any browser, including your phone.

---

## ✨ What it does

**🎄 Shows that know your yard**
- **59 effects.** 42 classics (chase, twinkle, fireworks, aurora, snowfall, candy cane…) and **17 newer shows** that use where each bulb actually sits:
  - 🛷 Sleigh Ride · 🍭 Candy Swirl · 🔮 Snow Globe · 🧚 Fairy Lights · ⭐ Star of Bethlehem · 🔔 Jingle Bells
  - 💧 Ripple · 🔦 Searchlight · 🫧 Lava Lamp · 🧬 DNA · 🏀 Bounce · 🌆 Synthwave · 🌌 Galaxy · 🧱 Stacker · 📺 Glitch · 🔊 The Drop
- **🎵 Music Sync.** Play anything on the PC (Spotify, YouTube, an MP3) and the lights react: every beat fires a colour ripple, the bass makes the glow thump, and when the song goes big the whole yard pumps on the beat. No microphone needed.

**🎉 Parties that run themselves**
- **Party themes** (🎄 Christmas, ❄️ Snow, 🌃 Neon Nights, 🌌 Cosmic, 🐍 Snakes, 🎆 Show, 🎉 Random) rotate shows on their own. Each show plays its whole part, then a short "show over" cue plays before the next.
- **A playlist you can edit.** While a party runs, tap the now-playing bar to see every show in it, play one now, remove one, or add more.
- **Party Builder.** Build your own theme on a full-screen canvas with a live preview.
- Everything runs on the server, so parties keep going with your phone in your pocket.

**🌇 Set it and forget it**
- **Dusk to dawn, or until bedtime.** Lights on at sunset, off at sunrise or at a time you pick (for example 11 PM), worked out from your ZIP code. A live countdown next to the clock shows when they next come on and go off.
- **Weather next to the clock,** with a heads-up if rain or snow is likely before the show ends.
- **It stays that way.** If a bulb gets unplugged and comes back during the day, or the PC restarts, PrismLume puts it right. If you switch lights on by hand during the day, they stay on for a time you choose (default 1 hour), then go off.
- **Schedules** run any effect at a set time. **Scenes** save a look you can recall in one tap. **Trigger URLs** work with Siri Shortcuts, Stream Deck or Home Assistant.

**📱 Easy to live with**
- Open it on your phone: **⚙️ Settings** shows a QR code. Add it to your home screen and it works like an app.
- **Android app** (`PrismLume.apk` on the [release page](https://github.com/Predator04/PrismLume/releases/latest)): notifications when a show starts or ends, a bulb drops offline, rain is coming or an update is out, plus **song shows**: pick a song on your phone and the lights follow its beat. Open the APK on your phone, allow installs from your browser, then scan the QR code in **⚙️ Settings**.
- **One-click updates.** A banner appears when there's a new version; **Update now** installs it and restarts.
- **Crash-safe.** Every save keeps a backup, and a damaged file can't wipe your setup.
- Optional **PIN lock** for the whole app.

<table>
<tr>
<td><img src="screenshots/playlist.png" alt="The party playlist: every show in the Christmas theme with play and remove buttons"></td>
<td><img src="screenshots/party-builder.png" alt="The Party Builder previewing the Candy Swirl show on the layout"></td>
</tr>
<tr>
<td><img src="screenshots/settings.png" alt="Settings: phone QR code, hand-on timer, fixed port"></td>
<td align="center"><img src="screenshots/phone.png" alt="PrismLume on a phone" width="220"></td>
</tr>
</table>

---

## 🚀 Get started (Windows)

1. **Download** `PrismLume.exe` from the [latest release](https://github.com/Predator04/PrismLume/releases/latest) and put it in its own folder, for example `C:\PrismLume`. Your settings are saved next to it.
2. **Run it.** Windows may show *"Windows protected your PC"*, because PrismLume isn't code-signed (signing costs money every year). Click **More info → Run anyway**. You only need to do this once.
3. PrismLume starts in the **system tray** and opens your browser at the setup page.
4. **Turn on LAN Control for each bulb** in the Govee Home app: open the bulb → ⚙️ (top right) → scroll down → **LAN Control** → on. It's **off by default**, and PrismLume can't see a bulb until it's on.
5. On the setup page, click **Scan**. Your bulbs appear. Click **Save & open dashboard**.
6. **Drag the bulbs** on the canvas to where they really are, then try **🎄 Christmas**.

> **Optional: Govee API key.** Paste it on the setup page so bulbs show their names from the Govee app. Get one in the Govee Home app under **Profile → ⚙️ → Apply for API Key**; it's emailed to you. Everything else works without it.

**To start PrismLume with Windows,** press `Win + R`, type `shell:startup`, press Enter, and put a shortcut to `PrismLume.exe` in that folder.

---

## 🐳 Docker (NAS / home server)

```bash
docker run -d --name prismlume --restart unless-stopped \
  --network host \
  -e TZ=America/Los_Angeles \
  -v /path/to/prismlume-data:/data \
  ghcr.io/predator04/prismlume:latest
```

Then open `http://<server-ip>:8813/setup`.

- **`--network host` is required.** Bulbs are found with a network broadcast, which Docker's default network blocks.
- **Set `TZ`** to your timezone, or schedules and sunset run on UTC.
- **To update:** `docker pull ghcr.io/predator04/prismlume:latest`, then recreate the container. A `docker-compose.yml` is included.
- Music Sync needs a Windows PC; it isn't available in Docker.

**From source (any OS):** `pip install -r requirements.txt`, then `python app.py`. Use `python app.py --scan` to list bulbs from the command line.

---

## 🎚 Everyday use

| You want to… | Do this |
|---|---|
| Start the Christmas show | **🎄 Christmas** (tap again to stop) |
| See or edit what's in the party | Tap the **▶ now playing** bar at the bottom |
| Make the lights dance to music | Play music on the PC, then **🎵 Music** |
| Run one effect | Pick it from the effect menu, set **Step** speed, then **Start** |
| Paint bulbs one colour | Pick a colour on the wheel, **tap the swatch**, tap bulbs (tap the swatch again to stop) |
| Put bulbs in order | **🔗 Set order**, then tap bulbs 1 → 2 → 3… |
| Lights on at sunset, off at sunrise | **⏰ Schedule** → enter your ZIP → **Enable** |
| How long hand-on lights stay on in the day | **⚙️ Settings** → *Lights switched on by hand* |
| Open on your phone | **⚙️ Settings** → scan the QR code |
| Save a look | **💾 Scenes** → name it → **Save current** |
| Back up everything | **🎛 Party setup** → **🎨 Create mode** → **📤 Export** |
| Hide the bulb list | **«** at the top of the list (bring it back with **» Lights**) |

The **❓ Help** button has the full in-app guide.

---

## 📻 Tips for an outdoor show

- **Sound for the street:** plug a small FM transmitter into the PC's headphone jack and put up a sign saying "Tune to 88.3 FM". Pick an empty frequency (radio-locator.com has a finder) and stay within your country's low-power limits.
- **Outdoor lights:** H6008-style bulbs aren't rated for rain, so use them in covered fixtures. For open-air runs, use Govee outdoor lights that have **LAN Control**.
- **Wi-Fi:** bulbs need **2.4 GHz** with a good signal. Give each one a reserved address in your router so it doesn't move around.

---

## 🔒 Privacy

PrismLume runs entirely on your network. It has **no accounts, no analytics and no tracking**. The only times it reaches the internet are:

| What | When | Why |
|---|---|---|
| GitHub | When the dashboard opens | To check for a new version |
| sunrise-sunset.org | Once a day, if sunset automation is on | Today's sunrise and sunset for your location |
| zippopotam.us | When you enter a ZIP code | To turn the ZIP into a location |
| open-meteo.com | Every 15 minutes while the dashboard is open, if sunset automation is on | The weather next to the clock (no account or key) |
| Govee's API | Only if you add an API key | To fetch your bulbs' names |

---

## 🐞 Troubleshooting

- **No bulbs found:**
  - Turn on **LAN Control** for each bulb in the Govee app.
  - Make sure the PC is on the same Wi-Fi as the bulbs.
  - Allow **UDP port 4002** through your firewall.
  - Close anything else using that port (Home Assistant's Govee LAN integration, for example).
  - On PCs with a VPN or Hyper-V/WSL, the scan can go out the wrong network adapter; add those bulbs by Device ID + IP instead.
- **A bulb stopped responding:** its address probably changed. PrismLume re-scans every 15 minutes and fixes this by itself. Reserving addresses in your router stops it happening.
- **The address keeps changing:** set a fixed port in **⚙️ Settings**.
- **Can't open it from your phone:** allow PrismLume (or its port) through the PC's firewall, and check the phone is on the same Wi-Fi.
- **"host is not allowed":** you're using your own domain name. Add it under **⚙️ Settings → Allowed host names**.
- **Update now says "already up to date" right after a release:** GitHub takes a minute or two to catch up. Try again shortly.
- **Schedules are at the wrong time (Docker):** set `TZ`.

Still stuck? [Open an issue](https://github.com/Predator04/PrismLume/issues/new/choose) and include what the **Logs** button shows.

---

## 🧰 For developers

- `app.py` is the Flask server and effect engine. `shows.py` holds the frame-based shows (pure code, no network, easy to test). `music.py` handles audio capture and beat detection. `layout.html` and `setup.html` are the dashboard and setup pages.
- Run the tests with `pip install -r requirements.txt pytest`, then `python -m pytest`. CI runs them on every push and before every release.
- **Releasing:** bump `VERSION` in `app.py`, add a section to `CHANGELOG.md`, then push a `vX.Y.Z` tag. GitHub Actions tests it, builds the `.exe` and the Docker image, and publishes the release with the changelog section as its notes.
- **LAN protocol:**
  - Discovery is a UDP multicast to `239.255.255.250:4001`; bulbs reply on port `4002`.
  - Commands are UDP to `bulb-ip:4003`: `turn`, `brightness`, `colorwc`, and `devStatus` (status, which bulbs answer on `4002`).

See [CONTRIBUTING.md](CONTRIBUTING.md) to help out and [SECURITY.md](SECURITY.md) to report a security problem.

---

## 📜 License & trademarks

[MIT](LICENSE): free to use, modify and share.

PrismLume is an independent project. It is **not affiliated with, endorsed by, or sponsored by Govee**. "Govee" is a trademark of its owner and is used here only to say which bulbs PrismLume works with.
