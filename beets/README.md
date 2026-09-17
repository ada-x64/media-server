# Beets audio ingestion

## Flow

1. slskd completes downloads in `/mnt/raid/media/slskd/downloads`.
2. `audio-ingest.timer` runs every five minutes.
3. Top-level downloads whose files have not changed for five minutes are moved to `/mnt/raid/media/audio-ingest/queue`.
4. Beets attempts MusicBrainz matching, writes accepted metadata, and moves audio into `/mnt/raid/media/music` using artist/album/track paths.
5. Imports without a strong MusicBrainz match fall back to their embedded tags. Duplicate albums are skipped rather than overwriting the catalog.
6. Skipped duplicate audio and leftover sidecars are retained under `/mnt/raid/media/audio-ingest/review`.
7. Jellyfin watches only `/media/music`, so raw or partially downloaded files are not exposed.

All services and managed files run as and are owned by `media:media` (UID/GID 947).

## Initial catalog

The existing catalog was indexed without moving files or rewriting tags. Audit results are written to:

- `/opt/media-server/beets/library-audit.txt`
- `/opt/media-server/beets/initial-duplicates.txt`

## Commands

```bash
systemctl status audio-ingest.timer
journalctl -u audio-ingest.service
sudo systemctl start audio-ingest.service
sudo -u media beet -c /opt/media-server/beets/config.yaml stats
sudo -u media /opt/media-server/beets/audit.sh
```
