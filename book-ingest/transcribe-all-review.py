#!/usr/bin/env python3
from __future__ import annotations
import csv, glob, html, re, sqlite3, subprocess, tempfile, zipfile
from pathlib import Path

BACKUP=Path('/mnt/raid/media/library.bak-20260913T015442Z')
OUT=Path('/opt/media-server/book-ingest/audit/review-transcriptions')
OUT.mkdir(parents=True,exist_ok=True)
manual=Path('/opt/media-server/book-ingest/audit/manual-review.csv')
ids=[int(x['calibre_id']) for x in csv.DictReader(manual.open())]
db=sqlite3.connect(BACKUP/'metadata.db')

def clean_markup(s):
 s=re.sub(r'(?is)<style[^>]*>.*?</style>|<script[^>]*>.*?</script>',' ',s)
 s=html.unescape(re.sub(r'(?s)<[^>]+>','\n',s))
 s='\n'.join(line.strip() for line in s.splitlines())
 return re.sub(r'\n{4,}','\n\n',s).strip()

def ocr_images(paths):
 chunks=[]
 for p in paths[:6]:
  try:
   r=subprocess.run(['tesseract',str(p),'stdout'],capture_output=True,text=True,timeout=90,check=False)
   if r.stdout.strip(): chunks.append(r.stdout)
  except subprocess.TimeoutExpired: pass
 return '\n\n'.join(chunks)

for n,book_id in enumerate(ids,1):
 row=db.execute("SELECT b.title,b.path,d.name,lower(d.format) FROM books b LEFT JOIN data d ON d.book=b.id WHERE b.id=? ORDER BY CASE lower(d.format) WHEN 'pdf' THEN 0 WHEN 'epub' THEN 1 WHEN 'mobi' THEN 2 ELSE 9 END LIMIT 1",(book_id,)).fetchone()
 if not row or not row[2]: text='[NO DOCUMENT FORMAT]'
 else:
  title,rel,name,fmt=row; path=BACKUP/rel/f'{name}.{fmt}'
  text=''
  if fmt=='pdf':
   r=subprocess.run(['pdftotext','-layout','-f','1','-l','4',str(path),'-'],capture_output=True,text=True,timeout=120,check=False); text=r.stdout
   if len(text.strip())<100:
    with tempfile.TemporaryDirectory() as td:
     subprocess.run(['pdftoppm','-f','1','-l','4','-jpeg','-r','150',str(path),str(Path(td)/'page')],capture_output=True,timeout=180,check=False)
     text=ocr_images(sorted(Path(td).glob('page-*.jpg')))
  elif fmt in {'epub','kepub'}:
   try:
    with tempfile.TemporaryDirectory() as td:
     td=Path(td)
     with zipfile.ZipFile(path) as z: z.extractall(td)
     htmls=[]
     for p in td.rglob('*'):
      if p.suffix.lower() in {'.html','.htm','.xhtml'}:
       try: htmls.append((p,clean_markup(p.read_text(encoding='utf-8',errors='replace'))))
       except OSError: pass
     text='\n\n'.join(x[1] for x in htmls)[:40000]
     if len(text.strip())<300 or text.count('\n')<5:
      refs=[]
      for p,_ in htmls[:3]:
       raw=p.read_text(encoding='utf-8',errors='replace')
       for src in re.findall(r'(?i)(?:src|href)=["\']([^"\']+\.(?:png|jpe?g))["\']',raw):
        q=(p.parent/src).resolve()
        if q.exists() and q not in refs: refs.append(q)
      if not refs: refs=sorted([p for p in td.rglob('*') if p.suffix.lower() in {'.png','.jpg','.jpeg'}])
      ocr=ocr_images(refs)
      if ocr.strip(): text=ocr+'\n\n'+text
   except (OSError,zipfile.BadZipFile): pass
  else:
   with tempfile.TemporaryDirectory() as td:
    target=Path(td)/'book.txt'; subprocess.run(['ebook-convert',str(path),str(target),'--txt-output-formatting','plain'],capture_output=True,text=True,timeout=300,check=False)
    if target.exists(): text=target.read_text(encoding='utf-8',errors='replace')[:40000]
  if not text.strip(): text='[NO EXTRACTABLE TEXT]'
  text=f'Calibre ID: {book_id}\nCurrent title: {title}\nSource: {path}\n\n{text[:40000]}'
 (OUT/f'{book_id}.txt').write_text(text,encoding='utf-8')
 if n%10==0: print(n,'/',len(ids),flush=True)
db.close()
