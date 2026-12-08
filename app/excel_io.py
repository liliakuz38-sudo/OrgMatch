"""Чтение и запись файлов Excel и Word. Исходные файлы только читаются, результат пишется в копию.
Word обрабатывается в docx_io.py, здесь — Excel и общий «вход» для обоих форматов."""
import datetime
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill

import docx_io
from matcher import display

KEYWORDS = ('организац', 'предприят', 'компан', 'работодат', 'наименован', 'юр', 'общество',
            'заказчик', 'покупател', 'контрагент')


def _fmt(v):
    if v is None:
        return ''
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.strftime('%d.%m.%Y')
    return display(v)


EXCEL = ('.xlsx', '.xlsm')
WORD = ('.docx',)
SUPPORTED = EXCEL + WORD


def kind(path):
    """'excel' или 'word' по расширению; для неподдерживаемых — понятная ошибка."""
    ext = Path(path).suffix.lower()
    if ext in EXCEL:
        return 'excel'
    if ext in WORD:
        return 'word'
    if ext in ('.xls', '.doc'):
        app = 'Excel' if ext == '.xls' else 'Word'
        new = '.xlsx' if ext == '.xls' else '.docx'
        raise ValueError(f'Старый формат {ext} не поддерживается. Откройте файл в {app} и сохраните '
                         f'как {new} (Файл → Сохранить как).')
    raise ValueError('Поддерживаются файлы Excel (.xlsx, .xlsm) и Word (.docx)')


def _sheet_info(name, rows):
    """Первые 14 строк + догадка, где заголовок и какой столбец с названиями."""
    rows = [[_fmt(v) for v in r[:40]] for r in rows[:14]]
    width = max((max((i + 1 for i, v in enumerate(r) if v), default=0) for r in rows), default=0)
    rows = [(r + [''] * width)[:width] for r in rows]
    header_row = 1
    for i, r in enumerate(rows[:10]):
        filled = [v for v in r if v]
        if len(filled) >= 2 and i + 1 < len(rows) and any(rows[i + 1]):
            header_row = i + 1
            break
    col = 0
    if rows:
        for i, v in enumerate(rows[header_row - 1]):
            if any(k in v.casefold() for k in KEYWORDS):
                col = i + 1
                break
    return {'name': name, 'rows': rows, 'header_row': header_row, 'col': col}


def preview(path):
    """Предпросмотр всех листов книги Excel или всех таблиц документа Word."""
    if kind(path) == 'word':
        return [_sheet_info(name, rows) for name, rows in docx_io.sheet_rows(path)]
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return [_sheet_info(ws.title, [list(r) for r in ws.iter_rows(min_row=1, max_row=14, max_col=40,
                                                                    values_only=True)])
                for ws in wb.worksheets]
    finally:
        wb.close()


def _all_rows(path, sheet, header_row):
    """Строки под заголовком (Excel — лист, Word — таблица)."""
    if kind(path) == 'word':
        return docx_io.read_rows(path, sheet)[header_row:]
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return [list(r) for r in wb[sheet].iter_rows(min_row=header_row + 1, values_only=True)]
    finally:
        wb.close()


def read_column(path, sheet, header_row, col):
    """Значения выбранного столбца под заголовком (по одной строке на строку листа)."""
    raws = [display(r[col - 1]) if col - 1 < len(r) else '' for r in _all_rows(path, sheet, header_row)]
    while raws and not raws[-1]:        # пустой «хвост» листа отбрасываем
        raws.pop()
    return raws


def read_table(path, sheet, header_row, cols):
    """Строки под заголовком; cols — номера нужных столбцов (0 = столбец не выбран)."""
    return [[r[c - 1] if c and c - 1 < len(r) else None for c in cols]
            for r in _all_rows(path, sheet, header_row)]


def read_header(path, sheet, header_row):
    """Заголовки выбранной строки (как текст)."""
    if kind(path) == 'word':
        rows = docx_io.read_rows(path, sheet)
        row = rows[header_row - 1] if header_row - 1 < len(rows) else []
    else:
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            row = next(wb[sheet].iter_rows(min_row=header_row, max_row=header_row, values_only=True), ())
        finally:
            wb.close()
    return [display(v) for v in row]


def output_name(name):
    """Имя копии: «Отчёт.docx» → «Отчёт_сопоставлено.docx», Excel всегда .xlsx."""
    p = Path(name)
    return f'{p.stem}_сопоставлено' + ('.docx' if kind(name) == 'word' else '.xlsx')


