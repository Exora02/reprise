# Development

How Reprise is built, how to change it safely, and how to release it.

## Run and test

```sh
uv sync
uv run pytest            # about 90 tests, 7 seconds, no network
uv run reprise           # the app, on http://127.0.0.1:8765
REPRISE_HOME=/tmp/r uv run reprise --port 8790 --no-browser   # a throwaway instance
```

Tests never call a real service: adapters are tested with recorded payload shapes and `httpx.MockTransport`,
transfers with fake services (`tests/test_transfer.py`).

## Layout

```
src/reprise/
  models.py       Track, Album, Artist, Playlist, Prefs, Candidate, Match
  normalize.py    folding, version tags (live, remix, edit...), artist splitting, transliteration
  matcher.py      identity (vetoes, scores, reasons) then preference (best version); tracks, albums, artists
  learn.py        logistic regression on the evidence behind scores, trained on your answers
  musicbrainz.py  other ISRCs of the same recording (cached, 1 request per second)
  transfer.py     plan (dry run), recheck, decide, search yourself, apply, undo, CSV; stop and errors
  flip.py         convert one link: find it in a text, read it, match it on every other service in parallel
  store.py        SQLite: jobs, items, remembered matches, artist map, caches, settings
  vault.py        logins in the system keychain, or the private database without one
  oauth.py        browser login (PKCE) for Spotify and TIDAL
  web.py          Starlette app, the job worker, local-only guard, remedies for errors
  cli.py          `reprise`: port check, replaces a leftover instance, opens the browser
  providers/
    _http.py      pacing transport: one request per slot, Retry-After, pause on long waits
    _api.py       JSON client and OAuth client (renewal on expiry or after a 401)
    spotify.py, tidal.py, qobuz.py, youtube.py, deezer.py
  templates/      Jinja pages; macros.html holds the pager
packaging/        PyInstaller entry point and build script for the apps
android/          the Android app: a Java shell (WebView) and Chaquopy running the Python package
```

## How a transfer runs

1. **Plan** (`transfer.plan`): list the source items, then match each one. Settled results (matched, or answered
   by you) are reused from `matches`; uncertain and missing ones are matched again. Nothing is written.
2. **Review**: items "to check" wait for an answer. Any item can also be searched by hand (`search_yourself`).
   Answers go to `matches` with `decided_by = 'user'` and retrain the model.
3. **Apply** (`transfer.apply`): list what the destination already has, skip it by id and by ISRC, add the rest in
   steps of 100, copy the description and cover of a new playlist, and record the result for the summary.

Job states: `queued`, `planning`, `review`, `ready`, `adding`, `applied`, plus `stopping`, `stopped`,
`interrupted` (found at startup), `failed`, `undone`. One worker thread runs jobs in order; `_check` between steps
makes Stop and Remove work.

Errors: a failing item is recorded as "could not check" and the job goes on; 5 errors in a row, or any 401, 403
or 429 from a service, stop the job (`Stopped`). A Retry-After over 60 seconds raises `TooLongToWait`, and the
service is paused until then (`paused.<service>` setting).

## Sync

`transfer.sync` runs a plan, then writes. Per transfer: `sync_mode` (`oneway`, `twoway` or none), `sync_every`
(`hourly`, `daily`, `weekly`), `next_sync`, `last_sync`. A scheduler thread in `web.App` starts due syncs every 30
seconds; it sets the next run before starting one, and postpones syncs while a service is paused.

- **One way**, playlists: add what the destination lacks, remove what the source does not have (by id and ISRC),
  except tracks that are candidates of an uncertain item. Tracks added by hand on the destination are removed:
  the interface says so.
- **Two ways**, playlists: compare each side with the baseline saved after the last sync (`sync_seen`: ids per
  side; `sync_pairs`: which source item is which destination item). New on the source goes to the destination; new
  on the destination is matched back and added to the source; removed on one side is removed on the other. The
  first run (no baseline) only adds. Switching to two ways clears the baseline.
- **Libraries** (liked songs, albums, artists): additions only, in the chosen direction(s).

Writing to the source needs a playlist the user can edit (theirs, or collaborative on Spotify).

## Matching

Identity first, preference second (`matcher.py`):

- **Tracks**: ISRC lookup, then MusicBrainz links, then text search. Hard vetoes: extra title words, other primary
  artist, strict version tags (live, remix and remixer, acoustic, instrumental, karaoke, cover, sped up, slowed,
  demo, re-recorded, other language), length off by more than 10 s. Same ISRC and same length can overrule a
  label-only difference (renamed artist, a remix tag one side left out). Scores: 0.95 and up is added, 0.6 to
  0.95 is asked, below is missing (configurable).
