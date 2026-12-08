"""Таблицы в документах Word (.docx).

Документ .docx — это zip-архив, внутри которого текст лежит в word/document.xml.
Читаем таблицы обычным XML-разбором. Копию пишем аккуратно: в исходный текст XML
только вставляем новые ячейки, ничего больше не трогая, — так Word гарантированно
откроет файл с тем же оформлением.

Каждая таблица документа показывается в программе как отдельный «лист»: «Таблица 1» и т. д.
Учитываются только таблицы верхнего уровня (таблица внутри ячейки таблицы — часть ячейки).
"""
import re
import shutil
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from matcher import display

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
DOC = 'word/document.xml'
TAG = re.compile(r'<(/?)w:(tbl|tr)([\s>/])')
NEW_WIDTH = 1700          # ширина нового столбца, в двадцатых долях пункта (~3 см)


# ---------------- чтение ----------------
def _top_tables(node, out):
    for child in node:
        if child.tag == W + 'tbl':
            out.append(child)
        else:
            _top_tables(child, out)


def _cell_text(tc):
    parts = []
    for p in tc.iter(W + 'p'):
        text = ''.join(t.text or '' for t in p.iter(W + 't'))
        if text.strip():
            parts.append(text)
    return display(' '.join(parts))


def _rows(tbl):
    """Строки таблицы как списки значений по столбцам сетки таблицы.
    Объединённые по вертикали ячейки получают значение верхней ячейки."""
    rows, above = [], {}
    for tr in tbl.findall(W + 'tr'):
        row = []
        before = tr.find(f'{W}trPr/{W}gridBefore')
        row.extend([''] * int(before.get(W + 'val', 0)) if before is not None else [])
        for tc in tr.findall(W + 'tc'):
            pr = tc.find(W + 'tcPr')
            span = vmerge = None
            if pr is not None:
                span = pr.find(W + 'gridSpan')
                vmerge = pr.find(W + 'vMerge')
            col = len(row)
            text = _cell_text(tc)
            if vmerge is not None and vmerge.get(W + 'val', 'continue') == 'continue':
                text = above.get(col, '')
            above[col] = text
            row.append(text)
            row.extend([''] * (int(span.get(W + 'val', 1)) - 1 if span is not None else 0))
        rows.append(row)
    return rows


def _tables(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read(DOC))
    tables = []
    _top_tables(root, tables)
    return [_rows(t) for t in tables]


def _index(sheet):
    m = re.search(r'\d+', str(sheet))
    return int(m.group()) - 1 if m else 0


def sheet_rows(path):
    """[(название «листа», строки)] — для предпросмотра."""
    tables = _tables(path)
    if not tables:
        raise ValueError('В документе Word нет таблиц. Программа ищет названия организаций в таблицах.')
    return [(f'Таблица {i + 1} (строк: {len(rows)})', rows) for i, rows in enumerate(tables)]


def read_rows(path, sheet):
    tables = _tables(path)
    i = _index(sheet)
    if i >= len(tables):
        raise ValueError(f'В документе нет таблицы №{i + 1}')
    return tables[i]


# ---------------- запись копии ----------------
def _top_spans(xml, tag_name, start=0, end=None, depth_tag='tbl'):
    """Находит в тексте XML элементы <w:tag_name> верхнего уровня (не вложенные в другую таблицу)."""
    end = len(xml) if end is None else end
    spans, tbl_depth, open_at = [], 0, None
    for m in TAG.finditer(xml, start, end):
        closing, name = m.group(1) == '/', m.group(2)
        if name == 'tbl':
            if closing:
                tbl_depth -= 1
                if tag_name == 'tbl' and tbl_depth == 0:
                    spans.append((open_at, xml.index('>', m.start()) + 1))
            else:
                if tag_name == 'tbl' and tbl_depth == 0:
                    open_at = m.start()
                tbl_depth += 1
        elif name == 'tr' and tag_name == 'tr' and tbl_depth == 0:
            if closing:
                spans.append(m.start())                     # позиция перед </w:tr>
            elif xml[xml.index('>', m.start()) - 1] == '/':
                spans.append(None)                          # пустая строка <w:tr/> — пропускаем
    return spans


