# Contributing

Thanks for helping make PrismLume better! Bug reports, show ideas and pull requests are all welcome.

## Run it from source

```bash
pip install -r requirements.txt pytest
python app.py            # opens the dashboard; PRISMLUME_NO_BROWSER=1 to skip opening the browser
python -m pytest         # the test suite (no real bulbs needed — nothing is sent on the network)
```

Use `PRISMLUME_DATA_DIR=/some/empty/folder` to try things without touching your real setup.

## Where things live

| File | What's in it |
|---|---|
| `app.py` | Flask server, LAN control, classic effects, parties, schedules, settings |
| `shows.py` | Frame-based shows. Each is a class with `frame(t)` returning one colour per bulb, with no network code, so it's easy to test |
| `music.py` | PC audio capture and beat detection for Music Sync |
| `layout.html` | The dashboard (plain HTML/CSS/JS, no build step) |
| `setup.html` | First-run setup page |
| `tests/` | pytest suite |

## Adding a new show

1. Add a class to `shows.py` (copy one like `Ripple`): `__init__(self, pts, colors, seed=None)`, `frame(self, t)`, and a `LENGTH` (seconds for one full performance).
2. Register it in `SHOWS` at the bottom of the file.
3. Add an `<option>` for it to the effect menu in `layout.html`.
4. Run `python -m pytest`. The show tests run every show on several layouts automatically.

The Party Builder preview renders shows on the server, so the preview matches automatically.

## Pull requests

- Keep changes focused; one feature or fix per PR.
- Add or update tests for behaviour changes; CI must pass.
- Add a line under **[Unreleased]** in `CHANGELOG.md`, written for people who use the app.
