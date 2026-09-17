# Prowlarr, Radarr, and Sonarr

## Services

- Prowlarr: `http://HOST:9696`
- Radarr: `http://HOST:7878`
- Sonarr: `http://HOST:8989`
- Lidarr: `http://HOST:8686`
- SABnzbd: `http://HOST:8085`
- Seerr: `http://HOST:5055`
- qBittorrent: `http://HOST:5421` (network namespace provided by Gluetun)

All services use UID/GID `947:947` (`media:media`). Radarr, Sonarr, and Lidarr mount `/mnt/raid/media` as `/data`.

## Data flow

- Radarr root: `/data/movies`
- Sonarr root: `/data/tv`
- Lidarr root: `/data/music` (default monitoring is disabled)
- qBittorrent movie category: `Movies` -> `/downloads/movies`
- qBittorrent TV category: `TV Shows` -> `/downloads/tv`
- qBittorrent music category: `Music` -> `/downloads/music`
- Arr remote path mapping: `/downloads/` -> `/data/downloads/`
- SABnzbd temporary data: `/data/downloads/usenet/incomplete`
- SABnzbd completed categories: `/data/downloads/usenet/complete/{movies,tv,music}`

SABnzbd is connected to all three Arr applications with categories `movies`, `tv`, and `music`. Provider credentials still need to be entered in SABnzbd.

Completed downloads are imported using hardlinks, allowing qBittorrent to continue seeding without consuming another full copy. Jellyfin reads only `/media/movies` and `/media/tv`, not the download tree.

Prowlarr is configured to full-sync indexers to Radarr, Sonarr, and Lidarr. No working indexers are configured yet; add only indexers you are authorized to use in Prowlarr. The configured 1337x endpoint currently fails its Cloudflare challenge in Prowlarr even though it works in an interactive browser.

## Existing catalog

The former Jellyfin-facing download trees were mirrored into the new catalog using hardlinks. Jellyfin provider IDs were then used to add records without guessing names:

- 51 movies added to Radarr, unmonitored, with files recognized
- 16 unique series added to Sonarr, unmonitored
- 6 TV folders require manual identification; see `import-existing.log`

Items were deliberately added unmonitored and no searches were triggered. Review them before enabling monitoring.

Lidarr's initial root scan matched 561 artists and 902 albums. All imported artists are unmonitored, so this seeds the recommendation/discovery data without triggering a mass download. Review the artists and choose which ones to monitor in Lidarr.

Use **Movies -> Library Import** and **Series -> Library Import** for anything listed in the review log or added outside the normal download-client workflow.

## Bootstrap

`bootstrap.py` is idempotent and restores root folders, download clients, remote path mappings, and Prowlarr application links if needed.

Lidarr and Beets currently coexist deliberately: Lidarr handles recommendations and future qBittorrent acquisitions, while Beets handles the separate slskd intake. Do not enable Lidarr renaming for the whole existing library until its Library Import matches have been reviewed.
