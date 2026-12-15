"""Evidence graph over all applications. Retain only match reasons, no quoted spans."""
import re
from collections import defaultdict, Counter
from itertools import combinations
import unicodedata

def norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).casefold().replace("ё","е")


def latin(s):
    table = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
                     "a b v g d e zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya".split()))
    return "".join(table.get(c,c) for c in norm(s)).replace("_","")




REPO=re.compile(r"(?<![\w.-])((?:github\.com|gitlab\.[a-z0-9.-]+|bitbucket\.org)/[\w.-]+/[\w.-]+)")
TITLE=re.compile(r"(?:проект[аеу]?|project|хакатон[ае]?|hackathon|приложение|сервис)\s*[:—-]?\s*[«\"“]([^»\"”\n]{4,90})[»\"”]")
EXCLUDE={"main","master","repositories","projects","readme","issues","settings","stars","followers","profile"}


def repositories(value):
    out=set()
    for path in REPO.findall(norm(value)):
        path=path.rstrip(".").removesuffix(".git")
        if path.split("/")[-1] not in EXCLUDE and path.split("/")[1] not in {"topics","orgs","users","features","marketplace","search"}:
            out.add(path)
    return out


def phrases(s,n):
    words=re.findall(r"[a-zа-я0-9]{2,}",norm(s))
    return {tuple(words[i:i+n]) for i in range(len(words)-n+1)}


class Graph:
    def __init__(self):
        self.parent={}
        self.index=defaultdict(set)
        self.edges=defaultdict(set)
        self.weak=defaultdict(set)
        self.docs={}
        self.seen=set()

    def find(self,a):
        self.parent.setdefault(a,a)
        while a!=self.parent[a]:
            self.parent[a]=self.parent[self.parent[a]]
            a=self.parent[a]
        return a

    def link(self,a,b,kind):
        if a==b:
            return
        self.edges[tuple(sorted((a,b)))].add(kind)
        u,v=self.find(a),self.find(b)
        self.parent[max(u,v)]=min(u,v)

    def put(self,a,kind,value):
        self.find(a)
        if value:
            self.index[kind,value].add(a)

    def identity(self,a,row):
        self.put(a,"name"," ".join(sorted(re.findall(r"[а-яa-z]{2,}",norm(row["name"])))) if len(str(row["name"]).split())>=2 else "")
        mail=norm(row["email"]).strip()
        phone=re.sub(r"\D","",str(row["phone"] or ""))
        tg=norm(row["handle"]).strip().rstrip("/").split("/")[-1].lstrip("@")
        if "@" in mail:
            self.put(a,"email",mail)
        if len(phone)>=10:
            self.put(a,"phone",phone[-10:])
        if re.fullmatch(r"[a-z][a-z0-9_]{4,}",tg):
            self.put(a,"handle",tg)

    def content(self,a,s,kind):
        for repo in repositories(s):
            self.put(a,"repository",repo)
        for t in TITLE.findall(norm(s)):
            key=" ".join(re.findall(r"\w+",t))
            if len(key)>=6:
                self.put(a,"project_title",key)
        for title in re.findall(r"[«“\"]([^»”\"\n]{9,90})[»”\"]",norm(s)):
            key=" ".join(re.findall(r"\w+",title))
            if len(key.split())>=2:
                self.put(a,"quoted_title",key)
        # Repeated, uncommon exact passages, including matches between CV and form.
        for gram in phrases(s,9):
            self.put(a,"passage",gram)
        if kind=="cv":
            grams=phrases(s,5)
            if len(grams)>=15:
                self.docs[a,len(self.docs)]=grams

    def finish(self):
        for (kind,_),owners in self.index.items():
            if kind=="passage" and len(owners)>4:
                continue
            for a,b in combinations(sorted(owners),2):
                if kind=="quoted_title":
                    self.weak[a].add(b)
                    self.weak[b].add(a)
                self.link(a,b,kind)
        for ((a,_),x),((b,_),y) in combinations(self.docs.items(),2):
            if a!=b and len(x&y)>=.65*min(len(x),len(y)):
                self.link(a,b,"near_document")
        return Counter(tag for tags in self.edges.values() for tag in tags)
