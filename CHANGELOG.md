# Changelog

Versions follow [semantic versioning](https://semver.org). Before 1.0, a minor version (0.x.0) can change behavior.

## 0.2.0 (2026-12-12)

First version tested on real accounts (Spotify, TIDAL, Qobuz).

### Added
- Saved albums and followed artists. Artists are recognized by their recordings (ISRC), not by name.
- Playlist descriptions and custom covers are copied (Spotify, TIDAL).
- Smarter matching: learning from your answers, transliteration between scripts, MusicBrainz links between ISRCs of the same recording (on by default).
- Logins kept in the system keychain; Spotify, TIDAL and Qobuz log in through their own pages.
- Request pacing; a service that asks to wait (quota) is paused until then.
- History: stop, start again, remove. Interrupted transfers are detected at startup.
- Every item to check says why. Errors on one item no longer stop a transfer.
- Ctrl+C really stops Reprise; a new start replaces a leftover one.
- Local server refuses requests from other websites.
- New design: dark by default, light theme, works on phones.

### Fixed
- Many issues found on live accounts: TIDAL ISRC lookup and search (current API), Spotify login redirect, Qobuz login (password logins retired by Qobuz), version fields in titles, featured artists left out, Spotify limits.

## 0.1.0 (2026-12-10)

First version: matching engine, Spotify, TIDAL and Qobuz adapters, local web UI.
