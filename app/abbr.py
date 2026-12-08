"""Аббревиатура для нового ID — по тем же правилам, что в таблице соответствий:

  филиал/подразделение  = аббревиатура вышестоящей организации + сокращение своего названия
                          («ДМ» + «Филиал Фабрика-9» → «ДМ Фабрика-9», «КДОК» + «Лесопильный цех» → «КДОК ЛЦ»)
  организация           = первые буквы значимых слов («Озёрная мебельная фабрика ООО» → «ОМФ»)
  школа / детсад        = «ШК 4 Кедровск», «ДС 2 Кедровск»
  администрация         = «АДМИН Кедровск»
  ИП                    = «ИП Соколов»
Предложенная аббревиатура помечается для проверки; её можно поправить в справочнике.
"""
import re

FORMS = {'ооо', 'оооо', 'ао', 'оа', 'пао', 'зао', 'оао', 'нао', 'мкпао', 'мкооо', 'ано', 'дпо', 'ип',
         'муп', 'гуп', 'фгуп'}
SERVICE = {'филиал', 'оп', 'обособленное', 'подразделение', 'в', 'г', 'город', 'города', 'по', 'и', 'им',
           'имени', 'с', 'д', 'п', 'головная', 'организация'}
WORD = re.compile(r'[A-Za-zА-Яа-яЁё0-9+№]+(?:-[A-Za-zА-Яа-яЁё0-9+]+)*')
CITY = re.compile(r'(?:\b[гсдп]\.\s*|\b[гсдп]\s+|\bгорода\s+|\bпос[её]лка\s+)([А-ЯЁ][а-яё]+(?:-[А-ЯЁа-яё][а-яё]+)?)',
                  re.I)
NUM = re.compile(r'№\s*(\d+)|\b(\d+)\b')


def _is_caps(w, shouting):
    """Слово уже само аббревиатура (ДОК, ОТК)? Если всё название написано заглавными,
    аббревиатурой считаем только короткие слова."""
    letters = [c for c in w if c.isalpha()]
    return len(letters) >= 2 and all(c.isupper() for c in letters) and len(w) <= (3 if shouting else 6)


def short(name):
    """Сокращение одного названия."""
    text = re.sub(r'[«»"„“”\'()]', ' ', str(name))
    words = [w for w in WORD.findall(text) if w.casefold() not in FORMS | SERVICE]
    if not words:
        return ' '.join(str(name).split())[:30]
    letters_all = [c for c in text if c.isalpha()]
    shouting = len(letters_all) > 8 and sum(c.isupper() for c in letters_all) / len(letters_all) > 0.8
    keep = [w for w in words if any(c.isdigit() for c in w) or _is_caps(w, shouting)]   # Фабрика-9, ДОК, ОТК
    plain = [w for w in words if w not in keep]
    if not plain:
        return ' '.join(keep)
    if len(plain) == 1 and not keep:
        return plain[0][:1].upper() + plain[0][1:]
    letters = ''.join(part[0].upper() for w in plain for part in w.split('-') if part)
    if keep and len(plain) <= 2 and not any(any(c.isdigit() for c in k) for k in keep):
        return letters + ''.join(keep)                                              # Кедровский ДОК → КДОК
    return ' '.join([letters] + keep)


def _city(name):
    m = CITY.search(name)
    return '-'.join(p.capitalize() for p in m.group(1).split('-')) if m else ''


def external(name):
    """Сторонняя организация."""
    low = name.casefold()
    num = NUM.search(name)
    num = (num.group(1) or num.group(2)) if num else ''
    city = _city(name)
    if re.search(r'\bип\b', low):
        m = re.search(r'\bИП\s+([А-ЯЁA-Z][а-яёa-zА-ЯЁ\-]+)', name, re.I)
        return f'ИП {m.group(1).capitalize()}' if m else 'ИП'
    if re.search(r'доу\b|детск\w* сад|д/сад|детсад', low):
        return ' '.join(x for x in ('ДС', num, city) if x)
    if re.search(r'\bскши?\b', low):
        return ' '.join(x for x in ('СКШИ' if re.search(r'\bскши\b', low) else 'СКШ', num, city) if x)
    if re.search(r'\bсош\b|\bоош\b|школ|лицей|гимназ', low):
        return ' '.join(x for x in ('ШК', num, city) if x)
    if 'администрац' in low:
        rest = ' '.join(re.sub(r'(?i)администрац\w*', ' ', name).split())
        return ' '.join(x for x in ('АДМИН', city or rest) if x)
    return short(name)


def suggest(entry, lookup_parent, taken):
    """lookup_parent(запись) -> ближайшая вышестоящая запись с аббревиатурой или None;
    taken — множество уже занятых аббревиатур (в нижнем регистре)."""
    if entry.get('kind') == 'structure':
        own = short(entry['name'])
        parent = lookup_parent(entry)
        base = f"{parent['abbr']} {own}" if parent and parent.get('abbr') else own
    else:
        base = external(entry['name'])
    base = ' '.join(base.split()) or entry['name']
    result, n = base, 2
    while result.casefold() in taken:
        result, n = f'{base} {n}', n + 1
    return result