def _cell(text, bold=False):
    run = ''
    if text not in (None, ''):
        rpr = '<w:rPr><w:b/></w:rPr>' if bold else ''
        run = f'<w:r>{rpr}<w:t xml:space="preserve">{escape(str(text))}</w:t></w:r>'
    return (f'<w:tc><w:tcPr><w:tcW w:w="{NEW_WIDTH}" w:type="dxa"/></w:tcPr>'
            f'<w:p>{run}</w:p></w:tc>')


def export(path, sheet, header_row, raws, resolve, out_path, headers):
    """Копия документа: в выбранную таблицу справа добавляются новые столбцы."""
    with zipfile.ZipFile(path) as z:
        xml = z.read(DOC).decode('utf-8')
    tables = _top_spans(xml, 'tbl')
    i = _index(sheet)
    if i >= len(tables):
        raise ValueError(f'В документе нет таблицы №{i + 1}')
    t_start, t_end = tables[i]
    # строки таблицы: позиции «перед </w:tr>» на первом уровне внутри таблицы
    inner_start = xml.index('>', t_start) + 1
    row_ends = _top_spans(xml, 'tr', inner_start, t_end - len('</w:tbl>'))

    matched, inserts = 0, []
    for n, pos in enumerate(row_ends):
        r = n + 1                                   # номер строки таблицы, с 1
        if pos is None:
            continue
        if r == header_row:
            cells = ''.join(_cell(h, bold=True) for h in headers)
        elif r > header_row and r - header_row - 1 < len(raws) and raws[r - header_row - 1]:
            values = resolve(raws[r - header_row - 1])
            matched += values[0] is not None
            cells = ''.join(_cell(v) for v in values)
        else:
            cells = ''.join(_cell('') for _ in headers)
        inserts.append((pos, cells))

    grid = re.compile(r'<w:tblGrid>(.*?)</w:tblGrid>', re.S).search(xml, t_start, t_end)
    old_width = sum(int(w) for w in re.findall(r'<w:gridCol w:w="(\d+)"', grid.group(1))) if grid else 0
    if grid:
        inserts.append((grid.end() - len('</w:tblGrid>'), f'<w:gridCol w:w="{NEW_WIDTH}"/>' * len(headers)))
    added = 0
    for pos, text in sorted(inserts, reverse=True):     # с конца, чтобы позиции не сдвигались
        xml = xml[:pos] + text + xml[pos:]
        added += len(text)

    # Чтобы таблица не вылезла за поля страницы, сжимаем все столбцы пропорционально
    # до прежней ширины таблицы (Word переносит текст в ячейках по словам).
    if old_width:
        factor = old_width / (old_width + NEW_WIDTH * len(headers))
        scale = lambda m: f'{m.group(1)}{round(int(m.group(2)) * factor)}{m.group(3)}'
        width_attr = re.compile(r'(<w:(?:gridCol|tcW) w:w=")(\d+)("(?: w:type="dxa")?\s*/>)')
        end = t_end + added
        xml = xml[:t_start] + width_attr.sub(scale, xml[t_start:end]) + xml[end:]

    # переписываем архив: все части как были, document.xml — новый
    tmp = str(out_path) + '.tmp'
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = xml.encode('utf-8') if item.filename == DOC else src.read(item.filename)
            dst.writestr(item, data)
    shutil.move(tmp, out_path)
    return matched


# ---------------- исправление названий прямо в таблице ----------------
CELL_TAG = re.compile(r'<(/?)w:(tbl|tr|tc)([\s>/])')


