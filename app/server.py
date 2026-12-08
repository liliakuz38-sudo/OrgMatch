"""Локальный сервер программы. Работает только на этом компьютере (адрес 127.0.0.1),
в интернет ничего не отправляет. Страница в браузере общается с ним через /api/..."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parent
ROOT = APP.parent
sys.path.insert(0, str(APP))

import excel_io  # noqa: E402
import store  # noqa: E402
import structure  # noqa: E402
import updater  # noqa: E402
from matcher import Matcher, display, key, tokens  # noqa: E402

WORK = ROOT / 'work'            # временные копии загруженных файлов
RESULTS = ROOT / 'Результаты'
EXAMPLE = ROOT / 'Пример'
LOCK = threading.Lock()
FILES = {}                       # id -> {name, path, sheets}
SESSION = {'files': [], 'methods': {}, 'outputs': {}}
RESTART = {'go': False}          # True — после ответа перезапуститься (установлено обновление)
STATUS_TEXT = {'memory': 'Из памяти', 'auto': 'Найдено автоматически', 'manual': 'Подтверждено вручную',
               'none': 'Нет в справочнике', 'skip': 'Не сопоставлено'}


def register(path, name):
    fid = uuid.uuid4().hex[:12]
    sheets = excel_io.preview(path)
    FILES[fid] = {'name': name, 'path': str(path), 'sheets': [s['name'] for s in sheets],
                  'demo': is_demo_file(Path(path).read_bytes())}
    return {'id': fid, 'name': name, 'sheets': sheets}


# ---------------- учебный пример ----------------
DEMO_HASHES = []                 # отпечатки файлов из папки «Пример» (считаются один раз)
DEMO_REAL = ('Учебный пример недоступен: в программе уже ваша настоящая база (справочник, память). '
             'Учебные файлы попали бы в неё как настоящие решения.')


def is_demo_file(data):
    """Файл из учебного примера? Сверяем по содержимому, а не по имени: копия из другой папки тоже узнаётся."""
    if not DEMO_HASHES:
        DEMO_HASHES.extend(hashlib.md5(p.read_bytes()).hexdigest() for p in EXAMPLE.iterdir()
                           if p.suffix.lower() in ('.xlsx', '.xlsm', '.docx'))
    return hashlib.md5(data).hexdigest() in DEMO_HASHES


def keep_demo_flag(file_is_demo):
    """Учебная база остаётся учебной, только пока в неё грузят учебные же файлы."""
    m = store.meta()
    if m.get('demo') and not file_is_demo:
        m.pop('demo')
        store.save_meta(m)


def matcher():
    m = store.meta()
    return Matcher(store.entries(), store.variants(), store.synonyms(), store.stopwords(), m['merges'])


# ---------------- справочник ----------------
def api_state(_):
    lst = store.entries()
    m = store.meta()
    return {'orgs': len(lst), 'with_id': sum(1 for e in lst if e.get('code') is not None),
            'structure': sum(1 for e in lst if e['kind'] == 'structure'),
            'variants': len(store.variants()), 'synonyms': len(store.synonyms()), 'results': str(RESULTS),
            'level_labels': m['level_labels'], 'pending': sum(1 for e in lst if e['kind'] == 'pending'),
            'structure_cols': m['structure_cols'], 'version': store.version(), 'user': store.user(),
            'is_admin': store.is_admin(), 'shared': store.is_shared(), 'data_dir': str(store.DATA),
            'todo': len(store.todo()), 'demo': store.is_demo(), 'app': updater.own(), 'update': updater.available()}


# ---------------- обновление программы ----------------
def api_update_status(_):
    return {'app': updater.own(), 'published': updater.published(), 'update': updater.available(),
            'shared': store.is_shared()}


def api_update_publish(_):
    return updater.publish()


def api_update_install(_):
    """Ставит новую версию и перезапускает программу на том же адресе — страница перезагрузится сама."""
    upd = updater.install()
    RESTART['go'] = True
    return upd


# ---------------- настройки: общая папка и администраторы ----------------
def api_settings(_):
    try:
        adm = store.admins()
    except ValueError:
        adm = []
    return {'data_dir': str(store.DATA), 'local_dir': str(store.LOCAL_DATA), 'shared': store.is_shared(),
            'available': store.DATA.is_dir(), 'user': store.user(), 'admins': adm,
            'is_admin': store.DATA.is_dir() and store.is_admin()}


DATA_FILES = ('orgs.json', 'variants.json', 'meta.json', 'synonyms.json', 'stopwords.json', 'structure_todo.json')


def api_connect(body):
    """Общая папка данных. Если в ней ещё нет данных — перенести туда текущие
    (так делает администратор один раз). Остальные просто подключаются к готовой папке."""
    path = Path(display(body.get('path')).strip('"'))
    if not display(body.get('path')) or not path.is_dir():
        raise ValueError(f'Папка не найдена: {path}. Проверьте путь (например, \\\\server\\Общая\\Эталон-данные).')
    probe = path / f'.probe_{uuid.uuid4().hex[:6]}'
    try:
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
    except OSError:
        raise ValueError('В эту папку нельзя записывать. Попросите ИТ дать права на запись всем пользователям программы.')
    if not (path / 'orgs.json').exists():
        if not body.get('copy'):
            return {'empty': True}
        if not store.is_admin():
            raise ValueError('Перенести данные в общую папку может только администратор')
        for name in DATA_FILES:
            src = store.DATA / name
            if src.exists():
                shutil.copy2(src, path / name)
        (path / 'access.json').write_text(json.dumps({'admins': store.admins() or [store.user()]},
                                                     ensure_ascii=False), encoding='utf-8')
    store.set_data_dir(path)
    return api_settings(None)


def api_disconnect(_):
    store.set_data_dir(None)
    return api_settings(None)


def api_admins_save(body):
    names = []
    for n in body.get('admins', []):
        n = display(n)
        if n and n.casefold() not in (x.casefold() for x in names):
            names.append(n)
    if store.user().casefold() not in (x.casefold() for x in names):
        raise ValueError('Себя из списка убрать нельзя — иначе вы потеряете права. Пусть это сделает другой администратор.')
    store.save_admins(names)
    return api_settings(None)


def api_orgs(_):
    return store.view()


def api_org_save(body):
    """Сторонняя организация: добавить (ID и аббревиатура — сами) или изменить.
    У узла структуры меняется только аббревиатура: название приходит из файла структуры."""
    lst = store.entries()
    name, ab, nid = display(body.get('name')), display(body.get('abbr')), body.get('nid')
    if nid:
        if not store.is_admin():
            raise ValueError('Изменять записи справочника может только администратор')
        e = next((x for x in lst if x['nid'] == nid), None)
        if e is None:
            raise ValueError('Запись не найдена')
    else:
        e = None
    if e is None or e['kind'] != 'structure':
        if not name:
            raise ValueError('Укажите наименование')
        for x in lst:
            if x is not e and x['kind'] != 'structure' and key(x['name']) == key(name):
                raise ValueError(f'Такая организация уже есть в справочнике: ID {x["code"]}')
    if ab:
        for x in lst:
            if x is not e and (x.get('abbr') or '').casefold() == ab.casefold():
                raise ValueError(f'Аббревиатура «{ab}» уже занята: ID {x["code"]}')
    if e is None:
        e = {'nid': store.new_nid('e'), 'code': None, 'name': name, 'abbr': ab, 'abbr_auto': False,
             'path': None, 'plv': None, 'kind': 'external', 'active': True}
        lst.append(e)
        structure.ensure_code(e['nid'], lst)
    else:
        if e['kind'] != 'structure':
            e['name'] = name
        if ab:
            e['abbr'], e['abbr_auto'] = ab, False
        elif e.get('code') is not None:
            structure.ensure_abbr(e, lst)
    store.save_entries(lst)
    return {'nid': e['nid'], 'code': e['code']}


def api_org_delete(body):
    """Удалить можно только стороннюю или исчезнувшую из структуры организацию."""
    lst = store.entries()
    e = next((x for x in lst if x['nid'] == body['nid']), None)
    if e is None:
        raise ValueError('Запись не найдена')
    if e['kind'] == 'structure' and e.get('active', True):
        raise ValueError('Организация есть в текущей структуре — её можно убрать только из файла структуры')
    store.backup('удаление организации')
    store.save_entries([x for x in lst if x is not e])
    data = store.variants()
    gone = [k for k, v in data.items() if e.get('code') is not None and v['code'] == e['code']]
    for k in gone:
        del data[k]
    store.save_variants(data)
    return {'removed_variants': len(gone)}


# ---------------- память ----------------
def api_memory(_):
    """Память; у каждой записи — актуальный ID (после объединений) и ссылка на запись справочника."""
    m = store.meta()
    nid_of = {e['code']: e['nid'] for e in store.entries() if e.get('code') is not None}
    out = []
    for k, v in store.variants().items():
        code = store.resolve_code(v['code'], m) if v['code'] is not None else None
        out.append(dict(v, key=k, code=code, nid=nid_of.get(code)))
    return sorted(out, key=lambda v: v['raw'].casefold())


def api_memory_save(body):
    """Меняет организацию у запомненного варианта (nid = None — «нет в справочнике»)."""
    data = store.variants()
    if body['key'] not in data:
        raise ValueError('Запись не найдена')
    code = None
    if body.get('nid'):
        lst = store.entries()
        code = structure.ensure_code(body['nid'], lst)['code']
        store.save_entries(lst)
    data[body['key']].update(code=code, source='manual')
    store.save_variants(data)
    return {'ok': True}


def api_memory_delete(body):
    store.backup('удаление из памяти')
    data = store.variants()
    for k in body['keys']:
        data.pop(k, None)
    store.save_variants(data)
    return {'ok': True}


# ---------------- архивные копии (закрытая папка администратора) ----------------
def api_archive_status(body):
    """auto=True — вызов при запуске программы: если пора, копия делается сама."""
    st = store.archive_status()
    st['made'], st['error'] = None, ''
    if body.get('auto') and st['dir'] and st['due']:
        try:
            with store.locked():
                st['made'] = store.make_archive().name
            st = dict(store.archive_status(), made=st['made'], error='')
        except (OSError, ValueError) as exc:
            st['error'] = str(exc) if isinstance(exc, ValueError) else f'Не удалось сделать копию: {exc}'
    return st


def api_archive_make(_):
    with store.locked():
        name = store.make_archive().name
    return dict(store.archive_status(), made=name, error='')


def api_archive_set(body):
    raw = display(body.get('path')).strip('"')
    if raw:
        path = Path(raw)
        if not path.is_dir():
            raise ValueError(f'Папка не найдена: {path}')
        data = store.DATA.resolve()
        if path.resolve() == data or data in path.resolve().parents:
            raise ValueError('Архивные копии нужно хранить не в папке с данными: если её удалят, пропадут и копии. '
                             'Выберите закрытую папку, например на своём диске.')
        probe = path / f'.probe_{uuid.uuid4().hex[:6]}'
        try:
            probe.write_text('ok', encoding='utf-8')
            probe.unlink()
        except OSError:
            raise ValueError('В эту папку нельзя записывать. Выберите другую.')
        store.set_archive_dir(path)
    else:
        store.set_archive_dir(None)
    return api_archive_status({'auto': True})


# ---------------- резервные копии ----------------
def api_backups(_):
    return store.list_backups()


def api_restore(body):
    saved = store.restore(body.get('id', ''))
    return {'ok': True, 'saved': saved}


# ---------------- словари ----------------
def api_dicts(_):
    return {'synonyms': store.synonyms(), 'stopwords': store.stopwords_raw()}


def api_dicts_save(body):
    groups = [{'main': display(g['main']), 'alts': [display(a) for a in g['alts'] if display(a)]}
              for g in body['synonyms'] if display(g.get('main'))]
    groups = [g for g in groups if g['alts']]
    words = lambda lst: sorted({t for w in lst for t in tokens(w)})
    stop = {'forms': words(body['stopwords']['forms']), 'service': words(body['stopwords']['service'])}
    store.backup('изменение словарей')
    store.save_dicts(groups, stop)
    return {'synonyms': len(groups), 'stopwords': len(stop['forms']) + len(stop['service'])}


def api_dicts_parse(body):
    """Читает правила синонимов из загруженного Excel. Ничего не сохраняет: правила добавляются
    в поле на экране «Словари», сохраняет их администратор кнопкой «Сохранить словари»."""
    return excel_io.read_synonyms(FILES[body['id']]['path'])


# ---------------- загрузка из Excel ----------------
def api_import_pairs(body):
    """Таблица соответствий для дашборда: вариант | ID | наименование | аббревиатура.
    Организации из неё попадают в справочник «на сверку» (сверяются при загрузке структуры)."""
    info, cols = FILES[body['id']], body['cols']
    order = ['variant', 'code', 'name', 'abbr']
    nums = [int(cols.get(k) or 0) for k in order]
    table = excel_io.read_table(info['path'], body['sheet'], int(body['header_row']), nums)
    header = excel_io.read_header(info['path'], body['sheet'], int(body['header_row']))
    if body.get('replace') and store.is_shared() and display(body.get('confirm')).upper() != 'ОЧИСТИТЬ':
        raise ValueError('Очистка общих данных не подтверждена: нужно ввести слово ОЧИСТИТЬ.')
    backup = store.backup('загрузка таблицы соответствий' + (' с чистого листа' if body.get('replace') else ''))
    lst = store.entries()
    if body.get('replace'):
        lst = []
        store.save_variants({})
        store.save_todo([])                       # досверка относилась к прежнему справочнику
        m = dict(store.meta(), merges=[])
    else:
        m = store.meta()
    by_code = {e['code']: e for e in lst if e.get('code') is not None}
    stats, pairs = Counter(), []
    for variant, code, name, ab in table:
        variant, name, ab = display(variant), display(name), display(ab)
        code = store.norm_code(code)
        if code is None:
            if variant or name:
                stats['no_code'] += 1
            continue
        e = by_code.get(code)
        if e is None:
            e = {'nid': store.new_nid('p'), 'code': code, 'name': name or variant, 'abbr': ab, 'abbr_auto': False,
                 'path': None, 'plv': None, 'kind': 'pending', 'active': True}
            lst.append(e)
            by_code[code] = e
            stats['orgs_added'] += 1
        elif e['kind'] in ('pending', 'external'):
            if name and e['name'] != name:
                e['name'] = name
            if ab and not e.get('abbr'):
                e['abbr'] = ab
        if variant and key(variant):
            pairs.append((key(variant), variant, code))
    # заголовки таблицы запоминаем — выгрузка для дашборда повторит их дословно
    m['dashboard_headers'] = [header[n - 1] if n and n - 1 < len(header) and header[n - 1] else d
                              for n, d in zip(nums, store.DEFAULT_META['dashboard_headers'])]
    if m.get('demo') and not info.get('demo'):
        m.pop('demo')                              # загружена настоящая таблица — база больше не учебная
    store.save_meta(m)
    store.save_entries(lst)
    seen = {}
    for k, _, code in pairs:
        if k in seen and seen[k] != code:
            stats['conflicts'] += 1
        seen[k] = code
    stats['pairs'] = len(seen)
    stats['pairs_new'] = store.remember(pairs, source='import') if pairs else 0
    return dict(stats, orgs_total=len(lst), pending=sum(1 for e in lst if e['kind'] == 'pending'), backup=backup)


def api_structure_plan(body):
    """Читает файл структуры и готовит сверку (ничего не сохраняет)."""
    info = FILES[body['id']]
    cols = [int(c) for c in body['cols'] if int(c or 0)]
    if not cols:
        raise ValueError('Укажите хотя бы один столбец уровня')
    rows = excel_io.read_table(info['path'], body['sheet'], int(body['header_row']), cols)
    nodes = structure.read_nodes(rows)
    if not nodes:
        raise ValueError('В выбранных столбцах нет названий')
    header = excel_io.read_header(info['path'], body['sheet'], int(body['header_row']))
    proposals = structure.plan(store.entries(), nodes, store.variants(), store.synonyms(), store.stopwords())
    SESSION['structure'] = {'nodes': nodes, 'cols': [header[c - 1] if c - 1 < len(header) else '' for c in cols],
                            'demo': info.get('demo')}
    levels = Counter(n['plv'][-1] for n in nodes)
    return {'proposals': proposals, 'nodes': store.view(nodes), 'levels': dict(levels),
            'old_count': sum(1 for e in store.entries() if e['kind'] == 'structure')}


def api_structure_todo(_):
    """Досверка: отложенные строки вместе с тем, что о них известно."""
    by_code = {e['code']: e for e in store.entries() if e['kind'] == 'pending' and e.get('code') is not None}
    items = []
    for t in store.todo():
        e = by_code.get(t['code'])
        if e:
            items.append(dict(t, name=e['name'], abbr=e.get('abbr', ''), old_path=e.get('old_path'),
                              was='structure' if e.get('old_path') else 'pending'))
    return {'items': items}


def api_structure_resolve(body):
    return structure.resolve(body.get('decisions') or [])


def api_org_relink(body):
    return structure.relink(body.get('nid'), body.get('to'))


def api_structure_apply(body):
    st = SESSION.get('structure')
    if not st:
        raise ValueError('Сначала загрузите файл структуры')
    res = structure.apply(store.entries(), st['nodes'], body['decisions'], st['cols'])
    keep_demo_flag(st.get('demo'))
    SESSION['structure'] = None
    return res


# ---------------- выгрузки ----------------
def _stamp():
    import datetime
    return datetime.datetime.now().strftime('%Y-%m-%d_%H-%M')


def api_export_data(body):
    """Выгрузка в Excel (в папку «Результаты»): таблица для дашборда, справочник или память."""
    RESULTS.mkdir(exist_ok=True)
    m = store.meta()
    lst = store.entries()
    by_code = {e['code']: e for e in lst if e.get('code') is not None}
    labels = [f'Уровень {i + 1}' for i in range(store.LEVELS)]
    tint = list(range(4, 4 + store.LEVELS))
    if body['what'] == 'dashboard':
        path = RESULTS / f'Таблица соответствий {_stamp()}.xlsx'
        rows = []
        for v in api_memory(None):
            code = store.resolve_code(v['code'], m) if v['code'] is not None else None
            e = by_code.get(code)
            if e is None:
                continue                        # «нет в справочнике» в таблицу для дашборда не идёт
            rows.append([v['raw'], e['code'], e['name'], e.get('abbr', '')] + store.levels_row(e))
        extra = []
        if m['merges']:
            extra.append(('Объединённые ID', ['Был ID', 'Стал ID', 'Дата'],
                          [[x['from'], x['to'], x.get('date', '')] for x in m['merges']], (12, 12, 12), []))
        auto = [[e['code'], e['name'], e['abbr']] + store.levels_row(e)
                for e in lst if e.get('abbr_auto') and e.get('code') is not None]
        if auto:
            extra.append(('Проверить аббревиатуры', ['ID', 'Наименование', 'Аббревиатура (предложена)'] + labels,
                          auto, (10, 50, 26) + (28,) * store.LEVELS, list(range(3, 3 + store.LEVELS))))
        excel_io.write_table(path, 'Соответствия', m['dashboard_headers'] + labels, rows,
                             (55, 10, 55, 24) + (30,) * store.LEVELS, tint, extra)
    elif body['what'] == 'orgs':
        path = RESULTS / f'Справочник организаций {_stamp()}.xlsx'
        kinds = {'structure': 'Структура', 'external': 'Сторонняя', 'pending': 'На сверке'}
        rows = [[e.get('code'), e['name'], e.get('abbr', ''), kinds[e['kind']] + ('' if e.get('active', True) else ' (нет в структуре)')]
                + store.levels_row(e) for e in lst if e.get('code') is not None or body.get('all')]
        excel_io.write_table(path, 'Организации', ['ID', 'Наименование', 'Аббревиатура', 'Вид'] + labels, rows,
                             (10, 55, 24, 22) + (30,) * store.LEVELS, tint)
    else:
        path = RESULTS / f'Память {_stamp()}.xlsx'
        rows = []
        for v in api_memory(None):
            e = by_code.get(store.resolve_code(v['code'], m)) if v['code'] is not None else None
            rows.append([v['raw'], e['code'] if e else None, e['name'] if e else 'Нет в справочнике',
                         e.get('abbr', '') if e else '', v.get('date', '')])
        excel_io.write_table(path, 'Варианты', ['Вариант написания', 'ID', 'Наименование', 'Аббревиатура', 'Дата'],
                             rows, (60, 10, 60, 24, 12))
    return {'name': path.name, 'folder': str(RESULTS)}


# ---------------- сопоставление рабочих файлов ----------------
def api_demo(_):
    if not store.is_demo():
        raise ValueError(DEMO_REAL)
    names = ['Заказы 1 квартал.xlsx', 'Заявки 2 квартал.xlsx', 'Список гостей выставки.docx']
    return [register(EXAMPLE / n, n) for n in names if (EXAMPLE / n).exists()]


def api_match(body):
    mt = matcher()
    counts, total, session_files = Counter(), 0, []
    for f in body['files']:
        info = FILES[f['id']]
        raws = excel_io.read_column(info['path'], f['sheet'], int(f['header_row']), int(f['col']))
        session_files.append(dict(f, raws=raws, name=info['name'], path=info['path']))
        for raw in raws:
            if raw:
                counts[raw] += 1
                total += 1
    # Написания, отличающиеся только регистром, пробелами, кавычками и т. п.,
    # объединяем в одну строку проверки: один вопрос вместо нескольких.
    groups = {}
    for raw, n in counts.items():
        groups.setdefault(key(raw) or raw, []).append((n, raw))
    items = []
    for spellings in groups.values():
        spellings.sort(key=lambda p: (-p[0], p[1]))
        r = mt.match(spellings[0][1])
        r.update(raw=spellings[0][1], count=sum(n for n, _ in spellings), raws=[raw for _, raw in spellings])
        items.append(r)
    order = {'ambiguous': 0, 'likely': 1, 'suggest': 2, 'notfound': 3, 'auto': 4, 'empty': 5}
    items.sort(key=lambda it: (order[it['status']], -it['count'], it['raw']))
    SESSION['files'] = session_files
    SESSION['methods'] = {raw: it['method'] for it in items for raw in it['raws']}
    return {'items': items, 'rows': total, 'spellings': len(counts)}


def customer_name(e):
    """Название для списка Заказчика. У филиала (уровень 4) добавляем организацию (уровень 3),
    чтобы было понятно, чей это филиал: «Московское отделение, Дубрава Сервис ООО».
    Если название организации уже есть в названии филиала — не повторяем."""
    if e.get('kind') != 'structure' or not e.get('plv') or e['plv'][-1] != 4 or len(e['path']) < 2:
        return e['name']
    org = next((n for n, lv in zip(e['path'][:-1], e['plv'][:-1]) if lv == 3), e['path'][-2])
    if key(org) and key(org) in key(e['name']):
        return e['name']
    return f"{e['name']}, {org}"


def api_export(body):
    # Под замком — только работа с общими данными (ID и память): это доли секунды.
    # Файлы (даже на тысячи строк) пишутся уже после, не задерживая коллег.
    with store.locked():
        lst = store.entries()
        by_nid = {e['nid']: e for e in lst}
        lost = [d for d in body['decisions'] if d.get('nid') and d['nid'] not in by_nid]
        if lost:
            raise ValueError('Пока вы проверяли список, администратор обновил справочник. '
                             'Нажмите «Сопоставить» ещё раз — решения из памяти подставятся сами.')
        fix_mode = body.get('mode') == 'fix'
        decisions = {raw: d for d in body['decisions'] for raw in d.get('raws') or [d['raw']]}
        # всем выбранным организациям нужен ID: у узла структуры, который встретился впервые, он появится сейчас
        for d in body['decisions']:
            if d.get('nid') in by_nid and d['kind'] in ('auto', 'manual'):
                structure.ensure_code(d['nid'], lst)
        store.save_entries(lst)

        def resolve(raw):
            d = decisions.get(raw) or {'kind': 'skip', 'nid': None}
            kind, e = d['kind'], by_nid.get(d.get('nid'))
            if kind == 'auto' and SESSION['methods'].get(raw) == 'memory':
                kind = 'memory'
            if kind in ('none', 'skip') or e is None:
                return [None, None, None] + [None] * store.LEVELS + [STATUS_TEXT['skip' if kind == 'skip' else 'none']]
            status = STATUS_TEXT[kind] + ('' if e.get('active', True) else ' (нет в текущей структуре)')
            return [e['code'], e['name'], e.get('abbr', '')] + store.levels_row(e) + [status]

        pairs = []
        if body.get('remember', True):
            for d in body['decisions']:
                e = by_nid.get(d.get('nid'))
                if d['kind'] in ('manual', 'auto') and e is not None or d['kind'] == 'none':
                    for raw in d.get('raws') or [d['raw']]:
                        if key(raw):
                            pairs.append((key(raw), raw, e['code'] if d['kind'] != 'none' else None))
        # обычный пользователь пополняет память, но не переписывает уже запомненное
        protect = not store.is_admin()
        mem = store.variants() if protect else {}
        blocked = sorted({raw for k, raw, code in pairs
                          if k in mem and mem[k]['code'] is not None and mem[k]['code'] != code}, key=str.casefold)
        saved = store.remember(pairs, protect=protect) if pairs else 0

    def new_name(raw):
        """Эталонное название для режима «для Заказчика» (None — оставить как в файле)."""
        d = decisions.get(raw)
        e = by_nid.get(d.get('nid')) if d and d['kind'] in ('auto', 'manual') else None
        return customer_name(e) if e else None

    RESULTS.mkdir(exist_ok=True)
    out_files, changes, kept = [], Counter(), Counter()
    SESSION['outputs'] = {}
    for f in SESSION['files']:
        base = Path((excel_io.fixed_name if fix_mode else excel_io.output_name)(f['name']))
        out, n = RESULTS / base.name, 2
        while out.exists():                       # не перезаписываем прежние результаты
            out, n = RESULTS / f'{base.stem}_{n}{base.suffix}', n + 1
        rows = sum(1 for r in f['raws'] if r)
        # для окна «Сравнить»: из какого файла и листа сделана копия
        SESSION['outputs'][out.name] = {'src': f['path'], 'src_name': f['name'], 'sheet': f['sheet'],
                                        'header_row': int(f['header_row']), 'col': int(f['col']),
                                        'mode': 'fix' if fix_mode else 'columns'}
        if fix_mode:
            fixed = excel_io.fix(f['path'], f['sheet'], int(f['header_row']), int(f['col']), f['raws'], new_name, out)
            for raw in f['raws']:
                if not raw:
                    continue
                new = new_name(raw)
                if new and new != raw:
                    changes[(f['name'], raw, new)] += 1
                elif not new:
                    kept[(f['name'], raw)] += 1
            out_files.append({'name': out.name, 'rows': rows, 'fixed': fixed,
                              'same': sum(1 for r in f['raws'] if r and new_name(r) == r)})
        else:
            matched = excel_io.export(f['path'], f['sheet'], int(f['header_row']), f['raws'], resolve, out)
            out_files.append({'name': out.name, 'rows': rows, 'matched': matched})
    SESSION['last'] = [f['name'] for f in out_files]
    order = lambda x: (x[0][0], x[0][1].casefold())
    return {'files': out_files, 'saved': saved, 'folder': str(RESULTS), 'mode': 'fix' if fix_mode else 'columns',
            'changes': [{'file': f, 'old': o, 'new': nw, 'count': c} for (f, o, nw), c in sorted(changes.items(), key=order)],
            'kept': [{'file': f, 'raw': r, 'count': c} for (f, r), c in sorted(kept.items(), key=order)],
            'new_ids': sum(1 for e in lst if e.get('abbr_auto')), 'memory_blocked': blocked}


def api_compare(body):
    """Исходный файл и сделанная из него копия — строка в строку, для окна «Сравнить»."""
    o = SESSION['outputs'].get(body.get('name'))
    if not o:
        raise ValueError('Сравнение доступно для файлов, сохранённых в этом сеансе. Сопоставьте файл ещё раз.')
    data = excel_io.compare(o['src'], result_file(body['name']), o['sheet'], o['header_row'])
    return dict(data, name=body['name'], src_name=o['src_name'], col=o['col'] - 1, mode=o['mode'])


def result_file(name):
    """Файл из папки «Результаты» по имени; другие папки недоступны."""
    path = RESULTS / Path(name).name
    if not name or path.name != name or not path.is_file():
        raise FileNotFoundError(name)
    return path


def zip_last():
    """Все файлы последнего сохранения одним архивом (собирается в памяти)."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in SESSION.get('last', []):
            z.write(result_file(name), name)
    return buf.getvalue()


