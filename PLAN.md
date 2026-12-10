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
- [ ] Undo for library transfers (remove only the albums/artists/songs Reprise added)

## Upstream

- [ ] Report to Minim: `add_playlist_cover_image` rejects images under 256 KB (inverted check) and sends raw bytes instead of base64. Reprise calls the endpoint directly for now.

## M3: smarter matching

- [ ] MusicBrainz bridge: ISRC to recording to other ISRCs (remasters with new codes)
- [ ] Learned classifier: logistic regression or small gradient boosting on the same features, trained on ISRC-confirmed pairs (positives) and other search results (hard negatives), plus your review answers; calibrated so 0.95 means 95%
- [ ] Transliteration for non-Latin scripts (Japanese, Cyrillic, Korean) in text search
- [ ] Evaluation report in CI: false match rate must not go up
- [ ] Scheduled one-way sync

## M4: reach

- [ ] Deezer (public ISRC endpoint)
- [ ] File import/export: CSV, JSPF/XSPF, M3U
- [ ] Local servers via tags: Navidrome, Jellyfin, Plex
- [ ] Apple Music (needs a paid developer account), YouTube Music (no ISRC: text matching only)
- [ ] Two-way sync with conflict handling
- [ ] Keyboard shortcuts on the review screen

## Non-goals

- Downloading music
- Any hosted service or shared API keys
