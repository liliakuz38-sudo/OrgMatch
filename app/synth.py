"""Учебные (вымышленные) данные: структура холдинга на 4 уровня, таблица соответствий
для дашборда, файл обновления структуры и «грязные» рабочие файлы.

Все названия выдуманы. Типы искажений в рабочих файлах повторяют реальные:
  A — пробелы, кавычки, регистр, «Фабрика6»/«Фабрика - 6»; B — порядок слов, ООО/АО, «филиал»;
  C — аббревиатуры и старые названия из словаря;       C? — сокращения, которых в словаре нет;
  D — опечатки;  E — только подразделение без компании; E+ — лишнее уточнение;
  F — «народные» названия (только через память);        X — организации нет в справочнике;
  X7 — «протянутая ячейка» (Фабрика-6 превратилась в Фабрику-7);
  P — частные лица (ФИО) -> «Частный покупатель»;  AC — сокращения из первых букв («КЗМФ», «ДМ КФ»).
Запуск: runtime\\python.exe -I -B app\\synth.py   (перезаписывает папку «Пример» и «Пример\Учебные данные»; рабочую data не трогает)
"""
import datetime
import json
import random
import re
import shutil
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

APP = Path(__file__).resolve().parent
ROOT = APP.parent
sys.path.insert(0, str(APP))
rng = random.Random(2026)

