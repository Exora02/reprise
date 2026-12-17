# Roadmap

What shipped, version by version, is in [CHANGELOG.md](CHANGELOG.md). How the code works is in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Where things stand (0.12)

- Four services, both ways: Spotify, TIDAL, Qobuz, YouTube Music. Playlists, liked songs, saved albums, followed artists.
- Matching tested on live Spotify to TIDAL and Spotify to YouTube Music transfers; many fixes came from them.
- Own API client for Spotify, TIDAL and Qobuz since 0.4.0 (Minim removed).
- Apps for Windows, macOS (Apple silicon) and Linux, and the package on PyPI, published by `release.yml`.
- Sync since 0.9.0: one way or two ways, hourly, daily or weekly; playlists only lose tracks, libraries only gain.
- Docker image since 0.10.0 (ghcr.io), with public address, allowed hosts and optional password settings.
- Link conversion since 0.11.0: one song, album or artist, on every connected service, with history and a bookmark.
- Android app since 0.12.0: Reprise inside the APK, share sheet, music links, signed and checked on an emulator in CI.

## Next

- Deezer as a full service: the public API for lookups by ISRC, and the web player's access (the `arl` cookie) for the library and writes.
- Android: an easier YouTube Music login on the phone.

## Road to 1.0

1.0 means: it works for people who are not developers, and updates never break their data.

**Proven on real accounts**
- [ ] Each kind of item, in each direction between the four services, at least once (see the live-test checklist in docs/DEVELOPMENT.md)
- [ ] Writes never run live yet: TIDAL liked songs, albums, artists and playlist deletion; Qobuz playlist creation; YouTube Music writes; playlist track removal on every service (used by sync)
- [ ] Token renewal over more than an hour, a quota pause and its resume
- [ ] One library of 5000+ tracks from end to end
- [ ] The "Open on ..." library links, checked per service
- [ ] Link conversion from each service's real links (share sheet text, short links, regional addresses)

**Nothing lost, nothing stuck**
- [ ] Versioned database migrations (today: a list of added columns in `Store.__init__`)
- [x] Removals only where you asked for them: Delete created playlist, and playlist sync (one way warns that hand-added tracks go)
- [x] No job without a way forward (interrupted, stopped, failed all offer Start again)

**Installable and supported**
- [x] PyPI and apps, published from a GitHub Release
- [ ] Tests on Windows and macOS runners too (keychain, paths, Ctrl+C)
- [ ] The Android app on a few real phones (Android 8 to 16), including logins and updates
- [ ] Troubleshooting page (Spotify quota, redirect URIs, Qobuz login, YouTube headers)
- [ ] Issue template for a wrong match, asking for the CSV report

**Trustworthy behavior**
- [ ] Adapter tests built from real responses saved during live runs (anonymized), so API changes show in CI
- [ ] Matching rules and thresholds written down (docs/DEVELOPMENT.md has the outline)

**Basics**
- [ ] Keyboard and screen-reader pass on the interface
- [ ] One security review of the local server, the server settings (password, allowed hosts) and the stored logins
- [ ] Live check of the Docker image behind a reverse proxy, with logins through the public address

## Later

- Self-hosted libraries: Navidrome, Jellyfin, Plex (Subsonic API, file tags)
- File import and export: CSV, JSPF/XSPF, M3U
- Undo for library transfers (remove only the songs, albums and artists Reprise added)
- French interface
- Smarter matching: learn from ISRC-confirmed pairs too, with a calibration report; MusicBrainz artist aliases for kanji and hanzi names
- Intel Mac app; signed apps if the first-launch warnings become a problem
- Deezer: new developer apps closed since 2024/2025; public playlists are readable without one
- Apple Music: needs a paid developer account per user, or the web player's access with an Apple Music subscription (not planned)

## Upstream

Minim was replaced in 0.4.0. While it was used, 11 bugs were worked around (Spotify: http redirect refused, cover
upload; TIDAL: token renewal on every request, ISRC filter dropped, old search, collection writes, barcode lookup,
playlist deletion path; Qobuz: password login retired, playlist creation, favorites type). They could still be
reported to Minim, with the owner's OK.

## Non-goals

- Downloading music
- Any hosted service or shared API keys
