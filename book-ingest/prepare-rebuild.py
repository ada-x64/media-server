#!/usr/bin/env python3
from __future__ import annotations
import csv, importlib.util, json, re, shutil, socket, sqlite3, tempfile, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

BACKUP=Path('/mnt/raid/media/library.bak-20260913T015442Z')
STAGING=Path('/mnt/raid/media/library-rebuild-staging')
AUDIT=Path('/opt/media-server/book-ingest/audit')
SUPPORTED={'pdf','epub','mobi','azw','azw3','docx','rtf','txt','html','htmlz','fb2','cbz','cbr'}
SKIP_IDS={353,379,382,407}
MANUAL_BOOKS={231,277,295,321,324,326,328,330,336,340,341,343,346,374,386,393,399,413,418,421,447,457,497}
MANUAL_ARTICLES={300,322,361,370,384}

spec=importlib.util.spec_from_file_location('auditmod','/opt/media-server/book-ingest/audit-library.py'); audit=importlib.util.module_from_spec(spec); spec.loader.exec_module(audit)

def latest(pattern): return sorted(AUDIT.glob(pattern))[-1]
deep={int(x['calibre_id']):x for x in csv.DictReader(latest('library-deep-audit-*.csv').open())}
hand={int(x['calibre_id']):x for x in csv.DictReader((AUDIT/'hand-reviewed-first-pages.csv').open())}

# Read current Zotero items without ever logging the key.
creds=audit.env_file(Path('/opt/media-server/book-ingest/zotero.env')); audit.force_ipv4()
raw_zotero=audit.zotero_items(creds['ZOTERO_USER_ID'],creds['ZOTERO_API_KEY'])
zotero={x['key']:x['data'] for x in raw_zotero}

def category(book_id,tags):
 if book_id in MANUAL_BOOKS: return 'book'
 if book_id in MANUAL_ARTICLES: return 'article'
 if book_id in hand and hand[book_id]['category'] in {'book','article'}: return hand[book_id]['category']
 proposal=deep.get(book_id,{})
 if proposal.get('confidence') in {'high','medium'} and proposal.get('proposed_category') in {'book','article'}:
  return proposal['proposed_category']
 low={x.casefold() for x in tags}
 if 'book' in low and 'article' not in low: return 'book'
 if 'article' in low and 'book' not in low: return 'article'
 if 'book' in low: return 'book'
 return None

def placeholder(value):
 v=(value or '').strip()
 return not v or v.casefold() in {'unknown','untitled','sample'} or bool(re.fullmatch(r'[0-9a-f]{24,}(?:-.*)?',v,re.I))

def set_text(parent,tag,text,attrs=None):
 e=ET.SubElement(parent,tag,attrs or {}); e.text=text; return e

