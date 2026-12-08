"""Загрузка структуры компании и сверка её со справочником.

Файл структуры — таблица, где уровни иерархии стоят в столбцах (в разных системах
названия столбцов разные — пользователь сам указывает, какой столбец какой уровень).
Каждая строка задаёт цепочку; каждое звено цепочки становится узлом справочника.

Сверка (plan) отвечает на вопрос: какой узел новой структуры соответствует каждой
организации, у которой уже есть ID. Варианты:
  same    — тот же путь, ничего не изменилось;
  moved   — то же название, но другая вышестоящая (перенос) — ID сохраняется сам;
  auto    — организация из таблицы соответствий нашлась в структуре однозначно;
  suggest — похоже на переименование, нужен человек;
  none    — пары нет: «нет в структуре» (для бывших узлов) или «сторонняя» (для остальных).
Узлы без ID при обновлении просто заменяются: на них ничего не ссылается.
"""
import datetime

import abbr
import store
from matcher import Matcher, display, key, tokens


def guess_level_cols(header):
    """Догадка, какие столбцы — уровни 1–4 (по словам lvl/уровень/org_name/podr в заголовке)."""
    found = []
    for i, h in enumerate(header):
        low = (h or '').casefold()
        if any(w in low for w in ('lvl', 'уровень', 'уров', 'podr', 'level')) or 'иерарх' in low:
            found.append(i + 1)
    if len(found) < 2:
        found = [i + 1 for i, h in enumerate(header) if h and 'id' not in h.casefold()][:4]
    return found[:store.LEVELS]


def read_nodes(rows):
    """rows — значения уровней 1–4 по строкам. Возвращает новые узлы (без ID)."""
    nodes, seen = [], set()
    for row in rows:
        path, plv = [], []
        for lv, value in enumerate(row, 1):
            name = display(value)
            if not name:
                continue
            if path and key(name) == key(path[-1]):   # выгрузка повторила название родителя на уровне ниже
                continue
            path.append(name)
            plv.append(lv)
            ident = (tuple(key(p) for p in path), tuple(plv))
            if ident not in seen:
                seen.add(ident)
                nodes.append({'nid': store.new_nid('s'), 'code': None, 'name': name, 'abbr': '', 'abbr_auto': False,
                              'path': list(path), 'plv': list(plv), 'kind': 'structure', 'active': True})
    return nodes


def _path_key(e):
    return tuple(key(p) for p in e['path']), tuple(e['plv'])


def plan(entries, nodes, variants, synonyms, stopwords):
    """Предложения сверки для каждой записи с ID (кроме уже признанных сторонними)."""
    by_path = {_path_key(n): n for n in nodes}
    by_name = {}
    for n in nodes:
        by_name.setdefault(key(n['name']), []).append(n)
    matcher = Matcher(nodes, None, synonyms, stopwords)
    olds = [e for e in entries if e.get('code') is not None and e['kind'] in ('structure', 'pending')]
    olds.sort(key=lambda e: (e['kind'] != 'structure', str(e['code'])))
    # написания из памяти помогают узнать «свою» организацию в новой структуре
    raws, m = {}, store.meta()            # meta читаем один раз (в сетевой папке каждое чтение — заметная пауза)
    for v in variants.values():
        if v['code'] is not None:
            raws.setdefault(store.resolve_code(v['code'], m), []).append(v['raw'])
    proposals = []
    for e in olds:
        p = {'code': e['code'], 'name': e['name'], 'abbr': e.get('abbr', ''),
             'kind': 'structure' if e.get('old_path') else e['kind'],
             'old_path': e.get('path') or e.get('old_path'), 'nid': None, 'status': 'none', 'candidates': []}
        if e['kind'] == 'structure' and _path_key(e) in by_path:
            p.update(status='same', nid=by_path[_path_key(e)]['nid'])
        elif e['kind'] == 'structure' and len(by_name.get(key(e['name']), [])) == 1:
            p.update(status='moved', nid=by_name[key(e['name'])][0]['nid'])
        else:
            # ищем по эталонному названию, а если не вышло — по известным написаниям
            r = matcher.match(e['name'])
            if r['status'] != 'auto':
                for raw in raws.get(e['code'], []):
                    r2 = matcher.match(raw)
                    if r2['status'] == 'auto':
                        r = dict(r2, status='likely')     # нашлось по написанию — пусть человек подтвердит
                        break
            p['candidates'] = [c['nid'] for c in r['candidates']][:6]
            if r['status'] == 'auto':
                p.update(status='auto', nid=r['nid'])
            elif r['status'] in ('likely', 'suggest') and r['nid']:
                p.update(status='suggest', nid=r['nid'])
            elif r['status'] == 'ambiguous':
                p.update(status='suggest', nid=None)
        proposals.append(p)
    # несколько ID указывают на один узел — их объединят (останется меньший)
    taken = {}
    for p in proposals:
        if p['nid']:
            taken.setdefault(p['nid'], []).append(p['code'])
    for p in proposals:
        codes = taken.get(p['nid'], [])
        p['merge_with'] = [c for c in codes if c != p['code']] if len(codes) > 1 else []
    return proposals


