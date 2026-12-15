"""Extract typed evidence per event, then verify it and compute B4."""
import json, sys, time, os, getpass, requests
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from jsonschema import validate
from run import HERE, FIELDS, RULES, segments
sys.path.insert(0,str(HERE.parent/'b4'))
from run_b4 import assess, load_json

RUBRIC=load_json(HERE.parent/'dasha-pr66/criteria.json')
EXTRACT="""Выбери цитаты для каждого действия в рамках одного события.
Каждый проект и независимый запуск выделяй отдельно.
Разные методы или метрики разделяй по объектам.
Сохраняй ссылки на каждое явно описанное действие.
Командное применение подтверждает только факт применения метода.
Личное обучение само по себе не доказывает выбор.
Учитывай отрицания, планы и чужие действия.
Отсутствующее основание обозначай пустым списком.
При конфликте укажи обе взаимоисключающие цитаты."""
VERIFY="""Проверь все поля предложенных событий по исходным цитатам и верни исправленные события.
Исправляй пропуски, ошибочные ссылки и смешение событий.
Каждое поле подтверждай только подходящими цитатами.
Для личного действия требуется явное авторство кандидата.
Противоречие требует несовместимых утверждений об одном событии.
Разные проекты и методы сами по себе совместимы.
Разногласие о числе не отменяет выбор метода.
Дисбаланс требует явного объяснения принятого решения.
При сомнении оставляй поле без подтверждения."""
def obj(**p):
    return dict(type="object",properties=p,required=list(p),additionalProperties=False)

def enum(items):
    return dict(type="string",enum=list(items))

def array(item):
    return dict(type="array",items=item)

def schema(req,ids):
    ref=array(enum(ids))
    event=obj(event={"type":["string","null"]},object={"type":["string","null"]},
              fields=obj(**{k:ref for k in FIELDS[req]}),
              balance_status=enum(["unknown","imbalanced","balanced","regression"]),
              dispute=enum(["none","material","incidental"]),conflicting_ids=ref)
    return obj(events=array(event))

def predict(model,prompt,payload,fmt,trace,key=None):
    if "???" in prompt or "�" in prompt or not any("а"<=c<="я" for c in prompt):
        raise ValueError("Corrupt prompt")
    body=dict(model=model,temperature=0,max_tokens=1600,
              response_format=dict(type="json_schema",json_schema=dict(name="events",strict=True,schema=fmt)),
              messages=[dict(role="system",content=prompt),dict(role="user",content=json.dumps(payload,ensure_ascii=False))])
    r=requests.post("https://api.proxyapi.ru/v1/chat/completions",headers={"Authorization":"Bearer "+(key or KEY)},
                    json=body,timeout=80,allow_redirects=False)
    r.raise_for_status()
    data=r.json()
    trace.append(dict(model=data.get("model"),usage=data.get("usage")))
    result=json.loads(data["choices"][0]["message"]["content"])
    validate(result,fmt)
    return result

def decide(req,ev,events):
    groups=[]
    for i,e in enumerate(events):
        f=e["fields"]
        conflict=len(set(e["conflicting_ids"]))>=2 and e["dispute"]!="none"
        material=conflict and e["dispute"]=="material"
        app={}
        if req=="ML-2.1":
            marks=[f["task"],f["applied"],(f["selected"]+f["trained"]) if f["selected"] and f["trained"] and e["object"] and not material else []]
        elif req=="ML-2.3":
            app["C3"]=({"balanced":False,"regression":False,"imbalanced":True}.get(e["balance_status"]) if f["balance"] else None)
            marks=[f["choice"],f["evaluation"],f["adjustment"]]
        else:
            marks=[f[k] for k in FIELDS[req]]
        facts=[]
        for j,ids in enumerate(marks,1):
            if ids:
                facts.append(dict(fact_id=f"F{i}_{j}",evidence_ids=sorted(set(ids)),project_id=f"G{i}",supported_criteria=[f"C{j}"],conflict=False))
        if conflict:
            facts.append(dict(fact_id=f"D{i}",evidence_ids=e["conflicting_ids"],project_id=f"G{i}",supported_criteria=[],conflict=True,conflict_affects_requirement=material))
        doc=dict(candidate_id="profile",requirement_id=req,evidence=ev,extracted_facts=facts,applicability=app)
        groups.append(assess(doc,RUBRIC)["assessment"])
    best=max(groups,key=lambda a:(["INSUFFICIENT","PARTIAL","SUPPORTED"].index(a["state"]),len(a["covered_criteria"])),default=None)
    state=best["state"] if best else "INSUFFICIENT"
    return dict(actual=state,conflict=any(g["conflicts"] for g in groups),
                defer=state!="SUPPORTED" and any(g["defer_to_human"] for g in groups),groups=groups)

def extract(req,ev,story,trace,key=None):
    fmt=schema(req,[e["evidence_id"] for e in ev])
    payload=dict(rule=RULES[req],fields=FIELDS[req],sources=ev,
                 scope="По условию общее событие, если не указано иное." if story else "Объединяй только явно связанные свидетельства.",
                 dispute="material если версия меняет итог, incidental если нет. При material оценивай бесспорную часть.")
    return predict("anthropic/claude-haiku-4-5",EXTRACT,payload,fmt,trace,key),payload,fmt

def evaluate(req,docs,rows,story=False):
    ev=[]
    for r in rows:
        if docs[r["document"]][r["start"]:r["end"]]!=r["quote"]:
            raise ValueError("Offset mismatch")
        ev.append(dict(evidence_id=r["id"],quote=r["quote"],source=dict(document_id=r["document"],start=r["start"],end=r["end"])))
    trace=[]
    if not rows:
        return decide(req,ev,[])
    draft,payload,fmt=extract(req,ev,story,trace)
    checked=predict("openai/gpt-4o-mini",VERIFY,dict(payload,proposal=draft),fmt,trace)
    return dict(evidence=ev,draft=draft,checked=checked,trace=trace,initial=decide(req,ev,draft["events"]),**decide(req,ev,checked["events"]))

if __name__=="__main__":
    from cases import CASES
    KEY=os.getenv("PROXYAPI_KEY") or getpass.getpass("Key: ")
    old={r["id"]:r["evidence"] for r in map(json.loads,(HERE/"hybrid_cases.jsonl").read_text(encoding="utf8").splitlines())}
    def work(c):
        try:
            return dict(id=c["id"],**evaluate(c["requirement_id"],dict(cv=c["cv"],form=c["application"]),old[c["id"]],True))
        except Exception as exc:
            return dict(id=c["id"],error=str(exc)[:180])
    with (HERE/"events.jsonl").open("x",encoding="utf8") as out,ThreadPoolExecutor(3) as pool:
        for row in pool.map(work,CASES):
            print(json.dumps(row,ensure_ascii=False),file=out,flush=True)
            print(row["id"],row.get("actual",row.get("error")),flush=True)