GROUP = 'Группа Дубрава'
# Вымышленный мебельный холдинг. Все названия выдуманы.
# бизнес (уровень 2) -> организации (уровень 3): (название, форма, аббревиатура, известные старые названия,
#                                                  незнакомые программе сокращения, «народные» названия)
ORGS = {
    'Мебельное производство': [
        ('Дубрава Мебель', 'АО', 'ДМ', ['Кедровмебель'], [], []),
        ('Дубрава Кухни', 'ООО', 'ДК', ['Кухонный двор'], [], []),
        ('Озёрная мебельная фабрика', 'ООО', 'ОМФ', [], ['Озёрмебель'], []),
        ('Мягкая линия', 'ООО', 'МЛ', [], [], []),
    ],
    'Торговля и логистика': [
        ('Дубрава Ритейл', 'ООО', 'ДР', [], ['Мебельный дом Дубрава'], ['Салоны Дубрава']),
        ('Дубрава Сервис', 'ООО', 'ДСР', [], ['Сервисный центр Дубрава', 'СЦД'], []),
        ('Дубрава Логистик', 'ООО', 'ДЛГ', ['Трансмебель'], [], []),
        ('Дубрава Дизайн', 'ООО', 'ДД', [], ['Дизайн-студия Дубрава'], []),
        ('Мебельная фурнитура Дубрава', 'ООО', 'МФД', [], [], []),
    ],
    'Деревообработка': [
        ('Дубрава Лес', 'ООО', 'ДЛ', ['Лесная компания Кедр'], ['ЛКК'], []),
        ('Кедровский ДОК', 'АО', 'КДОК', [], [], []),
    ],
    'Управляющая компания': [
        ('Дубрава Управление', 'АО', 'ДУ', [], [], ['Головной офис Дубрава']),
        ('Дубрава ИТ', 'ООО', 'ДИТ', [], [], []),
        ('Дубрава Упаковка', 'ООО', 'ДУП', [], [], []),
    ],
}
# организация -> подразделения 4-го уровня: (название, сокращение в аббревиатуре, другие написания)
UNITS = {
    'Дубрава Мебель': [('Филиал Фабрика-3', 'Ф-3', []), ('Филиал Фабрика-6', 'Ф-6', []), ('Филиал Фабрика-9', 'Ф-9', []),
                       ('Филиал Фабрика-12', 'Ф-12', []),
                       ('Филиал Новоозёрская фабрика', 'НОФ', ['НО фабрика', 'Н-О фабрика']),
                       ('Филиал Красноборская фабрика', 'КБФ', ['КБ фабрика', 'К-Б фабрика']), ('отдел кадров', '', []),
                       ('бухгалтерия', '', [])],
    'Озёрная мебельная фабрика': [('Филиал Цех-5', 'Ц-5', []), ('Филиал Цех-11', 'Ц-11', []),
                                  ('Сборочный участок Луговой', 'СУЛ', []), ('Склад готовой продукции', 'СГП', []),
                                  ('бухгалтерия', '', [])],
    'Дубрава Лес': [('Филиал Лесоучасток Кедровый', 'ЛУК', []),
                    ('Филиал Лесоучасток Сосновый', 'ЛУС', ['Лесоучасток Сосн.', 'Л/у Сосновый']),
                    ('Филиал Лесоучасток Таёжный', 'ЛУТ', []), ('ОП в г. Озёрск', 'Озёрск', [])],
    'Кедровский ДОК': [('Лесопильный цех', 'ЛЦ', []), ('Сушильный цех', 'СЦ', []), ('Цех плит', 'ЦП', []),
                       ('Цех шпона', 'ЦШ', []), ('Ремонтный цех', 'РЦ', [])],
    'Дубрава Ритейл': [('Восточное отделение', 'Восток', []), ('Западное отделение', 'Запад', [])],
    'Дубрава Сервис': [('Московское отделение', 'МО', []), ('отдел кадров', '', [])],
    'Дубрава Логистик': [('Филиал Склад Кедровый', 'СК', []), ('Филиал Склад Озёрный', 'СО', [])],
}
EXTERNAL = [  # (название, аббревиатура, другие написания, «народные»)
    ('Администрация г. Кедровск', 'АДМИН Кедровск', ['АДМИНИСТРАЦИЯ ГОРОДА КЕДРОВСК'], []),
    ('Администрация Кедровского МО', 'АДМИН Кедровского МО',
     ['Администрация Кедровского муниципального образования',
      'Администрация Кедровского районного муниципального образования'], []),
    ('МОУ Школа №4 г. Кедровск', 'ШК 4 Кедровск', ['МОУ ШКОЛА № 4 Г КЕДРОВСК'], []),
    ('МОУ Школа №8 г. Кедровск', 'ШК 8 Кедровск', ['МОУ школа №8 г.Кедровск'], []),
    ('МКОУ СОШ с. Луговое', 'ШК Луговое', ['МКОУ СОШ С ЛУГОВОЕ'], []),
    ('МКДОУ с. Луговое', 'ДС Луговое', ['МКДОУ С. ЛУГОВОЕ'], []),
    ('МДОУ №2 г. Кедровск', 'ДС 2 Кедровск', ['МДОУ № 2 Г.КЕДРОВСК'], []),
    ('Кедровская городская больница', 'Больница Кедровск', ['ОГБУЗ КЕДРОВСКАЯ ГОРОДСКАЯ БОЛЬНИЦА'], []),
    ('Кедровский колледж дизайна', 'Колледж дизайна Кедровск', ['ГБПОУ КЕДРОВСКИЙ КОЛЕДЖ ДИЗАЙНА'],
     ['ККД ГБПОУ']),
    ('Кедровский лесотехнический университет', 'КЛТУ', ['ФГБОУ ВО "КЛТУ"'], []),
    ('ИП Соколов В.А.', 'ИП Соколов', ['ИП Соколов В.А'], []),
    ('Кедровский завод мебельной фурнитуры', 'Завод фурнитуры Кедровск', ['ЗАО Кедровский завод мебельной фурнитуры'], []),
    ('Озёрский торгово-экономический техникум', 'Техникум Озёрск', ['ГБПОУ Озёрский торгово-экономический техникум'], []),
    ('Частный покупатель', 'Частное лицо', [], ['Розничные покупатели']),
]
# эти сторонние встретятся в файлах, но в учебной таблице соответствий их ещё нет
NEW_EXTERNAL = ['МДОУ №12 г. Кедровск', 'Кедровский водоканал ООО', 'АО "Кедровский хлебозавод"']
UNKNOWN = ['ООО "Ромашка"', 'ИП Петров С.С.', 'АО "Южный цементный завод"', 'ООО Стройтехмонтаж',
           'Администрация г. Озёрск']
DRAGGED = ['ДУБРАВА МЕБЕЛЬ АО ФИЛИАЛ ФАБРИКА7', 'ДУБРАВА МЕБЕЛЬ АО ФИЛИАЛ ФАБРИКА8', 'МОУ Школа №9 г. Кедровск']
# частные лица: в файлах вместо организации написано ФИО
PERSONS = ['Белова Ирина Сергеевна', 'Гончаренко Павел Ильич', 'Мартынов А. В.', 'Е.Н. Захарова',
           'Тихонова Мария Андреевна', 'Лавров Николай Петрович', 'Шмидт Ольга Валентиновна']
