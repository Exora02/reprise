# Changelog

Versions follow [semantic versioning](https://semver.org). Before 1.0, a minor version (0.x.0) can change behavior.

## 0.13.0 (2026-12-17)

### Added
- Deezer, both ways: playlists, liked songs (favorites), saved albums and followed artists. The catalog uses Deezer's public API (lookups by ISRC and barcode), your library its web player's access, signed in with your `arl` cookie.
- Deezer links in Convert, including link.deezer.com short links, and in the Android app's supported links.

### Changed
- When equal copies of a song exist (the album, a single, a soundtrack), the one on the same album as the source wins.

## 0.12.0 (2026-12-17)

### Added
- Android app (APK): Reprise runs inside the app, nothing else needed. Android 8 or newer, 64-bit.
  - Share a link to Reprise from any app to convert it. When exactly one of your services has it for sure, it opens there directly.
  - Reprise can open Spotify, TIDAL, Qobuz and YouTube Music links itself, once turned on in Android's "Open by default" settings (a button under Convert).
  - Results open in the service's own app when installed.
  - Transfers and syncs keep running while you use other apps, with a notification and a Quit button.
  - Built, signed and checked on an emulator by GitHub Actions, attached to each release. Updates install over the previous version and keep your data.
- Paste and Share buttons on the Convert page work inside the app.

## 0.11.0 (2026-12-17)

### Added
- Convert a link: a song, album or artist link from Spotify, TIDAL, Qobuz or YouTube Music, found on your other connected services at once, with the same matching (best version first, never a wrong song). Open, Copy, "Copy all links" and Share buttons. Uncertain results show the candidates: your pick is remembered, for conversions and transfers alike.
- Links with words around them (as shared from a phone), short links (spotify.link) and every address form (open.spotify.com, spotify: URIs, listen.tidal.com, play.qobuz.com and qobuz.com pages, youtu.be, music.youtube.com).
- A playlist link offers to transfer that playlist.
- History of converted links, with favorites.
- "Convert in Reprise" bookmark: opens the result directly when exactly one service has it for sure.
- `reprise flip <link>` in a terminal.

### Changed
- YouTube video titles are cleaned before matching: "Artist - Song (Official Video) [4K]" is "Song". Transfers from YouTube Music playlists with music videos match better too.
- On phones, the menu shows the logo without the name, to fit the new Convert entry.

## 0.10.0 (2026-12-12)

### Added
- Docker image `ghcr.io/exora02/reprise` (amd64, arm64) for a home server: data in `/data`, a health check, built and checked by GitHub Actions on each release.
- Server settings: `REPRISE_PUBLIC_URL` (the address behind your reverse proxy, used for login redirects), `REPRISE_ALLOWED_HOSTS`, an optional `REPRISE_PASSWORD`, and `--host` / `--public-url` options outside Docker.

## 0.9.0 (2026-12-12)

### Added
- Keep in sync: any transfer can sync every hour, day or week, or on demand with "Sync now".
  - One way: the destination playlist becomes a copy of the source. Tracks added there by hand are removed, with a clear warning.
  - Two ways: adding or removing a track on either side does the same on the other, from the second sync on. Works with Spotify collaborative playlists.
  - Liked songs, albums and artists only ever gain items, in one or both directions.
  - Paused services (daily quota) postpone a sync instead of failing it.
- Removing tracks from playlists on Spotify, TIDAL, Qobuz and YouTube Music.

### Fixed
- When a source playlist shrank, its removed tracks stayed in the transfer and could be added again.

### Changed
- "Sync with source" is now "Check the source again" (it matches, it does not write).

## 0.8.1 (2026-12-12)

### Fixed
- `uvx reprise-music` now works (the command was only named `reprise`).
- The PyPI page links to the source, changelog, issues and downloads.

## 0.8.0 (2026-12-12)

### Added
- Standalone apps for Windows, macOS (Apple silicon) and Linux: download, open, done. No Python needed. Built and smoke-tested by GitHub Actions and attached to each GitHub Release.
- Releases also publish the Python package on PyPI (`uvx reprise-music`).

### Changed
- On Windows and macOS, a new install keeps its data in the system's usual app folder. An existing `~/.local/share/reprise` keeps being used.

## 0.7.0 (2026-12-12)

### Added
- Guided setup: each service shows numbered steps with a link to the right dashboard, the redirect address with a copy button, and the classic mistakes to avoid (Spotify "Invalid redirect URI", localhost instead of 127.0.0.1, User Management).
- A "get started" path on the home page until two services are connected.

## 0.6.0 (2026-12-12)

### Added
- A clear ending: "Added 412 to TIDAL. 3 were already there.", what was left out and why, and an "Open on TIDAL" button to the playlist or library section.
- Progress in the browser tab title ("230/1200 · Road trip"), so a long transfer can run in the background.
- Errors that come with their fix: "Reconnect Spotify" when a login cannot be renewed (keeps your Client ID), and the Spotify "user not registered" case explained with a link to the dashboard.
- Login failures in plain words: declined, expired code, unknown Client ID, refused redirect address.

## 0.5.0 (2026-12-12)

### Added
- Find it yourself: every item has a "find" (or "change") link to search the destination yourself. Results are scored and explained like automatic ones, and any of them can be picked. Also from the review page ("search yourself").
- Large transfers: the tracklist shows 100 items per page, with a filter by title or artist (accents and case ignored). The review page shows 50 at a time.

## 0.4.1 (2026-12-12)

### Fixed
- Learning from your answers lowered perfect matches ("adjusted from your answers: 1.00 to 0.85"), most visible with YouTube Music. When you picked one of several identical copies, the others were learned as wrong. Now only your pick is learned (and "No match" as wrong candidates), the model is rebuilt at each transfer, and it can no longer lower a match the rules already find certain.
- A cut mention on one side only ("LP edit") no longer counts against a match when the length is the same to the second.

## 0.4.0 (2026-12-12)

### Changed
- Spotify, TIDAL and Qobuz now go through Reprise's own small API client instead of Minim. Same logins, same saved data: nothing to redo.
- Reprise is now a standard Python package (no Git dependency), ready for PyPI.

### Fixed
- Writing to TIDAL: liked songs, saved albums and followed artists (Minim crashed before sending), album lookup by barcode, and playlist deletion, using the endpoints of TIDAL's API specification.
- Creating a Qobuz playlist (Minim crashed); Qobuz favorites are now listed by type.

## 0.3.1 (2026-12-12)

### Fixed
- YouTube Music: headers pasted from a Windows browser (line ends "\r\n") were refused with "Invalid leading whitespace ... in header value". The paste is now cleaned: line ends, stray spaces, the request line and connection headers.

## 0.3.0 (2026-12-12)

### Added
- YouTube Music: playlists, liked songs, saved albums and subscribed artists, both ways. No ISRC there, so matching uses title, artists, length and album.
- "Add all ready": add every matched transfer in one click.
- Requests sent to each service today, on the home page.
- An artist's tracks and albums are kept a week, so re-runs spare request quotas.

### Fixed
- A recording reaching the same destination from two sources (liked on Qobuz and on Spotify) is added once, even when the two matched different copies of it.
- Adding to a destination is no longer refused while the source service is paused.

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
