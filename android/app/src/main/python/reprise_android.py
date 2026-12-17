"""Starts Reprise inside the Android app. The app shows http://127.0.0.1:<port> in a WebView."""

import os
import threading


def start(home: str, port: int) -> None:
    os.environ["REPRISE_HOME"] = home  # the app's private storage: logins stay in reprise.db there
    import uvicorn

    from reprise.web import build

    server = uvicorn.Server(uvicorn.Config(build(), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, name="reprise", daemon=True).start()
