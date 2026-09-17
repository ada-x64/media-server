# Seerr

Seerr is available at `http://HOST:5055`.

The first-run wizard must be completed with a Jellyfin user because that authenticated user becomes the initial Seerr administrator.

Use these internal Docker addresses during setup:

- Jellyfin: `http://jellyfin:8096`
- Radarr: host `radarr`, port `7878`
- Sonarr: host `sonarr`, port `8989`

Use each Arr application's API key from **Settings -> General**. Select `/data/movies` for Radarr and `/data/tv` for Sonarr, and enable library scans so Seerr can recognize already-available content.

Seerr does not integrate with Lidarr; use Lidarr's Discover interface for music recommendations.
