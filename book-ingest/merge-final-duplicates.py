#!/usr/bin/env python3
import sqlite3,subprocess
from pathlib import Path
LIB=Path('/mnt/raid/media/library')
# keep_id: duplicate IDs. Any format absent from the keeper is copied first.
MERGES={
 26:[67],24:[51],160:[159],40:[58],114:[155],22:[65],149:[175],9:[72],141:[142],
 27:[73],152:[158],98:[99],96:[151,166],97:[173],62:[89],12:[64],17:[71],1:[55],
 53:[105],84:[85],82:[162],81:[172],32:[70],116:[170],176:[177],124:[168],37:[50],2:[69],
 3:[75],25:[74],
}
db=sqlite3.connect(LIB/'metadata.db')
removed=[]
for keep,dupes in MERGES.items():
 existing={x[0].lower() for x in db.execute('select format from data where book=?',(keep,))}
 for duplicate in dupes:
  rows=list(db.execute('select b.path,d.name,lower(d.format) from books b join data d on d.book=b.id where b.id=?',(duplicate,)))
  for rel,name,fmt in rows:
   if fmt in existing:continue
   path=LIB/rel/f'{name}.{fmt}'
   subprocess.run(['calibredb','add_format','--library-path',str(LIB),str(keep),str(path)],check=True,stdout=subprocess.DEVNULL)
   existing.add(fmt)
  removed.append(duplicate)
db.close()
subprocess.run(['calibredb','remove','--library-path',str(LIB),'--permanent',','.join(map(str,removed))],check=True)
# Keep distinct translations/editions under unambiguous titles.
fixes={
 3:("What Is Enlightenment? (1784)","Immanuel Kant",None),
 25:("An Answer to the Question: What Is Enlightenment?","Immanuel Kant & Ted Humphrey",None),
 138:("Black Skin, White Masks (Pluto Press edition)","Frantz Fanon & Homi K. Bhabha & Ziauddin Sardar","isbn:9780745328485"),
 139:("Black Skin, White Masks (Richard Philcox translation)","Frantz Fanon & Richard Philcox","isbn:9780802197693"),
}
for bid,(title,authors,identifiers) in fixes.items():
 cmd=['calibredb','set_metadata','--library-path',str(LIB),str(bid),'--field','title:'+title,'--field','authors:'+authors]
 if identifiers:cmd += ['--field','identifiers:'+identifiers]
 subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL)
print('removed duplicate records:',len(removed))