def curated_opf(source:Path, destination:Path, book_id:int, cat:str):
 with tempfile.NamedTemporaryFile(suffix='.opf') as tmp:
  import subprocess
  p=subprocess.run(['ebook-meta',str(source),'--to-opf',tmp.name],capture_output=True,text=True,timeout=120,check=False)
  if p.returncode: return False
  tree=ET.parse(tmp.name); root=tree.getroot()
 metadata=next((x for x in root.iter() if x.tag.endswith('metadata')),None)
 if metadata is None: return False
 ns_dc='{http://purl.org/dc/elements/1.1/}'; ns_opf='{http://www.idpf.org/2007/opf}'
 h=hand.get(book_id); d=deep.get(book_id,{}); z=zotero.get(d.get('zotero_key','')) if d.get('confidence')=='high' else None
 if h:
  title=h['verified_title']; authors=[x.strip() for x in h['verified_authors'].split(';') if x.strip()]
  identifiers=[x.strip() for x in h['identifier'].split(';') if x.strip()]
  tags=[]; publisher=''; date=''
 elif z:
  title=z.get('title',''); authors=[]
  for c in z.get('creators',[]):
   name=c.get('name') or ' '.join(filter(None,[c.get('firstName'),c.get('lastName')]))
   if name: authors.append(name)
  identifiers=[]
  if z.get('DOI'): identifiers.append('doi:'+z['DOI'])
  for isbn in audit.normalized_isbns(z.get('ISBN','')): identifiers.append('isbn:'+isbn)
  tags=[x.get('tag','') for x in z.get('tags',[]) if x.get('tag')]
  publisher=z.get('publisher',''); date=z.get('date','')
 else:
  return False
 for child in list(metadata):
  if child.tag.endswith(('title','creator','subject','identifier','publisher','date')):
   metadata.remove(child)
 set_text(metadata,ns_dc+'title',title)
 for author in authors or ['Unknown']:
  set_text(metadata,ns_dc+'creator',author,{ns_opf+'role':'aut'})
 if publisher: set_text(metadata,ns_dc+'publisher',publisher)
 if date: set_text(metadata,ns_dc+'date',date)
 seen=set()
 for identifier in identifiers:
  if ':' not in identifier: continue
  typ,val=identifier.split(':',1); key=(typ.casefold(),val)
  if key in seen: continue
  seen.add(key); set_text(metadata,ns_dc+'identifier',val,{ns_opf+'scheme':typ.upper()})
 for tag in [*tags,cat]:
  if tag and tag.casefold() not in {x.casefold() for x in tags if x!=tag}:
   set_text(metadata,ns_dc+'subject',tag)
 tree.write(destination,encoding='utf-8',xml_declaration=True)
 return True

if STAGING.exists(): shutil.rmtree(STAGING)
(STAGING/'books').mkdir(parents=True); (STAGING/'articles').mkdir(parents=True)
db=sqlite3.connect(BACKUP/'metadata.db'); db.row_factory=sqlite3.Row
manifest=[]
for b in db.execute('SELECT id,title,path FROM books ORDER BY id'):
 bid=b['id']
 tags=[x[0] for x in db.execute('SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag=t.id WHERE l.book=?',(bid,))]
 cat=category(bid,tags)
 formats=list(db.execute('SELECT name,lower(format) format FROM data WHERE book=? ORDER BY format',(bid,)))
 if bid in SKIP_IDS:
  manifest.append({'old_id':bid,'status':'skipped','reason':'no usable document or catalog artifact','title':b['title'],'category':cat or ''}); continue
 if not cat:
  manifest.append({'old_id':bid,'status':'needs-category','reason':'unresolved category','title':b['title'],'category':''}); continue
 copied=0
 for f in formats:
  if f['format'] not in SUPPORTED: continue
  source=BACKUP/b['path']/f"{f['name']}.{f['format']}"
  if not source.exists(): continue
  target_dir=STAGING/('books' if cat=='book' else 'articles')/str(bid)
  target_dir.mkdir(parents=True,exist_ok=True)
  target=target_dir/source.name
  shutil.copy2(source,target)
  sidecar=Path(str(target)+'.opf')
  curated=curated_opf(source,sidecar,bid,cat)
  copied+=1
  manifest.append({'old_id':bid,'status':'staged','reason':'curated metadata' if curated else 'embedded/identifier pipeline','title':b['title'],'category':cat,'source':str(source),'staged':str(target),'sidecar':str(sidecar) if curated else ''})
 if not copied: manifest.append({'old_id':bid,'status':'skipped','reason':'no supported format','title':b['title'],'category':cat})
db.close()
with (AUDIT/'rebuild-manifest.csv').open('w',newline='',encoding='utf-8') as f:
 fields=sorted({k for row in manifest for k in row}); w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(manifest)
summary={}
from collections import Counter
summary['statuses']=dict(Counter(x['status'] for x in manifest)); summary['categories']=dict(Counter(x.get('category','') for x in manifest if x['status']=='staged')); summary['staged_bytes']=sum(Path(x['staged']).stat().st_size for x in manifest if x['status']=='staged')
(AUDIT/'rebuild-manifest-summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,indent=2))
