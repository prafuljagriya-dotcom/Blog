#!/usr/bin/env python3
"""Turn Google Business Profile, AgencyAnalytics and monday exports into the data files the desks show.

    python3 build.py --desk DESK_DIR --board board.json --files EXPORTS_DIR --out OUT_DIR [--blog BLOG_INDEX]

DESK_DIR   agent.json (settings), index.json (clients) and base.json (last known profiles and history)
board.json the monday board, as written by the query in the agent instructions
EXPORTS    GMB "Performance Report" CSVs, "locations" CSVs and AgencyAnalytics "Clients" xlsx files
BLOG_INDEX data/index.json of the blog desk (optional); its clients are matched by website address
OUT_DIR    now.json, gmb.json, gmb-now.json, board.json, base.json for the audit desk, blog-gmb.json for the blog desk

Nothing is sent anywhere. Every number is copied or added up from the files; nothing is guessed.
"""
import argparse, collections, csv, datetime as D, difflib, functools, glob, json, os, re, statistics as S
from urllib.parse import urlparse

ap = argparse.ArgumentParser()
for k in ('desk', 'board', 'files', 'out'): ap.add_argument('--' + k, required=True)
ap.add_argument('--blog')
ap.add_argument('--today', default=D.date.today().isoformat())
a = ap.parse_args()
J = lambda *p: json.load(open(os.path.join(*p), encoding='utf-8'))
CFG, IX, BASE, BOARD = J(a.desk, 'agent.json'), J(a.desk, 'index.json')['clients'], J(a.desk, 'base.json'), J(a.board)
warn = []

# ---------- text helpers ----------
STATES = dict(x.split('=') for x in 'alabama=al,alaska=ak,arizona=az,arkansas=ar,california=ca,colorado=co,connecticut=ct,delaware=de,florida=fl,georgia=ga,hawaii=hi,idaho=id,illinois=il,indiana=in,iowa=ia,kansas=ks,kentucky=ky,louisiana=la,maine=me,maryland=md,massachusetts=ma,michigan=mi,minnesota=mn,mississippi=ms,missouri=mo,montana=mt,nebraska=ne,nevada=nv,new hampshire=nh,new jersey=nj,new mexico=nm,new york=ny,north carolina=nc,north dakota=nd,ohio=oh,oklahoma=ok,oregon=or,pennsylvania=pa,rhode island=ri,south carolina=sc,south dakota=sd,tennessee=tn,texas=tx,utah=ut,vermont=vt,virginia=va,washington=wa,west virginia=wv,wisconsin=wi,wyoming=wy,nova scotia=ns,ontario=on,british columbia=bc,alberta=ab,manitoba=mb'.split(','))
SUF = dict(x.split('=') for x in 'street=st,avenue=ave,road=rd,drive=dr,highway=hwy,boulevard=blvd,lane=ln,court=ct,parkway=pkwy,place=pl,circle=cir,north=n,south=s,east=e,west=w,northeast=ne,northwest=nw,southeast=se,southwest=sw,route=rt,suite=ste,state=st'.split(','))
STOP = set('self storage mini units unit the llc and inc of at rv boat facility center warehouse warehouses stor store'.split())
n = lambda s: re.sub(r'[^a-z0-9]', '', (s or '').lower())
num = lambda s: (re.match(r'\s*(\d+)', s or '') or [0, ''])[1]
state = lambda s: STATES.get((s or '').strip().lower(), (s or '').strip().lower()[:2])
host = lambda u: re.sub(r'^https?://', '', (u or '').strip().lower()).split('/')[0].split('?')[0].removeprefix('www.')

@functools.lru_cache(None)
def addr(s): return ' '.join(SUF.get(w, w) for w in re.sub(r'[.,#]', ' ', (s or '').lower()).split())
@functools.lru_cache(None)
def core(s):
    t = re.findall(r'[a-z0-9]+', (s or '').lower()); return ' '.join([w for w in t if w not in STOP] or t)
@functools.lru_cache(None)
def ratio(x, y): return difflib.SequenceMatcher(None, x, y).ratio()
sim = lambda x, y: max(ratio(n(x), n(y)), ratio(core(x), core(y)))
def words(s):
    w = addr(s).split()
    if w and w[0][0].isdigit(): w = w[1:]
    return {x for x in w if x not in set(SUF.values()) and (len(x) > 2 or re.search(r'\d', x)) and x not in ('hwy', 'unit', 'highway')}
def state_of(address):
    for x in reversed([x.strip() for x in address.split(',')]):
        x = re.sub(r'\d[\d-]*', '', x).strip().lower()
        if x in ('united states', 'usa', 'canada', ''): continue
        if x in STATES: return STATES[x]
        if len(x) == 2: return x
        w = x.split(); return w[-1] if w and w[-1] in STATES.values() else ''
    return ''
digits = lambda s: re.sub(r'\D', '', s or '')[-10:]

# ---------- read the exports ----------
def day(s): y, m, d = map(int, s.split('-')); return D.date(y, m, d).isoformat()
def files(*pats): return sorted({f for p in pats for f in glob.glob(os.path.join(a.files, '**', p), recursive=True)})

def read_performance():
    G = {}
    for f in files('*Performance*Report*.csv', '*GMB*insights*.csv'):
        m = re.search(r'(\d{4}-\d{1,2}-\d{1,2})[_ -]+(\d{4}-\d{1,2}-\d{1,2})', os.path.basename(f))
        if not m: warn.append(f'No dates in the file name, skipped: {os.path.basename(f)}'); continue
        per = f'{day(m[1])}_{day(m[2])}'
        for x in list(csv.reader(open(f, encoding='utf-8-sig')))[2:]:
            if len(x) < 13: continue
            z = re.findall(r'\b(\d{5})(?:-\d{4})?\b(?=[^\d]*$)', x[2]) or re.findall(r'([A-Z]\d[A-Z] ?\d[A-Z]\d)', x[2])
            v = [int(q or 0) for q in x[4:]]
            r = G.setdefault((n(x[1]), n(x[2])), dict(name=x[1].strip(), address=x[2].strip(), street=x[2].split(',')[0], zip=z[-1] if z else '', state=state_of(x[2]), per={}))
            r.setdefault('files', set()).add(f)
            r['per'][per] = dict(sm=v[0], sd=v[1], mm=v[2], md=v[3], c=v[4], w=v[8])
    return list(G.values())

