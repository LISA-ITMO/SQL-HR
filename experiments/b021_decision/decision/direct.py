"""Independent control. Full short documents, constrained decision, no evidence extraction."""
import json
import sys
from pathlib import Path
from run import API, STATES, RULES
from cases import CASES

STATE = """Ты проверяешь опыт по двум документам. Ответь одной цифрой.
0 = INSUFFICIENT. Никакое условие не подтверждено, например есть только планы или список навыков.
1 = PARTIAL. Есть хотя бы одно условие, но чего-то не хватает или действия в разных проектах.
2 = SUPPORTED. Доказаны все условия для одной задачи и одного события.
Считай событие одним, если нет различий. Разные методы и независимые запуски не объединяй. Если утверждения противоречат друг другу, учитывай только бесспорную часть.
"""
CONFLICT = """Найди прямое противоречие двух источников. Ответь одной цифрой.
0 = нет противоречия. Пропущенные детали, разные проекты, разные методы и дополняющие сведения совместимы.
1 = есть противоречие, которое не влияет на выполнение требования.
2 = есть противоречие, от которого зависит выполнение требования. Нужна проверка человеком.
Пример. Один источник говорит о написании отчёта, другой о построении графика. Ответ 0.
Пример. Два источника дают разные даты одной встречи, проверяется только факт встречи. Ответ 1.
Пример. Автор заявляет о личном выступлении, а в другом источнике прямо отрицает своё выступление. Проверяется личное выступление. Ответ 2.
"""
def main():
    api = API("http://127.0.0.1:18841")
    target=Path(sys.argv[1])
    rows = {c["id"]:dict(id=c["id"],requirement_id=c["requirement_id"],trace=[]) for c in CASES}
    with target.open("x",encoding="utf8") as out:
        for task in (STATE,CONFLICT):
            for c in sorted(CASES,key=lambda c:c["requirement_id"]):
                r=rows[c["id"]]
                prompt=task+"Условия оценки. "+RULES[c["requirement_id"]]+f"\nРезюме — {c['cv']}\nАнкета — {c['application']}\nОтвет одной цифрой"
                n=api.choose(prompt,3)
                r["trace"].append(api.trace[-1])
                if task==STATE:
                    r["state"]=STATES[n]
                else:
                    r.update(conflict=n!=0,defer=n==2)
                    print(json.dumps(r,ensure_ascii=False),file=out,flush=True)
                print(c["id"],n,flush=True)

if __name__=="__main__":
    main()
