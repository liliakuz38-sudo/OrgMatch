"""Обновление программы через общую папку.

Администратор нажимает «Опубликовать обновление» — папка app копируется в
<общая папка данных>\\Обновление\\app, рядом кладётся version.json.
У остальных при запуске программа сравнивает номер версии и предлагает установить:
новая app копируется рядом (app.new), текущая переименовывается в app_прежняя,
app.new — в app. Данные, settings.json и «Результаты» не затрагиваются.
"""
import datetime
import json
import shutil
from pathlib import Path

import store

APP = Path(__file__).resolve().parent
ROOT = APP.parent
GUIDE = 'Инструкция.txt'
SKIP = shutil.ignore_patterns('__pycache__', '*.pyc', '*.tmp')


def _read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def own():
    """Версия этой программы (номер растёт с каждой доработкой)."""
    return _read(APP / 'version.json') or {'version': 0, 'date': '', 'data_format': 0}


def folder():
    return store.DATA / 'Обновление'


def published():
    """Версия, лежащая в общей папке; None — обновлений ещё не публиковали (или данные локальные)."""
    if not store.is_shared():
        return None
    return _read(folder() / 'version.json')


def available():
    """Опубликованная версия, если она новее этой программы."""
    p = published()
    if p and int(p.get('version') or 0) > int(own()['version']):
        return {k: p.get(k) for k in ('version', 'date', 'user', 'published')}
    return None


def publish():
    """Администратор кладёт свою версию программы в общую папку."""
    if not store.is_shared():
        raise ValueError('Обновление публикуется в общую папку данных, а сейчас данные хранятся на этом ПК. '
                         'Подключите общую папку в «Настройках».')
    store.check_dir()
    me, p = own(), published()
    if p and int(p.get('version') or 0) > int(me['version']):
        raise ValueError(f'В общей папке уже лежит более новая версия ({p["version"]} от {p.get("date")}). '
                         f'Сначала установите её у себя.')
    if p and int(p.get('version') or 0) == int(me['version']):
        raise ValueError(f'Версия {me["version"]} уже опубликована ({p.get("published")}, {p.get("user")}).')
    dst = folder()
    dst.mkdir(exist_ok=True)
    # сначала убираем version.json: пока идёт копирование, никто не начнёт ставить полуготовую версию
    (dst / 'version.json').unlink(missing_ok=True)
    tmp, cur = dst / 'app.new', dst / 'app'
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        shutil.copytree(APP, tmp, ignore=SKIP)
        if (ROOT / GUIDE).exists():
            shutil.copy2(ROOT / GUIDE, tmp / GUIDE)
        shutil.rmtree(cur, ignore_errors=True)
        tmp.rename(cur)
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError(f'Не удалось скопировать программу в общую папку: {exc}')
    info = dict(me, user=store.user(), published=datetime.datetime.now().strftime('%d.%m.%Y %H:%M'))
    (dst / 'version.json').write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding='utf-8')
    return info


def install():
    """Ставит опубликованную версию вместо этой. После — программу нужно перезапустить."""
    upd = available()
    if not upd:
        raise ValueError('Новой версии в общей папке нет')
    src = folder() / 'app'
    new, old = ROOT / 'app.new', ROOT / 'app_прежняя'
    shutil.rmtree(new, ignore_errors=True)
    try:
        shutil.copytree(src, new, ignore=SKIP)
        got = _read(new / 'version.json') or {}
        if got.get('version') != upd['version'] or not (new / 'server.py').exists():
            raise OSError('в общей папке неполная копия программы')
    except OSError as exc:
        shutil.rmtree(new, ignore_errors=True)
        raise ValueError(f'Не удалось скопировать обновление: {exc}. Программа не изменилась.')
    shutil.rmtree(old, ignore_errors=True)
    try:
        APP.rename(old)
    except OSError as exc:
        shutil.rmtree(new, ignore_errors=True)
        raise ValueError(f'Не удалось заменить папку app: {exc}. Закройте открытые файлы из папки программы '
                         f'и повторите. Программа не изменилась.')
    try:
        new.rename(APP)
    except OSError as exc:
        old.rename(APP)                         # возвращаем как было
        shutil.rmtree(new, ignore_errors=True)
        raise ValueError(f'Не удалось заменить папку app: {exc}. Программа не изменилась.')
    guide = APP / GUIDE
    if guide.exists():
        try:
            shutil.copy2(guide, ROOT / GUIDE)
            guide.unlink()
        except OSError:
            pass                                # инструкция — не главное
    return upd