SOCIAL = {'facebook': 'Facebook', 'instagram': 'Instagram', 'linkedin': 'LinkedIn', 'pinterest': 'Pinterest', 'tiktok': 'TikTok', 'twitter': 'X', 'youtube': 'YouTube'}
def read_profiles():
    P, at = [], ''
    for f in files('*ocations*.csv'):
        m = re.search(r'(20\d\d)(\d\d)(\d\d)', os.path.basename(f)); at = max(at, '-'.join(m.groups()) if m else '')
        for x in csv.DictReader(open(f, encoding='utf-8-sig')):
            g = lambda k: (x.get(k) or '').strip()
            h = ['' if g(d + ' hours') in ('', 'x') else g(d + ' hours') for d in 'Sunday Monday Tuesday Wednesday Thursday Friday Saturday'.split()]
            sp = re.findall(r'(\d{4}-\d\d-\d\d):', g('Special hours'))
            so = [v for k, v in SOCIAL.items() if any(k in c and x[c] for c in x if c and c.startswith('Place page URLs'))]
            gb = dict(n=g('Business name'), sr=g('Address line 1'), ct=g('Locality'), st=state(g('Administrative area')).upper(), zp=g('Postal code')[:5], ph=g('Primary phone'), ph2=g('Additional phones'), url=g('Website'), cat=g('Primary category'), cats=[c.strip() for c in g('Additional categories').split(',') if c.strip()], d=g('From the business').replace('\r', ''), h=h if any(h) else None, hol=max(sp) if sp else None, op=g('Opening date') or None, so=', '.join(so) or None, pc=bool(g('Cover photo')), pn=len([p for p in g('Other photos').split(',') if p.strip()]))
            P.append(dict(status=g('Status'), code=g('Store code'), name=gb['n'], street=gb['sr'], city=gb['ct'], state=gb['st'].lower(), zip=gb['zp'], file=f, gb={k: v for k, v in gb.items() if v not in ('', None, [])}))
    return P, at

AAK = {'s': 'Google Analytics 4 Sessions', 'c': 'Google Search Console Clicks', 'p': 'Google Search Console Avg Position', 'i': 'Google Search Console Impressions', 'kw': 'Keywords', 'kg': 'Google Change', 'kl': 'Google Local Change', 'km': 'Google Mobile Change', 'gi': 'Google My Business Impressions', 'gc': 'Google My Business Call Clicks', 'gw': 'Google My Business Website Clicks'}
def read_aa():
    import openpyxl
    R = {}
    val = lambda x: None if x in (None, '-', '') else float(str(x).replace('%', '').replace(',', ''))
    for f in files('*Clients_20*.xlsx'):
        m = re.search(r'Clients_(\d{4}-\d\d-\d\d)_(\d{4}-\d\d-\d\d)', os.path.basename(f)); per = f'{m[1]}_{m[2]}'
        rows = list(openpyxl.load_workbook(f, read_only=True, data_only=True).active.iter_rows(values_only=True))
        H = [re.sub(r'\s+', ' ', str(h or '')).strip() for h in rows[0]]
        for r in rows[1:]:
            x = dict(zip(H, r)); u = (x.get('Client URL') or '').strip()
            e = R.setdefault(str(x.get('Client ID')), dict(name=x['Client'], host='' if u == '-' else host(u), made=x.get('Date Created'), per={}))
            e['per'][per] = {k: val(x.get(c)) for k, c in AAK.items()}
    return R

def read_words():
    """BrightLocal rank tracker: the newest reading of every website, as [search term, Google, Google Maps]."""
    import openpyxl
    R = {}
    for f in files('*rank-tracker*.xlsx'):
        for ws in openpyxl.load_workbook(f, read_only=True, data_only=True):
            rows = list(ws.iter_rows(values_only=True))
            if not rows or 'Search Term' not in rows[0]: continue
            for r in rows[1:]:
                x = dict(zip(rows[0], r)); h, d = host(x.get('URL') or ''), str(x.get('Date Run') or ws.title)[:10]
                if h and x.get('Search Term'): R.setdefault(h, {}).setdefault(d, {})[x['Search Term']] = [x.get('Rank (Google)'), x.get('Rank (Google Maps)')]
    return {h: dict(at=max(v), w=[[t, *q] for t, q in v[max(v)].items()]) for h, v in R.items()}

PERF, (PROF, PAT), AA, WORDS = read_performance(), read_profiles(), read_aa(), read_words()

# ---------- match a location to its Google rows ----------
def index(rows):
    ix = collections.defaultdict(list)
    for k, r in enumerate(rows):
        for key in {('z', r['zip'][:5]), ('n', num(r['street'])), ('c', core(r['name'])), ('m', n(r['name']))}:
            if key[1]: ix[key].append(k)
    return ix
def score(t, r):
    z, z2 = t['zip'][:5], r['zip'][:5]
    if t['state'] and r['state'] and t['state'] != r['state']: return 0, ''
    nm = max(sim(x, r['name']) for x in t['names']); cv = max(ratio(core(x), core(r['name'])) for x in t['names'])
    nok = num(t['street']) != '' and num(t['street']) == num(r['street']); ov = bool(words(t['street']) & words(r['street']))
    cok = len(n(t['city'])) > 3 and n(t['city']) in n(r.get('address') or r.get('city') or '')
    if z and z == z2 and nok and (ov or cv >= .6): return 3 + nm + ov * .5, 'address'
    if nok and ov and (cv >= .6 or cok): return 2.8 + nm, 'address'
    if t['strict']: return 0, ''
    if z and z == z2 and nm >= .9: return 2 + nm, 'name'
    if nm >= .92 and cok: return 1.6 + nm, 'name'
    if nm >= .92 and (not z or not z2 or z[:3] == z2[:3]): return 1.5 + nm, 'name'
    return 0, ''
def best(rows, ix, t):
    ks = {k for key in [('z', t['zip'][:5]), ('n', num(t['street']))] + [(q, f(x)) for x in t['names'] for q, f in (('c', core), ('m', n))] if key[1] for k in ix.get(key, ())}
    o = sorted(((score(t, rows[k]), k) for k in ks), key=lambda x: -x[0][0]); o = [(s, rows[k]) for s, k in o if s[0]]
    return [x for x in o if x[0][0] >= o[0][0][0] - .75 and num(x[1]['street']) == num(o[0][1]['street'])] if o else []
GI, LI = index(PERF), index(PROF)

# ---------- the board, joined to the desk ----------
C = {c['id']: c for c in IX}; by_host = {}
for c in IX:
    for h in (c['host'], c.get('alt')):
        if h: by_host.setdefault(h, c['id'])
