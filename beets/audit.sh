#!/usr/bin/env bash
set -euo pipefail
export BEETSDIR=/opt/media-server/beets
out=/opt/media-server/beets/library-audit.txt
tmp="${out}.tmp"
{
  echo "Beets library audit — $(date --iso-8601=seconds)"
  echo
  beet -c "$BEETSDIR/config.yaml" stats
  echo
  echo "Tracks with incomplete core metadata:"
  sqlite3 -header -column "$BEETSDIR/library.db" \
    "select id,path,artist,album,title from items where coalesce(trim(artist),'')='' or coalesce(trim(album),'')='' or coalesce(trim(title),'')='' order by path;"
  echo
  echo "Albums without a MusicBrainz release ID:"
  sqlite3 -header -column "$BEETSDIR/library.db" \
    "select albumartist,album,count(*) tracks from items where coalesce(mb_albumid,'')='' group by album_id order by albumartist,album;"
  echo
  echo "Duplicate albums:"
  beet -c "$BEETSDIR/config.yaml" duplicates -a -c
} > "$tmp"
mv "$tmp" "$out"