def _smaller(a, b):
    """Меньший ID: числа сравниваем как числа, текст — после чисел."""
    ka = (0, a) if isinstance(a, int) else (1, str(a))
    kb = (0, b) if isinstance(b, int) else (1, str(b))
    return a if ka <= kb else b


def _link(old, node, m, variants, today, keep_name=True):
    """ID старой записи переходит к узлу структуры. Если у узла уже есть ID — дубли объединяются
    (остаётся меньший). Возвращает (переименование или None, объединение или None)."""
    renamed = merged = None
    if node['code'] is None:
        node['code'] = old['code']
        node['abbr'], node['abbr_auto'] = old.get('abbr', ''), old.get('abbr_auto', False)
    elif node['code'] != old['code']:
        win = _smaller(node['code'], old['code'])
        lose = old['code'] if win == node['code'] else node['code']
        if win != node['code']:
            node['code'] = win
            node['abbr'], node['abbr_auto'] = old.get('abbr', ''), old.get('abbr_auto', False)
        m['merges'].append({'from': lose, 'to': win, 'date': today})
        merged = (lose, win)
    if keep_name and key(old['name']) != key(node['name']):
        renamed = (old['name'], node['name'])
        # прежнее название остаётся в памяти как вариант написания
        variants.setdefault(key(old['name']), {'raw': old['name'], 'code': node['code'], 'date': today,
                                                'source': 'rename'})
    return renamed, merged


def _remap(variants, merged):
    """Варианты написания объединённых ID переводим на оставшийся."""
    lose_to_win = {lose: win for lose, win in merged}
    for v in variants.values():
        if v['code'] in lose_to_win:
            v['code'] = lose_to_win[v['code']]


def _clean(e):
    """Служебные поля досверки больше не нужны."""
    return {k: v for k, v in e.items() if k not in ('old_path', 'old_plv', 'was')}


def _as_external(old):
    return dict(_clean(old), kind='external', path=None, plv=None, active=True)


def _as_missing(old):
    """«Нет в новой структуре»: бывший узел структуры помним с прежним местом, но неактивным;
    организация из таблицы соответствий становится сторонней."""
    if old['kind'] == 'structure':
        return dict(old, active=False)
    if old.get('old_path'):
        return dict(_clean(old), kind='structure', path=old['old_path'], plv=old['old_plv'], active=False)
    return _as_external(old)


def _deferred(old):
    """Строка, отложенная на досверку: ID сохраняется, запись «на сверке», прежнее место запоминаем."""
    was_struct = old['kind'] == 'structure'
    return dict(old, kind='pending', path=None, plv=None, active=True,
                old_path=old['path'] if was_struct else old.get('old_path'),
                old_plv=old['plv'] if was_struct else old.get('old_plv'))


def apply(entries, nodes, decisions, level_cols):
    """decisions: [{'code', 'action': 'link'|'external'|'missing'|'defer', 'nid', ...}].
    Новая структура и принятые решения сохраняются сразу, отложенные строки уходят в досверку."""
    backup = store.backup('сверка со структурой')
    m = store.meta()
    variants = store.variants()
    node_by_nid = {n['nid']: n for n in nodes}
    today = datetime.date.today().isoformat()
    renamed, merged, externals, missing = [], [], 0, 0
    keep = [e for e in entries if e['kind'] == 'external']           # сторонние остаются как есть
    keep_codes = {e['code'] for e in keep}
    todo = []

    by_code = {d['code']: d for d in decisions}
    olds = [e for e in entries if e.get('code') is not None and e['kind'] in ('structure', 'pending')]
    olds.sort(key=lambda e: (0, e['code']) if isinstance(e['code'], int) else (1, str(e['code'])))
    for old in olds:
        if old['code'] in keep_codes:
            continue
        d = by_code.get(old['code']) or {'action': 'missing'}
        if d['action'] == 'link' and d.get('nid') in node_by_nid:
            r, mg = _link(old, node_by_nid[d['nid']], m, variants, today)
            if r:
                renamed.append(r)
            if mg:
                merged.append(mg)
        elif d['action'] == 'defer':
            keep.append(_deferred(old))
            todo.append({'code': old['code'], 'status': 'suggest' if d.get('status') == 'suggest' else 'none',
                         'nid': d.get('nid') if d.get('nid') in node_by_nid else None,
                         'candidates': [c for c in (d.get('candidates') or []) if c in node_by_nid][:6]})
        elif d['action'] == 'external':
            keep.append(_as_external(old))
            externals += 1
        else:
            row = _as_missing(old)
            keep.append(row)
            if row['kind'] == 'external':
                externals += 1
            else:
                missing += 1

    _remap(variants, merged)
    final = nodes + keep
    _fill_abbr(final)
    store.save_entries(final)
    store.save_variants(variants)
    m['structure_cols'] = level_cols
    store.save_meta(m)
    store.save_todo(todo)
    return {'nodes': len(nodes), 'linked': sum(1 for n in nodes if n['code'] is not None),
            'renamed': renamed, 'merged': merged, 'externals': externals, 'missing': missing,
            'todo': len(todo), 'backup': backup}