K = CFG['columns']; link = lambda s: (re.search(r'https?://[^\s"<>]+', s or '') or [s or ''])[0]
mine = [i for i in BOARD if CFG['analyst'].lower() in (i['p'].get(K['analyst']) or '').lower()]
rows, off, EXTRA = {}, [], set()
for i in mine:
    site = host(link(i['p'].get(K['site']))); cid = by_host.get(site)
    if not cid:
        k = [c['id'] for c in IX if n(c['name']) == n(i['name'])]; cid = k[0] if len(k) == 1 else None
    if not cid and i['subs']:  # on the board, but not on the desk yet: read its files too
        x = 'b' + str(i['id']); EXTRA.add(x); C[x] = dict(id=x, name=i['name'], host=site, alt=None, am=i['p'].get(K['am']) or '', nloc=len(i['subs']), city=i['subs'][0]['c'].get(K['city']) or '', gmb=[])
        BASE[x] = dict(name=i['name'], locs=[dict(name=s['name'], city=s['c'].get(K['city']) or '', state=s['c'].get(K['state']) or '', tier=s['c'].get(K['tier']) or '') for s in i['subs']])
        for j, s in enumerate(i['subs']): rows[x, j] = (i, s)
    for s in i['subs']:
        L = BASE[cid]['locs'] if cid in BASE else []
        k = [j for j, l in enumerate(L) if n(l['name']) == n(s['name'])]
        if len(k) != 1: k = [j for j, l in enumerate(L) if n(l.get('city')) == n(s['c'].get(K['city']))] or k
        if len(k) != 1 and len(L) == 1: k = [0]
        if len(k) == 1: rows.setdefault((cid, k[0]), (i, s))
        else: off.append(f"{i['name']} / {s['name']}" + ('' if cid else ' (not on the desk)'))

# ---------- periods ----------
dt = D.date.fromisoformat
days = lambda p: (dt(p[1]) - dt(p[0])).days + 1
nxt = lambda d, k=1: (dt(d) + D.timedelta(k)).isoformat()
def periods(h):
    """All periods the files give, plus those that follow by adding or subtracting two of them."""
    P = {tuple(k.split('_')): v for k, v in h.items()}; Q = dict(P)
    for p, x in P.items():
        for q, y in P.items():
            if nxt(p[1]) == q[0]: Q.setdefault((p[0], q[1]), [i + j if i is not None and j is not None else None for i, j in zip(x, y)])
            if p[0] == q[0] and p[1] < q[1]: Q.setdefault((nxt(p[1]), q[1]), [j - i if i is not None and j is not None and j >= i else None for i, j in zip(x, y)])
            if p[1] == q[1] and p[0] < q[0]: Q.setdefault((p[0], nxt(q[0], -1)), [i - j if i is not None and j is not None and i >= j else None for i, j in zip(x, y)])
    return Q
def windows(h, end):
    """year = longest period up to the last day, last = its last 90 days or so, before = the time before that, ago = the same dates one year earlier"""
    Q = periods(h); E = [p for p in Q if p[1] == end]; o = {}
    if E: o['year'] = max(E, key=days)
    L = [p for p in E if 80 <= days(p) <= 100]
    if L:
        o['last'] = min(L, key=lambda p: abs(days(p) - 90)); B = [p for p in Q if nxt(p[1]) == o['last'][0] and days(p) >= 80]
        if B: o['before'] = max(B, key=days)
    for w in ('year', 'last'):
        if w in o:
            Y = [p for p in Q if all(abs((dt(p[k]) - dt(o[w][k])).days + 365) <= 4 for k in (0, 1))]
            if Y: o['ago_' + w] = Y[0]
    return {k: (p, Q[p]) for k, p in o.items()}

# ---------- Google profiles ----------
STAT = {'Published': 'In our account, live', 'Missing store code': 'In our account, live (no store code)', 'Not published': 'In our account, NOT live (not published)', 'Duplicate': 'In our account, marked Duplicate by Google', 'Suspended': 'In our account, suspended by Google'}
# "Missing store code" only says that the code is empty. Without any views in the performance files the profile is most likely not verified.
NONUM = 'In our account, no numbers (most likely not verified)'
GONE = 'In our files, no views in the last 90 days'
stat = lambda s: 5 if s in (NONUM, GONE) else 4 if 'suspended' in s else 3 if 'Duplicate' in s else 2 if 'NOT live' in s else 0 if 'live' in s.lower() else -1
STOCK = re.compile(r"nestled|look no further|fast-paced world|when it comes to|rest assured|unlock|elevate|seamless(?:ly)?|bustling|hidden gem|got you covered|one[- ]stop[- ]shop|state-of-the-art|top[- ]rated|near you|near me|peace of mind|hassle[- ]free|premier", re.I)
OTHERS = re.compile(r'(^|\.)(neighbor|storagepro|extraspace|publicstorage|cubesmart|lifestorage|sparefoot|selfstorage|storage|uhaul|storagearea|usstoragecenters)\.com$')
def check_text(d, city):
    b = []
    if city and n(city) not in n(d[:150]): b.append('city')
    if re.search(r'\(?\b\d{3}\)?[ .-]+\d{3}[ .-]\d{4}\b', d): b.append('phone')
    if re.search(r'https?:|www\.|\b[\w-]+\.(com|net|org)\b', d, re.I): b.append('web')
    if re.search(r'\$\s?\d|\b\d+% off|first month free|free month|half off|move-in special', d, re.I): b.append('price')
    w = list(dict.fromkeys(x.lower() for x in STOCK.findall(d)))
    return b + (['stock:' + ', '.join(w)] if w else [])
