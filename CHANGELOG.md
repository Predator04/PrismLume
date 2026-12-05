# Changelog

What's new in each PrismLume release. The Windows app shows a banner when a new version is out, and **Update now** installs it.

## [2.33.1] - 2026-12-05
### Fixed
- **Two PrismLumes could run at once.** If the watchdog briefly couldn't read PrismLume's heartbeat, it started a second copy, which ran its own show on the same bulbs. Now:
  - only one PrismLume can run at a time; a second copy opens the running one's dashboard and exits;
  - the watchdog first checks that PrismLume is really gone, and leaves it alone if it's running and answering;
  - after an update, an older watchdog hands over to a current one.

## [2.33.0] - 2026-12-04
### Added
- **A much better right-click menu on the tray icon.**
  - **What's playing** right now at the top (also when you hover over the icon), for example "▶ Christmas · stacker" or "🎻 Wizards in Winter · 1:23 / 3:06", plus when the lights next switch on or off by themselves.
  - **🎄 Start Christmas, ⏹ Stop show / ▶ Resume, 💡 All lights on, ⚫ All lights off.**
  - **🌙 Skip tonight's show:** the lights stay off tonight (even if PrismLume restarts or a bulb is plugged back in) and the normal schedule is back tomorrow. Untick it to bring tonight's show back.
  - **🎼 Show Studio**, **⬆ Update** (when one is out), **📂 Open PrismLume folder**, **📜 Open log**, and the version next to Quit.

### Changed
- Code tidy-ups (no change in behaviour).

## [2.32.0] - 2026-12-03
### Added
- **Watchdog: PrismLume comes back by itself.** A small helper checks on PrismLume every 15 seconds. If it stops (crashed, closed by another program) or freezes, the helper starts it again within about a minute. It survives the program that started PrismLume closing, which is what took the lights down on Dec 1 and Dec 3. **Quit** from the tray icon still quits for good, and updates aren't interrupted.
- **Start with Windows** in the tray menu: PrismLume (and its watchdog) starts when you log in.

### Changed
- Bulb offline/online alerts on the phone only while a show is running. During the day the bulbs are off on purpose, so going quiet isn't news.

## [2.31.0] - 2026-12-01
### Added
- **🎼 Show Studio** (dashboard → 🎼 Studio): make and edit song shows with the song's waveform on the same timeline as the lights.
  - **New show from a song:** pick an MP3 and PrismLume finds its notes, bangs, drum hits and sections and builds a first draft.
  - **Lanes:** Sections (click to pick colours, split or merge), Effects (drag to add a chase, chase back, bounce, solid, rainbow, pulse, sparkle or blackout), Bangs (click to add one, or press **B** on the beat while it plays; drag to move, **Del** to remove), and a Lights strip showing exactly what every bulb does.
  - **Preview:** your house plays along as the song plays. Tick **also on the house** to watch your changes on the real lights before saving.
  - Undo, and Save to use the show from the dashboard and the phone app.

## [2.30.0] - 2026-12-01
### Added
- **Watch the show live in the phone app.** The Lights tab now opens with a **Live** panel: your bulbs where they sit on your layout, each glowing in the colour it's showing right now, about 8 times a second. You can watch the chases run and the bangs light the whole house from anywhere.
- **The phone app updates itself.** When a new version is out, an **⬆ Update** card appears on the Lights tab, and **Settings → App update** has **Check for updates**. The app downloads the new version from GitHub, checks it against the release's published checksum, and opens Android's installer: tap **Install**. The first time, Android asks you to allow PrismLume to install apps, and Google Play Protect may ask to scan it. Tap **Scan app**, then **Install**.

## [2.29.0] - 2026-12-01
### Changed
- **Song shows hit harder.** The big bangs, where the whole band slams at once, now light **every bulb full white at full brightness**, then fade quickly into the section's colour. The chases are crisp: each note's bulb is fully on until the next note, then cuts off, with no other flashing to wash them out. Wizards in Winter has 148 bangs. Song shows made earlier: run `scripts/sequence_song.py` again to get their bangs.

### Added
- **Your show comes back after a song.** When a song show ends, or you stop it from the song player (phone Song tab or dashboard), the show that was on before starts again. The main ⏹ Stop still turns everything off. The phone's Song tab also has a ▶ Resume button.

