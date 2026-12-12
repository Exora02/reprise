import argparse
import os
import socket
import sys
import threading
import webbrowser


def port_free(port: int) -> bool:
    with socket.socket() as s:
        if os.name != "nt":  # like uvicorn: a port left in TIME_WAIT by a clean exit counts as free
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(prog="reprise", description="Transfer playlists between streaming services.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    # Check before opening the browser, or it would land on whatever already uses the port.
    if not port_free(args.port):
        stop = (f"netstat -ano | findstr :{args.port}   then   taskkill /PID <number> /F" if os.name == "nt"
                else f"fuser -k {args.port}/tcp")
        sys.exit(f"Port {args.port} is already in use, most likely by a Reprise that is still running.\n"
                 f"Use that one, or stop it first:  {stop}")

    import uvicorn

    from .web import build

    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    print(f"Reprise is running at {url}  (Ctrl+C to stop)")
    uvicorn.run(build(), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
