from .qobuz import Qobuz
from .spotify import Spotify
from .tidal import Tidal

PROVIDERS = {p.name: p for p in (Spotify, Tidal, Qobuz)}