def codes(c, old, new, st, fx):
    """Problems on a profile that is in the new export. A finding about the website is kept only while the field it is about has not changed."""
    F = dict(map(tuple, fx)); o = {}; same = lambda k: (old or {}).get(k) == new.get(k)
    if st == 4: o['sus'] = ''
    if st == 3: o['dup'] = ''
    if st == 2: o['npb'] = ''
    if not new.get('url'): o['web0'] = ''
    else:
        for k in ('webs', 'web4', 'webx'):
            if k in F and same('url'): o[k] = F[k]
        h = host(new['url'])
        if h not in (c['host'], c.get('alt')) and 'webs' not in o and (not same('url') or 'weby' in F):
            if OTHERS.search(h): o['webs'] = new['url']
            else: o['weby'] = h
    if 'two' in F or new.get('two'): o['two'] = ''
    if 'tel' in F and digits(new.get('ph')) not in re.sub(r'\D', '', str(F['tel'])): o['tel'] = F['tel']
    if not new.get('h'): o['hrs'] = ''
    d = new.get('d') or ''
    if not d: o['dsc0'] = ''
    elif same('d') and any(k.startswith('dsc') for k in F): o.update({k: v for k, v in F.items() if k.startswith('dsc') and k != 'dsc0'})
    elif not same('d'):
        if len(d) < 250: o['dscs'] = str(len(d))
        else:
            b = check_text(d, new.get('ct'))
            if b: o['dscc'] = '|'.join(b)
    if 'cat' in F and same('cat') : o['cat'] = F['cat']
    if 'cats' in F:
        left = [x for x in F['cats'] if n(x[0]) not in {n(z) for z in new.get('cats', []) + [new.get('cat', '')]}]
        if left: o['cats'] = left
    return [[k, v] for k, v in o.items()]

# the locations file and the performance file of one Google account hold the same profiles
def pairs():
    names = lambda rows, f: {(n(r['name']), n(r['street'])[:10]) for r in rows if (f in r['files'] if 'files' in r else r['file'] == f)}
    LF, PF, O = {r['file'] for r in PROF}, {f for r in PERF for f in r['files']}, {}
    for f in LF:
        a_ = names(PROF, f); k = max(((len(a_ & names(PERF, q)), q) for q in PF), default=(0, ''))
        if k[0] >= 10: O[f] = k[1]
    return O
PAIR = pairs()

perf_ends = sorted({p.split('_')[1] for r in PERF for p in r['per']}); END = perf_ends[-1] if perf_ends else ''
L, seen, USED = {}, {}, set()
for cid, b in BASE.items():
    for j, l in enumerate(b['locs']):
        i, s = rows.get((cid, j), (None, None)); g = l.get('gb') or {}; q = (lambda k: s['c'].get(K[k]) or '') if s else (lambda k: '')
        t = dict(names=tuple(x for x in dict.fromkeys([s and s['name'], i and i['name'], None if s else g.get('n')]) if x) or (l['name'] or b['name'],), street=q('street') or g.get('sr') or '', zip=q('zip') or g.get('zp') or '', city=q('city') or g.get('ct') or l.get('city') or '', state=state(q('state') or g.get('st') or l.get('state')), strict=bool(s and s['name'] in CFG.get('strict', [])) or not s)
        p, m = best(PERF, GI, t), best(PROF, LI, t)
        USED.update((n(x['name']), num(x['street']), core(x['name'])) for _, x in p + m)
        h = dict(l.get('hist') or {}); surf = None; maps = 0
        for sc, r in p:
            for per, v in r['per'].items():
                h.setdefault(per, [v['sm'] + v['sd'] + v['mm'] + v['md'], v['c'], v['w']])
        if p:
            longest = max(((per, r) for sc, r in p for per in r['per']), key=lambda x: (x[0].split('_')[1], days(x[0].split('_'))))
            v = longest[1]['per'][longest[0]]; surf = [longest[0], v['sm'] + v['sd'], v['mm'] + v['md'], v['sm'] + v['mm']]; maps = v['mm'] / max(1, sum(v[q] for q in ('sm', 'sd', 'mm', 'md')))
        o = dict(hist=h, w=windows(h, END), surf=surf, maps=maps, s=s, i=i, repeat=0)
        if p:
            key = (p[0][1]['name'], p[0][1]['address'])
            if key in seen: o['repeat'] = 1 if seen[key][0] == cid else 2  # 1: twice in one client, 2: also at another client
            seen.setdefault(key, (cid, j))
        # not published, duplicate or suspended in one account, while a profile in another account has views: that one is live, this one is a second copy
        bad = m and m[0][1]['status'] in ('Not published', 'Duplicate', 'Suspended')
        if bad and p and PAIR.get(m[0][1]['file']) and not any(PAIR[m[0][1]['file']] in r['files'] for _, r in p) and o['w'].get('last', (0, [0]))[1][0]:
            r = m[0][1]; o['status'] = 'In our account, live'; o['copy'] = {'Not published': 2, 'Duplicate': 3, 'Suspended': 4}[r['status']]
            if g and 'two' not in g: o['two'] = [[r['name'], r['street'], {2: 'not published', 3: 'marked duplicate', 4: 'suspended'}[o['copy']], r['gb'].get('ph', '')]]
        elif m:
            r = m[0][1]; o['status'] = STAT.get(r['status'], 'In our account'); o['code'] = 'Yes' if r['code'] else 'No'
            o['gb'] = {**{k: g[k] for k in ('two', 'oth') if k in g}, **r['gb']}
            if g.get('url') == r['gb'].get('url') and g.get('lk'): o['gb']['lk'] = g['lk']
            twin = [x for sc, x in m[1:] if sc[1] == 'address' and x['file'] == r['file']]
            if twin and 'two' not in o['gb']: o['gb']['two'] = [[x['name'], x['street'], {'Duplicate': 'marked duplicate', 'Not published': 'not published', 'Suspended': 'suspended'}.get(x['status'], 'live'), x['gb'].get('ph', '')] for x in twin]
            o['fx'] = codes(C[cid], g, o['gb'], stat(o['status']), l.get('fx') or [])
            o['fixed'] = [k for k, _ in l.get('fx') or [] if k not in {x[0] for x in o['fx']}]
        L[cid, j] = o

def not_on_board():
    """Profiles with the website, or the exact name, of one of the analyst's clients, at an address the board does not have."""
    H, N, O = {}, {}, {}
    for cid in dict.fromkeys(k for k, _ in rows):
        for h in {C[cid]['host'], C[cid].get('alt')} - {None, ''}: H[h] = cid
        N[n(C[cid]['name'])] = cid
    known = lambda x: any(num(x['street']) == u[1] and (core(x['name']) == u[2] or n(x['name']) == u[0]) for u in USED)
    views = lambda x: max((sum(v[q] for q in ('sm', 'sd', 'mm', 'md')) for y in PERF if num(y['street']) == num(x['street']) and core(y['name']) == core(x['name']) for v in y['per'].values()), default=None)
    for x in PROF + PERF:
        cid = H.get(host(x['gb'].get('url'))) if 'gb' in x else None; how = 'site'
        if not cid and n(x['name']) in N and x['state'] in {state(l.get('state')) for l in BASE[N[n(x['name'])]]['locs']}: cid, how = N[n(x['name'])], 'name'
        if not cid or not num(x['street']) or known(x) or f'{cid}|0' in CFG.get('unsure', {}): continue
        city = x.get('city') or (x.get('address', '').split(',') + ['', ''])[1].strip()
        e = O.setdefault((cid, num(x['street'])), dict(c=cid, n=x['name'], a=x['street'], ct=city, st=x['state'].upper(), how=how, v=views(x)))
        if x.get('status'): e['s'] = x['status']
    return sorted(O.values(), key=lambda e: -(e['v'] or 0))