## [2.28.0] - 2026-12-01
### Added
- **Song shows, choreographed note by note.** A song is turned into a light sequence: every note lights one bulb at its pitch (low notes left, high notes right), so fast runs race across the house. Big drum hits flash the whole house, and each part of the song gets its own colours. Pick one from **🎻 Song show…** on the dashboard and the PC plays the song with the lights in sync. Or open the phone app's **Song** tab: **Song shows on your PC** streams the song to your phone and plays it with the lights, with nothing to copy to the phone. Make one with `python scripts/sequence_song.py song.mp3 <data>/sequences/<name>.json`, and put `<name>.mp3` next to it for PC playback. The song file stays on your PC.
- **▶ Resume** after Stop: brings back the last party theme or effect with one tap, on the dashboard and in the phone app.

## [2.27.2] - 2026-12-01
### Fixed
- **Fewer false "bulb offline" alerts on your phone.** Bulbs that drop off Wi-Fi for a minute or two and come back no longer send alerts. The phone now hears about a bulb only after 5 minutes of silence, and gets "back online" only after an "offline" alert. The dashboard still shows a bulb offline after about 90 seconds.

## [2.27.1] - 2026-12-01
### Fixed
- **Android app: songs stopped if you left the Song tab.** Switching to Lights during "Syncing with PrismLume…" cancelled the song, so nothing played. Songs now keep playing when you switch tabs, go to the home screen or turn the screen off. A "Playing" notification has a Stop button, and the Lights tab shows the song.

### Changed
- The Android app is now signed with a permanent key, so future versions install over the old one. **If you installed the 2.27.0 app, uninstall it once before installing this one.**

## [2.27.0] - 2026-12-01
### Added
- **Android companion app** (`PrismLume.apk` on the release page). Scan the QR code in ⚙️ Settings to connect, then:
  - **Notifications** when a show starts or ends, a bulb goes offline or comes back, rain is likely before showtime, or an update is out. Each can be turned off.
  - **Controls:** what's playing, the on/off countdown, the weather, party themes, Stop, and all lights on/off.
  - **Song shows:** pick a song on your phone. The app finds its beats, plays it, and the lights follow the beat in time with the music.

### Fixed
- Lights on weak or power-saving Wi-Fi could show ⚠ "not responding" for a moment while they were fine. PrismLume now waits longer for an answer, asks the bulb directly before counting a miss, and only shows a bulb offline after about 90 seconds of silence.

## [2.26.0] - 2026-12-01
### Added
- **Turn the show off at a set time.** In ⏰ Schedule, choose when tonight's show ends: sunrise (all night, as before) or 9 PM through 2 AM. The countdown by the clock shows "🌙 Off 11:00 PM · in …".
- **Weather next to the clock:** the temperature and conditions where your lights are, with a heads-up like "🌧️ 48% 5:00 PM" when rain or snow is likely before the show ends. Choose °F or °C in ⚙️ Settings. Uses Open-Meteo (free, no account).

## [2.25.0] - 2026-12-01
### Added
- **Countdown by the clock:** see when the lights next switch on and off by themselves, for example "🌇 On 4:26 PM · in 17m" and "🌅 Off tomorrow 6:34 AM · in 14h 25m". It covers sunset/sunrise, your schedules and the hand-on timer, and counts down live. Tap it to open the schedule.

## [2.24.4] - 2026-12-01
### Added
- **Warm ↔ cool white.** Click a bulb and slide from candle-warm to daylight-cool, using the bulb's own white mode. ([#3](https://github.com/Predator04/PrismLume/issues/3))

### Changed
- PrismLume now asks before anything you can't undo: deleting a party theme, schedule or scene, importing a backup over your setup, removing the background photo, or clearing the log. ([#5](https://github.com/Predator04/PrismLume/issues/5))
- On phones, the toolbar is now one row you swipe sideways, so the lights get the whole screen. Before, it wrapped into about ten rows of buttons.

## [2.24.3] - 2026-12-01
### Changed
- Lights switched on by hand during the day now stay on for a time you choose in **⚙️ Settings** (15 minutes to 4 hours, default 1 hour, or until sunset), then go off again. This works whether you used PrismLume, the Govee app or the wall switch: PrismLume asks the bulbs once a minute whether they're on.

### Fixed
- A bulb that dropped off Wi-Fi for a moment was treated as "unplugged and plugged back in" and switched off, even if you had just turned it on. A bulb now has to be gone for about a minute first, and one missed check no longer shows it as offline.

## [2.24.2] - 2026-12-01
### Fixed
- Bulbs that are plugged back in during the day (smart bulbs power up ON) are switched off again within about 30 seconds when sunset automation is on. Lights left on across a PrismLume restart are switched off too. A bulb that comes back during a show rejoins it.

