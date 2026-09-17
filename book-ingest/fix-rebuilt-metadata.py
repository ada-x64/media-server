#!/usr/bin/env python3
import subprocess

LIB='/mnt/raid/media/library'
UPDATES={
 50:("Why the Great Philosophers Aren't That Great","Toby Svoboda"),
 51:("A Summary of Non-Philosophy","François Laruelle"),
 52:("Hermeneutics","Theodore George"),
 53:("The Heart Sutra: Unpacking a Path to Freedom","Andy Cohen & Carl Jerome"),
 55:("The End Times of Philosophy","François Laruelle"),
 56:("Phenomenology","David Woodruff Smith"),
 57:("The Empire Strikes Back: A Posttranssexual Manifesto","Sandy Stone"),
 59:("Official KU Academic Record","Connor Hulett"),
 60:("How to Talk to Strangers on the Internet","Unknown"),
 61:("Graphics Incognito","Mark Owens"),
 62:("Tao Te Ching","Lao-Tzu & J. H. McDonald"),
 63:("The Philosopher's Use of Analogy","Margaret MacDonald"),
 64:("The Death of a Technical Skill","John J. Horton & Prasanna Tambe"),
 65:("Graph Rewriting: Applications of Graph Rewriting and the Graph Rewriting Calculus","Jan Lehmann"),
 66:("Applied Logic, Lecture 9: Analytic Tableaux vs. Refinement Logic","Unknown"),
 67:("A Principled Approach to Operating System Construction in Haskell","Thomas Hallgren & Mark P. Jones & Rebekah Leslie & Andrew Tolmach"),
 68:("Heidegger and Carnap on the Overcoming of Metaphysics","Unknown"),
 69:("ZeroTier Secure Sessions Protocol","Monica Moniot & Adam Ierymenko"),
 70:("Three Pillars of Phenomenology: Husserl, Heidegger and Merleau-Ponty","Erdem Erciyes"),
 71:("The Diner's Defence: Producers, Consumers, and the Benefits of Existence","Abelard Podgorski"),
 73:("How Do Committees Invent?","Melvin E. Conway"),
 74:("An Answer to the Question: What Is Enlightenment?","Immanuel Kant & Ted Humphrey"),
 75:("What Is Enlightenment?","Immanuel Kant"),
 76:("Minds and Machines","Hilary Putnam"),
 77:("Review of Pilgrimages/Peregrinajes: Theorizing Coalition against Multiple Oppressions","Paula M. L. Moya"),
 85:("The Man Without Content","Giorgio Agamben"),
 112:("Kwan Um Chanting Book","Kwan Um School of Zen"),
 161:("Beyond the Limits of Thought","Graham Priest"),
 162:("The True Life: A Plea for Corrupting the Young","Alain Badiou & Susan Spitzer"),
 165:("Last Writings: Nothingness and the Religious Worldview","Nishida Kitaro & David A. Dilworth"),
 166:("Moral Luck: Philosophical Papers 1973–1980","Bernard Williams"),
 167:("Moral Luck: Philosophical Papers 1973–1980","Bernard Williams"),
 169:("The Affect Theory Reader","Melissa Gregg & Gregory J. Seigworth"),
 174:("Waiting for God","Simone Weil"),
 175:("Haskell Programming from First Principles","Christopher Allen & Julie Moronuki"),
}
for book_id,(title,authors) in UPDATES.items():
    cmd=['calibredb','set_metadata','--library-path',LIB,str(book_id),'--field','title:'+title,'--field','authors:'+authors]
    subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL)
print(f'updated {len(UPDATES)} records')