HEAD_FILL = PatternFill('solid', fgColor='DDEBF7')
LEVEL_FILL = PatternFill('solid', fgColor='FFF2CC')        # столбцы уровней — отдельным цветом
LEVEL_HEAD_FILL = PatternFill('solid', fgColor='FFE699')


def write_table(path, title, headers, rows, widths, tint=(), extra=()):
    """Новая книга. tint — номера столбцов (с 0), которые закрасить; extra — дополнительные листы
    [(название, заголовки, строки, ширины, tint)]."""
    from openpyxl import Workbook
    wb = Workbook()
    sheets = [(title, headers, rows, widths, tint)] + list(extra)
    for i, (name, hdr, data, wid, tn) in enumerate(sheets):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = name[:31]
        ws.append(hdr)
        for j, c in enumerate(ws[1]):
            c.font = Font(bold=True)
            c.fill = LEVEL_HEAD_FILL if j in tn else HEAD_FILL
        for r in data:
            ws.append(r)
        for j in tn:
            for row in ws.iter_rows(min_row=2, min_col=j + 1, max_col=j + 1):
                row[0].fill = LEVEL_FILL
        for j, w in enumerate(wid):
            ws.column_dimensions[ws.cell(1, j + 1).column_letter].width = w
        ws.freeze_panes = 'A2'
        ws.auto_filter.ref = ws.dimensions
    wb.save(path)


LEVELS = 4
EXCEL_HEADERS = (['ID', 'Эталонное наименование', 'Аббревиатура'] + [f'Уровень {i + 1}' for i in range(LEVELS)]
                 + ['Статус сопоставления'])
WORD_HEADERS = ['ID', 'Эталонное наименование', 'Аббревиатура', 'Иерархия', 'Статус сопоставления']


def export(path, sheet, header_row, raws, resolve, out_path):
    """Сохраняет копию с новыми столбцами.
    resolve(raw) -> [ID, наименование, аббревиатура, уровень 1..4, статус].
    В Excel уровни идут отдельными столбцами (закрашены), в Word — одной цепочкой, чтобы таблица поместилась."""
    if kind(path) == 'word':
        def to_word(raw):
            v = resolve(raw)
            chain = ' → '.join(x for x in v[3:3 + LEVELS] if x)
            return v[:3] + [chain] + v[3 + LEVELS:]
        return docx_io.export(path, sheet, header_row, raws, to_word, out_path, WORD_HEADERS)
    wb = load_workbook(path)
    ws = wb[sheet]
    start = ws.max_column + 1
    widths = (10, 50, 22) + (28,) * LEVELS + (26,)
    levels = range(3, 3 + LEVELS)
    for i, title in enumerate(EXCEL_HEADERS):
        c = ws.cell(header_row, start + i, title)
        c.font = Font(bold=True)
        c.fill = LEVEL_HEAD_FILL if i in levels else PatternFill('solid', fgColor='E2EFDA')
        ws.column_dimensions[c.column_letter].width = widths[i]
    matched = 0
    for n, raw in enumerate(raws):
        if not raw:
            continue
        values = resolve(raw)
        if values[0] is not None:
            matched += 1
        for i, v in enumerate(values):
            cell = ws.cell(header_row + 1 + n, start + i)
            if v not in (None, ''):
                cell.value = v
            if i in levels:
                cell.fill = LEVEL_FILL
    out_path = Path(out_path)
    wb.save(out_path)
    wb.close()
    return matched


def fixed_name(name):
    """Имя исправленной копии: «Список.xlsx» → «Список_исправлено.xlsx»."""
    p = Path(name)
    return f'{p.stem}_исправлено' + ('.docx' if kind(name) == 'word' else '.xlsx')


def fix(path, sheet, header_row, col, raws, new_name, out_path):
    """Копия файла, где в выбранном столбце названия заменены на эталонные.
    Больше в файле ничего не меняется: ни подсветки, ни примечаний, ни новых столбцов.
    new_name(raw) -> новое название или None. Возвращает число исправленных ячеек."""
    if kind(path) == 'word':
        return docx_io.fix(path, sheet, header_row, col, raws, new_name, out_path)
    wb = load_workbook(path)
    ws = wb[sheet]
    changed = 0
    for n, raw in enumerate(raws):
        if not raw:
            continue
        new = new_name(raw)
        cell = ws.cell(header_row + 1 + n, col)
        if not new or new == raw or (isinstance(cell.value, str) and cell.value.startswith('=')):
            continue                                   # формулы не трогаем
        cell.value = new
        changed += 1
    wb.save(out_path)
    wb.close()
    return changed