def api_check(body):
    """Перед скачиванием: каких файлов уже нет в «Результатах» (папку могли очистить)."""
    names = [body['name']] if body.get('name') else SESSION.get('last', [])
    return {'missing': [n for n in names if not (RESULTS / Path(n).name).is_file()]}


def api_open(_):
    RESULTS.mkdir(exist_ok=True)
    os.startfile(RESULTS)        # открывает папку в Проводнике
    threading.Thread(target=_to_front, args=(RESULTS.name,), daemon=True).start()
    return {'ok': True, 'folder': str(RESULTS)}


def _to_front(name):
    """Windows открывает Проводник позади браузера — выводим окно папки вперёд."""
    import ctypes
    import time
    from ctypes import wintypes
    u = ctypes.windll.user32
    found = []

    def check(hwnd, _):
        buf = ctypes.create_unicode_buffer(260)
        u.GetClassNameW(hwnd, buf, 260)
        if buf.value == 'CabinetWClass' and u.IsWindowVisible(hwnd):
            u.GetWindowTextW(hwnd, buf, 260)
            if buf.value == name or buf.value.startswith(name + ' '):
                found.append(hwnd)
        return True
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(check)
    for _ in range(20):
        time.sleep(0.15)
        u.EnumWindows(cb, 0)
        if found:
            hwnd = found[0]
            # временно «присоединяемся» к активному окну: так Windows разрешает сменить его
            me = ctypes.windll.kernel32.GetCurrentThreadId()
            fg = u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)
            u.AttachThreadInput(me, fg, True)
            u.ShowWindow(hwnd, 9)                 # 9 = восстановить, если свёрнуто
            u.SetForegroundWindow(hwnd)
            u.BringWindowToTop(hwnd)
            u.AttachThreadInput(me, fg, False)
            return


