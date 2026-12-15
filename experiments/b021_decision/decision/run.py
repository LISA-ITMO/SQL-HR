"""Evidence pointers and decision by constrained llama.cpp inference."""
import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "pipeline"))
from retrieve import fuse

FIELDS = {
    "ML-2.1": dict(task="Названа конкретная задача машинного обучения",
                   applied="Метод действительно применили к задаче",
                   selected="Сам кандидат участвовал в выборе метода",
                   trained="Сам кандидат обучил или применил метод"),
    "ML-2.2": dict(prep="Кандидат выполнил предобработку данных",
                   features="Кандидат создал, изменил или отобрал признаки"),
    "ML-2.3": dict(choice="Кандидат выбрал метрику для модели",
                   evaluation="Кандидат измерил качество на тесте или кросс-валидации",
                   balance="Указано распределение классов или тип задачи",
                   adjustment="Кандидат явно учёл дисбаланс в решении"),
    "BD-2.1": dict(condition="Названо проверяемое требование к данным",
                   checked="Кандидат лично проверил или обеспечил выполнение требования"),
}
RULES = {
    "ML-2.1": "Нужны задача, применение метода, личное участие и в выборе, и в применении того же метода. Применение командой подтверждает только применение. Обучение не доказывает выбор.",
    "ML-2.2": "Нужны личная предобработка и работа с признаками на тех же данных.",
    "ML-2.3": "Нужны личный выбор метрики и измерение той же метрики на тесте или кросс-валидации. При дисбалансе нужен его явный учёт. При неизвестном балансе полное подтверждение невозможно. При регрессии или сбалансированных классах учёт не нужен.",
    "BD-2.1": "Нужны проверяемое требование к данным и личная проверка этого условия.",
}
STATES = ["INSUFFICIENT", "PARTIAL", "SUPPORTED"]

def segments(docs):
    rows = []
    for doc, text in docs.items():
        for m in re.finditer(r"\S[^\n]*?(?=[.!?…](?:\s|$)|\n|$)[.!?…]?", text):
            quote = m[0].rstrip()
            rows.append(dict(id=f"E{len(rows)+1}", document=doc, start=m.start(),
                             end=m.start()+len(quote), quote=quote))
    return rows

class API:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.trace = []

    def choose(self, question, count):
        assert 1 <= count <= 10
        grammar = "root ::= " + " | ".join(json.dumps(str(i)) for i in range(count))
        body = dict(messages=[dict(role="user", content=question)], temperature=0,
                    max_tokens=1, grammar=grammar, cache_prompt=True, seed=42)
        req = Request(self.base+"/v1/chat/completions", json.dumps(body).encode(),
                      {"Content-Type":"application/json"})
        with urlopen(req, timeout=180) as r:
            data = json.load(r)
        if data.get("truncated") or data["choices"][0].get("truncated"):
            raise ValueError("Context was truncated. Increase server context size.")
        answer = data["choices"][0]["message"]["content"]
        if answer not in [str(i) for i in range(count)]:
            raise ValueError(repr(answer))
        self.trace.append(dict(prompt=question, answer=answer, usage=data.get("usage")))
        return int(answer)

def evaluate(docs, req, api, *, story=False):
    candidates = segments(docs)
    fields = FIELDS[req]
    if len(candidates) > 9:
        ranks = fuse(" ".join(fields.values()), [r["quote"] for r in candidates])
        candidates = [candidates[i] for i,score in sorted(ranks[:9]) if score > 0]
    options = "\n".join(f"{i} [{r['document']}] {r['quote']}" for i,r in enumerate(candidates,1))
    prefix = ("Выбери номер фразы, прямо подтверждающей утверждение. Ответ 0, если доказательства нет. "
              "План, отрицание и знание не доказывают выполнение. Действия команды не считай личными.\n"
              +options+"\nУтверждение — ")
    pointers = {}
    for key,claim in fields.items():
        n = api.choose(prefix+claim+". Только цифра.", len(candidates)+1) if candidates else 0
        pointers[key] = candidates[n-1]["id"] if n else None
    # Preserve potential counterevidence even when it supports no positive claim.
    extra = {}
    for key,claim in dict(other="Метод выбрал только другой человек",
                          score="Сообщено числовое значение метрики").items() if req=="ML-2.1" else []:
        for doc in docs:
            local = [r for r in candidates if r["document"]==doc]
            if local:
                n = api.choose(prefix+claim+f" в документе {doc}. Только цифра.",len(candidates)+1)
                if n and candidates[n-1] in local:
                    extra[key+"_"+doc] = candidates[n-1]["id"]
    used = set(pointers.values()) | set(extra.values())
    evidence = [r for r in candidates if r["id"] in used]
    for r in evidence:
        if docs[r["document"]][r["start"]:r["end"]] != r["quote"]:
            raise ValueError("Invalid source offsets")
    state = conflict = 0
    if evidence:
        context = "\n".join(f"{r['id']} [{r['document']}] {r['quote']}" for r in evidence)
        common = ("Оцени свидетельства по правилу. "+RULES[req]+
                  " Разные проекты, методы и независимые запуски нельзя объединять. "
                  "Намерение, отрицание и знание не подтверждают действие. "+
                  ("Если не сказано обратное, это одно событие." if story else "Связь событий должна быть обоснована.")+
                  "\n"+context+"\n")
        state = api.choose(common+"Какие условия выполнены? 0 ни одного, 1 часть, 2 все. Ответь цифрой.",3)
        conflict = api.choose(common+"Есть ли два взаимоисключающих утверждения об одном событии? 0 нет, 1 да, но оценка не меняется, 2 да, меняют оценку. Ответь цифрой.",3)
    return dict(requirement_id=req,fields=pointers,additional=extra,evidence=evidence,
                state=STATES[state],conflict=bool(conflict),defer=conflict==2)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--api",default="http://127.0.0.1:18841")
    p.add_argument("--input",type=Path)
    p.add_argument("--out",type=Path,required=True)
    args = p.parse_args()
    api = API(args.api)
    if args.input:
        docs = json.loads(args.input.read_text(encoding="utf-8-sig"))
        items = [("profile",docs,k) for k in FIELDS]
    else:
        from cases import CASES
        items = [(c["id"],dict(cv=c["cv"],form=c["application"]),c["requirement_id"]) for c in CASES]
    start = time.monotonic()
    with args.out.open("x",encoding="utf8") as out:
        for ident,docs,req in items:
            api.trace.clear()
            row = evaluate(docs,req,api,story=not args.input)
            row.update(id=ident,trace=api.trace)
            print(json.dumps(row,ensure_ascii=False),file=out,flush=True)
            print(ident,req,row["state"],row["conflict"],row["defer"],round(time.monotonic()-start,1),flush=True)

if __name__=="__main__":
    main()
