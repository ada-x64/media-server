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

`bisac.py` selects the classifier named by `BISAC_BACKEND` (`openrouter` by
default, or `typesafe`). Both backends classify each exact-ISBN book once during
ingestion from bounded file/OPF metadata and non-authoritative, exact-ISBN
Google Books hints.

The OpenRouter backend uses `deepseek/deepseek-v4-flash-0731`. It first receives
the 53 BISAC categories, requests the complete official headings for relevant
categories through a tool call, and returns one to three primary-first codes
plus a short reason.

The TypeSafe backend uses `jev-latest`. Since a TypeSafe Choice accepts at most
255 options, it builds a tree from the 5,861 local headings and performs a
bounded beam search through direct-child Choices. A final Choice selects the
primary subject and independent Nouls decide which candidates qualify as
secondary subjects. Jev does not generate prose; code creates a deterministic
reason containing the selected codes and confidence values.

Local code validates every returned code against
`data/bisac_subject_headings.json`, removes a redundant `General` heading when a
specific heading in the same branch was also selected, and constructs exact
official labels. There is no model-response cache. Every successful decision
and its evidence is appended to
`/mnt/raid/media/library-ingest/bisac-audit.jsonl`.

Audit and Zotero tags use `BISAC CODE — OFFICIAL LABEL`. Because Calibre uses
commas as tag separators, commas inside Calibre's display copy of a label are
represented as semicolons. The Zotero outbox retains the canonical labels.
Classification/API failures do not block an otherwise valid Calibre import.

Configuration defaults to:

- backend `openrouter`;
- `data/bisac_subject_headings.json`;
- `data/google-books-api-key`;
- `data/openrouter-media-models` and model `deepseek/deepseek-v4-flash-0731`;
- `data/typesafe-api-key` and model `jev-latest`.

Override these with `BISAC_BACKEND`, `BISAC_AUTHORITY`,
`GOOGLE_BOOKS_API_KEY_FILE`, `OPENROUTER_API_KEY_FILE`, `OPENROUTER_MODEL`,
`TYPESAFE_API_KEY_FILE`, and `TYPESAFE_MODEL`. Jev tuning variables are
`TYPESAFE_BISAC_BEAM_WIDTH` (default 5), `TYPESAFE_BISAC_SHORTLIST_SIZE`
(default 5), `TYPESAFE_BISAC_PRIMARY_CONFIDENCE` (default 0.5), and
`TYPESAFE_BISAC_SECONDARY_PROBABILITY` (default 0.5). Calibrate the thresholds
against reviewed books before relying on them for unattended writes.

The TypeSafe key file must be readable by the `media` service account and not
world-readable. For example:

```bash
sudo install -o media -g media -m 640 /path/to/key \
  /opt/media-server/book-ingest/data/typesafe-api-key
```

Run a read-only comparison against historical audit inputs before switching:

```bash
cd /opt/media-server/book-ingest
sudo -u media ./evaluate_bisac_backends.py --limit 10 \
  --output /tmp/bisac-backend-comparison.json
```

This uses the recorded OpenRouter result unless `--rerun-openrouter` is passed.
Agreement with that result is not ground truth; manually review disagreements.
For accuracy metrics, pass `--gold reviewed.json`, where the JSON is an object
mapping each ISBN to a primary-first list of accepted BISAC codes. The report
also includes Jev latency and token totals. Set `BISAC_BACKEND=typesafe` in the
import service environment to cut over, or set it back to `openrouter` to roll
back.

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
  /opt/media-server/book-ingest/test_bisac.py \
  /opt/media-server/book-ingest/test_bisac_openrouter.py \
  /opt/media-server/book-ingest/test_bisac_taxonomy.py \
  /opt/media-server/book-ingest/test_bisac_typesafe.py \
  /opt/media-server/book-ingest/test_sync_zotero_ingest.py
```
