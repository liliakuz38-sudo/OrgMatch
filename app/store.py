"""Хранение данных программы. Всё лежит в папке data:

  orgs.json      справочник — список записей (см. ниже)
  variants.json  память: вариант написания -> ID
  meta.json      настройки: названия уровней, заголовки таблицы для дашборда, журнал объединений
  synonyms.json, stopwords.json — словари

Запись справочника:
  nid        внутренний ключ записи (не меняется, пользователю не показывается)
  code       ID — тот самый, что идёт в дашборд; None, пока организация не встречалась в файлах
  name       эталонное наименование (для узла структуры — его собственное название на своём уровне)
  abbr       аббревиатура; abbr_auto=True — предложена программой, стоит проверить
  path, plv  для узла структуры: цепочка названий от верхнего уровня и номера уровней этих названий
  kind       'structure' — из файла структуры, 'external' — сторонняя организация,
             'pending'   — загружена из таблицы соответствий и ещё не сверена со структурой
  active     False — организация с ID исчезла из структуры (запись хранится, чтобы не потерять ID)
"""
import contextlib
import datetime
import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_DATA = ROOT / 'data'
SETTINGS = ROOT / 'settings.json'      # настройки этого компьютера: где лежат данные
LEVELS = 4
KEEP_BACKUPS = 40                      # сколько последних резервных копий хранить
KEEP_DAILY_DAYS = 60                   # ежедневные копии хранятся столько дней
DEMO_DATA = ROOT / 'Пример' / 'Учебные данные'   # учебные данные: копируются в пустую папку data
NO_RESTORE = {'access.json', 'program.json'}   # администраторов и версию данных при восстановлении не откатываем
PROGRAM = 'program.json'               # в папке данных: каким форматом данных она уже записана
DEFAULT_META = {
    'level_labels': ['Уровень 1', 'Уровень 2', 'Уровень 3', 'Уровень 4'],
    'structure_cols': [],          # заголовки столбцов уровней в последнем загруженном файле структуры
    'dashboard_headers': ['Наименование организации', 'ID', 'Полное наименование', 'Аббревиатура'],
    'merges': [],                  # [{'from': ID, 'to': ID, 'date': ...}]
}


# ---------------- где лежат данные ----------------
def settings():
    try:
        return json.loads(SETTINGS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_settings(obj):
    SETTINGS.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf-8')


def _data_dir():
    shared = settings().get('data_dir')
    return Path(shared) if shared else LOCAL_DATA


DATA = _data_dir()


def set_data_dir(path):
    """path = None — снова локальная папка data."""
    global DATA
    s = settings()
    if path:
        s['data_dir'] = str(path)
    else:
        s.pop('data_dir', None)
    save_settings(s)
    DATA = _data_dir()


def is_shared():
    return DATA != LOCAL_DATA


def check_dir():
    if not DATA.is_dir():
        raise ValueError(f'Папка с данными недоступна: {DATA}. Проверьте подключение к сети '
                         f'или выберите папку в разделе «Настройки».')


def user():
    """Имя пользователя Windows — по нему узнаём администратора и подписываем решения."""
    return os.environ.get('USERNAME') or os.environ.get('USER') or 'unknown'


# ---------------- права ----------------
def admins():
    """Список администраторов общей папки. В локальной папке администратор — любой."""
    return _read('access.json', {}).get('admins', [])


def is_admin():
    lst = admins()
    return not lst or user().casefold() in (a.casefold() for a in lst)


def save_admins(lst):
    _write('access.json', {'admins': lst})


# ---------------- чтение и запись ----------------
def _retry(fn, tries=60):
    """Сетевая папка: файл может быть на миг занят другим пользователем — пробуем ещё раз."""
    for i in range(tries):
        try:
            return fn()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)


def _read(name, default):
    check_dir()
    path = DATA / name
    if not path.exists():
        return default
    return json.loads(_retry(lambda: path.read_text(encoding='utf-8')))


def _write(name, obj):
    """Пишет во временный файл и подменяет им основной — файл не испортится при сбое."""
    check_dir()
    fd, tmp = tempfile.mkstemp(dir=DATA, suffix='.tmp')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    _retry(lambda: os.replace(tmp, DATA / name))


def version():
    """Отметка времени последнего изменения данных — страница по ней узнаёт, что коллеги что-то сохранили."""
    try:
        return max((f.stat().st_mtime for f in DATA.glob('*.json')), default=0)
    except OSError:
        return 0


