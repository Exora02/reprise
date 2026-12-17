import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

import httpx


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket() as s:
        if os.name != "nt":  # like uvicorn: a port left in TIME_WAIT by a clean exit counts as free
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def replace_old_reprise(port: int) -> bool:
    """If an older Reprise still holds the port (a Ctrl+C that did not reach it), ask it to quit."""
    url = f"http://127.0.0.1:{port}"
    try:
        if "<title>reprise" not in httpx.get(url, timeout=3).text:
            return False  # something else uses the port: leave it alone
        httpx.post(f"{url}/quit", timeout=3)
    except httpx.HTTPError:
        return False
    for _ in range(50):
        if port_free(port):
            return True
        time.sleep(0.1)
    return False


def flip_command(text: str) -> int:
    """`reprise flip <link>`: print the same item on your other connected services."""
    from . import flip
    from .models import Match, Playlist
    from .providers import PROVIDERS
    from .store import Store
    from .vault import Vault
    from .web import saved_client

    store = Store()
    vault = Vault(store)
    clients: dict = {}

    def client(name: str):
        if name not in clients:
            clients[name] = saved_client(store, vault, PROVIDERS[name], name)
        return clients[name]

    connected = [n for n in PROVIDERS if store.get_setting(f"conn.{n}") is not None]
    paused = lambda n: (store.get_setting(f"paused.{n}") or 0) > time.time()  # noqa: E731
    try:
        result = flip.run(store, PROVIDERS, client, connected, text, paused)
    except (ValueError, LookupError) as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        for name, c in clients.items():  # keep renewed logins, as the app does
            vault.set(name, {**vault.get(name), "tokens": c.tokens()})
    print(flip.all_links(result, PROVIDERS).splitlines()[0])
    if isinstance(result.source, Playlist):
        print("A playlist: open Reprise to transfer it.")
    for name, m in result.results.items():
        label = PROVIDERS[name].label
        if not isinstance(m, Match):
            print(f"{label:<14} could not check: {m}")
        elif m.status == "matched":
            print(f"{label:<14} {m.best.url}")
        elif m.status == "review":
            print(f"{label:<14} not sure, maybe {m.best.url}  (answer in Reprise: Convert)")
        else:
            print(f"{label:<14} not found")
    return 0


def main() -> None:
    if sys.argv[1:2] == ["flip"]:
        if len(sys.argv) < 3:
            sys.exit("usage: reprise flip <link>")
        sys.exit(flip_command(" ".join(sys.argv[2:])))
    parser = argparse.ArgumentParser(prog="reprise", description="Transfer playlists between streaming services. "
                                     "Convert one link: reprise flip <link>")
    parser.add_argument("--port", type=int, default=int(os.environ.get("REPRISE_PORT", 8765)))
    parser.add_argument("--host", default=os.environ.get("REPRISE_HOST", "127.0.0.1"),
                        help="address to listen on (default 127.0.0.1: this computer only; 0.0.0.0 on a server)")
    parser.add_argument("--public-url", default=os.environ.get("REPRISE_PUBLIC_URL", ""),
                        help="the address you open Reprise at, behind a reverse proxy (e.g. https://reprise.example.com)")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.public_url:
        os.environ["REPRISE_PUBLIC_URL"] = args.public_url  # read by the web app's configuration
    local = args.host in ("127.0.0.1", "localhost", "::1")

    # Check before opening the browser, or it would land on whatever already uses the port.
    if not port_free(args.port, args.host if local else "0.0.0.0"):
        if replace_old_reprise(args.port):
            print("Stopped the Reprise that was still running in the background.", flush=True)
        else:
            stop = (f"netstat -ano | findstr :{args.port}   then   taskkill /PID <number> /F" if os.name == "nt"
                    else f"fuser -k {args.port}/tcp")
            sys.exit(f"Port {args.port} is used by another program.\nStop it first:  {stop}\n"
                     f"or start Reprise on another port with --port (then update the redirect URIs).")

    import uvicorn

    from .web import build

    url = args.public_url or f"http://127.0.0.1:{args.port}"
    if local and not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    print(f"Reprise is running at {url}  (Ctrl+C to stop)", flush=True)
    if not local and not os.environ.get("REPRISE_PASSWORD"):
        print("Listening beyond this computer without REPRISE_PASSWORD: keep it on a private network "
              "(Tailscale, a reverse proxy with its own login, an SSH tunnel).", flush=True)
    try:
        uvicorn.run(build(), host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=2)
    except KeyboardInterrupt:
        pass
    # Leave nothing behind: a transfer blocked on a slow request must not keep the process (and port) alive.
    print("Reprise stopped.", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