act = lambda v: (v[1] or 0) + v[2]
def change(w, amount, floor):
    """Last 90 days against the time before, per day. None when there is too little to judge."""
    if 'last' not in w or 'before' not in w: return None
    (p, x), (q, y) = w['last'], w['before']; x, y = amount(x), amount(y)
    if x is None or y is None or y / days(q) * 90 < floor: return None
    return (x / days(p)) / (y / days(q))
def yoy(w, k, amount):
    if 'ago_' + k not in w: return None
    x, y = amount(w[k][1]), amount(w['ago_' + k][1])
    return round(x / y - 1, 3) if x is not None and y else None
raw = {k: change(o['w'], act, 40) for k, o in L.items() if not o['repeat']}
GMED = S.median([x for x in raw.values() if x is not None]) if any(x is not None for x in raw.values()) else 1
word = lambda k: '' if k is None else 'Up' if k >= 1.2 else 'Down' if k <= .8 else 'Flat'

# ---------- AgencyAnalytics ----------
def made(s):
    try: return D.datetime.strptime(s, '%b %d, %Y').date().isoformat()
    except (TypeError, ValueError): return ''
AEND = max((p.split('_')[1] for e in AA.values() for p in e['per']), default='')
strip = lambda s: n(re.sub(r'\(.*?\)|\b(llc|inc|corp)\b', '', (s or '').lower()))
ah, an = collections.defaultdict(list), collections.defaultdict(list)
for k, e in AA.items(): e['id'] = k; (ah[e['host']].append(e) if e['host'] else None); an[strip(e['name'])].append(e)
SITE = {}  # visits of every row that belongs to a client by its website address
for h, E_ in ah.items():
    for e in E_:
        for p, v in e['per'].items():
            if v['s'] and v['s'] >= 200: SITE.setdefault((p, h), []).append(v['s'])
def twin(e, c):
    """The host of another client with the same visits in every period: then this row, which has no website address, is that client's."""
    P = [(p, v['s']) for p, v in e['per'].items() if v['s'] and v['s'] >= 200]
    return next((h for h in {h for _, h in SITE} - {c['host'], c.get('alt')} if P and len(P) > 1 and sum(any(abs(x / s - 1) < .01 for x in SITE.get((p, h), [])) for p, s in P) >= min(2, len(P)) and all((p, h) not in SITE or any(abs(x / s - 1) < .01 for x in SITE[p, h]) for p, s in P)), None)
NAMES = collections.defaultdict(set)
for i in BOARD: NAMES[strip(i['name'])].add(host(link(i['p'].get(K['site']))))
aa = {}
for c in C.values():
    R = ah.get(c['host'], []) + (ah.get(c['alt'], []) if c.get('alt') and c['alt'] != c['host'] else []); how = 'site'
    if not R: R, how = an.get(strip(c['name'])) or [e for e in an.get(strip(c['name'] + ' ' + (c.get('city') or '')), []) if c.get('city')], 'name'
    old = {tuple(k.split('_')): v for k, v in (BASE.get(c['id'], {}).get('aa') or {}).items()}
    def fits(e):
        """Sessions only grow inside one year, so the right account can not be under the earlier number."""
        x = e['per'].get(max(e['per'], key=lambda p: p.split('_')[1])); z = [v for p, v in old.items() if p[0] == max(e['per']).split('_')[0]]
        ok = [.97 * b <= a_ <= 4 * b for v in z for a_, b in ((x['c'], v[0]), (x['s'], v[1])) if a_ is not None and b]
        return (sum(ok) - sum(not q for q in ok), sum(v is not None for v in x.values()))
    if how == 'name' and any(e['host'] for e in R):
        R = [e for e in R if not e['host'] or fits(e)[0] > 0]
    if how == 'name' and R and len(NAMES[strip(c['name'])]) > 1 and not any(e['host'] for e in R):
        warn.append(f"AgencyAnalytics: the row {R[0]['name']} has no website address and {len(NAMES[strip(c['name'])])} clients on the board have this name. It was not used."); R = []
    if how == 'name':
        same = [(e, twin(e, c)) for e in R]
        for e, h in same:
            if h: warn.append(f"AgencyAnalytics: {e['name']} has no website address and the same visits as {h}. It was not used for {c['name']}.")
        R = [e for e, h in same if not h]
    if not R: continue
    R = sorted(R, key=fits, reverse=True); e = R[0]; per = max(e['per'], key=lambda p: (p.split('_')[1], days(p.split('_')))); x = dict(e['per'][per])
    for z in R[1:]:
        y = z['per'].get(per) or {}
        if x['s'] and y.get('s') and abs(x['s'] / y['s'] - 1) < .02: x.update({k: v for k, v in y.items() if x[k] is None})
    h = {**{'_'.join(k): v for k, v in old.items()}}
    for p, v in e['per'].items(): h[p] = [v['c'], v['s']]
    if x['c'] is not None: h[per][0] = x['c']
    w = windows(h, AEND); lost = [k for q, v in old.items() if q[0] == per.split('_')[0] and q[1] < per.split('_')[1] for k, a_, b in (('clicks', x['c'], v[0]), ('sessions', x['s'], v[1])) if b and b >= 50 and (a_ is None or a_ < .9 * b)]
    # the last 90 days straight from the files: did the tracking stop, how did the keywords and the position move
    nine = min((p for p in e['per'] if p.split('_')[1] == AEND and 80 <= days(p.split('_')) <= 100 and p != per), key=lambda p: abs(days(p.split('_')) - 90), default=None); z = dict(e['per'].get(nine) or {})
    for y in R[1:]:
        y9, y1 = y['per'].get(nine) or {}, y['per'].get(per) or {}
        if x['s'] and y1.get('s') and abs(x['s'] / y1['s'] - 1) < .02: z.update({k: v for k, v in y9.items() if z.get(k) is None})
    stop = [k for k, q in (('clicks', 'c'), ('sessions', 's'), ('gmb', 'gi')) if nine and (x[q] or 0) >= 20 and not z[q]]
    aa[c['id']] = dict(x=x, w=w, hist=h, how=how, made=made(e['made']), lost=lost, per=per, k=None if 'clicks' in stop else change(w, lambda v: v[0], 40), nine=nine, z=z, stop=stop,
                       t=[[p, *(None if v[q] is None else int(v[q]) for q in 'cs'), None if v['p'] is None else round(v['p'], 1), None if v['i'] is None else int(v['i'])] for p, v in sorted({**e['per'], per: x, **({nine: z} if nine else {})}.items(), key=lambda q: (-days(q[0].split('_')), q[0]))])
