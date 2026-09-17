#!/usr/bin/env python3
import concurrent.futures,csv,re,sqlite3,subprocess
from pathlib import Path
ROOT=Path('/mnt/raid/media/library');OUT=Path('/opt/media-server/book-ingest/audit/cover-audit.csv')
db=sqlite3.connect(ROOT/'metadata.db');rows=db.execute('select id,title,path from books order by id').fetchall();db.close()
def one(row):
 bid,title,rel=row;p=ROOT/rel/'cover.jpg'
 if not p.exists():return {'id':bid,'title':title,'cover':str(p),'status':'missing','ocr':''}
 try:r=subprocess.run(['tesseract',str(p),'stdout'],capture_output=True,text=True,timeout=90,check=False);text=' '.join(r.stdout.split())
 except subprocess.TimeoutExpired:text=''
 low=text.lower();hexed=bool(re.search(r'\b[0-9a-f]{24,}\b',low));bad=hexed or 'image not available' in low or low.strip() in {'unknown','untitled'}
 title_words={x for x in re.findall(r'[a-z0-9]+',title.lower()) if len(x)>2};ocr_words=set(re.findall(r'[a-z0-9]+',low));overlap=len(title_words&ocr_words)/len(title_words) if title_words else 0
 status='bad-placeholder' if bad else 'title-agrees' if overlap>=.35 else 'review'
 return {'id':bid,'title':title,'cover':str(p),'status':status,'overlap':f'{overlap:.2f}','ocr':text[:1000]}
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:out=list(ex.map(one,rows))
with OUT.open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
from collections import Counter
print(Counter(x['status'] for x in out));print(OUT)
for x in out:
 if x['status']=='bad-placeholder':print(x['id'],x['title'],'OCR=',x['ocr'][:100])
