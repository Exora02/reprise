<p align="center">
  <img src="docs/assets/banner.svg" width="880" alt="Reprise: a repeat sign whose two dots are lit like visor eyes, next to a tracklist where each song is matched, missing or to check">
</p>

<p align="center">
  <a href="https://github.com/Exora02/reprise/actions/workflows/tests.yml"><img src="https://github.com/Exora02/reprise/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-0b0b0b" alt="License: GPL-3.0"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-0b0b0b" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/status-beta-ec8603" alt="Status: beta">
</p>

<p align="center">
  <a href="#why">Why</a> ·
  <a href="#how-matching-works">How matching works</a> ·
  <a href="#what-moves">What moves</a> ·
  <a href="#install">Install</a> ·
  <a href="https://github.com/Exora02/reprise/releases/latest">Download</a> ·
  <a href="#connect-your-services">Connect</a> ·
  <a href="#privacy-and-safety">Privacy</a> ·
  <a href="PLAN.md">Roadmap</a>
</p>

---

Reprise moves your playlists, liked songs, saved albums and followed artists between **Spotify**, **TIDAL**, **Qobuz**, **YouTube Music** and **Deezer**, and converts a single song, album or artist link from one to the others. It runs on your computer, has no track limit, and is built around two rules:

1. **Never add the wrong song.** If a track has no real equivalent, Reprise says so. It does not quietly swap in the closest title. When it is not sure, it asks you.
2. **Always pick the best version.** When a recording exists several times on the destination, Reprise takes the one available in your country, with your explicit or clean preference, at the highest quality, from the original album rather than a compilation.

## Why

Most transfer tools match by name and hope. They will happily turn *Oiseau* by Django into *Oiseau de minuit* by Django Santana, add a karaoke cover in place of the original, or pick the 16-bit compilation copy when a 24-bit original exists. Many also cap free transfers at a few hundred tracks.

|  | Typical online transfer service | Reprise |
|---|---|---|
| Track limit | Often capped on the free plan | None |
| Where it runs | Their servers, holding your tokens | Your computer |
| No real equivalent | Closest name is added | Reported missing, or you decide |
| Several versions | Usually the first search result | Best quality, your explicit and edition choices |
| Running it again | Duplicates | Adds only what is new, remembers your answers |

<table>
  <tr>
    <td width="68%"><img src="docs/assets/transfer.png" alt="A transfer: 4 matched, 1 to check, 1 missing, with the tracklist and the quality of each match"></td>
    <td width="32%"><img src="docs/assets/review-phone.png" alt="The review screen on a phone: pick the right version or no match"></td>
  </tr>
  <tr>
    <td>Every transfer is a dry run first. Nothing is written until you press Add.</td>
    <td>Uncertain items wait for your answer.</td>
  </tr>
</table>

<sub>Screenshots use demo data.</sub>

## How matching works

```mermaid
flowchart LR
    A[Source item] --> B{"ISRC or UPC<br/>lookup"}
    B -->|found| C[Candidates]
    B -->|nothing certain| S[Text search] --> C
    C --> V["Hard vetoes<br/>title words, artist,<br/>version, duration"]
    V --> SC[Score 0 to 1]
    SC -->|"0.95 and up"| ADD[Added]
    SC -->|"0.6 to 0.95"| ASK[You decide]
    SC -->|"below 0.6"| MISS[Reported missing]
    ADD --> R["Best version<br/>quality, explicit, edition"]
```

**Tracks** are looked up by ISRC, the code labels give each recording. Text search is only a fallback. A candidate is refused outright when:

- its title has words the source does not have (*Oiseau* vs *Oiseau de minuit*);
- the main artist differs (*Django* vs *Django Santana*);
- it is another version: live, remix (or another remixer), acoustic, instrumental, karaoke, cover, sped up or slowed, demo, re-recorded, other language;
- its length differs by more than 10 seconds.

Spelling noise is ignored: "- 2011 Remaster" against a separate version field, "feat." in the title against the artist list, accents and punctuation. A same-ISRC candidate with contradicting details (a title in another script, for example) always goes to you, never to the bin.

**Albums** are looked up by UPC barcode, then by title, artist and track count. Live albums, tributes and very different track lists are refused. Deluxe and standard editions are told apart, and you choose which one you want.

**Artists** are never matched by name alone. Reprise looks a few of the artist's songs up by ISRC on the destination and sees which artist holds them: that one is the match, even under another name (you confirm it then). A same-name artist holding none of those recordings is reported missing. Without recordings to compare, albums in common decide, or you do, with a few albums of each candidate shown.

