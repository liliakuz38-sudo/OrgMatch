"""Проверка на учебных данных (правильные ответы известны заранее). Отчёт — app/test_report.txt.

1. Перенос: учебная таблица соответствий сверяется со структурой — что нашлось само, что нет.
2. Точность: первый рабочий файл при текущей памяти; второй — после того, как решения
   по первому сохранены в память.
3. Обновление структуры: что программа предложит при загрузке новой версии.
Запускать в копии программы с учебными данными (runtime\\python.exe -I -B app\\test_accuracy.py).
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import excel_io  # noqa: E402
import store  # noqa: E402
store.DATA = store.DEMO_DATA        # проверка всегда на учебных данных, рабочие не трогаем
import structure  # noqa: E402
from matcher import Matcher, key  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / 'Пример'
truth = json.loads((EX / '_ответы.json').read_text(encoding='utf-8'))
out = open(ROOT / 'app' / 'test_report.txt', 'w', encoding='utf-8')
STOP = store.stopwords()
SYN = store.synonyms()


def ident(e):
    """Ответ в терминах учебных данных: ('S', организация, филиал) или ('E', название)."""
    if e is None:
        return None
    if e['kind'] == 'structure':
        return ['S', e['path'][2] if len(e['path']) > 2 else e['path'][-1], e['path'][3] if len(e['path']) > 3 else '']
    return ['E', e['name']]


def run(file, header_row, variants):
    raws = [r for r in excel_io.read_column(EX / file, 'Данные', header_row, 4) if r]
    counts = Counter(raws)
    lst = store.entries()
    m = Matcher(lst, variants, SYN, STOP, store.meta()['merges'])
    by = {e['nid']: e for e in lst}
    res, by_type, wrong = Counter(), defaultdict(Counter), []
    for raw, n in counts.items():
        t = truth[raw]
        want = t['t']
        r = m.match(raw)
        got = ident(by.get(r['nid']))
        cands = [ident(by[c['nid']]) for c in r['candidates']]
        if r['status'] == 'auto':
            ok = got == want
            kind = 'авто: верно' if ok else 'авто: ОШИБКА'
            if not ok:
                wrong.append((raw, got, want, r['method']))
        elif want is None:
            kind = 'нет в справочнике/неоднозначно: не подставлено (верно)'
        elif r['status'] == 'ambiguous':
            kind = 'выбор из нескольких: верный есть' if want in cands else 'выбор из нескольких: верного нет'
        elif r['status'] in ('likely', 'suggest'):
            label = 'почти наверняка' if r['status'] == 'likely' else 'похоже'
            if got == want:
                kind = f'{label}: первый вариант верный'
            elif want in cands:
                kind = f'{label}: верный есть в списке'
            else:
                kind = f'{label}: верного нет в списке'
                wrong.append((raw, got, want, r['status']))
        else:
            kind = 'не найдено (искать вручную)'
        res[kind] += 1
        by_type[t['type']][kind] += 1
    out.write(f'\n=== {file}: строк {len(raws)}, разных написаний {len(counts)}\n')
    for k, v in sorted(res.items(), key=lambda kv: -kv[1]):
        out.write(f'  {v:4d}  {v / len(counts):5.1%}  {k}\n')
    out.write('  -- по типам искажений\n')
    for tp in sorted(by_type):
        out.write(f'  {tp:3s} ' + '; '.join(f'{k}={v}' for k, v in by_type[tp].most_common()) + '\n')
    for w in wrong:
        out.write(f'     РАЗОБРАТЬ {w}\n')
    return counts


# 1. перенос (состояние после synth.bootstrap)
lst = store.entries()
out.write('=== Перенос учебной таблицы соответствий\n')
out.write(f"  узлов структуры: {sum(1 for e in lst if e['kind'] == 'structure')}, с ID: "
          f"{sum(1 for e in lst if e['kind'] == 'structure' and e['code'] is not None)}, сторонних: "
          f"{sum(1 for e in lst if e['kind'] == 'external')}\n")
out.write(f"  объединения: {store.meta()['merges']}\n")
for e in lst:
    if e['kind'] == 'external':
        out.write(f"  сторонняя: {e['code']} {e['name']} | {e['abbr']}\n")

# 2. точность
c1 = run('Заказы 1 квартал.xlsx', 1, store.variants())
memory = dict(store.variants())
code_of = {}
for e in store.entries():
    code_of[json.dumps(ident(e), ensure_ascii=False)] = e['code']
added = 0
for raw in c1:
    want = truth[raw]['t']
    if truth[raw]['type'] == 'AMB':
        continue
    code = code_of.get(json.dumps(want, ensure_ascii=False)) if want else None
    if want and code is None:
        continue                                        # узел ещё без ID — в реальной программе он появится
    memory[key(raw)] = {'raw': raw, 'code': code}
    added += 1
out.write(f'\nВ память добавлено решений по первому файлу: {added}\n')
run('Заявки 2 квартал.xlsx', 3, memory)

# 3. обновление структуры
rows = excel_io.read_table(EX / 'Структура компании (обновление).xlsx', 'Структура', 1, [3, 4, 5, 6])
nodes = structure.read_nodes(rows)
props = structure.plan(store.entries(), nodes, store.variants(), SYN, STOP)
by = {n['nid']: n for n in nodes}
out.write('\n=== Обновление структуры\n')
out.write('  ' + str(Counter(p['status'] for p in props)) + '\n')
for p in props:
    if p['status'] != 'same':
        tgt = by[p['nid']]['path'] if p['nid'] else None
        out.write(f"  {p['status']:8s} ID {p['code']}: {p['name']} -> {tgt}  кандидаты={len(p['candidates'])}\n")
out.close()
print('ok')