@contextlib.contextmanager
def locked(wait=20, stale=60):
    """Замок на время изменения данных: пока один пользователь сохраняет, другой ждёт.
    Внутри замка функции читают свежие данные с диска, меняют их и записывают —
    поэтому изменения двух пользователей не затирают друг друга.
    Замок старше stale секунд считается брошенным (например, компьютер выключили) и снимается."""
    check_dir()
    lock = DATA / '.lock'
    start = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps({'user': user(), 'time': time.time()}).encode('utf-8'))
            os.close(fd)
            break
        except (FileExistsError, PermissionError):     # PermissionError — замок как раз удаляют
            try:
                info = json.loads(lock.read_text(encoding='utf-8') or '{}')
            except (OSError, ValueError):
                info = {}
            if time.time() - float(info.get('time') or time.time()) > stale:
                _unlink(lock)
                continue
            if time.time() - start > wait:
                raise ValueError(f'Данные сейчас сохраняет {info.get("user", "другой пользователь")}. '
                                 f'Подождите немного и повторите.')
            time.sleep(0.2)
    try:
        check_format()
        try:
            daily_backup()
        except OSError:
            pass                  # копия «на день» не должна мешать сохранению
        yield
    finally:
        _unlink(lock)


def app_format():
    """Формат данных, который понимает эта версия программы (растёт, только когда меняется устройство данных)."""
    try:
        return int(json.loads((Path(__file__).resolve().parent / 'version.json').read_text(encoding='utf-8'))['data_format'])
    except (OSError, ValueError, KeyError):
        return 0


def check_format():
    """Старая версия программы не должна записывать данные, которые уже сохранила новая:
    она может не знать новых полей и испортить их. Новая версия отмечает свой формат в program.json."""
    mine, base = app_format(), int(_read(PROGRAM, {}).get('data_format') or 0)
    if base > mine:
        raise ValueError('Общие данные уже сохранены более новой версией программы — ваша версия устарела, '
                         'и сохранять изменения в ней нельзя. Установите обновление (полоса вверху экрана) '
                         'или попросите администратора опубликовать новую версию.')
    if base < mine:
        _write(PROGRAM, {'data_format': mine, 'user': user(),
                         'time': datetime.datetime.now().isoformat(timespec='seconds')})


def _unlink(path):
    """Удалить файл замка. Если его в этот миг читает другой пользователь, Windows не даст удалить —
    пробуем ещё раз (до 3 секунд)."""
    for _ in range(30):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.1)


def entries():
    return _read('orgs.json', [])


def save_entries(lst):
    _write('orgs.json', lst)


def meta():
    return dict(DEFAULT_META, **_read('meta.json', {}))


def is_demo():
    """В программе учебная база (из «Пример\\Учебные данные»), а не настоящая."""
    return bool(meta().get('demo'))


def save_meta(m):
    _write('meta.json', m)


def variants():
    return _read('variants.json', {})


def save_variants(data):
    _write('variants.json', data)


def todo():
    """Досверка структуры: строки, решение по которым отложено ([{code, status, nid, candidates}])."""
    return _read('structure_todo.json', [])


def save_todo(items):
    _write('structure_todo.json', items)


def synonyms():
    return _read('synonyms.json', [])


def stopwords():
    """Слова, которые не мешают сравнению: из словаря + встроенный список правовых форм
    (ООО, АО, ПАО, МКПАО, АНО, ДПО…) — он действует всегда, даже если словарь заменили."""
    from abbr import FORMS
    words = _read('stopwords.json', {})
    own = list(words.get('forms', [])) + list(words.get('service', []))
    return own + sorted(FORMS - set(own))


def stopwords_raw():
    return _read('stopwords.json', {'forms': [], 'service': []})


def save_dicts(synonym_groups, stop):
    _write('synonyms.json', synonym_groups)
    _write('stopwords.json', stop)


def _copy_data(target, reason):
    target.mkdir(parents=True, exist_ok=True)
    for f in DATA.glob('*.json'):
        _retry(lambda: shutil.copy2(f, target / f.name))
    info = {'user': user(), 'reason': reason, 'time': datetime.datetime.now().isoformat(timespec='seconds'),
            'orgs': _count(target / 'orgs.json'), 'variants': _count(target / 'variants.json')}
    (target / '_info.txt').write_text(json.dumps(info, ensure_ascii=False), encoding='utf-8')


def _count(path):
    try:
        return len(json.loads(path.read_text(encoding='utf-8')))
    except (OSError, ValueError):
        return None


def backup(reason=''):
    """Копия всех данных перед крупным изменением: backup\\дата-время_пользователь.
    Хранятся последние KEEP_BACKUPS копий (старые резервные копии удаляются)."""
    root = DATA / 'backup'
    base = datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S') + '_' + user()
    root.mkdir(parents=True, exist_ok=True)
    target, n = root / base, 2
    while True:                       # две копии в одну секунду не должны затирать друг друга
        try:
            target.mkdir()
            break
        except FileExistsError:
            target, n = root / f'{base}_{n}', n + 1
    _copy_data(target, reason)
    old = sorted((d for d in root.iterdir() if d.is_dir() and d.name[:4].isdigit()), key=lambda d: d.name)
    for d in old[:-KEEP_BACKUPS]:
        shutil.rmtree(d, ignore_errors=True)
    return str(target)


