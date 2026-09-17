#!/usr/bin/env python3
"""Reconcile Calibre into Zotero without modifying existing Zotero metadata."""
from __future__ import annotations
import argparse,json,mimetypes,re,socket,sqlite3,subprocess,urllib.parse,urllib.request,urllib.error
from collections import defaultdict
from datetime import datetime,timezone
from difflib import SequenceMatcher
from pathlib import Path

LIB=Path('/mnt/raid/media/library'); DB=LIB/'metadata.db'
ENV=Path('/opt/media-server/book-ingest/zotero.env')
AUDIT=Path('/opt/media-server/book-ingest/audit')
BISAC_AUTHORITY=Path('/opt/media-server/book-ingest/data/bisac_subject_headings.json')
BISAC_TAG_RE=re.compile(r'^BISAC ([A-Z]{3}\d{6})(?:\s+—.*)?$')

def env():
 out={}
 for raw in ENV.read_text().splitlines():
  line=raw.strip()
  if line and not line.startswith('#') and '=' in line:
   k,v=line.split('=',1);out[k.strip()]=v.strip().strip('"').strip("'")
 return out

def norm(s): return re.sub(r'[^a-z0-9]+',' ',(s or '').lower()).strip()
def sim(a,b): return SequenceMatcher(None,norm(a),norm(b)).ratio() if norm(a) and norm(b) else 0
def isbns(s): return {re.sub(r'[^0-9Xx]','',x).upper() for x in re.findall(r'(?:97[89][0-9 -]{10,20}[0-9]|[0-9][0-9 -]{7,16}[0-9Xx])',s or '') if len(re.sub(r'[^0-9Xx]','',x)) in (10,13)}
def doi(s): return re.sub(r'^https?://(?:dx\.)?doi\.org/','',(s or '').strip().lower()).rstrip(' .;,)')
def canonical_tags(tags):
 labels={s['code']:s['label'] for c in json.loads(BISAC_AUTHORITY.read_text())['categories'] for s in c['subjects']}
 out=[]
 for tag in tags:
  match=BISAC_TAG_RE.match(tag)
  value=f"BISAC {match.group(1)} — {labels[match.group(1)]}" if match and match.group(1) in labels else tag
  if value and value.casefold() not in {x.casefold() for x in out}:out.append(value)
 return out
def api(method,url,key,data=None):
 req=urllib.request.Request(url,method=method,headers={'Zotero-API-Key':key,'Zotero-API-Version':'3','Content-Type':'application/json'},data=json.dumps(data).encode() if data is not None else None)
 with urllib.request.urlopen(req,timeout=90) as r:return json.load(r) if r.length != 0 else {}
def post_batches(url,key,objects,log,kind):
 created={}
 for start in range(0,len(objects),50):
  batch=objects[start:start+50]; response=api('POST',url,key,batch)
  for local_index,item in response.get('successful',{}).items():
   global_index=start+int(local_index); created[global_index]=item
   log.append({'action':'create '+kind,'key':item.get('key',''),'index':global_index})
  if response.get('failed'): raise RuntimeError(f'Zotero {kind} failures: {response["failed"]}')
 return created

