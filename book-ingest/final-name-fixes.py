#!/usr/bin/env python3
import sqlite3,subprocess
LIB='/mnt/raid/media/library'
updates={
 19:("Valve Handbook for New Employees","Valve"),
 22:("Graph Rewriting: Applications of Graph Rewriting and the Graph Rewriting Calculus","Jan Lehmann"),
 25:("What Is Enlightenment?","Immanuel Kant"),
 26:("A Principled Approach to Operating System Construction in Haskell","Thomas Hallgren & Mark P. Jones & Rebekah Leslie & Andrew Tolmach"),
 40:("Conflict-free Replicated Data Types","Nuno Preguiça & Carlos Baquero & Marc Shapiro"),
 62:("Tao Te Ching","Lao-Tzu & J. H. McDonald"),
 89:("Tao Te Ching","Lao-Tzu & J. H. McDonald"),
 53:("The Heart Sutra: Unpacking a Path to Freedom","Andy Cohen & Carl Jerome"),
 105:("The Heart Sutra: Unpacking a Path to Freedom","Andy Cohen & Carl Jerome"),
 3:("What Is Enlightenment?","Immanuel Kant"),
 75:("What Is Enlightenment?","Immanuel Kant"),
 37:("Why the Great Philosophers Aren't That Great","Toby Svoboda"),
 50:("Why the Great Philosophers Aren't That Great","Toby Svoboda"),
 58:("Conflict-free Replicated Data Types","Nuno Preguiça & Carlos Baquero & Marc Shapiro"),
 65:("Graph Rewriting: Applications of Graph Rewriting and the Graph Rewriting Calculus","Jan Lehmann"),
 67:("A Principled Approach to Operating System Construction in Haskell","Thomas Hallgren & Mark P. Jones & Rebekah Leslie & Andrew Tolmach"),
 154:("Landscapes of Fear","Yi-Fu Tuan"),
}
for bid,(title,authors) in updates.items():
 cmd=['calibredb','set_metadata','--library-path',LIB,str(bid),'--field','title:'+title,'--field','authors:'+authors]
 if bid==154:cmd += ['--field','identifiers:isbn:9780816684595']
 subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL)
# The Valve handbook is a book rather than an article.
db=sqlite3.connect(LIB+'/metadata.db');tags=[x[0] for x in db.execute('select t.name from tags t join books_tags_link l on l.tag=t.id where l.book=19') if x[0].casefold() not in {'book','article'}];db.close();tags.append('book')
subprocess.run(['calibredb','set_metadata','--library-path',LIB,'19','--field','tags:'+','.join(tags)],check=True,stdout=subprocess.DEVNULL)
print('manual fixes applied',len(updates))