def daily_backup():
    """Первое изменение за день сохраняет копию «как было утром» в backup\\daily\\дата.
    Хранятся KEEP_DAILY_DAYS дней — чтобы откатиться, даже если ошибку заметили не сразу."""
    if not (DATA / 'orgs.json').exists():
        return
    root = DATA / 'backup' / 'daily'
    today = datetime.date.today()
    target = root / today.isoformat()
    if target.is_dir():
        return
    tmp = root / f'.{today.isoformat()}_{uuid.uuid4().hex[:6]}'
    _copy_data(tmp, 'ежедневная копия')
    try:
        os.replace(tmp, target)
    except OSError:               # копию за сегодня уже сделал коллега
        shutil.rmtree(tmp, ignore_errors=True)
    edge = (today - datetime.timedelta(days=KEEP_DAILY_DAYS)).isoformat()
    for d in root.iterdir():
        if d.is_dir() and d.name[:4].isdigit() and d.name < edge:
            shutil.rmtree(d, ignore_errors=True)


def _backup_dirs():
    root = DATA / 'backup'
    out = []
    for kind, folder in (('change', root), ('daily', root / 'daily')):
        if folder.is_dir():
            out += [(kind, d) for d in folder.iterdir() if d.is_dir() and d.name[:4].isdigit()]
    return out