- **Albums**: UPC, then title, artist and track count; deluxe and standard editions told apart.
- **Artists**: never by name alone. Evidence in order: artist ids learned from matched songs, the destination
  artist holding the source artist's recordings (ISRC), album titles in common. A same-name artist holding none of
  the recordings scores 0.3.
- **Learning**: positives are the versions you picked, negatives the candidates of a "No match". It can move an
  uncertain score by 0.15 and never lowers a certain one.
- **Preference**: available, edition, explicit, Atmos, bit depth and sample rate, album over compilation,
  remaster.

Every false match found live should become a case in `tests/test_matcher.py`.

## Adding a service

A provider is a class in `providers/` registered in `providers/__init__.py`. It needs:

- `name`, `label`, `fields` (what the connect form asks), `secrets` (fields kept in the vault), `steps` and `help`
  (the guided setup; `{redirect}` becomes the address with a copy button), `rate` (requests per second);
- login: either `fields` only, or `start_login` / `finish_login` (see `oauth.BrowserLogin`, or Qobuz);
- `__init__(..., tokens=None)` raising `LookupError` without a usable login, `tokens()`, and a `pacer`;
- library: `playlists`, `playlist`, `playlist_tracks` (`LIKED` for liked songs), `saved_albums`,
  `followed_artists`;
- catalog: `by_isrc`, `search`, `by_upc`, `search_albums`, `search_artists`, `artist_albums`, optionally
  `artist_tracks`;
- writes: `create_playlist`, `add_tracks` (`LIKED` saves), `remove_tracks` (every occurrence in a playlist;
  each service removes by its own entry ids), `save_albums`, `follow_artists`, `delete_playlist`, optionally
  `set_cover` with `cover_max_bytes`;
- `link(target)`: where to see the result;
- links: `parse_link(url)` (a static method returning `(kind, id)` or `None`; it must not match other services'
  addresses) and `lookup(kind, id)` (one track, album, artist, or `Playlist`).

Errors must start with the HTTP status (`ApiError`), so refusals stop a job cleanly.

## Service notes

- **Spotify**: personal apps need a Premium owner, allow 5 users, and have a daily request quota (a long
  Retry-After when used up). Search returns 10 results at most; artist albums are read 10 at a time. Library writes
  go through `PUT /me/library`; playlist items through `/playlists/{id}/items`.
- **TIDAL**: JSON:API. Search is `GET /searchResults?filter[query]=...`. Collection endpoints use `me` and take no
  `countryCode`. Relationship writes take 50 items at most. Playlist covers: create an artwork, upload, attach.
- **Qobuz**: no public API. The app id and OAuth key come from the web player's bundle; login through
  `qobuz.com/signin/oauth`, which returns to the root URL with `?code_autorisation=`. No custom playlist covers.
- **Deezer**: two APIs. The public one (`api.deezer.com`, no login, 50 requests per 5 seconds) for the catalog: it
  answers errors with HTTP 200 and an `error` object (code 800 not found, 4 quota). `track/isrc:` returns one copy
  only, so `by_isrc` also searches the title and keeps the same ISRC. The web player's `gw-light.php`, with the `arl`
  cookie and a session token from `deezer.getUserData` (`checkForm`, renewed when refused), for the library and
  writes: `deezer.pageProfile` (playlists, albums, artists tabs), `song.getFavoriteIds` then `song.getListData`,
  `playlist.getSongs`, `playlist.create|addSongs|deleteSongs|delete`, `favorite_song.add`, `album.addFavorite`,
  `artist.addFavorite`. Method names follow the deezer-py project.
- **YouTube Music**: ytmusicapi with browser headers (cleaned of Windows line ends). No ISRC, so matching relies on
  title, artists, length and album; search keeps official songs. Likes go one request per song.

## Converting a link

`flip.run` finds the first link in a text (`parse_link` of each service, after following short links), reads it
with `lookup` (kept a month in `cache`), and matches it on every other connected service at once (one thread
each). Settled answers in `matches` are reused, and new ones are saved there: conversions and transfers teach each
other. An answer to an uncertain result is saved like a review answer. The `flips` table keeps the history. The
page `/flip?url=...` also takes `text=` (what a phone share sends) and `go=1` (open the result directly when exactly
one service has it for sure).

## Android app

`android/` is a Gradle project. Chaquopy installs Python 3.13, the locked dependencies (`uv export`) and the
Reprise wheel into the APK; `reprise_android.start` runs the web app on `127.0.0.1:8765` in a thread, and
`MainActivity` shows it in a WebView.

