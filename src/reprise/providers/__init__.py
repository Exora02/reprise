from .deezer import Deezer
from .qobuz import Qobuz
from .spotify import Spotify
from .tidal import Tidal
from .youtube import YouTubeMusic

PROVIDERS = {p.name: p for p in (Spotify, Tidal, Qobuz, YouTubeMusic, Deezer)}
