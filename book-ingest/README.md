# Calibre intake automation

Drop supported files into:

- `/mnt/raid/media/library-ingest/books` for books
- `/mnt/raid/media/library-ingest/articles` for articles

`library-ingest-import.timer` checks once a minute and ignores files modified in
the last 60 seconds.

For books, the importer searches the book content for a checksum-valid ISBN,
falling back to an ISBN embedded in the file. If found, Calibre's
`fetch-ebook-metadata` downloads metadata using that exact ISBN and applies it.
It then runs the conservative BISAC classifier described below. For articles,
no online book-metadata or BISAC lookup is attempted. Files without an ISBN are
imported as-is; there is no title/author search.

The intake folder supplies the Calibre tag `book` or `article`. Files placed
directly in `library-ingest` are imported without a category and only use an
already-embedded ISBN.

Files are added with `calibredb add`, using Calibre's normal duplicate handling.
The intake copy is removed only when `calibredb` succeeds. Jellyfin indexes the
resulting Calibre library directly. `calibre-jellyfin-sync.timer` can mirror the
`book` and `article` tags into Jellyfin collections.

## BISAC classification

`bisac_openrouter.py` classifies each exact-ISBN book once during ingestion. It
sends file/OPF metadata and non-authoritative Google Books hints to the pinned
OpenRouter model `deepseek/deepseek-v4-flash-0731`. The model first receives the
53 BISAC categories, requests the complete official headings for the relevant
categories through a tool call, and returns one to three primary-first codes
plus a short reason.

Local code performs no semantic ranking. It validates every returned code
against `data/bisac_subject_headings.json`, removes a redundant `General`
heading when a specific heading in the same branch was also selected, and
constructs exact official labels. There is no model-response cache. Every
successful decision and its evidence is appended to
`/mnt/raid/media/library-ingest/bisac-audit.jsonl`.

Audit and Zotero tags use `BISAC CODE — OFFICIAL LABEL`. Because Calibre uses
commas as tag separators, commas inside Calibre's display copy of a label are
represented as semicolons. The Zotero outbox retains the canonical labels.
Classification/API failures do not block an otherwise valid Calibre import.

Configuration defaults to:

- `data/bisac_subject_headings.json`
- `data/google-books-api-key`
- `data/openrouter-media-models`
- model `deepseek/deepseek-v4-flash-0731`

Override these with `BISAC_AUTHORITY`, `GOOGLE_BOOKS_API_KEY_FILE`,
`OPENROUTER_API_KEY_FILE`, and `OPENROUTER_MODEL`.

## Zotero ingestion synchronization

After a successful Calibre import, `import.py` atomically writes an event under
`/mnt/raid/media/library-ingest/.zotero-outbox`. The event contains the ISBN,
Calibre ID, canonical BISAC tags, model reason, and model identifier. It is a
durable delivery queue, not an inference cache.

`sync-zotero-ingest.py --apply` consumes those events. It finds an existing
Zotero parent by equivalent ISBN (with an exact-title preference), or creates a
book parent when none exists. It then merges only the new BISAC codes, creates
an idempotent child note containing the reason, and adds missing linked-file
attachments. Existing non-BISAC tags and metadata are preserved. Successfully
processed events are deleted; failed events remain for the next timer run.

The older `sync-zotero.py` remains a manual whole-library reconciliation tool.
The Jellyfin timer continues to mirror only the coarse `book`/`article`
collections.

## Useful commands

```bash
systemctl status library-ingest-import.timer zotero-ingest-sync.timer
journalctl -u library-ingest-import.service
journalctl -u zotero-ingest-sync.service
sudo systemctl start library-ingest-import.service
sudo systemctl start zotero-ingest-sync.service
PYTHONPYCACHEPREFIX=/tmp/bisac-pycache python3 -m unittest -v \
  /opt/media-server/book-ingest/test_bisac_openrouter.py \
  /opt/media-server/book-ingest/test_sync_zotero_ingest.py
```
