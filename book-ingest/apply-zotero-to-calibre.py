#!/usr/bin/env python3
import csv,sqlite3,subprocess
from pathlib import Path

LIB='/mnt/raid/media/library'
REPORT=Path('/opt/media-server/book-ingest/audit/library-zotero-audit-20260913T034305Z.csv')
db=sqlite3.connect(LIB+'/metadata.db')
rows=list(csv.DictReader(REPORT.open()))
for row in rows:
    if row['confidence']!='high' or not row['zotero_key']:
        continue
    bid=int(row['calibre_id']); title=row['zotero_title'].strip(); authors=[x.strip() for x in row['zotero_authors'].split(';') if x.strip()]
    existing=[x[0] for x in db.execute('SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag=t.id WHERE l.book=?',(bid,))]
    ztags=[x.strip() for x in row['zotero_tags'].split(';') if x.strip()]
    merged=[]
    for tag in [*existing,*ztags]:
        if tag and tag.casefold() not in {x.casefold() for x in merged}: merged.append(tag)
    cmd=['calibredb','set_metadata','--library-path',LIB,str(bid)]
    if title: cmd += ['--field','title:'+title]
    if authors: cmd += ['--field','authors:'+' & '.join(authors)]
    cmd += ['--field','tags:'+','.join(merged)]
    subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL)
db.close()
print('Applied high-confidence Zotero metadata to',sum(r['confidence']=='high' and bool(r['zotero_key']) for r in rows),'Calibre records')
