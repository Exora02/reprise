# Reprise

Move your playlists, liked songs, saved albums and followed artists between **Spotify**, **TIDAL** and **Qobuz**, locally, with no track limits and no account on a third-party server.

Reprise is built around two rules:

1. **Never add the wrong song.** A track that has no real equivalent is reported as missing, not replaced by the closest name. When Reprise is unsure, it asks you.
2. **Always pick the best version.** When several releases of the same recording exist, Reprise picks the one available in your region, with your explicit/clean preference, at the highest quality (24/192 over 24/96 over 16/44.1), and prefers the original album over a compilation.

> Status: early alpha. The matching engine is tested; the service adapters have not yet been run against every live account type. Please report what breaks.

## How matching works

For each source track:

1. **ISRC lookup** on the destination (the recording code labels assign). This finds every release of the same recording.
2. **Text search** only if the ISRC finds nothing acceptable.
3. **Hard vetoes** reject a candidate before any scoring:
   - the core title has words the source does not have ("Oiseau" vs "Oiseau de minuit");
   - the primary artist differs ("Django" vs "Django Santana");
   - the version differs: live, remix (and by whom), acoustic, instrumental, karaoke, cover, sped up or slowed, demo, re-recorded, other language;
   - the duration differs by more than 10 seconds.
4. **Score** what is left (title, all artists, duration, album). Noise that services spell differently is ignored: "- 2011 Remaster" vs a separate version field, "feat." in the title vs the artist list, accents, punctuation.
5. **Decide**: at or above 0.95 the track is added; between 0.6 and 0.95 you review it; below, it is reported missing. A same-ISRC candidate with contradicting metadata (for example a title in another script) is always sent to review, never dropped silently.
6. **Rank** the accepted versions by your preferences and quality.

Your review answers are stored and reused: Reprise never asks the same question twice.

**Albums** follow the same idea: UPC barcode first, then title + artist + track count. A live album, a tribute, or an album with a very different track list is refused. Deluxe and standard editions are told apart; you choose whether to keep the same edition, or prefer deluxe or standard.

**Artists** are never matched by name alone. Many artists share a name, so Reprise needs evidence:
- the artist appeared on songs you already transferred (strongest: transfer songs first), or
- enough of the artist's albums exist on both sides.

Same name without evidence goes to review, with a few albums of each candidate shown so you can tell them apart.

## Features

- Local web UI (binds to 127.0.0.1 only)
- Playlists and liked songs (in order), saved albums, followed artists
- Dry run first: nothing is written until you press Apply
- Review screen for uncertain matches, with links to listen to each candidate
- Sync again: re-running a transferred playlist only adds the new tracks
- Recheck missing tracks later (catalogs change)
- Copies playlist descriptions, and custom covers where the destination allows it (Spotify, TIDAL; Qobuz builds its own covers)
- Undo: deletes the playlist Reprise created (never touches others)
- CSV report of every track, with the reason when a match was refused
- Duplicate removal (optional)
- Gentle on the services: requests are paced per service so rate limits are rarely hit; on a 429 Reprise waits as asked, halves its pace and recovers slowly
- Dark theme by default, light theme one click away, readable on a phone

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/Exora02/reprise
reprise
```

This opens http://127.0.0.1:8765. To run from a clone: `uv run reprise`.

## Connecting services

You use your own API credentials; Reprise has no server and no shared keys.

- **Spotify**: create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) (Web API), add the redirect URI `http://127.0.0.1:8766/callback`, and paste its Client ID. Since February 2026, Development Mode apps need a Premium account owner and allow up to 5 users.
- **TIDAL**: create an app at [developer.tidal.com](https://developer.tidal.com/dashboard), add the same redirect URI, enable the playlists, collection, search and user scopes, and paste the Client ID and secret.
- **Qobuz**: Qobuz has no public API. Reprise logs in the way the Qobuz Web Player does, so it can break when Qobuz changes its web player, and it may not be allowed by Qobuz's terms of service. Your password goes to Qobuz only; Reprise does not store it.

Tokens are stored locally by [Minim](https://github.com/bbye98/minim), the library Reprise uses to talk to each service. Reprise's own data (transfers, remembered decisions, settings) lives in `~/.local/share/reprise/reprise.db` (or `$REPRISE_HOME`).

## Development

```sh
uv sync
uv run pytest
```

`tests/test_matcher.py` is the golden set of tricky matches. Every false match found in the wild should become a case there.

See [PLAN.md](PLAN.md) for the roadmap.

## License

GPL-3.0-or-later. Reprise is not affiliated with Spotify, TIDAL or Qobuz.
