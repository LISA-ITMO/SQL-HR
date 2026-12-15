"""Select evidence groups, then evaluate the selected text with the direct prompts."""
import json
import sys
from pathlib import Path
from run import API, FIELDS, RULES, STATES, segments, fuse
from direct import STATE
from cases import CASES

SELECT = """Выбери документы, содержащие сведения о задаче, действиях, ограничениях или результате по теме. Учитывай также противоположные утверждения. Ответь только цифрой.
0 — ничего подходящего
1 — только резюме
2 — только анкета
3 — оба источника
Тема — базы данных
Резюме — Оптимизировал запросы SQL
Анкета — Работал с таблицами PostgreSQL
Ответ 3
Тема — базы данных
Резюме — Администрировал сервер MySQL
Анкета — Преподавал английский
Ответ 1
Тема — базы данных
Резюме — Водитель
Анкета — Фотограф
Ответ 0
"""
TOPIC={"ML-2.1":"машинное обучение, задача, выбор или применение модели",
       "ML-2.2":"обработка данных или признаки",
       "ML-2.3":"метрики, оценка модели или баланс классов",
       "BD-2.1":"качество данных, проверки или разделение выборок"}

def select(docs,req,api):
    rows = segments(docs)
    blocks = {k:[] for k in ("cv","form")}
    for r in rows:
        blocks[r["document"]].append(r)
    for k, group in blocks.items():
        if len(group)>4:
            order=fuse(TOPIC[req]+" "+" ".join(FIELDS[req].values()),[r["quote"] for r in group])
            blocks[k]=[group[i] for i,s in sorted(order[:4]) if s>0]
    content={k:"\n".join(r["quote"] for r in g) for k,g in blocks.items()}
    if not any(content.values()):
        return []
    choice=api.choose(SELECT+f"Тема — {TOPIC[req]}\nРезюме — {content['cv']}\nАнкета — {content['form']}\nОтвет",4)
    return [r for i,k in enumerate(("cv","form")) if choice & (1<<i) for r in blocks[k]]

def process(items,api):
    results=[]
    for ident,req,docs in items:
        api.trace.clear()
        evidence=select(docs,req,api)
        for e in evidence:
            if e["quote"]!=docs[e["document"]][e["start"]:e["end"]]:
                raise ValueError("Invalid source offsets")
        results.append(dict(id=ident,requirement_id=req,evidence=evidence,trace=list(api.trace),
                            fields={},additional={e["id"]:e["id"] for e in evidence},
                            state="INSUFFICIENT",conflict=False,defer=False))
        print(ident,len(evidence),flush=True)
    for task in (STATE, "Проверка противоречий. Разные события и отсутствие деталей совместимы. "):
        for row in results:
            if not row["evidence"]:
                continue
            context="\n".join(("Резюме" if e["document"]=="cv" else "Анкета")+" — "+e["quote"] for e in row["evidence"])
            prompt=task+"Условия оценки. "+RULES[row["requirement_id"]]+"\n"+context+"\nОтвет одной цифрой"
            if task!=STATE:
                prompt=task+context+"\nИсточники прямо исключают друг друга по одному факту? 1 = да, 0 = нет. Ответ"
            n=api.choose(prompt,3 if task==STATE else 2)
            row["trace"].append(api.trace[-1])
            if task==STATE:
                row["state"]=STATES[n]
            else:
                defer=False
                if n:
                    defer=bool(api.choose(context+"\nМеняет ли противоречие оценку по правилу «"+RULES[row["requirement_id"]]+"»? 1 = да, 0 = нет. Ответ",2))
                    row["trace"].append(api.trace[-1])
                row.update(conflict=bool(n),defer=defer)
    for row in results:
        ev=row["evidence"]
        options="\n".join(f"{i} — {r['quote']}" for i,r in enumerate(ev,1))
        prefix=("Найди доказательство. Если его нет, выбери 0. Пример. 1 — Я создал сайт. 2 — Я купил дом. "
                "Купил дом → 2. Продал дом → 0. Создал сайт → 1.\n"+options+"\n")
        for key,claim in FIELDS[row["requirement_id"]].items():
            idx=api.choose(prefix+claim+" →",len(ev)+1) if ev else 0
            if ev:
                row["trace"].append(api.trace[-1])
            row["fields"][key]=ev[idx-1]["id"] if idx else None
    return results

if __name__=="__main__":
    api=API("http://127.0.0.1:18841")
    if len(sys.argv)>2:
        docs=json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig"))
        items=[("profile",req,docs) for req in RULES]
    else:
        items=[(c["id"],c["requirement_id"],dict(cv=c["cv"],form=c["application"])) for c in sorted(CASES,key=lambda x:x["requirement_id"])]
    with Path(sys.argv[1]).open("x",encoding="utf8") as out:
        for row in process(items,api):
            print(json.dumps(row,ensure_ascii=False),file=out)
