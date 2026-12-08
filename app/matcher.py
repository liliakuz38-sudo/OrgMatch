"""Сопоставление названий организаций со справочником (структура компании до 4 уровней + сторонние).

Порядок поиска — от надёжного к ненадёжному:
  1. память (такое написание уже подтверждали);
  2. точное совпадение после чистки текста;
  3. те же значимые слова в любом порядке (без ООО/АО, «филиал» и т. п.);
  4. слитное написание («НО фабрика» = «НОфабрика»);
  5. словарь синонимов (сокращения и старые названия).
  На шагах 2–5 название ищется сразу по всем уровням; если подошли узлы разных уровней,
  берётся самый глубокий (4-й, потом 3-й…). Учитываются и сочетания «вышестоящая + своё
  название»: «ДМ, филиал Фабрика-9» найдёт филиал Фабрика-9 у ДМ.
  6. сокращение из первых букв: «Н-ОФ» = «Новоозёрская фабрика», «КДОК ЛЦ» = «Лесопильный цех» КДОК —
     предлагается человеку, молча не подставляется;
  7. фамилия, имя, отчество («Иванова Анна Петровна», «Иванов И. И.») — предлагается «Частное лицо»/«Физлицо»;
  8. похожие названия (опечатки, неполные названия) — только как подсказка человеку.
     Если написано только название компании, первой предлагается её «Управление»/«Исполнительная
     дирекция», а не случайный филиал.
Числа в названии должны совпадать строго: Фабрика-6 никогда не станет Фабрикой-7.
"""
import math
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

TOKEN = re.compile(r'[a-zа-я]+\+?|\d+')
CYR = re.compile(r'[а-я]')
LAT = re.compile(r'[a-z]')
# латинские буквы, похожие на русские (после приведения к нижнему регистру)
LOOKALIKE = str.maketrans('aceopxykmtbh', 'асеорхукмтвн')
RAW_WORD = re.compile(r'[^\W\d_]+\+?|\d+')
# отчество: Петрович, Ильич, Петровна, Ильинична, Кузьминична
PATRONYMIC = re.compile(r'(?:ович|евич|ьич|ична|овна|евна)$')
# «Иванов И. И.», «Иванова И.И.», «И. И. Иванов»
INITIALS = re.compile(r'^(?:[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.?)?'
                      r'|[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.)?\s*[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?)$')
# так в справочнике называют частных лиц
PERSON_NAMES = {'физлицо', 'физлица', 'физ лицо', 'физическое лицо', 'физические лица', 'частное лицо',
                'частные лица', 'частный покупатель', 'частный клиент'}
# так называют головное подразделение компании
HEAD_WORDS = {'управление', 'исполнительная', 'дирекция', 'аппарат', 'головной', 'офис', 'центральный'}


def display(value):
    """Название в том виде, в каком его видит человек: без лишних пробелов."""
    return '' if value is None else ' '.join(str(value).split())


def tokens(text):
    """Разбивает название на слова и числа, убирая всё лишнее."""
    s = str(text).replace('№', ' ')
    s = unicodedata.normalize('NFKC', s).casefold().replace('ё', 'е')
    out = []
    for t in TOKEN.findall(s):
        if CYR.search(t) and LAT.search(t):      # «Cеверный» с латинской C
            t = t.translate(LOOKALIKE)
        out.append(t)
    return out


def key(text):
    """Ключ варианта написания для памяти."""
    return ' '.join(tokens(text))