## [2.24.1] - 2026-12-01
### Fixed
- **Update now** could say "already up to date" for a few minutes after a new release, because GitHub's "latest release" answer lags.
- Shows send fewer commands to the bulbs by skipping colour changes too small to see.
- In Docker setups where `ping` can't run, the offline indicator no longer marks every bulb offline.
- Adding a bulb now checks its address.

### Added
- `PRISMLUME_NO_BROWSER` and `PRISMLUME_NO_TRAY` start-up options for servers.

## [2.24.0] - 2026-12-01
### Added
- **⚙️ Settings:** a fixed port (PrismLume restarts on it), a QR code to open PrismLume on your phone, and allowed host names for custom domains.
- Tap the colour swatch for **paint mode**, then tap bulbs to paint them (works on phones).
- `PrismLume.exe --scan` lists bulbs from the command line.
- Automated tests run on every change and before every release.

### Changed
- Every save is crash-safe and keeps a backup. A damaged file is set aside and the backup is used. Imports and backups are checked, so bad data can't break the dashboard.
- The PIN is stored hashed and locks out after repeated wrong guesses. Web pages on other sites can't control your lights.
- The colour picker and brightness slider no longer flood the network. Start/Stop shows the right state after a reload.
- The Docker image runs as a regular user.

## [2.23.0] - 2026-12-01
### Added
- **🎵 Music Sync:** the lights react to whatever the PC is playing (beats, bass and big moments), with no microphone needed.

## [2.22.0] - 2026-12-01
### Added
- Six Christmas shows: 🛷 Sleigh Ride, 🍭 Candy Swirl, 🔮 Snow Globe, 🧚 Fairy Lights, ⭐ Star of Bethlehem and 🔔 Jingle Bells.
- **Party playlist:** a now-playing bar while a party runs; tap it to see every show, play one now, remove it or add more.

### Changed
- Each show in a party plays its whole part (the full build-up and drop, the whole stack, every bounce) instead of a fixed 20 seconds.
- The Christmas theme now includes the Neon Nights shows and seven big multicolour Christmas palettes.

## [2.21.0] - 2026-11-30
### Added
- Ten shows that use where each bulb sits on your layout: Ripple, Searchlight, Lava Lamp, DNA, Bounce, Synthwave, Galaxy, Stacker, Glitch and The Drop.
- Ten colour palettes and two party themes: 🌃 Neon Nights and 🌌 Cosmic.

### Fixed
- **Update now** restarted the new version with stale settings, so it failed to start ("Failed to load Python DLL").

## [2.20.3] - 2026-11-30
### Added
- A **» Lights** pull tab brings back the hidden lights panel.

## [2.20.2] - 2026-11-30
### Added
- One-click **Update now** in the update banner, and the version number in the header.

### Changed
- The Windows app runs in the system tray, with no console window.

## [2.20.1] - 2026-11-30
### Added
- A button to hide and show the lights panel.

### Fixed
- The Party Builder showed half-drawn under the canvas instead of opening full-screen.

## [2.20.0] - 2026-11-30
### Added
- A "show over" cue between party shows (curtain, blackout or double flash).
- Add a bulb by hand on the setup page when the scan can't find it.

### Fixed
- Security and reliability fixes from a full code review, including stored cross-site scripting, a forgeable PIN cookie and cross-site requests.
- Sunset automation in time zones where sunset falls after midnight UTC.

[Unreleased]: https://github.com/Predator04/PrismLume/compare/v2.26.0...HEAD
[2.26.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.26.0
[2.25.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.25.0
[2.24.4]: https://github.com/Predator04/PrismLume/releases/tag/v2.24.4
[2.24.3]: https://github.com/Predator04/PrismLume/releases/tag/v2.24.3
[2.24.2]: https://github.com/Predator04/PrismLume/releases/tag/v2.24.2
[2.24.1]: https://github.com/Predator04/PrismLume/releases/tag/v2.24.1
[2.24.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.24.0
[2.23.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.23.0
[2.22.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.22.0
[2.21.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.21.0
[2.20.3]: https://github.com/Predator04/PrismLume/releases/tag/v2.20.3
[2.20.2]: https://github.com/Predator04/PrismLume/releases/tag/v2.20.2
[2.20.1]: https://github.com/Predator04/PrismLume/releases/tag/v2.20.1
[2.20.0]: https://github.com/Predator04/PrismLume/releases/tag/v2.20.0