def _children(xml, start, end, name):
    """Элементы <w:name> первого уровня внутри [start, end): список (начало, конец).
    Вложенные таблицы пропускаются."""
    out, depth, open_at = [], 0, None
    for m in CELL_TAG.finditer(xml, start, end):
        closing, tag = m.group(1) == '/', m.group(2)
        gt = xml.index('>', m.start())
        self_closing = xml[gt - 1] == '/'
        if tag == 'tbl':
            depth += -1 if closing else (0 if self_closing else 1)
            continue
        if depth or tag != name:
            continue
        if closing:
            out.append((open_at, gt + 1))
        elif self_closing:
            out.append((m.start(), gt + 1))
        else:
            open_at = m.start()
    return out


def _new_cell_xml(tc, text):
    """Ячейка с тем же оформлением (свойства ячейки, абзаца и первого фрагмента текста), но с новым текстом."""
    head = re.match(r'<w:tc\b[^>]*>', tc).group()
    tcpr = re.match(r'<w:tc\b[^>]*>\s*(<w:tcPr>.*?</w:tcPr>|<w:tcPr/>)', tc, re.S)
    p_open = re.search(r'<w:p\b[^>]*?(?<!/)>', tc)
    ppr = re.search(r'<w:pPr>.*?</w:pPr>', tc, re.S)
    rpr = re.search(r'<w:r(?:\s[^>]*)?>\s*(<w:rPr>.*?</w:rPr>)', tc, re.S)
    run = f'<w:r>{rpr.group(1) if rpr else ""}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'
    para = (p_open.group() if p_open else '<w:p>') + (ppr.group() if ppr else '') + run + '</w:p>'
    return head + (tcpr.group(1) if tcpr else '') + para + '</w:tc>'


def fix(path, sheet, header_row, col, raws, new_name, out_path):
    """Копия документа, где в столбце col названия заменены на эталонные.
    new_name(raw) -> новое название или None (оставить как есть).
    Возвращает число исправленных строк (строки с объединённой ячейкой тоже считаются)."""
    with zipfile.ZipFile(path) as z:
        xml = z.read(DOC).decode('utf-8')
    tables = _top_spans(xml, 'tbl')
    i = _index(sheet)
    if i >= len(tables):
        raise ValueError(f'В документе нет таблицы №{i + 1}')
    t_start, t_end = tables[i]
    inner = xml.index('>', t_start) + 1
    changes, fixed_rows = [], 0
    for n, (r_start, r_end) in enumerate(_children(xml, inner, t_end - len('</w:tbl>'), 'tr')):
        k = n + 1 - header_row - 1                      # индекс в raws
        if k < 0 or k >= len(raws) or not raws[k]:
            continue
        new = new_name(raws[k])
        if not new or new == raws[k]:
            continue
        row = xml[r_start:r_end]
        before = re.search(r'<w:gridBefore w:val="(\d+)"', row.split('<w:tc', 1)[0])
        grid = int(before.group(1)) if before else 0
        for c_start, c_end in _children(xml, r_start + 1, r_end, 'tc'):
            tc = xml[c_start:c_end]
            pr = re.match(r'<w:tc\b[^>]*>\s*<w:tcPr>(.*?)</w:tcPr>', tc, re.S)
            pr = pr.group(1) if pr else ''
            span = re.search(r'<w:gridSpan w:val="(\d+)"', pr)
            vmerge = re.search(r'<w:vMerge(?: w:val="(\w+)")?\s*/>', pr)
            if grid == col - 1:
                fixed_rows += 1
                if not (vmerge and vmerge.group(1) != 'restart'):   # продолжение объединённой ячейки — текста в ней нет
                    changes.append((c_start, c_end, _new_cell_xml(tc, new)))
                break
            grid += int(span.group(1)) if span else 1
    for c_start, c_end, text in sorted(changes, reverse=True):
        xml = xml[:c_start] + text + xml[c_end:]
    tmp = str(out_path) + '.tmp'
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            dst.writestr(item, xml.encode('utf-8') if item.filename == DOC else src.read(item.filename))
    shutil.move(tmp, out_path)
    return fixed_rows