AMED = S.median([v['k'] for v in aa.values() if v['k']] or [1])
# a location without a full year in the Google files: AgencyAnalytics has the same Google numbers, when the client has one location
for cid, z in aa.items():
    o = L.get((cid, 0)); x = z['x']
    if not o or (cid, 1) in L or not x.get('gi') or x.get('gw') is None: continue
    if 'year' in o['w'] and days(o['w']['year'][0]) > 300: continue
    o['part'] = 2 if 'year' in o['w'] else 1  # 2: the Google files have a part of the year
    get = lambda v: [None if q is None else int(q) for q in (v.get('gi') or 0, v.get('gc'), v.get('gw') or 0)]
    if x.get('gc') is not None:
        if 'year' in o['w']: continue
        o['w'] = windows({z['per']: get(x), **({z['nine']: [q or 0 for q in get(z['z'])]} if z['nine'] else {})}, AEND)
    else: o['w']['year'] = (tuple(z['per'].split('_')), get(x))
    o['src'] = 'aa'

# ---------- what the desks show ----------
os.makedirs(a.out, exist_ok=True)
def out(name, x):
    p = os.path.join(a.out, name); json.dump(x, open(p, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':')); print(f'{name}: {os.path.getsize(p) // 1024} KB')
R2 = lambda x: None if x is None else round(x, 2)
now, grows, over, base = {}, [], {}, {}
for cid, b in BASE.items():
    c = C.get(cid); locs, G, T, U = [], [], [], []
    if not c: continue
    for j, l in enumerate(b['locs']):
        o = L[cid, j]; w = o['w']; y = w.get('year'); full = y and days(y[0]) > 300; idx = None if raw.get((cid, j)) is None else raw[cid, j] / GMED
        cur = dict(gmb=o.get('status') or l.get('gmb') or '', gb=o.get('gb') or l.get('gb'), fx=o['fx'] if 'fx' in o else l.get('fx') or [])
        v = {}
        if y: v = dict(views=y[1][0], calls=y[1][1], clicks=y[1][2], per='_'.join(y[0]))
        elif l.get('views') is not None: v = dict(views=l['views'], calls=l['calls'], clicks=l['clicks'], per=l.get('per'))
        if o.get('src'): v['src'] = 'aa'
        if v and y: v.update(trend=word(idx), k=R2(idx), last=w['last'][1] if 'last' in w else None, ya=yoy(w, 'year', act), yl=yoy(w, 'last', act))
        if o['surf'] and y: v['surf'] = o['surf']
        flag = ''
        if y and full and not o.get('src') and y[1][0] > 2000 and act(y[1]) / y[1][0] < .05: flag = 'spike' if o['maps'] > .5 else 'low'
        # a profile with numbers is live, whatever account it is in
        if o.get('two'): cur['gb'] = {**cur['gb'], 'two': o['two']}; cur['fx'] = cur['fx'] + [['two', '']] * ('two' not in [f[0] for f in cur['fx']])
        if stat(cur['gmb']) == -1 and y: cur['gmb'] = 'Live, seen in AgencyAnalytics' if o.get('src') else 'In our account, live'
        # an old "not published" is out of date when the profile has views in the newest 90 days
        late = w['last'][1][0] if 'last' in w else (aa.get(cid, {}).get('z') or {}).get('gi') if len(b['locs']) == 1 else 0
        if 'gb' not in o and stat(cur['gmb']) == 2 and late: cur['gmb'] = 'In our account, live'; cur['fx'] = [f for f in cur['fx'] if f[0] != 'npb']
        if 'no store code' in cur['gmb'] and not v.get('views'): cur['gmb'] = NONUM
        if v.get('views') and 'last' in w and not w['last'][1][0] and stat(cur['gmb']) == 0: cur['gmb'] = GONE
        d = {k: x for k, x in {**v, 'gmb': cur['gmb']}.items() if x is not None or k == 'calls'}
        if 'gb' in o: d.update(gb=o['gb'], fx=o['fx'], code=o['code'], det=PAT, fixed=o['fixed'])
        elif l.get('det'): d.update(gb=l['gb'], fx=l.get('fx') or [], det=l['det'])
        if cur['fx'] != (o['fx'] if 'fx' in o else l.get('fx') or []): d['fx'] = cur['fx']
        if o.get('two'): d['gb'] = cur['gb']
        if y or 'gb' in o or l.get('det') or l.get('new') or stat(cur['gmb']) == 5: over.setdefault(cid, {})[j] = d
        before = round(act(w['before'][1]) / days(w['before'][0]) * 30, 1) if 'before' in w else None
        st = stat(cur['gmb']); st = 1 if st == 0 and 'no store code' in cur['gmb'] else st
        tier = (o['s']['c'].get(K['tier']) if o['s'] else l.get('tier')) or ''; am = (o['i']['p'].get(K['am']) if o['i'] else c['am']) or ''
        opt = [k for k, bad in (('hol', (cur['gb'].get('hol') or '') < a.today), ('pho', 'gb' in o and not o['gb'].get('pn')), ('cov', 'gb' in o and not o['gb'].get('pc')), ('soc', not cur['gb'].get('so'))) if bad] if cur['gb'] else []
        grows.append([cid, j, b['name'], l['name'], l.get('city') or '', l.get('state') or '', tier, am, st, v.get('views'), v.get('calls'), v.get('clicks'), v.get('trend') or '', [k for k, _ in cur['fx']], int(o['repeat']), 2 if full else 1 if y else 0, v.get('last'), v.get('k'), 1 if 'gb' in o else 0, d.get('ya'), len(o.get('fixed') or []), opt, flag, before, o['part'] if o.get('src') else 0, o.get('copy', 0), int('gb' in o and st in (2, 3, 4) and stat(l.get('gmb') or '') == 0)])
        T.append(v.get('trend') or ''); U.append(cur['gmb'])
        if y and o['repeat'] != 1: G.append((y, w.get('last'), w.get('before')) if y[1][1] is not None else (w['last'], w['last'], None) if 'last' in w else (y, None, None))
        nb = dict(name=l['name'], city=l.get('city'), state=l.get('state'), tier=l.get('tier'), gmb=cur['gmb'], gb=cur['gb'], fx=cur['fx'], hist=o['hist'], views=v.get('views'), calls=v.get('calls'), clicks=v.get('clicks'), per=v.get('per'), det=PAT if 'gb' in o else l.get('det'), new=1 if y or l.get('new') else None)
        locs.append({k: x for k, x in nb.items() if x not in (None, '', [])})
    e = {}
    u = list(dict.fromkeys(x for x in U if x))
    if set(u) != set(c.get('gmb') or []) - {''}: e['s'] = u
    if G:
        e['g'] = dict(n=len(G), of=len(b['locs']), v=sum(y[1][0] for y, *_ in G), c=sum(y[1][1] or 0 for y, *_ in G), w=sum(y[1][2] for y, *_ in G), m=round(S.mean(act(y[1]) / days(y[0]) * 30 for y, *_ in G), 1), t=', '.join(t for t in T if t))
        if any(y[1][1] is None for y, *_ in G): e['g'].update(nc=1, **({'c': None} if len(G) == 1 else {}))
        z = [(q, r) for _, q, r in G if q and r]
        if z and sum(act(r[1]) / days(r[0]) * 90 for q, r in z) >= 40: e['g']['k'] = R2(sum(act(q[1]) / days(q[0]) for q, r in z) / sum(act(r[1]) / days(r[0]) for q, r in z) / GMED)
        ys = [(x[1], L[cid, j]['w']['ago_year'][1]) for j in range(len(b['locs'])) if 'ago_year' in L[cid, j]['w'] and L[cid, j]['repeat'] != 1 for x in [L[cid, j]['w']['year']]]
        if ys and sum(act(q) for _, q in ys): e['g']['y'] = round(sum(act(p) for p, _ in ys) / sum(act(q) for _, q in ys) - 1, 3)
    if cid in aa:
        z = aa[cid]; x = z['x']; e['a'] = {k: (round(v, 1) if k == 'p' else v) for k, v in x.items() if v is not None}
        e['a'].update(how=z['how'], made=z['made'], per=z['per'], m=None if x['c'] is None else round(x['c'] / days(z['per'].split('_')) * 30 / max(1, c['nloc'] or 1), 1))
        if z['k'] is not None: e['a']['k'] = R2(z['k'] / AMED)
        if 'last' in z['w']: e['a']['last'] = z['w']['last'][1]
        if z['lost']: e['a']['lost'] = z['lost']
        if z['stop']: e['a']['stop'] = z['stop']
        if len(z['t']) > 1: e['a']['t'] = z['t']
        if z['nine']: e['a'].update({k: v for k, v in (('kg9', z['z'].get('kg')), ('p9', None if z['z'].get('p') is None else round(z['z']['p'], 1)), ('c9', z['z'].get('c'))) if v is not None})
        q = yoy(z['w'], 'year', lambda v: v[0]);
        if q is not None: e['a']['y'] = q
    k = WORDS.get(c['host']) or WORDS.get(c.get('alt'))
    if k: e['r'] = k
    if e: now[cid] = e
    base[cid] = dict(name=b['name'], locs=locs, aa=aa[cid]['hist'] if cid in aa else b.get('aa') or {})