# сокращения из первых букв, которых нет ни в справочнике, ни в словаре
ACRONYMS = [('КЗМФ', ('E', 'Кедровский завод мебельной фурнитуры')),
            ('ОТЭТ', ('E', 'Озёрский торгово-экономический техникум')),
            ('ГБПОУ ОТЭТ', ('E', 'Озёрский торгово-экономический техникум')),
            ('ККД', ('E', 'Кедровский колледж дизайна')),
            ('ДМ КФ', ('S', 'Дубрава Мебель АО', 'Филиал Красноборская фабрика')),
            ('КФ ДМ', ('S', 'Дубрава Мебель АО', 'Филиал Красноборская фабрика')),
            ('АО ДМ филиал НФ', ('S', 'Дубрава Мебель АО', 'Филиал Новоозёрская фабрика')),
            ('ОМФ СГП', ('S', 'Озёрная мебельная фабрика ООО', 'Склад готовой продукции'))]
SYNONYMS = [
    {'main': 'мебельная фабрика', 'alts': ['МФ']},
    {'main': 'деревообрабатывающий комбинат', 'alts': ['ДОК']},
    {'main': 'муниципальное образование', 'alts': ['МО']},
    {'main': 'Дубрава Мебель', 'alts': ['Кедровмебель']},
    {'main': 'Дубрава Кухни', 'alts': ['Кухонный двор']},
    {'main': 'Дубрава Логистик', 'alts': ['Трансмебель']},
    {'main': 'Дубрава Лес', 'alts': ['Лесная компания Кедр']},
]
STOPWORDS = {
    'forms': ['ооо', 'ао', 'пао', 'зао', 'оао', 'нао', 'оа', 'оооо', 'ано', 'ип'],
    'service': ['филиал', 'оп', 'обособленное', 'подразделение', 'в', 'г', 'город', 'города', 'по',
                'с', 'д', 'п', 'головная', 'организация'],
}
SUFFIX = ['ОТК', 'ЦУ', 'склад', 'участок 2']
FORM_TYPO = {'АО': ['ОА', 'ОАО', 'ЗАО'], 'ООО': ['ОООО', 'ООО']}
STRUCT_HEADERS = ['Код', 'Компания', 'Уровень 1 — холдинг', 'Уровень 2 — направление',
                  'Уровень 3 — предприятие', 'Уровень 4 — подразделение']
DASH_HEADERS = ['Как написано в файлах', 'ID', 'Наименование', 'Аббревиатура']


# ---------------- структура ----------------
def org_full(core, form):
    return f'{core} {form}'


def structure_rows(update=False):
    """Строки файла структуры: (L1, L2, L3, L4). update=True — следующая версия структуры."""
    rows = []
    for biz, orgs in ORGS.items():
        for core, form, *_ in orgs:
            b = biz
            name = org_full(core, form)
            if update and core == 'Дубрава Дизайн':
                b = 'Мебельное производство'                       # перенос в другую группу бизнесов
            if update and core == 'Мягкая линия':
                name = 'Дубрава Мягкая мебель ООО'                   # переименование «до неузнаваемости»
            if update and biz == 'Управляющая компания':
                b = 'Управляющая компания и ИТ'                    # переименован бизнес (уровень 2)
            rows.append((GROUP, b, name, ''))
            for unit, _, _ in UNITS.get(core, []):
                u = unit
                if update and unit == 'Сборочный участок Луговой':
                    u = 'Сборочный цех Луговой'                     # переименование, похожее
                if update and unit == 'Филиал Фабрика-12':
                    continue                                       # исчез из структуры
                rows.append((GROUP, b, name, u))
            if update and core == 'Дубрава Мебель':
                rows.append((GROUP, b, name, 'Филиал Фабрика-14'))  # новый филиал
    return rows