def resolve(decisions):
    """Досверка: решения по отложенным строкам [{'code', 'action', 'nid'}] — сохраняются сразу."""
    lst = store.entries()
    todo = store.todo()
    waiting = {t['code'] for t in todo}
    m, variants = store.meta(), store.variants()
    today = datetime.date.today().isoformat()
    nodes = {e['nid']: e for e in lst if e['kind'] == 'structure' and e.get('active', True)}
    done, renamed, merged = set(), [], []
    for d in decisions:
        code = d.get('code')
        old = next((e for e in lst if e.get('code') == code and e['kind'] == 'pending'), None)
        if code not in waiting or old is None:
            continue                                   # уже решено (например, коллегой) — пропускаем
        i = lst.index(old)
        if d.get('action') == 'link':
            node = nodes.get(d.get('nid'))
            if node is None:
                raise ValueError(f'ID {code}: выбранного узла нет в структуре — выберите заново')
            r, mg = _link(old, node, m, variants, today)
            if r:
                renamed.append(r)
            if mg:
                merged.append(mg)
            del lst[i]
        elif d.get('action') == 'external':
            lst[i] = _as_external(old)
        elif d.get('action') == 'missing':
            lst[i] = _as_missing(old)
        else:
            raise ValueError(f'ID {code}: не выбрано решение')
        done.add(code)
    if not done:
        return {'done': 0, 'left': len(todo), 'renamed': [], 'merged': []}
    _remap(variants, merged)
    _fill_abbr(lst)
    store.save_entries(lst)
    store.save_variants(variants)
    store.save_meta(m)
    left = [t for t in todo if t['code'] not in done]
    store.save_todo(left)
    return {'done': len(done), 'left': len(left), 'renamed': renamed, 'merged': merged}


def relink(nid, to):
    """Перепривязать ID записи справочника к другому узлу структуры. Написания из памяти остаются
    за этим ID. Прежний узел остаётся в структуре без ID; сторонняя запись исчезает (её ID у узла)."""
    lst = store.entries()
    e = next((x for x in lst if x['nid'] == nid), None)
    node = next((x for x in lst if x['nid'] == to), None)
    if e is None or e.get('code') is None:
        raise ValueError('Запись не найдена или у неё нет ID')
    if node is None or node['kind'] != 'structure' or not node.get('active', True):
        raise ValueError('Выберите узел структуры (организацию или подразделение из файла структуры)')
    if node is e:
        return {'code': e['code'], 'merged': None}
    m, variants = store.meta(), store.variants()
    today = datetime.date.today().isoformat()
    old = dict(e)
    if e['kind'] == 'structure' and e.get('active', True):
        e.update(code=None, abbr='', abbr_auto=False)  # прежний узел остаётся в структуре, но без ID
        _, mg = _link(old, node, m, variants, today, keep_name=False)
    else:
        lst.remove(e)                                   # сторонняя / на сверке / исчезнувшая
        _, mg = _link(old, node, m, variants, today)
    if mg:
        _remap(variants, [mg])
    _fill_abbr(lst)
    store.save_entries(lst)
    store.save_variants(variants)
    store.save_meta(m)
    todo = store.todo()
    left = [t for t in todo if t['code'] != old['code']]
    if len(left) != len(todo):
        store.save_todo(left)
    return {'code': node['code'], 'merged': mg}


def _fill_abbr(lst):
    """Записям с ID без аббревиатуры — предложить её."""
    for e in lst:
        if e.get('code') is not None and not e.get('abbr'):
            ensure_abbr(e, lst)


def parent_with_abbr(lst):
    """Функция: ближайшая вышестоящая запись с аббревиатурой."""
    by_path = {(tuple(e['path']), tuple(e['plv'])): e for e in lst if e.get('kind') == 'structure' and e.get('path')}

    def find(e):
        for k in range(len(e.get('path') or ()) - 1, 0, -1):
            anc = by_path.get((tuple(e['path'][:k]), tuple(e['plv'][:k])))
            if anc and anc.get('abbr'):
                return anc
        return None
    return find


def ensure_abbr(e, lst):
    taken = {x['abbr'].casefold() for x in lst if x.get('abbr') and x is not e}
    e['abbr'] = abbr.suggest(e, parent_with_abbr(lst), taken)
    e['abbr_auto'] = True


def ensure_code(nid, lst):
    """Записи без ID присваивает следующий номер и предлагает аббревиатуру. Возвращает запись."""
    e = next(x for x in lst if x['nid'] == nid)
    if e.get('code') is None:
        merged_from = [x['from'] for x in store.meta()['merges']]
        e['code'] = store.next_code(lst, merged_from)
        if not e.get('abbr'):
            ensure_abbr(e, lst)
    return e
