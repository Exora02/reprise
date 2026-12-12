# Roadmap

## M0 + M1: done in 0.1.0

- [x] Provider adapters on Minim: Spotify (Web API after the February 2026 changes), TIDAL (v2 API), Qobuz (Web Player API)
- [x] Matching: ISRC first, text search fallback, hard vetoes, score, review band, missing
- [x] Version-tag parser (live, remix and remixer, acoustic, karaoke, sped up, re-recorded, language, edits)
- [x] Quality ranking: availability, explicit preference, Atmos, bit depth and sample rate, album over compilation, remaster preference
- [x] SQLite store: jobs, items, remembered decisions
- [x] Local web UI: connect, pick playlists, dry run, review, apply, sync again, recheck missing, undo, CSV report, settings
- [x] Golden test set for matching, end-to-end test with fake services

## M2: library objects

- [x] Saved albums: UPC lookup, then title + artist + track count; edition preference (same, deluxe, standard)
- [x] Followed artists: same name required, then evidence (artist ids learned from matched songs and albums, or album overlap); otherwise review with album samples
- [x] Request pacing per service with Retry-After, multiplicative slow down and additive recovery
- [x] Dark theme from the project palette, phone-first layout
- [x] Playlist description and custom cover (Spotify and TIDAL; Qobuz has no custom covers)
- [ ] Live test pass on real accounts for each service pair; fix adapter edge cases (pagination limits, batch sizes, real rate ceilings)
- [x] Progress for the Add step
- [x] Logins in the system keychain (private database file as fallback)
- [ ] Undo for library transfers (remove only the albums/artists/songs Reprise added)

## Upstream

- [ ] Report to Minim: `add_playlist_cover_image` rejects images under 256 KB (inverted check) and sends raw bytes instead of base64. Reprise calls the endpoint directly for now.
- [ ] Report to Minim: `TIDALAPIClient._request` renews the token before every request (`if True or ...`). Reprise uses a subclass for now.
- [ ] Report to Minim: Qobuz "password" flow fails since Qobuz retired user/login (401 "User authentication is required"). Reprise runs the qobuz.com OAuth login itself.
- [ ] Report to Minim: TIDAL `tracks.get_tracks(isrcs=...)` builds `filter[isrc]` but never sends it (`params=params` missing). Reprise calls `_get_resources` itself.
- [ ] Report to Minim: TIDAL search uses the query as a path id; the current API wants GET /searchResults?filter[query]=... (INVALID_RESOURCE_ID otherwise). Reprise calls it directly.
- [ ] Report to Minim: Spotify client rejects `http://127.0.0.1` redirect URIs, which Spotify allows for loopback. Reprise runs the login itself for now.

## M3: smarter matching

- [x] MusicBrainz bridge (on by default): ISRC to recording to other ISRCs, cached, 1 request per second
- [x] Learning from review answers: logistic regression on the score evidence, moves a score by 0.15 at most
- [ ] Learning from more than answers: ISRC-confirmed pairs as positives, other search results as hard negatives; calibration report so 0.95 means 95%
- [x] Transliteration between scripts (Cyrillic, kana, hangul...) for comparison and text search
- [ ] Kanji and hanzi names: transliteration gives Chinese readings, so Japanese names still need aliases (MusicBrainz artist aliases)
- [ ] Evaluation report in CI: false match rate must not go up
- [ ] Scheduled one-way sync

## Done in 0.3.0

- [x] YouTube Music (ytmusicapi, browser headers, no ISRC)
- [x] Add a recording once, also across sources (id and ISRC)
- [x] Artist answers kept a week; requests per service per day on the home page
- [x] Add all ready transfers in one click

## Next

- [ ] Replace Minim with Reprise's own clients (7 known Minim bugs worked around; unreleased dependency blocks PyPI)
- [ ] Publish on PyPI with Trusted Publishing (needs the user to add a pending publisher on pypi.org)

## M4: reach

- [ ] Deezer (public ISRC endpoint)
- [ ] File import/export: CSV, JSPF/XSPF, M3U
- [ ] Local servers via tags: Navidrome, Jellyfin, Plex
- [ ] Apple Music (needs a paid developer account per user)
- [ ] Deezer: new developer apps closed since 2024/2025; public playlists readable without one
- [ ] Two-way sync with conflict handling
- [ ] Keyboard shortcuts on the review screen

## Non-goals

- Downloading music
- Any hosted service or shared API keys