**The best version** is chosen in this order: available in your country, your edition choice, your explicit choice, Dolby Atmos (if you want it), bit depth and sample rate (24/192 over 24/96 over 16/44.1), original album over compilation, your remaster choice.

Your answers are stored and reused, so Reprise never asks the same question twice. You keep the last word: any item can be searched yourself on the destination ("find" or "change" in the tracklist), and any result picked, even one Reprise would refuse.

### Getting smarter

- **Learning from your answers.** After 20 answers, a small model learns from what you picked and what you refused (for example, that you always accept a same-title, same-artist track whose length is unknown). It can move a score by 0.15 at most: it sharpens the rules, it never overrides a refusal or an ISRC match. Runs locally; you can turn it off.
- **Other scripts.** *Группа крови* by Кино and *Gruppa krovi* by Kino are recognized as the same song through transliteration and sent to you to confirm. Transliteration is only used between two different scripts, never within one, where it would merge different words that sound alike.
- **MusicBrainz.** Labels often give a remaster or a reissue a new ISRC. When the exact ISRC finds nothing, Reprise asks [MusicBrainz](https://musicbrainz.org), a non-profit open music database, for the other ISRCs of the same recording, and can still find the exact track. Answers are cached and requests stay under MusicBrainz's limit of one per second. On by default; one checkbox in Settings turns it off.

## What moves

|  | Spotify | TIDAL | Qobuz | YouTube Music | Deezer |
|---|:---:|:---:|:---:|:---:|:---:|
| Playlists, in order | read, write | read, write | read, write | read, write | read, write |
| Liked songs | read, write | read, write | read, write | read, write | read, write (favorites) |
| Saved albums | read, write | read, write | read, write | read, write | read, write |
| Followed artists | read, write | read, write | read, write | read, write (subscriptions) | read, write |
| Playlist description | copied | copied | copied | copied | copied |
| Playlist cover | copied | copied | not possible, Qobuz builds its own | not possible | not possible |
| Audio quality shown | not in the API | Lossless, Hi-Res, Atmos | exact bit depth and sample rate | one quality for all | one quality for all |
| ISRC codes | yes | yes | yes | no: matched by title, artists, length | yes |
| API | official | official | unofficial (web player) | unofficial (through [ytmusicapi](https://github.com/sigma67/ytmusicapi)) | official for the catalog, unofficial (web player) for your library |

YouTube Music has no ISRC codes, so tracks to or from it are matched by title, artists, length and album. Expect a few more items to check. Search keeps official songs, not music videos or uploads.

Requests are paced per service, so rate limits are rarely hit, and the home page shows how many each service received today. When a service says "too many requests", Reprise waits as told (up to a minute), halves its pace, then speeds up again slowly. When it asks for a longer wait, as Spotify does once an app's daily quota is used up, Reprise pauses that service until then and says when. Answers that rarely change (an artist's tracks and albums) are kept a week, so re-running a transfer costs few requests.

If a song reaches the same destination twice (liked on Qobuz and on Spotify, say), it is added once: Reprise skips what is already there, by id and by ISRC.

## Using it

- **Convert a link.** Paste a Spotify, TIDAL, Qobuz, YouTube Music or Deezer link (a song, album or artist) under Convert: Reprise finds it on your other connected services with the same matching, and gives you Open, Copy and Share buttons. When it is not sure, pick the right one and it remembers. A playlist link becomes a transfer. From the browser, the "Convert in Reprise" bookmark opens the result directly when exactly one service has it. In a terminal: `reprise flip <link>`.
- **Dry run first.** Choose playlists, liked songs, albums or artists: Reprise matches everything and shows the result. Nothing is written until you press Add, and the summary then says what was added, what was already there, and opens the result on the destination.
- **You have the last word.** Answer the items to check, or use "find" on any item to search the destination yourself and pick any result.
- **Big libraries.** Pages of 100, a filter by title or artist, "Add all ready" for several transfers at once.
- **Keep in sync.** Any transfer can sync every hour, day or week. One way: the destination playlist becomes a copy of the source. Two ways: adding or removing a track on either side does the same on the other (Spotify collaborative playlists included). Liked songs, albums and artists only ever gain items. Reprise must be running for scheduled syncs (a home server suits it).
- **Run it again by hand.** "Sync now", "Check the source again" (matches what is new), "Search missing again" (catalogs change). Answers and matches are kept.
- **History.** Stop a running transfer, start an interrupted one again, remove one from the list. Each one has a CSV report.

## Install

### The app

Download the file for your system from the [latest release](https://github.com/Exora02/reprise/releases/latest) and open it. No Python needed.

| System | File |
|---|---|
| Windows | `reprise-<version>-windows-x64.exe` |
| macOS (Apple silicon) | `reprise-<version>-macos-arm64.zip`, then open `reprise` inside |
| Linux | `reprise-<version>-linux-x64.tar.gz`, then run `./reprise` |
| Android | `reprise-<version>-android.apk`, see [Android](#android) |

Your browser opens Reprise. Keep its small window open while you use it; close the window (or press Ctrl+C in it) to stop Reprise.

The apps are not signed with a paid certificate, so the first launch shows a warning:
- **Windows** ("Windows protected your PC"): click More info, then Run anyway.
- **macOS** ("cannot be opened"): right click the file, Open, then Open again. Or System Settings, Privacy & Security, Open Anyway.

### Android

Download `reprise-<version>-android.apk` from the [latest release](https://github.com/Exora02/reprise/releases/latest) and open it (allow your browser to install apps when Android asks). Android 8 or newer, 64-bit. Reprise runs entirely on the phone, like on a computer.

- **Share to Reprise.** In Spotify, TIDAL, Qobuz, YouTube Music or Deezer, Share a song, album or artist, then pick Reprise: it converts the link. When exactly one of your services has it for sure, it opens there directly; otherwise you get the results.
- **Open music links with Reprise.** Under Convert, "Open by default settings", turn on the supported links: tapping a Spotify, TIDAL, Qobuz, YouTube Music or Deezer link then goes through Reprise.
- **Keeps running.** A notification shows while Reprise runs, so transfers and syncs go on while you use other apps. Its Quit button stops Reprise.
- **Updates.** Download the new APK and open it: your data and logins are kept. [Obtainium](https://github.com/ImranR98/Obtainium) can watch this repository and install new versions for you.
- **Logins.** The phone has its own data: connect your services there too, with the same Client IDs (the redirect URI is the same). YouTube Music and Deezer ask for a login copied from a computer's browser (request headers, a cookie): copy it there and send it to your phone.

### With Python

With [uv](https://docs.astral.sh/uv/) installed:

```sh
uvx reprise-music          # run the latest version
uv tool install reprise-music && reprise   # or install it
```

The development version: `uv tool install git+https://github.com/Exora02/reprise`. From a clone: `uv sync && uv run reprise`.

Reprise opens http://127.0.0.1:8765. Your data stays on your computer: `~/.local/share/reprise` on Linux, `%LOCALAPPDATA%\Reprise` on Windows, `~/Library/Application Support/Reprise` on macOS, or `$REPRISE_HOME`.

### Home server (Docker)

Run Reprise on a server so scheduled syncs keep going while your computer is off. The image is `ghcr.io/exora02/reprise` (amd64 and arm64).

```yaml
# compose.yaml
services:
  reprise:
    image: ghcr.io/exora02/reprise:latest
    restart: unless-stopped
    ports:
      - "127.0.0.1:8765:8765"      # reachable through your reverse proxy only
    volumes:
      - ./reprise-data:/data        # database and logins
    environment:
      REPRISE_PUBLIC_URL: https://reprise.example.com
      # REPRISE_PASSWORD: choose-one   # if the address is reachable by others
```

| Setting | What it does |
|---|---|
| `REPRISE_PUBLIC_URL` | The address you open Reprise at, behind your reverse proxy. Login redirects use it, so register `https://reprise.example.com/callback` in your Spotify and TIDAL apps (Spotify needs https for anything but 127.0.0.1). |
| `REPRISE_PASSWORD` | Optional. Every page asks for it (any user name). Skip it if only you can reach the address, on Tailscale for example. |
| `REPRISE_ALLOWED_HOSTS` | Other names or addresses allowed to open Reprise, comma separated, for example `192.168.1.10` for direct access on your network. |
| `REPRISE_PORT` | The port inside the container, 8765 by default. |

Without a reverse proxy, open Reprise through an SSH tunnel (`ssh -L 8765:localhost:8765 your-server`, then http://127.0.0.1:8765) and keep the default redirect address `http://127.0.0.1:8765/callback`. Containers have no system keychain: logins are kept in the database under `/data`, readable only by the container's user.

The same settings work outside Docker: `reprise --host 0.0.0.0 --public-url https://reprise.example.com`.

## Connect your services

You use your own API access. Reprise has no server and ships no shared keys.

Logins happen in your browser on the service's own page, which then sends you back to `http://127.0.0.1:8765/callback`. If you start Reprise with another port (`reprise --port 9000`), use that port in the redirect URI.

<details>
<summary><b>Spotify</b></summary>

1. Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) and select **Web API**.
2. Add the redirect URI `http://127.0.0.1:8765/callback` exactly (127.0.0.1, not localhost).
3. Paste the app's **Client ID** in Reprise and log in.

Since February 2026, apps in Development Mode need a Premium account owner and allow up to 5 users.
</details>

<details>
<summary><b>TIDAL</b></summary>

1. Create an app at [developer.tidal.com/dashboard](https://developer.tidal.com/dashboard).
2. Add the redirect URI `http://127.0.0.1:8765/callback` and enable the playlists, collection, search and user scopes.
3. Paste the **Client ID** in Reprise and log in. The client secret is not needed.
</details>

<details>
<summary><b>YouTube Music</b></summary>

1. Open music.youtube.com, signed in.
2. Open the developer tools (F12), Network tab, then click Library in the page.
3. Pick a request named `browse` and copy its request headers (Firefox: right click, Copy Request Headers; Chrome: Headers, Request Headers, view source).
4. Paste them in Reprise.

These headers are your Google session: Reprise keeps them with your other logins, and signing out of YouTube Music revokes them. The official YouTube API allows about 100 searches a day, too few for a library, so Reprise uses the unofficial access of [ytmusicapi](https://github.com/sigma67/ytmusicapi). It may break when YouTube changes, and may go against its terms of service.
</details>

<details>
<summary><b>Deezer</b></summary>

1. Open deezer.com in a computer's browser, signed in.
2. Open the developer tools (F12): Storage tab in Firefox, Application tab in Chrome or Edge. Then Cookies, `https://www.deezer.com`.
3. Copy the value of the cookie named `arl`, and paste it in Reprise.

The cookie is your Deezer session: Reprise keeps it with your other logins, and signing out of Deezer in that browser revokes it. Deezer no longer accepts new developer apps, so Reprise reads and writes your library through its web player's access (the catalog uses Deezer's public API). It may break when Deezer changes, and may go against its terms of service. Liked songs, albums and artists are added one request each.
</details>

<details>
<summary><b>Qobuz</b></summary>

Press **Connect**: qobuz.com opens, you sign in there (with its captcha), and Qobuz sends you back to Reprise. Reprise never sees your password. Qobuz retired email and password logins for third-party tools in 2026; this is the same login its web player uses.

Qobuz has no public API, so Reprise uses the web player's access. It can break when Qobuz changes its player, and it may go against Qobuz's terms of service.
</details>

## Privacy and safety

- Everything runs on your computer (or phone). No telemetry, no account, no Reprise server.
- The web interface listens on 127.0.0.1 only, and refuses requests coming from other websites. On a server, you choose who can reach it (public address, allowed hosts, optional password).
- Nothing is written to a service before you press Add.
- Reprise only deletes what it created: the "Delete created playlist" action never touches your other playlists.
- Logins (service tokens) are kept in your system keychain: macOS Keychain, Windows Credential Manager, or GNOME Keyring / KWallet on Linux. Without a keychain, as on a headless server, they stay in Reprise's database, readable only by your user account. Reprise never sees your Qobuz password: you sign in on qobuz.com.
- Reprise's own data (transfers, remembered answers, settings) lives in `reprise.db`, in the data folder listed under Install.
- Besides the services you connect, Reprise only contacts MusicBrainz, and only with ISRC codes (which identify recordings, not you). You can turn it off in Settings. When you convert a short link (spotify.link), Reprise opens it once to read the address behind it.

## Status

Reprise is in beta: it has run on real Spotify, TIDAL and YouTube Music libraries, and many of its rules come from those runs. Some writes have not been tried on every service yet (see the [roadmap](PLAN.md)). Please [open an issue](https://github.com/Exora02/reprise/issues) with the CSV report when a match is wrong: every false match becomes a test case.

## Development

```sh
uv sync
uv run pytest
uv run reprise
```

How it works, how to add a service, the service quirks, and how to release: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). The roadmap to 1.0 is in [PLAN.md](PLAN.md), the history in [CHANGELOG.md](CHANGELOG.md).

## Credits and license

Reprise talks to Spotify, TIDAL and Qobuz with its own small client (`providers/_api.py`), and to YouTube Music through [ytmusicapi](https://github.com/sigma67/ytmusicapi) by sigma67. Versions before 0.4.0 used [Minim](https://github.com/bbye98/minim) by Benjamin Ye, which showed the way to many of these endpoints.

Released under the [GPL-3.0](LICENSE) or later. Reprise is not affiliated with Spotify, TIDAL, Qobuz, YouTube or Deezer.
