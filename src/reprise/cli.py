import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

import httpx


def port_free(port: int) -> bool:
    with socket.socket() as s:
        if os.name != "nt":  # like uvicorn: a port left in TIME_WAIT by a clean exit counts as free
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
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


def main() -> None:
    parser = argparse.ArgumentParser(prog="reprise", description="Transfer playlists between streaming services.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    # Check before opening the browser, or it would land on whatever already uses the port.
    if not port_free(args.port):
        if replace_old_reprise(args.port):
            print("Stopped the Reprise that was still running in the background.", flush=True)
        else:
            stop = (f"netstat -ano | findstr :{args.port}   then   taskkill /PID <number> /F" if os.name == "nt"
                    else f"fuser -k {args.port}/tcp")
            sys.exit(f"Port {args.port} is used by another program.\nStop it first:  {stop}\n"
                     f"or start Reprise on another port with --port (then update the redirect URIs).")

    import uvicorn

    from .web import build

    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    print(f"Reprise is running at {url}  (Ctrl+C to stop)", flush=True)
    try:
        uvicorn.run(build(), host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=2)
    except KeyboardInterrupt:
        pass
    # Leave nothing behind: a transfer blocked on a slow request must not keep the process (and port) alive.
    print("Reprise stopped.", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
