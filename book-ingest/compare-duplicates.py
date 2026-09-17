#!/usr/bin/env python3
from __future__ import annotations
import hashlib,json,re,sqlite3,subprocess,zipfile
from pathlib import Path

ROOT=Path('/mnt/raid/media/library')
DB=ROOT/'metadata.db'
OUT=Path('/opt/media-server/book-ingest/audit/duplicate-quality.json')

def run(cmd,timeout=120):
 try:return subprocess.run(cmd,capture_output=True,text=True,timeout=timeout,check=False)
 except subprocess.TimeoutExpired:return None

def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
 return h.hexdigest()

def pdf_metrics(path):
 r=run(['pdfinfo',str(path)],30); info=r.stdout if r else ''
 pages=int(m.group(1)) if (m:=re.search(r'^Pages:\s*(\d+)',info,re.M|re.I)) else None
 text=''; sample_pages=min(pages or 10,20)
 r=run(['pdftotext','-f','1','-l',str(sample_pages),str(path),'-'],120)
 if r and r.returncode==0:text=r.stdout
 images=None
 r=run(['pdfimages','-list',str(path)],120)
 if r and r.returncode==0:
  images=sum(1 for line in r.stdout.splitlines() if re.match(r'^\s*\d+\s+\d+\s+',line))
 return {'pages':pages,'sample_pages':sample_pages,'sample_text_chars':len(re.sub(r'\s+','',text)),'images':images,'pdfinfo_ok':bool(info)}

def epub_metrics(path):
 text_chars=images=html_files=0
 try:
  with zipfile.ZipFile(path) as z:
   for i in z.infolist():
    low=i.filename.lower()
    if low.endswith(('.html','.htm','.xhtml')):
     html_files+=1
     raw=z.read(i)[:5_000_000].decode('utf-8','replace')
     text=re.sub(r'(?s)<[^>]+>',' ',raw)
     text_chars+=len(re.sub(r'\s+','',text))
    elif low.endswith(('.png','.jpg','.jpeg','.gif','.webp')):images+=1
  return {'html_files':html_files,'text_chars':text_chars,'images':images,'zip_ok':True}
 except (OSError,zipfile.BadZipFile):return {'zip_ok':False}

db=sqlite3.connect(DB);db.row_factory=sqlite3.Row
groups=db.execute("SELECT lower(title) title_key,lower(author_sort) author_key,group_concat(id) ids FROM books GROUP BY lower(title),lower(author_sort) HAVING count(*)>1 ORDER BY title_key").fetchall()
report=[]
for group in groups:
 ids=[int(x) for x in group['ids'].split(',')]; entries=[]
 for bid in ids:
  b=db.execute('SELECT title,author_sort,path FROM books WHERE id=?',(bid,)).fetchone()
  formats=[]
  for d in db.execute('SELECT name,lower(format) format FROM data WHERE book=? ORDER BY format',(bid,)):
   path=ROOT/b['path']/f"{d['name']}.{d['format']}"
   item={'format':d['format'],'path':str(path),'size':path.stat().st_size,'sha256':sha(path)}
   if d['format']=='pdf':item.update(pdf_metrics(path))
   elif d['format'] in {'epub','kepub'}:item.update(epub_metrics(path))
   formats.append(item)
  entries.append({'id':bid,'title':b['title'],'author_sort':b['author_sort'],'formats':formats})
 report.append({'title':entries[0]['title'],'ids':ids,'entries':entries})
db.close();OUT.write_text(json.dumps(report,indent=2),encoding='utf-8')
print(OUT)
for g in report:
 print(f"\n{g['title']} IDs {g['ids']}")
 for e in g['entries']:
  for f in e['formats']:
   bits=[f"ID {e['id']}",f['format'].upper(),f"{f['size']/1048576:.1f} MiB",f"sha={f['sha256'][:12]}"]
   if f['format']=='pdf':bits += [f"pages={f.get('pages')}",f"text20={f.get('sample_text_chars')}",f"images={f.get('images')}"]
   if f['format']=='epub':bits += [f"html={f.get('html_files')}",f"text={f.get('text_chars')}",f"images={f.get('images')}"]
   print(' | '.join(bits))