GET = {'/api/state': api_state, '/api/orgs': api_orgs, '/api/memory': api_memory, '/api/dicts': api_dicts,
       '/api/settings': api_settings, '/api/structure/todo': api_structure_todo, '/api/update/status': api_update_status}
POST = {'/api/demo': api_demo, '/api/match': api_match, '/api/export': api_export, '/api/open': api_open, '/api/check': api_check,
        '/api/memory/save': api_memory_save, '/api/memory/delete': api_memory_delete,
        '/api/org/save': api_org_save, '/api/org/delete': api_org_delete, '/api/dicts/save': api_dicts_save,
        '/api/dicts/parse': api_dicts_parse, '/api/compare': api_compare,
        '/api/import-pairs': api_import_pairs, '/api/structure/plan': api_structure_plan,
        '/api/structure/apply': api_structure_apply, '/api/structure/resolve': api_structure_resolve,
        '/api/org/relink': api_org_relink, '/api/export-data': api_export_data,
        '/api/settings/connect': api_connect, '/api/settings/disconnect': api_disconnect,
        '/api/admins/save': api_admins_save, '/api/backups': api_backups, '/api/backup/restore': api_restore,
        '/api/archive/status': api_archive_status, '/api/archive/make': api_archive_make,
        '/api/archive/set': api_archive_set,
        '/api/update/publish': api_update_publish, '/api/update/install': api_update_install}