# ---------------- словарь синонимов из Excel ----------------
def _find(header, words, skip=()):
    for i, h in enumerate(header):
        if i not in skip and any(w in h for w in words):
            return i
    return None


def read_synonyms(path):
    """Правила синонимов из книги Excel. На каждом листе ищется строка заголовка (в первых 5 строках)
    со столбцами «Основное/Наименование» и «Другое написание/Вариант/Синоним».
    Если есть столбец «Брать?», берутся только строки с «да». Несколько вариантов в ячейке — через «;».
    Листы со столбцом ID без столбца «Брать?» пропускаются: это таблица соответствий, а не словарь."""
    if kind(path) != 'excel':
        raise ValueError('Словарь загружается из файла Excel (.xlsx)')
    wb = load_workbook(path, read_only=True, data_only=True)
    groups, sheets, skipped = [], [], []
    try:
        for ws in wb.worksheets:
            rows = [[_fmt(v).casefold() for v in r[:30]] for r in ws.iter_rows(max_row=5, max_col=30, values_only=True)]
            for hr, header in enumerate(rows):
                alt = _find(header, ('друг', 'вариант', 'синоним', 'написан', 'старое', 'сокращ'))
                main = _find(header, ('основн', 'эталон', 'наименован', 'новое'), skip={alt})
                if alt is not None and main is not None:
                    break
            else:
                continue
            take = _find(header, ('брать', 'взять', 'добав'))
            if take is None and any(h.strip() in ('id', 'код') for h in header):
                skipped.append(ws.title)
                continue
            n = 0
            for r in ws.iter_rows(min_row=hr + 2, values_only=True):
                r = list(r)
                cell = lambda i: _fmt(r[i]) if i is not None and i < len(r) else ''
                if take is not None and cell(take).casefold() != 'да':
                    continue
                m = cell(main)
                alts = [a for a in (display(x) for x in cell(alt).replace('\n', ';').split(';')) if a]
                if m and alts:
                    groups.append({'main': m, 'alts': alts})
                    n += 1
            sheets.append({'sheet': ws.title, 'rules': n})
    finally:
        wb.close()
    return {'groups': groups, 'sheets': sheets, 'skipped': skipped}


# ---------------- сравнение исходного и итогового файла ----------------
def _grid(path, sheet, header_row, data_only):
    """Строки листа начиная со строки заголовка (Excel) или таблицы документа (Word)."""
    if kind(path) == 'word':
        return docx_io.read_rows(path, sheet)[header_row - 1:]
    wb = load_workbook(path, read_only=True, data_only=data_only)
    try:
        return [list(r) for r in wb[sheet].iter_rows(min_row=header_row, values_only=True)]
    finally:
        wb.close()


def compare(src, out, sheet, header_row):
    """Исходный и итоговый файл строка в строку: [номер строки, было, стало, номера изменённых ячеек].
    Сравниваются «сырые» значения (формулы — как формулы), показываются — вычисленные значения."""
    word = kind(src) == 'word'
    shown = _grid(src, sheet, header_row, True)
    left_raw = shown if word else _grid(src, sheet, header_row, False)
    right_raw = _grid(out, sheet, header_row, False)
    width_l = max((len(r) for r in left_raw), default=0)
    width_r = max((len(r) for r in right_raw), default=0)

    def cell(row, j):
        return row[j] if j < len(row) else None

    rows = []
    for i in range(max(len(left_raw), len(right_raw))):
        lr = left_raw[i] if i < len(left_raw) else []
        ls = shown[i] if i < len(shown) else []
        rr = right_raw[i] if i < len(right_raw) else []
        left = [_fmt(cell(ls, j)) for j in range(width_l)]
        right, changed = [], []
        for j in range(width_r):
            same = j < width_l and _fmt(cell(lr, j)) == _fmt(cell(rr, j))
            right.append(left[j] if same else _fmt(cell(rr, j)))
            if not same and right[j] != (left[j] if j < width_l else ''):
                changed.append(j)
        if any(left) or any(right):
            rows.append([header_row + i, left, right, changed])
    while rows and not any(rows[-1][1]) and not any(rows[-1][2]):
        rows.pop()
    if not rows:
        return {'header_l': [], 'header_r': [], 'rows': []}
    head = rows.pop(0) if rows[0][0] == header_row else [header_row, [''] * width_l, [''] * width_r, []]
    return {'header_l': head[1], 'header_r': head[2], 'rows': rows}
