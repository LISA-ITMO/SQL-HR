"""Local processing only. No downloads, external models or original paths in output."""
import csv
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path


def deny(event, args):
    if event.startswith(("socket.", "urllib.", "http.client.", "webbrowser.", "subprocess.", "os.system")):
        raise PermissionError("offline")


sys.addaudithook(deny)


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()


def digest(b):
    return hashlib.sha256(b).hexdigest()


def save(path, obj):
    with path.open("xb") as f:
        f.write(encoded(obj))


def private(path):
    if str(path).startswith(("\\\\", "//")):
        raise ValueError("Local paths only")
    p = Path(path).resolve()
    if any((d/".git").exists() for d in (p, *p.parents)) or p.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("Use a private directory outside the repository")
    return p


def norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).casefold().replace("ё","е")


def latin(s):
    table = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
                     "a b v g d e zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya".split()))
    return "".join(table.get(c,c) for c in norm(s)).replace("_","")


def personal(row):
    parts = set(re.findall(r"[a-zа-я]{3,}",norm(row[1])))
    names = parts | {latin(t) for t in parts}
    for t in list(names):
        names.update([t.replace("iy","ii"),t.replace("kh","h"),t.replace("ya","ia"),t.replace("yu","iu")])
    for cell in (row[9],row[10]):
        if cell:
            names.update(re.findall(r"[a-z0-9_]{5,}",norm(cell).split("@") [0].split("/")[-1]))
    return names - {"https","telegram","gmail","yandex"}


# Reject whole lines with direct contacts or non-research personal information.
SENSITIVE = re.compile(
    r"@|https?\s*:|www\.|(?:\w[\w-]*\.)+(?:ru|com|net|org|io|dev|me|ai|рф|su|edu|pro|tech|app|site|kz|by|xyz)\b"
    r"|(?:\+?\d[\s().–—-]*){6,}|(?:\d{1,2}[./-]){2}\d{2,4}"
    r"|(?:телефон|мобильн|электронн.{0,6}почт|телеграм|контакт|соцсети|дата рождения|возраст|полный адрес|адрес проживания|прожива|гражданств|паспорт|судимост|семейное полож|группа крови|здоровь|диагноз|инвалидност|полис|воинск|водительск|зарплат|место жительств|разрешение на работу)"
    r"|\b(?:ису|фио|снилс|инн|telegram|тел|почта|e-?mail|phone|mobile|whatsapp|linkedin|skype|discord|instagram|vkontakte|contact|born|address|citizenship|nationality|gender|birthday|dob|salary|группа|улица|ул|кв|проспект)\b"
    r"|\b\d{1,2}\s*(?:лет|года?|years old)\b|\b[а-я]+(?:ович|евич|овна|евна|ична)\b"
    r"|\b[a-zа-я]\d{4,5}[a-zа-я]?\b", re.I)
NAME_LINE = re.compile(r"^(?:[А-ЯЁA-Z][а-яёa-z-]+[ \t]+){1,3}[А-ЯЁA-Z][а-яёa-z-]+$")
TECH = re.compile(r"\b(?:ml|ai|nlp|data|science|engineer|machine|learning|python|developer|deep|computer|vision|sql|аналитик|разработчик|инженер)\b",re.I)


def clean(text,names,first=False):
    """Preserve line boundaries, create new text versions and audit masks."""
    blocks=[]
    result=[]
    for i,line in enumerate(text.splitlines(keepends=True)):
        s=norm(line).strip()
        tokens=set(re.findall(r"\w+",s))
        reason=None
        if s and first and i==0:
            reason="header"
        elif SENSITIVE.search(s) or any(t in names for t in tokens) or re.search(
                r"\b(?:мужчина|женщина|родился|родилась|рождения|город|резюме обновлено|место проживания|дата рожд|male|female|location)\b",s):
            reason="private"
        elif re.search(r"\b(?:[А-ЯЁA-Z][а-яёa-z-]+[ \t]+){2}[А-ЯЁA-Z][а-яёa-z-]+\b",line):
            reason="possible_name"
        elif (NAME_LINE.fullmatch(line.strip()) or (line.strip().isupper() and 2<=len(tokens)<=4)) and not TECH.search(s):
            reason="possible_name"
        if reason:
            blocks.append((i+1,reason))
            result.append("[скрыто]"+line[len(line.rstrip("\r\n")):])
        else:
            result.append(line)
    return "".join(result),blocks