def write_structure(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Структура'
    ws.append(STRUCT_HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for i, (l1, l2, l3, l4) in enumerate(rows, 1):
        ws.append([700000 + i * 7, l1, l1, l2, l3, l4 or None])
    for col, w in zip('ABCDEF', (10, 20, 22, 30, 40, 40)):
        ws.column_dimensions[col].width = w
    wb.save(path)


# ---------------- искажения ----------------
def typo(text):
    words = text.split()
    idx = [i for i, w in enumerate(words) if len(w) >= 7 and w.isalpha()]
    if not idx:
        return None
    i = rng.choice(idx)
    w, pos = words[i], rng.randrange(1, len(words[i]) - 2)
    kind = rng.choice('dsx')
    if kind == 'd':
        w = w[:pos] + w[pos + 1:]                       # пропущена буква
    elif kind == 's':
        w = w[:pos] + w[pos + 1] + w[pos] + w[pos + 2:]  # буквы переставлены
    else:
        w = w[:pos] + w[pos] + w[pos:]                  # буква удвоена
    words[i] = w
    return ' '.join(words)


def noise(s):
    """Тип A: то, что люди делают не задумываясь."""
    r = rng.random()
    if r < 0.25:
        s = s.upper()
    elif r < 0.32:
        s = s.lower()
    if rng.random() < 0.3:
        s = s.replace('ё', 'е').replace('Ё', 'Е')
    m = re.search(r'(?i)(фабрика|цех)-', s)
    if m and rng.random() < 0.35:
        s = s[:m.end() - 1] + rng.choice(['', ' - ', '- ', ' –']) + s[m.end():]
    if '№' in s and rng.random() < 0.4:
        s = s.replace('№', rng.choice(['№ ', '']))
    r = rng.random()
    if r < 0.12:
        s = ' ' + s
    elif r < 0.27:
        s = s + ' '
    elif r < 0.33:
        s = s.replace(' ', '  ', 1)
    elif r < 0.37:
        s = s.replace(' ', ' ', 1)
    return s


def company_styles(core, form):
    return [f'{form} "{core}"', f'{form} «{core}»', f'{core.upper()} {form}', f'{core}, {form}', core,
            f'{form} {core.upper()}', f'{form} {core}']


def variants_pool():
    """[(написание, правильный ответ, тип)]. Ответ: ('S', L3, L4 или '') или ('E', название) или None."""
    pool = []
    for biz, orgs in ORGS.items():
        for core, form, ab, known, unknown, nicks in orgs:
            t = ('S', org_full(core, form), '')
            vs = [(org_full(core, form), 'A'), (ab, 'C')] + [(s, 'B') for s in company_styles(core, form)]
            vs += [(f'{rng.choice(FORM_TYPO.get(form, [form]))} "{core}"', 'B'), (f'{form} {ab}', 'C'),
                   (f'{form} "{ab}"', 'C')]
            for old in known:
                vs += [(f'{form} "{old}"', 'C'), (f'{old.upper()} {form}', 'C'), (old, 'C')]
            for old in unknown:
                vs += [(f'{form} "{old}"', 'C?'), (old, 'C?')]
            tp = typo(core)
            if tp:
                vs += [(f'{form} "{tp}"', 'D'), (f'{tp.upper()} {form}', 'D')]
            rng.shuffle(vs)
            pool += [(v, t, k) for v, k in vs[:9]] + [(n, t, 'F') for n in nicks]
            for unit, uab, alts in UNITS.get(core, []):
                if unit[0].islower():
                    continue                                   # мелкие подразделения в файлах не встречаются
                t = ('S', org_full(core, form), unit)
                own = unit.replace('Филиал ', '')
                P = lambda: rng.choice(company_styles(core, form))
                L = lambda: rng.choice(['филиал', 'Филиал', 'ОП', ''])
                vs = [(f'{P()} {L()} {own}', 'B'), (f'{P()}, {L()} {own}', 'B'), (f'{P()}, {own}', 'B'),
                      (f'{L().capitalize()} {own} {P()}', 'B'), (f'{own} {P()}', 'B'), (f'{ab} {own}', 'C'),
                      (f'{ab}, {uab}', 'C'), (f'{own.upper()} {ab}', 'C'), (own, 'E'), (own.upper(), 'E'),
                      (f'{org_full(core, form).upper()} ФИЛИАЛ {own.upper()}', 'A'),
                      (f'{P()} {L()} {own} {rng.choice(SUFFIX)}', 'E+')]
                for old in known:
                    vs += [(f'{form} "{old}" {L()} {own}', 'C')]
                for alt in alts:
                    vs += [(f'{P()} {L()} {alt}', 'C?'), (alt, 'C?')]
                tp = typo(own)
                if tp:
                    vs += [(f'{P()} {L()} {tp}', 'D'), (f'{ab} {tp}', 'D')]
                rng.shuffle(vs)
                pool += [(v, t, k) for v, k in vs[:8]]
    for name, ab, extra, nicks in EXTERNAL:
        t = ('E', name)
        vs = [(name, 'A')] + [(x, 'B') for x in extra]
        tp = typo(name)
        if tp:
            vs.append((tp, 'D'))
        pool += [(v, t, k) for v, k in vs] + [(n, t, 'F') for n in nicks]
    pool += [(n, None, 'XN') for n in NEW_EXTERNAL]
    pool += [(n, ('E', 'Частный покупатель'), 'P') for n in PERSONS]
    pool += [(n, t, 'AC') for n, t in ACRONYMS]
    pool += [(n, None, 'X') for n in UNKNOWN] + [(n, None, 'X7') for n in DRAGGED]
    out, seen = [], {}
    for raw, t, k in pool:
        raw = noise(raw) if k not in ('F', 'X', 'X7', 'XN', 'P') else raw
        d = ' '.join(raw.split())
        norm = d.casefold().replace('ё', 'е')
        if not d or norm in seen:
            if norm in seen and seen[norm][1] != t:
                seen[norm] = (seen[norm][0], 'AMB')
            continue
        seen[norm] = (raw, t)
        out.append([raw, t, k])
    return [(raw, (None if seen[' '.join(raw.split()).casefold().replace('ё', 'е')][1] == 'AMB' else t),
             'AMB' if seen[' '.join(raw.split()).casefold().replace('ё', 'е')][1] == 'AMB' else k)
            for raw, t, k in out]


# ---------------- таблица соответствий (как у пользователя) ----------------
def dashboard_table(pool):
    """Учебная «ручная» таблица: ID, «как я думаю должно называться», аббревиатура.
    Есть дубли (два ID у одной организации), старое название и организация, которой нет в структуре."""
    rows, ids, n = [], {}, 0

    def new_id(t, name, ab):
        nonlocal n
        n += 1
        ids[t] = (n, name, ab)
        return n

    for biz, orgs in ORGS.items():
        for core, form, ab, *_ in orgs:
            name = org_full(core, form).upper()
            if core == 'Озёрная мебельная фабрика':
                name = 'ОЗЁРМЕБЕЛЬ ООО'                             # в таблице записано старое название
            new_id(('S', org_full(core, form), ''), name, ab)
            for unit, uab, _ in UNITS.get(core, []):
                if unit[0].islower() or rng.random() < 0.3:
                    continue                                    # часть филиалов ещё не встречалась
                new_id(('S', org_full(core, form), unit), f'{org_full(core, form).upper()} {unit.upper()}',
                       f'{ab} {uab}')
    for name, ab, *_ in EXTERNAL:
        new_id(('E', name), name, ab)
    dup_t = ('S', 'Дубрава Сервис ООО', '')
    dup = n + 1
    n += 1                                                       # дубль: тот же «Дубрава Сервис» под другим ID
    gone = n + 1
    n += 1                                                       # организация, которой нет в структуре
    seen_t = set()
    for raw, t, k in pool:
        if t in ids and (t not in seen_t or rng.random() < 0.45):
            seen_t.add(t)
            code, name, ab = ids[t]
            if t == dup_t and rng.random() < 0.4:
                code, name, ab = dup, 'ООО «Дубрава Сервис»', 'ДСР'
            rows.append([' '.join(raw.split()), code, name, ab])
    rows.append(['Мебельторг', gone, 'МЕБЕЛЬТОРГ ООО', 'МТОРГ'])
    rows.append(['ООО "Мебельторг"', gone, 'МЕБЕЛЬТОРГ ООО', 'МТОРГ'])
    if not any(r[1] == dup for r in rows):
        rows.append(['Дубрава Сервис, ООО', dup, 'ООО «Дубрава Сервис»', 'ДСР'])
    rng.shuffle(rows)
    return rows


def write_dashboard(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Лист1'
    ws.append(DASH_HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    for col, w in zip('ABCD', (60, 8, 60, 24)):
        ws.column_dimensions[col].width = w
    wb.save(path)


# ---------------- рабочие файлы ----------------
PRODUCTS = ['Шкаф-купе', 'Кухонный гарнитур', 'Диван угловой', 'Стол обеденный', 'Кровать двуспальная',
            'Комод', 'Стеллаж офисный', 'Кресло рабочее']


def write_input(path, rows, header, title=None):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Данные'
    if title:
        ws.append([title])
        ws['A1'].font = Font(bold=True, size=13)
        ws.append([])
    ws.append(header)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
        c.fill = PatternFill('solid', fgColor='DDEBF7')
    start = datetime.date(2025, 1, 9)
    for i, raw in enumerate(rows, 1):
        ws.append([i, start + datetime.timedelta(days=rng.randrange(85)), f'Контакт {rng.randrange(1, 4000):04d}',
                   raw, rng.choice(PRODUCTS), rng.choice([1, 2, 3, 5, 10, 20])])
    for col, w in zip('ABCDEF', (6, 12, 18, 62, 26, 8)):
        ws.column_dimensions[col].width = w
    wb.save(path)


def sample(pool, n):
    weights = [1 + rng.expovariate(1 / 7) for _ in pool]
    rows = list(pool) + rng.choices(pool, weights=weights, k=n - len(pool))   # каждое название хотя бы раз
    rng.shuffle(rows)
    return rows


def bootstrap(dash_path, struct_path):
    """Начальное состояние программы: учебная таблица загружена и сверена со структурой
    (как если бы пользователь прошёл перенос и согласился со всеми предложениями)."""
    import excel_io
    import store
    import structure
    from matcher import key
    store.save_entries([])
    store.save_variants({})
    store.save_meta(dict(store.DEFAULT_META, dashboard_headers=DASH_HEADERS, demo=True))  # учебная база — помечена
    lst, pairs = [], []
    by_code = {}
    for variant, code, name, ab in excel_io.read_table(dash_path, 'Лист1', 1, [1, 2, 3, 4]):
        if code not in by_code:
            by_code[code] = {'nid': store.new_nid('p'), 'code': code, 'name': name, 'abbr': ab, 'abbr_auto': False,
                             'path': None, 'plv': None, 'kind': 'pending', 'active': True}
            lst.append(by_code[code])
        pairs.append((key(variant), variant, code))
    store.save_entries(lst)
    store.remember(pairs, source='import')
    rows = excel_io.read_table(struct_path, 'Структура', 1, [3, 4, 5, 6])
    nodes = structure.read_nodes(rows)
    props = structure.plan(lst, nodes, store.variants(), SYNONYMS, STOPWORDS['forms'] + STOPWORDS['service'])
    decisions = [{'code': p['code'], 'nid': p['nid'], 'action': 'link' if p['nid'] else 'external'} for p in props]
    return structure.apply(store.entries(), nodes, decisions, STRUCT_HEADERS[2:])


def main():
    import store
    # учебные данные пишутся в «Пример\Учебные данные», рабочая папка data не трогается
    data, ex = store.DEMO_DATA, ROOT / 'Пример'
    data.mkdir(parents=True, exist_ok=True)
    store.DATA = data
    ex.mkdir(exist_ok=True)
    dump = lambda p, obj: p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf-8')
    dump(data / 'synonyms.json', SYNONYMS)
    dump(data / 'stopwords.json', STOPWORDS)
    write_structure(ex / 'Структура компании.xlsx', structure_rows())
    write_structure(ex / 'Структура компании (обновление).xlsx', structure_rows(update=True))

    pool = variants_pool()
    write_dashboard(ex / 'Таблица соответствий (учебная).xlsx', dashboard_table(pool))
    rng.shuffle(pool)
    cut = int(len(pool) * 0.6)
    pool1 = pool[:cut]
    pool2 = rng.sample(pool1, len(pool1) // 2) + pool[cut:]
    write_input(ex / 'Заказы 1 квартал.xlsx', [p[0] for p in sample(pool1, 1200)],
                ['№', 'Дата', 'Контактное лицо', 'Организация', 'Товар', 'Кол-во'])
    write_input(ex / 'Заявки 2 квартал.xlsx', [p[0] for p in sample(pool2, 900)],
                ['№', 'Дата', 'Контактное лицо', 'Покупатель', 'Товар', 'Кол-во'],
                title='Заявки на поставку мебели, 2 квартал 2025')
    truth = {' '.join(raw.split()): {'t': t, 'type': k} for raw, t, k in pool}
    dump(ex / '_ответы.json', truth)
    res = bootstrap(ex / 'Таблица соответствий (учебная).xlsx', ex / 'Структура компании.xlsx')
    shutil.rmtree(data / 'backup', ignore_errors=True)     # резервные копии учебным данным не нужны
    print(f"variants={len(pool)} nodes={res['nodes']} linked={res['linked']} merged={res['merged']} "
          f"renamed={len(res['renamed'])} externals={res['externals']}")


if __name__ == '__main__':
    main()