def edit_distance(a, b, limit):
    """Число правок (вставка/удаление/замена буквы); > limit — дальше не считаем."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def acronym_parts(text, stop=()):
    """Части сокращения из первых букв: «Ново-Озёрская фабрика» -> [н, о, ф].
    Слова целиком заглавными (ДОК, ТЭЦ) и числа берутся целиком: «Кедровский ДОК» -> [к, док].
    Если всё название набрано заглавными, целиком берутся только слова до 3 букв.
    ООО, АО, «филиал» и другие служебные слова пропускаются."""
    s = unicodedata.normalize('NFKC', str(text).replace('№', ' ')).replace('ё', 'е').replace('Ё', 'Е')
    letters = [c for c in s if c.isalpha()]
    all_caps = bool(letters) and sum(c.isupper() for c in letters) > 0.8 * len(letters)
    parts = []
    for w in RAW_WORD.findall(s):
        low = w.casefold()
        if low in stop:
            continue
        if w.isdigit() or (w.isupper() and len(w) > 1 and (not all_caps or len(w) <= 3)):
            parts.append(low)
        else:
            parts.append(low[0])
    return parts


def acronym(text, stop=()):
    """Сокращение из первых букв: «Новоозёрская фабрика» -> «нф», «Кедровский ДОК» -> «кдок»."""
    parts = acronym_parts(text, stop)
    return ''.join(parts) if len(parts) > 1 else ''


def level_of(e):
    return e['plv'][-1] if e.get('kind') == 'structure' and e.get('plv') else 0


class Matcher:
    LIKELY = 0.86     # выше — «почти наверняка»
    SUGGEST = 0.50    # выше — «похоже», ниже — «не найдено»

    def __init__(self, entries, variants=None, synonyms=(), stopwords=(), merges=()):
        """entries — записи справочника (store.py); результат ссылается на запись по её nid."""
        self.stop = set(stopwords)
        self.syn = defaultdict(list)             # первое слово -> [(вариант, основное)]
        for group in synonyms:
            main = tuple(tokens(group['main']))
            for alt in group['alts']:
                alt = tuple(tokens(alt))
                if alt and alt != main:
                    self.syn[alt[0]].append((alt, main))
        for lst in self.syn.values():
            lst.sort(key=lambda p: -len(p[0]))   # сначала длинные фразы

        self.by_nid = {e['nid']: e for e in entries}
        self.level = {e['nid']: level_of(e) for e in entries}
        merged = {m['from']: m['to'] for m in merges}
        code_nid = {e['code']: e['nid'] for e in entries if e.get('code') is not None}
        by_path = {(tuple(e['path']), tuple(e['plv'])): e for e in entries
                   if e.get('kind') == 'structure' and e.get('path')}
        self.memory = {}                          # ключ написания -> nid или None («нет в справочнике»)
        self.maps = {k: defaultdict(set) for k in ('exact', 'words', 'glue', 'synonym')}
        self.items = []                           # (nid, набор слов, слитная строка) — для нечёткого поиска
        self.acro = defaultdict(set)              # сокращение из первых букв -> nid
        self.words_of = defaultdict(set)          # nid -> все значимые слова его названий
        self.person = set()                       # «Физлицо», «Частное лицо»

        for e in entries:
            self._add_text(e['nid'], e['name'])
            if e.get('abbr'):
                self._add_text(e['nid'], e['abbr'])
            if any(' '.join(self._sig(tokens(t))) in PERSON_NAMES or ' '.join(tokens(t)) in PERSON_NAMES
                   for t in (e['name'], e.get('abbr') or '')):
                self.person.add(e['nid'])
            own_acr = acronym(e['name'], self.stop)
            if len(own_acr) >= 3:
                self.acro[own_acr].add(e['nid'])
            # и окончание названия: «… филиал Ново-Озёрская фабрика» -> «ноф» (не меньше 3 слов)
            parts = acronym_parts(e['name'], self.stop)
            for i in range(1, len(parts) - 2):
                self.acro[''.join(parts[i:])].add(e['nid'])
            if e.get('kind') == 'structure' and len(e.get('path') or ()) > 1:
                own = [self._canon(tokens(e['name']))]
                if e.get('abbr'):
                    own.append(self._canon(tokens(e['abbr'])))
                # сокращение своего названия вместе с вышестоящей: «КДОК ЛЦ», «ЛЦ КДОК»
                if len(own_acr) >= 2:
                    for k in range(1, len(e['path'])):
                        anc = by_path.get((tuple(e['path'][:k]), tuple(e['plv'][:k])))
                        heads = {''.join(self._canon(tokens(e['path'][k - 1]))), acronym(e['path'][k - 1], self.stop)}
                        if anc and anc.get('abbr'):
                            heads.add(''.join(self._canon(tokens(anc['abbr']))))
                        for h in heads - {''}:
                            self.acro[h + own_acr].add(e['nid'])
                            self.acro[own_acr + h].add(e['nid'])
                # сочетания с каждым вышестоящим уровнем: «ДМ Фабрика-9», «Дубрава Мебель филиал Фабрика-3»
                for k in range(1, len(e['path'])):
                    anc = by_path.get((tuple(e['path'][:k]), tuple(e['plv'][:k])))
                    texts = [e['path'][k - 1]] + ([anc['abbr']] if anc and anc.get('abbr') else [])
                    for t in texts:
                        a = self._canon(tokens(t))
                        for o in own:
                            if a and o and set(a) != set(o):
                                self._add_canon(e['nid'], a + o)

        for item in (variants or {}).values():
            toks = tokens(item['raw'])
            if not toks:
                continue
            code = item['code']
            guard = 0
            while code in merged and guard < 20:
                code, guard = merged[code], guard + 1
            if code is None:
                self.memory[' '.join(toks)] = None
            elif code in code_nid:
                self.memory[' '.join(toks)] = code_nid[code]
                self._add_text(code_nid[code], item['raw'])

        self._build_fuzzy_index()

    # ---------- ключи ----------
    def _sig(self, toks):
        """Значимые слова: без ООО/АО и служебных слов."""
        return [t for t in toks if t not in self.stop] or list(toks)

    def _syn(self, toks):
        """Заменяет сокращения и старые названия на основные."""
        out, i = [], 0
        while i < len(toks):
            for alt, main in self.syn.get(toks[i], ()):
                if tuple(toks[i:i + len(alt)]) == alt:
                    out.extend(main)
                    i += len(alt)
                    break
            else:
                out.append(toks[i])
                i += 1
        return out

    def _canon(self, toks):
        return self._sig(self._syn(toks))

    def _add_text(self, nid, text):
        toks = tokens(text)
        if not toks:
            return
        self.maps['exact'][' '.join(toks)].add(nid)
        self.maps['words'][' '.join(sorted(self._sig(toks)))].add(nid)
        self._add_canon(nid, self._canon(toks))

    def _add_canon(self, nid, canon):
        if not canon:
            return
        self.maps['synonym'][' '.join(sorted(set(canon)))].add(nid)
        self.maps['glue'][''.join(canon)].add(nid)
        self.words_of[nid].update(canon)
        self.items.append((nid, frozenset(canon), ''.join(canon)))

    # ---------- нечёткий поиск ----------
    def _build_fuzzy_index(self):
        df = defaultdict(set)
        self.inverted = defaultdict(list)
        for idx, (nid, toks, _) in enumerate(self.items):
            for t in toks:
                df[t].add(nid)
                self.inverted[t].append(idx)
        n = max(len(self.by_nid), 1)
        self.weight = {t: math.log(1 + n / len(nids)) for t, nids in df.items()}
        self.unknown_weight = math.log(1 + n)
        self.vocab = [t for t in self.weight if t.isalpha() and len(t) >= 5]
        self._typo_cache = {}
        # считаем один раз, а не при каждом сравнении: числа в названии и «вес» всех его слов
        self.item_nums = [frozenset(t for t in toks if t.isdigit()) for _, toks, _ in self.items]
        self.item_w = [self._w(toks) for _, toks, _ in self.items]

    def _fix_typo(self, tok):
        """Если слова нет в справочнике — ищет слово, отличающееся на 1–2 буквы."""
        if tok in self.weight or not tok.isalpha() or len(tok) < 5:
            return tok, False
        if tok not in self._typo_cache:
            limit = 1 if len(tok) < 8 else 2
            best, best_d = None, limit + 1
            for v in self.vocab:
                d = edit_distance(tok, v, limit)
                if d < best_d:
                    best, best_d = v, d
            self._typo_cache[tok] = best
        fixed = self._typo_cache[tok]
        return (fixed, True) if fixed else (tok, False)

    def _w(self, toks):
        return sum(self.weight.get(t, self.unknown_weight) for t in toks)

    def _fuzzy(self, canon):
        fixed, soft = [], False
        for t in canon:
            t2, changed = self._fix_typo(t)
            fixed.append(t2)
            soft = soft or changed
        a = frozenset(fixed)
        a_nums = {t for t in a if t.isdigit()}
        a_glue = ''.join(fixed)
        seen = set()
        for t in a:
            seen.update(self.inverted.get(t, ()))
        best = {}
        wa = self._w(a)
        for idx in seen:
            b_nums = self.item_nums[idx]
            if not b_nums <= a_nums:              # числа должны совпадать строго
                continue
            nid, b, b_glue = self.items[idx]
            common = self._w(a & b)               # вес объединения = вес(a) + вес(b) − вес(общих слов)
            score = common / (wa + self.item_w[idx] - common) * (0.93 if soft else 1.0)
            incomplete = a < b                    # в файле только часть названия
            if incomplete:
                # только название компании: её «Управление» / «Исполнительная дирекция» — первой
                score = max(score, 0.8 if (b - a) <= HEAD_WORDS else 0.75)
            sure = (not incomplete) and a_nums == b_nums
            if nid not in best or score > best[nid][0]:
                best[nid] = (score, sure, b_glue)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], -self.level[kv[0]]))[:10]
        result = []
        for nid, (score, sure, b_glue) in ranked:
            if sure and score < 0.95:             # «ПеноплексСПб» против «ПЕНОПЛЭКС СПБ»
                ratio = SequenceMatcher(None, a_glue, b_glue).ratio()
                if ratio >= 0.9:
                    score = max(score, ratio * 0.95)
            result.append((nid, score, sure))
        result.sort(key=lambda r: (-r[1], -self.level[r[0]]))
        return result

    # ---------- главный метод ----------
    def match(self, raw):
        """Результат: status (auto/likely/suggest/ambiguous/notfound/empty), method,
        nid (запись справочника или None), score, candidates [{nid, score}]."""
        toks = tokens(raw)
        if not toks:
            return {'status': 'empty', 'method': 'empty', 'nid': None, 'score': 0, 'candidates': []}
        exact = ' '.join(toks)
        canon = self._canon(toks)
        if exact in self.memory:
            nid = self.memory[exact]
            # Название, подходящее нескольким организациям, из памяти не подставляем молча —
            # предлагаем прошлый выбор и показываем остальные варианты.
            others = self.maps['synonym'].get(' '.join(sorted(set(canon))), set())
            if nid is not None and len(others | {nid}) > 1:
                cands = [{'nid': nid, 'score': 1}] + [{'nid': c, 'score': 1} for c in sorted(others - {nid})]
                return {'status': 'likely', 'method': 'memory', 'nid': nid, 'score': 0.8, 'candidates': cands}
            return {'status': 'auto', 'method': 'memory', 'nid': nid, 'score': 1,
                    'candidates': [{'nid': nid, 'score': 1}] if nid is not None else []}

        keys = (('exact', exact), ('words', ' '.join(sorted(self._sig(toks)))),
                ('glue', ''.join(canon)), ('synonym', ' '.join(sorted(set(canon)))))
        for method, k in keys:
            nids = self.maps[method].get(k)
            if nids:
                return self._exact_result(nids, method)

        nids = self.acro.get(''.join(canon))
        if not nids:
            # «Дубрава Мебель, филиал КФ»: одно слово — сокращение, остальные — из того же названия
            nids = {n for t, used in self._acro_parts(canon) for n in self.acro.get(t, ())
                    if set(canon) - used <= self.words_of[n]}
        if nids:
            res = self._exact_result(nids, 'acronym')
            if res['status'] == 'auto':           # по первым буквам — только подсказка, не молча
                res.update(status='likely', score=0.85)
            # в списке выбора — ещё и похожие по словам: сокращение могло совпасть случайно
            res['candidates'] += [{'nid': n, 'score': round(s, 3)} for n, s, _ in self._fuzzy(canon)
                                  if s >= 0.5 and n not in nids][:4]
            return res

        if self.person and self._is_person(raw, toks):
            cands = [{'nid': n, 'score': 0.9} for n in sorted(self.person)]
            return {'status': 'likely', 'method': 'person', 'nid': cands[0]['nid'], 'score': 0.9, 'candidates': cands}

        ranked = self._fuzzy(canon)
        cands = [{'nid': n, 'score': round(s, 3)} for n, s, _ in ranked if s >= 0.3][:6]
        if not ranked or ranked[0][1] < self.SUGGEST:
            # «ГБПОУ ОТЭТ»: целиком не нашлось, но одно из слов — сокращение из первых букв
            # остальные слова — короткие и незнакомые справочнику (тип учреждения), иначе не угадываем
            hits = sorted({n for t, used in self._acro_parts(canon) for n in self.acro.get(t, ())
                           if all(len(w) <= 6 and w not in self.weight for w in set(canon) - used)})
            if hits:
                cands = [{'nid': n, 'score': 0.6} for n in hits] + [c for c in cands if c['nid'] not in hits]
                return {'status': 'suggest' if len(hits) == 1 else 'ambiguous', 'method': 'acronym',
                        'nid': hits[0] if len(hits) == 1 else None, 'score': 0.6, 'candidates': cands[:6]}
            return {'status': 'notfound', 'method': 'none', 'nid': None, 'score': 0, 'candidates': cands}
        nid, score, sure = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else 0
        likely = sure and score >= self.LIKELY and second <= score - 0.1
        return {'status': 'likely' if likely else 'suggest', 'method': 'fuzzy',
                'nid': nid, 'score': round(score, 3), 'candidates': cands}

    @staticmethod
    def _acro_parts(canon):
        """Слова, которые могут быть сокращением: каждое слово от 3 букв, а также «Н-ОФ» —
        короткое слово вместе со следующим. Возвращает (сокращение, какие слова оно заняло)."""
        out = [(t, {t}) for t in canon if len(t) >= 3]
        out += [(a + b, {a, b}) for a, b in zip(canon, canon[1:]) if len(a) <= 2 and len(a + b) >= 3]
        return out

    def _is_person(self, raw, toks):
        """Похоже на ФИО: 2–4 слова без цифр и без ООО/«филиал», одно из них — отчество;
        или фамилия с инициалами. Слова, известные справочнику (кроме самих инициалов), — не ФИО."""
        if not 2 <= len(toks) <= 4 or any(t.isdigit() for t in toks):
            return False
        long = [t for t in toks if len(t) > 1]
        if any(t in self.stop or t in self.weight for t in long):
            return False
        if INITIALS.match(display(raw)):
            return True
        return len(long) == len(toks) >= 3 and any(len(t) >= 5 and PATRONYMIC.search(t) for t in toks)

    def _exact_result(self, nids, method):
        """Если совпало несколько узлов — берём самый глубокий уровень (4, потом 3…);
        несколько узлов на одном уровне — спрашиваем человека."""
        nids = sorted(nids, key=lambda n: (-self.level[n], n))
        top = [n for n in nids if self.level[n] == self.level[nids[0]]]
        cands = [{'nid': n, 'score': 1} for n in nids]
        if len(top) > 1:
            return {'status': 'ambiguous', 'method': 'ambiguous', 'nid': None, 'score': 1, 'candidates': cands}
        return {'status': 'auto', 'method': method, 'nid': top[0], 'score': 1, 'candidates': cands}