- `RepriseApp` starts Python once per process, off the main thread. `MainActivity` waits for `/health`.
- Intents: `SEND` (text) goes to `/flip?go=1&text=...`, `VIEW` (music hosts in the manifest) to
  `/flip?go=1&url=...`. Any other address opens outside the WebView, in the app made for it when there is one, never
  in Reprise itself (it may be set to open music links).
- `window.RepriseApp` (a JavaScript bridge, only Reprise's own pages load in the WebView): `share`, `paste`,
  `openLinkSettings`. Pages check for it and fall back to the browser APIs.
- `ServerService` is a foreground service (data sync) that keeps the process alive; its Quit ends the process.
- The port is fixed (8765): it is in the login redirect URIs.

Build locally (JDK 17+, the Android SDK, and Python 3.13 as `python3.13` or `REPRISE_BUILD_PYTHON`):

```sh
uv build --wheel
uv export --frozen --no-dev --no-hashes --no-emit-project -o dist/android-requirements.txt
cd android && ./gradlew assembleRelease     # app/build/outputs/apk/release/app-release.apk
```

Without `REPRISE_KEYSTORE`, the APK is signed with the debug key (installable, but not as an update of a release).
The release key lives in the GitHub secrets `ANDROID_KEYSTORE_BASE64` (a PKCS12 file), `ANDROID_KEYSTORE_PASSWORD`
and `ANDROID_KEY_ALIAS`, with a copy in the owner's password manager. Losing it means users must uninstall to
update. `android/smoke-test.sh` installs and starts the APK on an emulator and checks that it serves its pages.

## Server settings

`web.Config` reads `REPRISE_PUBLIC_URL`, `REPRISE_ALLOWED_HOSTS` and `REPRISE_PASSWORD`; `cli.py` adds `--host`
(`REPRISE_HOST`), `--port` (`REPRISE_PORT`) and `--public-url`. `LocalOnly` allows a Host header that is a loopback
name, the public address's host, or an allowed host; checks the Origin of writes; and asks for the password (HTTP
Basic) on everything but `/health`. Login redirects are built from `Config.base_url` (the public address, or
`http://127.0.0.1:<port>`). The Docker image sets `REPRISE_HOME=/data` and `REPRISE_HOST=0.0.0.0` and runs
`reprise --no-browser` as an unprivileged user.

## Data

`store.py` creates tables (including `flips`, the converted links) with `CREATE TABLE IF NOT EXISTS` and adds later columns in `Store.__init__`. When adding
a column, append it with its type to that list so existing databases follow (a time must be `REAL`: a `TEXT`
column would compare as text). Data folder: `REPRISE_HOME`, else
`~/.local/share/reprise` on Linux, `%LOCALAPPDATA%\Reprise` on Windows, `~/Library/Application Support/Reprise` on
macOS (an existing `~/.local/share/reprise` is kept everywhere).

## Releasing

1. Update `version` in `pyproject.toml` (the only place: the code reads it at run time) and add a dated section to
   `CHANGELOG.md`. Minor version for features, patch for fixes.
2. Commit, tag `vX.Y.Z` (annotated), push the commit and the tag.
3. Publish a GitHub Release for the tag. `release.yml` then runs the tests, builds and smoke-tests the apps on
   Windows, macOS and Linux and attaches them, builds and signs the Android APK, checks it on an emulator and
   attaches it, builds, checks and pushes the Docker image (amd64, arm64) to ghcr.io, and publishes to PyPI with
   Trusted Publishing.

To check the builds without releasing, run the release workflow by hand (Actions, release, Run workflow): the
apps come out as artifacts, the image is built and smoke-tested but not pushed, and PyPI is skipped. Locally: `./packaging/build.sh` builds the app for the current
system into `dist/`.

## Live-test checklist

Run before calling a version stable. Use small test playlists and remove what was added afterwards.

1. Connect each service from scratch with the guided steps; disconnect and Reconnect one.
2. For each source and destination pair: transfer a 3-song playlist, Add, Open on the destination, Delete created
   playlist.
3. Liked songs, saved albums, followed artists to each destination, from a source with only 1 or 2 of them.
4. Find it yourself on a missing item; change a matched one.
5. A large library: pages, filter, Add all.
6. Sync one way and two ways on small test playlists (add and remove on each side, then Sync now), and a
   scheduled hourly sync left running.
7. Leave Reprise running more than an hour, then sync (token renewal).
8. The apps on Windows and macOS: first launch, logins kept after an update, Ctrl+C or closing the window stops it.
9. Android: install, connect a service (the login comes back from the browser), share a link from each service's
   app, open a music link with Reprise, a transfer while using other apps, Quit, update over the previous APK.