pct = lambda xs: [xs[round(k * (len(xs) - 1) / 20)] for k in range(21)] if (xs := sorted(xs)) else []
nr = [r for r in grows if r[9] is not None and r[10] is not None and r[15] == 2 and not r[14] and r[0] not in EXTRA]
common = lambda k: '_'.join(collections.Counter(o['w'][k][0] for o in L.values() if k in o['w'] and 'before' in o['w']).most_common(1)[0][0]) if any(k in o['w'] and 'before' in o['w'] for o in L.values()) else None
info = dict(made=a.today, wl=common('last'), wb=common('before'), mix=int(any(l.get('det') and 'gb' not in L[k] for cid in BASE for j, l in enumerate(BASE[cid]['locs']) for k in [(cid, j)] if k in L)), gEnd=END, aEnd=AEND, det=PAT, detOld=CFG.get('details_before'), gq=pct([e['g']['m'] for e in now.values() if 'g' in e]), aq=pct([e['a']['m'] for e in now.values() if e.get('a', {}).get('m') is not None]), gmed=round(GMED, 3), amed=round(AMED, 3), yoy=dict(g=sum('y' in e.get('g', {}) for e in now.values()), a=sum('y' in e.get('a', {}) for e in now.values())), n=dict(locs=sum(r[0] not in EXTRA for r in grows), nums=sum(r[15] > 0 for r in grows if r[0] not in EXTRA), det=sum(r[18] for r in grows if r[0] not in EXTRA), aa=len(set(aa) - EXTRA), clients=len(IX), words=sum('r' in e for k, e in now.items() if k not in EXTRA)), off=off, unsure=CFG.get('unsure', {}), more=not_on_board())
pick = lambda X, extra: {k: v for k, v in X.items() if (k in EXTRA) == extra}
out('now.json', dict(info=info, c=pick(now, 0), x=pick(now, 1)))
out('gmb.json', dict(info=info, extra=[r for r in grows if r[0] in EXTRA], med=[round(S.median(r[k] for r in nr)) for k in (9, 10, 11)] if nr else [], n=len(nr), rows=[r for r in grows if r[0] not in EXTRA]))
out('gmb-now.json', pick(over, 0)); out('base.json', pick(base, 0))