def load_calibre():
 db=sqlite3.connect(DB);db.row_factory=sqlite3.Row;out=[]
 for b in db.execute('select id,title,path,pubdate from books order by id'):
  bid=b['id']; authors=[x[0] for x in db.execute('select a.name from authors a join books_authors_link l on l.author=a.id where l.book=? order by l.id',(bid,))]
  tags=[x[0] for x in db.execute('select t.name from tags t join books_tags_link l on l.tag=t.id where l.book=? order by t.name',(bid,))]
  ids={str(x[0]).lower():str(x[1]) for x in db.execute('select type,val from identifiers where book=?',(bid,))}
  pubs=[x[0] for x in db.execute('select p.name from publishers p join books_publishers_link l on l.publisher=p.id where l.book=?',(bid,))]
  comments=[x[0] for x in db.execute('select text from comments where book=?',(bid,))]
  formats=[]
  for d in db.execute('select name,lower(format) format from data where book=? order by format',(bid,)):
   host=LIB/b['path']/f"{d['name']}.{d['format']}"; formats.append({'host':str(host),'linked':'/media/library/'+str(host.relative_to(LIB)),'format':d['format']})
  low={x.casefold() for x in tags}; category='book' if 'book' in low else 'article'
  out.append({'id':bid,'title':b['title'],'authors':authors,'tags':tags,'identifiers':ids,'publisher':pubs[0] if pubs else '', 'abstract':comments[0] if comments else '', 'date':str(b['pubdate'] or '')[:10], 'category':category,'formats':formats,'path':b['path']})
 db.close();return out

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
 cfg=env();uid=cfg['ZOTERO_USER_ID'];key=cfg['ZOTERO_API_KEY'];baseurl=f'https://api.zotero.org/users/{uid}/items'
 snapshot=AUDIT/'zotero-pre-sync-api-items.json'
 all_items=json.loads(snapshot.read_text());tops=[];attachments=[]
 for x in all_items:
  d=x.get('data',{})
  if d.get('itemType')=='attachment':attachments.append(x)
  elif d.get('itemType')!='note' and not d.get('parentItem'):tops.append(x)
 by_title=defaultdict(list);by_doi=defaultdict(list);by_isbn=defaultdict(list)
 for x in tops:
  d=x['data'];by_title[norm(d.get('title',''))].append(x)
  if doi(d.get('DOI','')):by_doi[doi(d['DOI'])].append(x)
  for i in isbns(d.get('ISBN','')):by_isbn[i].append(x)
 existing_paths={(x['data'].get('parentItem',''),x['data'].get('path','')) for x in attachments if x['data'].get('path')}
 books=load_calibre();plan=[];new=[]
 for b in books:
  candidates=[];reason=''
  d=doi(b['identifiers'].get('doi',''))
  if d and by_doi[d]:candidates=by_doi[d];reason='doi'
  if not candidates:
   for i in isbns(b['identifiers'].get('isbn','')):
    valid=[x for x in by_isbn[i] if sim(b['title'],x['data'].get('title',''))>=.55]
    candidates.extend(valid)
   if candidates:reason='isbn+title'
  if not candidates and by_title[norm(b['title'])]:candidates=by_title[norm(b['title'])];reason='exact title'
  if not candidates:
   scored=[]
   for x in tops:
    ts=sim(b['title'],x['data'].get('title','')); za=' '.join((c.get('name') or c.get('lastName','')) for c in x['data'].get('creators',[])); aas=max((sim(a,za) for a in b['authors']),default=0)
    if ts>=.92 and aas>=.55:scored.append((ts+aas*.05,x))
   if scored:candidates=[max(scored,key=lambda z:z[0])[1]];reason='strong title+author'
  if candidates:
   if len(candidates)>1:candidates.sort(key=lambda x:sim(b['title'],x['data'].get('title','')),reverse=True)
   parent=candidates[0];pkey=parent['key'];status='existing'
  else:
   pkey='';status='new';new.append(b)
  plan.append({'book':b,'status':status,'parent_key':pkey,'reason':reason})
 summary={'calibre_records':len(books),'matched_existing':sum(x['status']=='existing' for x in plan),'new_zotero_items':len(new),'linked_attachments_to_add':sum(len(x['book']['formats']) for x in plan),'apply':args.apply}
 stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'); plan_path=AUDIT/f'zotero-sync-plan-{stamp}.json';plan_path.write_text(json.dumps({'summary':summary,'plan':plan},indent=2),encoding='utf-8');print(json.dumps(summary,indent=2));print(plan_path)
 if not args.apply:return
 log=[]; templates={}
 for typ in ('book','journalArticle'):
  templates[typ]=api('GET','https://api.zotero.org/items/new?'+urllib.parse.urlencode({'itemType':typ}),key)
 parents=[];new_plan_indices=[]
 for pi,p in enumerate(plan):
  if p['status']!='new':continue
  b=p['book'];typ='book' if b['category']=='book' else 'journalArticle';item=dict(templates[typ]);item['title']=b['title'];item['creators']=[{'creatorType':'author','name':a} for a in b['authors']];item['date']=b['date'];item['abstractNote']=re.sub(r'<[^>]+>',' ',b['abstract']);item['tags']=[{'tag':t} for t in canonical_tags(b['tags']) if t.casefold() not in {'book','article'}]
  if typ=='book':item['publisher']=b['publisher'];item['ISBN']=b['identifiers'].get('isbn','')
  else:item['DOI']=b['identifiers'].get('doi','');item['ISSN']=b['identifiers'].get('issn','')
  parents.append(item);new_plan_indices.append(pi)
 created=post_batches(baseurl,key,parents,log,'parent')
 for object_index,item in created.items():plan_index=new_plan_indices[object_index];plan[plan_index]['parent_key']=item['key']
 attachment_template=api('GET','https://api.zotero.org/items/new?'+urllib.parse.urlencode({'itemType':'attachment','linkMode':'linked_file'}),key)
 attach_objects=[]
 for p in plan:
  key_parent=p['parent_key']
  for f in p['book']['formats']:
   if (key_parent,f['linked']) in existing_paths:continue
   item=dict(attachment_template);item['parentItem']=key_parent;item['title']=Path(f['linked']).name;item['path']=f['linked'];item['contentType']=mimetypes.guess_type(f['linked'])[0] or 'application/octet-stream';attach_objects.append(item)
 post_batches(baseurl,key,attach_objects,log,'attachment')
 # One-way Zotero tag merge into Calibre for existing matches only.
 db=sqlite3.connect(DB)
 for p in plan:
  if p['status']!='existing':continue
  parent=next((x for x in tops if x['key']==p['parent_key']),None)
  if not parent:continue
  ztags=[x.get('tag','') for x in parent['data'].get('tags',[]) if x.get('tag')]
  merged=[]
  for t in [*p['book']['tags'],*ztags]:
   if t and t.casefold() not in {x.casefold() for x in merged}:merged.append(t)
  subprocess.run(['calibredb','set_metadata','--library-path',str(LIB),str(p['book']['id']),'--field','tags:'+','.join(merged)],check=True,stdout=subprocess.DEVNULL)
 db.close()
 log_path=AUDIT/f'zotero-sync-changes-{stamp}.json';log_path.write_text(json.dumps({'summary':summary,'changes':log,'plan':plan},indent=2),encoding='utf-8');print(log_path)

if __name__=='__main__':
 real=socket.getaddrinfo;socket.getaddrinfo=lambda h,p,family=0,type=0,proto=0,flags=0:real(h,p,socket.AF_INET,type,proto,flags)
 main()
