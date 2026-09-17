#!/usr/bin/env python3
from __future__ import annotations
import re, sqlite3, subprocess, tempfile
from pathlib import Path

IDS = [279,311,329,378,392,407,427,444,453,474,480,481,482]
ROOT = Path('/mnt/raid/media/library')
OUT = Path('/opt/media-server/book-ingest/audit/transcriptions')
OUT.mkdir(parents=True, exist_ok=True)
db=sqlite3.connect('/mnt/raid/media/library/metadata.db')
for book_id in IDS:
    row=db.execute("SELECT b.title,b.path,d.name,lower(d.format) FROM books b LEFT JOIN data d ON d.book=b.id WHERE b.id=? ORDER BY CASE lower(d.format) WHEN 'pdf' THEN 0 WHEN 'epub' THEN 1 ELSE 2 END LIMIT 1",(book_id,)).fetchone()
    if not row or not row[2]:
        text=f'[No document format exists in Calibre for record {book_id}]\n'
    else:
        title, rel, name, fmt=row
        path=ROOT/rel/f'{name}.{fmt}'
        if fmt=='pdf':
            p=subprocess.run(['pdftotext','-layout','-f','1','-l','4',str(path),'-'],capture_output=True,text=True,timeout=120,check=False)
            text=p.stdout
        else:
            with tempfile.TemporaryDirectory(prefix='title-transcript-') as td:
                target=Path(td)/'book.txt'
                p=subprocess.run(['ebook-convert',str(path),str(target),'--txt-output-formatting','plain'],capture_output=True,text=True,timeout=300,check=False)
                text=target.read_text(encoding='utf-8',errors='replace') if target.exists() else ''
        text=text.replace('\r','')
        text='\n'.join(line.rstrip() for line in text.splitlines())
        text=re.sub(r'\n{5,}','\n\n\n',text).strip()
        if not text:
            text='[No extractable text in opening pages]\n'
        text=text[:30000]
        text=f'Calibre ID: {book_id}\nCurrent title: {title}\nSource: {path}\n\n{text}\n'
    (OUT/f'{book_id}.txt').write_text(text,encoding='utf-8')
    print(book_id, len(text))
db.close()