# эти действия меняют общие данные — выполняются под замком (см. store.locked)
WRITES = {'/api/memory/save', '/api/memory/delete', '/api/org/save', '/api/org/delete',
          '/api/dicts/save', '/api/import-pairs', '/api/structure/apply', '/api/admins/save',
          '/api/backup/restore', '/api/structure/resolve', '/api/org/relink'}
# а эти доступны только администраторам
ADMIN = {'/api/org/delete', '/api/structure/resolve', '/api/org/relink', '/api/dicts/save', '/api/import-pairs', '/api/structure/plan',
         '/api/structure/apply', '/api/admins/save', '/api/memory/save', '/api/memory/delete',
         '/api/backups', '/api/backup/restore', '/api/archive/status', '/api/archive/make', '/api/archive/set',
         '/api/update/publish'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _run(self, fn, arg, path=''):
        try:
            with LOCK:
                if path in ADMIN and not store.is_admin():
                    raise ValueError('Это действие доступно только администратору справочника')
                if path in WRITES:
                    with store.locked():
                        result = fn(arg)
                else:
                    result = fn(arg)
            self._send(200, result)
            if RESTART['go']:
                threading.Thread(target=self.server.shutdown, daemon=True).start()
        except Exception as exc:                     # ошибку показываем пользователю, а не роняем сервер
            text = str(exc) if isinstance(exc, ValueError) else f'{type(exc).__name__}: {exc}'
            self._send(500, {'error': text})

    def _attachment(self, name, data):
        """Отдаёт файл браузеру как скачивание — он попадёт в папку «Загрузки» пользователя."""
        quoted = urllib.parse.quote(name)
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Disposition', f"attachment; filename=\"download\"; filename*=UTF-8''{quoted}")
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        if path == '/':
            self._send(200, (APP / 'web' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif path in ('/api/download', '/api/download-all'):
            try:
                with LOCK:
                    if path == '/api/download':
                        name = urllib.parse.parse_qs(url.query).get('name', [''])[0]
                        data = result_file(name).read_bytes()
                    else:
                        name, data = 'Результаты сопоставления.zip', zip_last()
                self._attachment(name, data)
            except FileNotFoundError:
                self._send(404, {'error': 'Файл не найден в папке «Результаты». Возможно, его удалили.'})
        elif path in GET:
            self._run(GET[path], None)
        else:
            self._send(404, {'error': 'not found'})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        data = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if path == '/api/upload':
            name = urllib.parse.unquote(self.headers.get('X-Filename', 'file.xlsx'))

            def upload(_):
                excel_io.kind(name)              # проверка формата с понятным сообщением
                if not store.is_demo() and is_demo_file(data):
                    raise ValueError('это файл из учебного примера, а в программе уже ваша настоящая база — '
                                     'учебные данные попали бы в неё как настоящие решения.')
                target = WORK / f'{uuid.uuid4().hex[:8]}_{Path(name).name}'
                target.write_bytes(data)
                return register(target, Path(name).name)
            self._run(upload, None)
        elif path == '/api/shutdown':
            self._send(200, {'ok': True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif path in POST:
            self._run(POST[path], json.loads(data.decode('utf-8') or '{}'), path)
        else:
            self._send(404, {'error': 'not found'})


class Server(ThreadingHTTPServer):
    # в Windows «переиспользование адреса» позволяет двум программам занять один порт — запрещаем
    allow_reuse_address = False
    daemon_threads = True


def main():
    store.seed_demo()
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(exist_ok=True)
    httpd = None
    # после установки обновления новая версия занимает тот же порт: открытая страница просто перезагрузится
    same = int(sys.argv[sys.argv.index('--port') + 1]) if '--port' in sys.argv else None
    if same:
        for _ in range(50):
            try:
                httpd = Server(('127.0.0.1', same), Handler)
                port = same
                break
            except OSError:             # прежняя версия ещё не освободила порт
                time.sleep(0.2)
    for port in ([] if httpd else range(8765, 8790)):
        try:
            httpd = Server(('127.0.0.1', port), Handler)
            break
        except OSError:                 # порт занят (например, программа уже запущена) — берём следующий
            continue
    if httpd is None:
        raise SystemExit('Не нашлось свободного порта 8765–8789')
    url = f'http://127.0.0.1:{port}/'
    print(f'Программа запущена (версия {updater.own()["version"]}):', url)
    print('Не закрывайте это окно, пока работаете. Чтобы завершить — закройте его.')
    if '--no-browser' not in sys.argv and not same:
        webbrowser.open(url)
    httpd.serve_forever()
    httpd.server_close()
    shutil.rmtree(WORK, ignore_errors=True)
    if RESTART['go']:
        print('Обновление установлено — перезапуск…')
        args = [a for a in sys.argv[1:] if a != '--port' and a != str(same)]
        subprocess.Popen([sys.executable, '-I', '-B', str(APP / 'server.py'), *args, '--port', str(port)], cwd=str(ROOT))


if __name__ == '__main__':
    main()