def list_backups():
    """Резервные копии для экрана «Резервные копии»: новые сверху."""
    out = []
    for kind, d in _backup_dirs():
        try:
            info = json.loads((d / '_info.txt').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            info = {}
        name = d.name
        when = info.get('time') or (name[:10] + ' ' + name[11:19].replace('-', ':') if kind == 'change' else name)
        if not info.get('user') and kind == 'change':
            info['user'] = name[20:]
        count = lambda fname: info[fname[:-5]] if fname[:-5] in info else _count(d / fname)
        out.append({'id': ('daily/' if kind == 'daily' else '') + name, 'kind': kind,
                    'time': when.replace('T', ' '), 'user': info.get('user', ''), 'reason': info.get('reason', ''),
                    'orgs': count('orgs.json'), 'variants': count('variants.json')})
    return sorted(out, key=lambda b: (b['time'], b['kind'] == 'change', b['id']), reverse=True)


def restore(backup_id):
    """Вернуть данные из резервной копии. Перед этим текущее состояние тоже сохраняется в копию,
    поэтому восстановление можно отменить. Список администраторов не откатывается."""
    src = next((d for kind, d in _backup_dirs()
                if ('daily/' if kind == 'daily' else '') + d.name == backup_id), None)
    if src is None or not (src / 'orgs.json').exists():
        raise ValueError('Резервная копия не найдена')
    saved = backup('перед восстановлением')
    for f in src.glob('*.json'):
        if f.name not in NO_RESTORE:
            _write(f.name, json.loads(_retry(lambda: f.read_text(encoding='utf-8'))))
    if not (src / 'structure_todo.json').exists():     # копия сделана до досверки — досверки в ней нет
        _write('structure_todo.json', [])
    return saved


def seed_demo():
    """Новая установка без общей папки: в пустую папку data кладутся учебные данные.
    Если в data уже что-то есть — ничего не трогаем."""
    if is_shared() or (LOCAL_DATA / 'orgs.json').exists() or not (DEMO_DATA / 'orgs.json').exists():
        LOCAL_DATA.mkdir(exist_ok=True)
        return
    LOCAL_DATA.mkdir(exist_ok=True)
    for f in DEMO_DATA.glob('*.json'):
        shutil.copy2(f, LOCAL_DATA / f.name)


# ---------------- архивные копии в закрытую папку администратора ----------------
ARCHIVE_PREFIX = 'Эталон-база_'
ARCHIVE_EVERY_DAYS = 30        # как часто делать архивную копию автоматически
ARCHIVE_KEEP_DAYS = 731        # сколько хранить (24 месяца)


def archive_dir():
    """Папка для архивных копий — своя у каждого администратора (хранится в settings.json на его ПК)."""
    path = settings().get('archive_dir')
    return Path(path) if path else None


def set_archive_dir(path):
    s = settings()
    if path:
        s['archive_dir'] = str(path)
    else:
        s.pop('archive_dir', None)
    save_settings(s)


def _archive_date(f):
    try:
        return datetime.date.fromisoformat(f.name[len(ARCHIVE_PREFIX):len(ARCHIVE_PREFIX) + 10])
    except ValueError:
        return None


def archives():
    """Архивные копии в папке администратора: [(дата, файл)], новые сверху."""
    folder = archive_dir()
    if not folder or not folder.is_dir():
        return []
    out = [(_archive_date(f), f) for f in folder.glob(ARCHIVE_PREFIX + '*.zip')]
    return sorted([x for x in out if x[0]], key=lambda x: x[1].name, reverse=True)


def make_archive():
    """Архив всех данных (справочник, память, словари, администраторы) в папку администратора.
    Хранятся копии за ARCHIVE_KEEP_DAYS дней, старые удаляются."""
    import zipfile
    folder = archive_dir()
    if not folder:
        raise ValueError('Не указана папка для архивных копий (Настройки → «Архивные копии»).')
    if not folder.is_dir():
        raise ValueError(f'Папка для архивных копий недоступна: {folder}')
    files = sorted(DATA.glob('*.json'))
    if not any(f.name == 'orgs.json' for f in files):
        raise ValueError('В папке данных нет справочника — копировать нечего.')
    today = datetime.date.today().isoformat()
    target, n = folder / f'{ARCHIVE_PREFIX}{today}.zip', 2
    while target.exists():
        target, n = folder / f'{ARCHIVE_PREFIX}{today}_{n}.zip', n + 1
    tmp = folder / f'.{target.name}.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.writestr(f.name, _retry(lambda: f.read_bytes()))
        z.writestr('Как восстановить.txt',
                   'Архивная копия базы «Эталон» от ' + today + ' (' + user() + ').\r\n'
                   'Чтобы вернуть базу: закройте программу у всех, распакуйте эти файлы .json\r\n'
                   'в папку данных (общую сетевую папку) с заменой и снова запустите программу.\r\n'
                   'Подробнее — Инструкция.txt, раздел «Архивные копии».\r\n')
    os.replace(tmp, target)
    edge = datetime.date.today() - datetime.timedelta(days=ARCHIVE_KEEP_DAYS)
    for day, f in archives():
        if day < edge:
            try:
                f.unlink()
            except OSError:
                pass
    return target


def archive_status():
    folder = archive_dir()
    lst = archives()
    last = lst[0][0] if lst else None
    age = (datetime.date.today() - last).days if last else None
    return {'dir': str(folder) if folder else '', 'available': bool(folder and folder.is_dir()),
            'last': last.isoformat() if last else None, 'last_file': lst[0][1].name if lst else None,
            'age': age, 'count': len(lst), 'due': age is None or age >= ARCHIVE_EVERY_DAYS,
            'every': ARCHIVE_EVERY_DAYS}


def new_nid(prefix='e'):
    return prefix + uuid.uuid4().hex[:12]


def norm_code(value):
    """Код из Excel может прийти как 12, 12.0 или '12' — приводим к одному виду."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, int):
        return value
    text = ' '.join(str(value).split())
    if not text:
        return None
    return int(text) if text.isdigit() else text


def next_code(lst, extra=()):
    nums = [e['code'] for e in lst if isinstance(e.get('code'), int)] + [c for c in extra if isinstance(c, int)]
    return max(nums, default=0) + 1


def resolve_code(code, m=None):
    """ID после объединений: если 333 объединили с 229, вернёт 229."""
    merged = {x['from']: x['to'] for x in (m or meta())['merges']}
    guard = 0
    while code in merged and guard < 20:
        code, guard = merged[code], guard + 1
    return code


def remember(pairs, source='manual', protect=False):
    """pairs: [(ключ, название как в файле, ID или None)]. Возвращает число новых или изменённых записей.
    protect=True (обычный пользователь): уже запомненную организацию не перезаписываем —
    исправить запись в памяти может только администратор."""
    data = variants()
    today = datetime.date.today().isoformat()
    added = 0
    for key, raw, code in pairs:
        old = data.get(key)
        if old and old['code'] == code:
            continue
        if protect and old and old['code'] is not None:
            continue
        added += 1
        data[key] = {'raw': raw, 'code': code, 'date': today, 'source': source, 'user': user()}
    save_variants(data)
    return added


def level_of(e):
    """Номер уровня записи (1–4); у сторонних — 0."""
    return e['plv'][-1] if e.get('kind') == 'structure' and e.get('plv') else 0


def levels_row(e, m=None):
    """Названия по уровням 1–4 для столбцов «Уровень 1…4» (пусто, где уровня нет)."""
    row = [''] * LEVELS
    if e.get('path'):
        for name, lv in zip(e['path'], e['plv']):
            if 1 <= lv <= LEVELS:
                row[lv - 1] = name
    return row


def chain_text(e):
    return ' → '.join(e['path']) if e.get('path') else e['name']


def view(lst=None):
    """Справочник для страницы программы."""
    lst = entries() if lst is None else lst
    return [dict(e, level=level_of(e)) for e in lst]