# ---------- the blog desk: the same profiles, only for its clients, with the checks written out ----------
NOACC = re.compile(r'^(need access|requested access|needs verification|no response)', re.I)
MONTHS = 'January February March April May June July August September October November December'.split()
SINCE = 'since ' + MONTHS[(dt(info['wl'].split('_')[0]) + D.timedelta(4)).month - 1] if info['wl'] else 'in the last 90 days'
def checks(r, o):
    """What is missing or has to be checked on one location, beside the problems on the profile itself."""
    X, st, b, numbers, fresh = [], r[8], ((o['s'] or {}).get('c', {}).get(K['gmb']) or '').strip() if o['s'] else None, r[15] > 0, r[18]
    if b is not None:
        ok = re.match(r'^verified&optimized$', b, re.I); dup = re.match(r'^duplicate$', b, re.I); T = 'Your board and Google do not agree'
        if fresh and st == 3 and not dup: X.append(['board', 'check', 'high', T, f'Your board says {b or "nothing"}. Google marks this profile as a duplicate.'])
        elif fresh and st == 2 and ok: X.append(['board', 'check', 'high', T, 'Your board says Verified&Optimized. Google shows this profile as not published.'])
        elif not b: X.append(['board', 'check', 'medium' if numbers else 'low', 'No GMB status on your board', 'The profile is live and has numbers. Set the status.' if numbers else 'It is not in your Google files either.'])
        elif NOACC.match(b) and r[24] == 1: X.append(['board', 'check', 'medium', 'AgencyAnalytics can read this profile', f'Your board says {b}, but AgencyAnalytics shows its views and website clicks. The Google account that is connected there has access. Use it to open the profile.'])
        elif (NOACC.match(b) or dup) and numbers: X.append(['board', 'check', 'medium', T, f'Your board says {b}, but the profile has new views and calls. Open it, then update the board.'])
        elif re.match('need access', b, re.I) and fresh: X.append(['board', 'check', 'medium', T, 'Your board says access is needed, but the profile is already in our account. Finish it there.'])
        elif ok and (not numbers or r[24] == 1) and not fresh: X.append(['board', 'check', 'low', 'Not in your newest Google files', 'Your board says Verified&Optimized. See which Google account has it, and export that account too.'])
        if st < 0 and r[15] == 0 and NOACC.match(b): X.append(['none', 'miss', 'high', 'No Google profile in our account', f'Your board says {b}. Ask the AM for access, so the profile can be checked.'])
    if r[17] is not None and r[17] <= .8 and 'last' in o['w'] and 'before' in o['w']:
        x, y = (act(o['w'][k][1]) / days(o['w'][k][0]) for k in ('last', 'before'))
        X.append(['drop', 'check', 'high' if r[17] <= .65 else 'medium', 'Fewer calls and website clicks ' + SINCE, f'About {round(x * 30)} a month now, about {round(y * 30)} a month before. This one went down by {round((1 - x / y) * 100)}%, the profile in the middle by {round((1 - GMED) * 100)}%.'])
    if r[24] == 1 and r[16] and not r[16][0]: X.append(['gone', 'check', 'high', 'No views in the last 90 days', f'The profile had {r[9]:,} views this year, but none in the last 90 days. Search for it on Google Maps. It can be closed, removed or disconnected.'])
    if r[22] == 'low': X.append(['low', 'check', 'medium', 'Seen a lot, chosen rarely', f'{r[9]:,} views, but only {r[10]:,} calls and {r[11]:,} website clicks. Look at the photos, the reviews, the category and the website link.'])
    if r[22] == 'spike': X.append(['spike', 'check', 'low', 'Very high Maps views', f'{r[9]:,} views, most of them from Maps on phones, and few calls. This can be people passing by. Do not use the views in a report.'])
    if r[21]:
        names = [dict(hol='holiday hours', pho='photos', cov='a cover photo', soc='social links')[k] for k in r[21]]
        X.append(['opt', 'miss', 'low', 'Not filled in: ' + (', '.join(names[:-1]) + ' and ' + names[-1] if len(names) > 1 else names[0]), 'Add the holiday hours first. A wrong “open” sign on a holiday brings bad reviews.' if 'hol' in r[21] else 'Nice to have. Do it when you open the profile.'])
    return X
if a.blog:
    B, at, W, blog = json.load(open(a.blog, encoding='utf-8')), collections.defaultdict(list), collections.defaultdict(set), {}
    for c in IX:
        for h in {c['host'], c.get('alt')} - {None, ''}: at[h].append(c['id'])
    for r in B['board']: W[r['id']].add(host(r['website']))
    for c in B['clients']:
        m = {x for h in W[c['id']] | {host(c.get('site'))} for x in at.get(h, [])} or ({c['id']} & set(C)); L_ = []
        if len(m) != 1: warn.append(f'blog desk: {c["name"]} matches {len(m)} clients'); continue
        cid = m.pop()
        for r in (r for r in grows if r[0] == cid):
            o, l = L[cid, r[1]], base[cid]['locs'][r[1]]; d = over.get(cid, {}).get(r[1], {}); g = l.get('gb') or {}
            x = dict(src=o.get('src'), i=r[1], n=r[3], ct=r[4], st=r[5], s=r[8], b=((o['s'] or {}).get('c', {}).get(K['gmb']) if o['s'] else None), v=None if r[9] is None else r[9:12], per=l.get('per'), l=r[16], k=r[12], ya=r[19], det=PAT if r[18] else (l.get('det') or CFG.get('details_before')) if g else None,
                     g={k: v for k, v in g.items() if k in ('n', 'sr', 'ct', 'st', 'zp', 'ph', 'ph2', 'cat', 'cats', 'h', 'hol', 'so', 'url', 'd', 'op', 'two') and v not in (None, '', [])} or None, fx=l.get('fx'), X=checks(r, o), fixed=d.get('fixed'), rep=r[14])
            if 'last' in o['w'] and 'before' in o['w']: x['m'] = [round(act(o['w'][k][1]) / days(o['w'][k][0]) * 30) for k in ('last', 'before')]
            L_.append({k: v for k, v in x.items() if v not in (None, '', [], 0) or k in ('i', 's')})
        blog[c['id']] = L_
    out('blog-gmb.json', dict(info=info, med=[round(S.median(r[k] for r in nr)) for k in (9, 10, 11)] if nr else [], n=len(nr), c=blog))

snap = lambda i: dict(id=i['id'], name=i['name'], host=host(link(i['p'].get(K['site']))), am=i['p'].get(K['am']) or '', group=i['group'], live=i['p'].get(K['live']) or '', sf=(re.search(r'/Asset/(\w+)', i['p'].get(K['notes']) or '') or ['', ''])[1], ga4=i['p'].get(K['ga4']) or '', subs=[dict(id=s['id'], name=s['name'], **{k: s['c'].get(K[c]) or '' for k, c in (('city', 'city'), ('state', 'state'), ('tier', 'tier'), ('gmb', 'gmb'), ('yext', 'yext'), ('pillar', 'pillar'), ('health', 'health'), ('triage', 'triage'), ('touch', 'touch'), ('tstat', 'tstat'), ('blog', 'blog'), ('need', 'need'))}) for s in i['subs']])
out('board.json', dict(at=a.today, items=[snap(i) for i in mine]))
print(json.dumps(info, ensure_ascii=False)[:1500]); [print('NOTE', w) for w in warn]
