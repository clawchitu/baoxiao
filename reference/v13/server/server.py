# -*- coding: utf-8 -*-
"""
出差报销小助手 - 服务器版
手机端和电脑端共用一个后端，数据存 SQLite，发票存磁盘，两端实时同步。
"""
import os, re, io, zipfile, uuid, json, datetime
from flask import Flask, request, jsonify, send_file, send_from_directory


def loads_safe(s):
    try:
        return json.loads(s) if s else {}
    except Exception:
        return {}

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'data')
UPLOAD_DIR = os.path.join(DATA_DIR, 'uploads')
DB_PATH = os.path.join(DATA_DIR, 'expense.db')
TEMPLATE = os.path.join(BASE, '科希家报销单模板.xlsx')
STATIC_DIR = os.path.join(BASE, 'static')

SUBSIDY_PER_NIGHT = 80
CATEGORIES = ['交通费', '住宿费', '招待费', '办公费']
CAT_COL = {'交通费': 'E', '住宿费': 'F', '招待费': 'G', '办公费': 'H'}
DETAIL_START, DETAIL_END = 4, 24

app = Flask(__name__, static_folder=None)


# ---------------- 数据库 ----------------
def db():
    import sqlite3
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS trips(
            id TEXT PRIMARY KEY, region TEXT, startDate TEXT, endDate TEXT, createdAt TEXT);
        CREATE TABLE IF NOT EXISTS expenses(
            id TEXT PRIMARY KEY, mode TEXT, region TEXT, date TEXT, category TEXT,
            tripId TEXT, amount REAL, description TEXT, createdAt TEXT);
        CREATE TABLE IF NOT EXISTS invoices(
            id TEXT PRIMARY KEY, expenseId TEXT, name TEXT, type TEXT,
            kind TEXT, filename TEXT, createdAt TEXT);
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY, value TEXT);
        ''')


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


# ---------------- 工具 ----------------
def newid(p):
    return p + uuid.uuid4().hex[:12]


def nights(s, e):
    if not s or not e:
        return 0
    try:
        d = (datetime.date.fromisoformat(e) - datetime.date.fromisoformat(s)).days
        return max(d, 0)
    except Exception:
        return 0


def subsidy_month(t):
    """补贴归属月份 = 行程返回月份（跨月行程补贴留到次月，不在出发月重复计算）"""
    return ((t.get('endDate') or t.get('startDate') or '')[:7])


def month_of_date(d):
    return (d or '')[:7]


def date_range(s, e):
    def short(x):
        p = (x or '').split('-')
        return (str(int(p[1])) + '.' + str(int(p[2]))) if len(p) >= 3 else (x or '')
    return short(s) if (not e or e == s) else (short(s) + '-' + short(e))


def xml_escape(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


def set_cell(xml, ref, value, typ='s'):
    """在 sheet1.xml 中写一个单元格，保留样式。返回新 xml。"""
    pat = re.compile(r'<c r="' + re.escape(ref) + r'"([^>]*?)(?:/>|>([\s\S]*?)</c>)')
    m = pat.search(xml)
    if not m:
        return xml
    sm = re.search(r'\bs="(\d+)"', m.group(1))
    sattr = (' s="' + sm.group(1) + '"') if sm else ''
    if typ == 'n':
        num = round(float(value), 2)
        cell = '<c r="' + ref + '"' + sattr + '><v>' + str(num) + '</v></c>'
    else:
        cell = ('<c r="' + ref + '"' + sattr + ' t="inlineStr"><is><t>'
                + xml_escape(value) + '</t></is></c>')
    return xml[:m.start()] + cell + xml[m.end():]


# ---------------- 页面路由 ----------------
@app.route('/')
def desktop_page():
    return send_from_directory(STATIC_DIR, 'desktop.html')


@app.route('/m')
def mobile_page():
    return send_from_directory(STATIC_DIR, 'mobile.html')


@app.route('/static/<path:fn>')
def static_files(fn):
    return send_from_directory(STATIC_DIR, fn)


# ---------------- 数据 API ----------------
@app.route('/api/state')
def api_state():
    with db() as c:
        header = c.execute("SELECT value FROM settings WHERE key='header'").fetchone()
        return jsonify({
            'trips': rows(c, 'SELECT * FROM trips ORDER BY startDate DESC'),
            'expenses': rows(c, 'SELECT * FROM expenses ORDER BY date, createdAt'),
            'invoices': rows(c, 'SELECT * FROM invoices'),
            'header': (loads_safe(header['value']) if header else {}),
        })


@app.route('/api/trips', methods=['POST'])
def add_trip():
    d = request.json or {}
    region = (d.get('region') or '').strip()
    sd = d.get('startDate') or ''
    ed = d.get('endDate') or sd
    if not region or not sd:
        return jsonify(error='请填出差地点和出发日期'), 400
    if ed < sd:
        return jsonify(error='返回日期不能早于出发日期'), 400
    t = {'id': newid('t'), 'region': region, 'startDate': sd, 'endDate': ed,
         'createdAt': datetime.datetime.now().isoformat()}
    with db() as c:
        c.execute('INSERT INTO trips VALUES(?,?,?,?,?)',
                  (t['id'], t['region'], t['startDate'], t['endDate'], t['createdAt']))
    return jsonify(t)


@app.route('/api/trips/<tid>', methods=['PUT'])
def update_trip(tid):
    d = request.json or {}
    sd = d.get('startDate')
    ed = d.get('endDate')
    if sd and ed and ed < sd:
        return jsonify(error='返回日期不能早于出发日期'), 400
    with db() as c:
        t = c.execute('SELECT * FROM trips WHERE id=?', (tid,)).fetchone()
        if not t:
            return jsonify(error='行程不存在'), 404
        c.execute('UPDATE trips SET startDate=?, endDate=? WHERE id=?',
                  (sd or t['startDate'], ed, tid))
    return jsonify(ok=True, subsidy=nights(sd or t['startDate'], ed) * SUBSIDY_PER_NIGHT)


@app.route('/api/trips/<tid>', methods=['DELETE'])
def del_trip(tid):
    with db() as c:
        eids = [r['id'] for r in c.execute('SELECT id FROM expenses WHERE tripId=?', (tid,))]
        _delete_expenses(c, eids)
        c.execute('DELETE FROM trips WHERE id=?', (tid,))
    return jsonify(ok=True)


def _delete_expenses(conn, eids):
    for eid in eids:
        invs = conn.execute('SELECT filename FROM invoices WHERE expenseId=?', (eid,)).fetchall()
        for iv in invs:
            try:
                os.remove(os.path.join(UPLOAD_DIR, iv['filename']))
            except Exception:
                pass
        conn.execute('DELETE FROM invoices WHERE expenseId=?', (eid,))
        conn.execute('DELETE FROM expenses WHERE id=?', (eid,))


@app.route('/api/expenses', methods=['POST'])
def add_expenses():
    """一次可提交多笔：{mode,region,date,tripId,description,items:[{category,amount}]}"""
    d = request.json or {}
    mode = d.get('mode')
    region = (d.get('region') or '').strip()
    date = d.get('date') or ''
    trip_id = d.get('tripId') or ''
    desc = (d.get('description') or '').strip()
    items = d.get('items') or []
    if mode not in ('trip', 'local'):
        return jsonify(error='模式错误'), 400
    if not date:
        return jsonify(error='请填日期'), 400
    if mode == 'trip' and not trip_id:
        return jsonify(error='请选择行程'), 400
    if mode == 'local' and not region:
        return jsonify(error='请填客户/地点'), 400
    valid = []
    for it in items:
        try:
            amt = round(float(it.get('amount') or 0), 2)
        except Exception:
            amt = 0
        if amt > 0 and it.get('category') in CATEGORIES:
            valid.append((it['category'], amt))
    if not valid:
        return jsonify(error='请至少填一项大于 0 的金额'), 400

    stamp = datetime.datetime.now().isoformat()
    recs = []
    with db() as c:
        for cat, amt in valid:
            rec = {'id': newid('e'), 'mode': mode, 'region': region, 'date': date,
                   'category': cat, 'tripId': trip_id, 'amount': amt,
                   'description': desc, 'createdAt': stamp}
            c.execute('INSERT INTO expenses VALUES(?,?,?,?,?,?,?,?,?)',
                      (rec['id'], rec['mode'], rec['region'], rec['date'], rec['category'],
                       rec['tripId'], rec['amount'], rec['description'], rec['createdAt']))
            recs.append(rec)
    return jsonify({'records': recs, 'total': round(sum(a for _, a in valid), 2)})


@app.route('/api/expenses/<eid>', methods=['DELETE'])
def del_expense(eid):
    with db() as c:
        _delete_expenses(c, [eid])
    return jsonify(ok=True)


@app.route('/api/invoices/upload', methods=['POST'])
def upload_invoices():
    """multipart: expenseId, kind(invoice/other), files[]"""
    eid = request.form.get('expenseId') or ''
    kind = request.form.get('kind') or 'invoice'
    files = request.files.getlist('files')
    out = []
    with db() as c:
        for f in files:
            if not f or not f.filename:
                continue
            iid = newid('i')
            safe = os.path.basename(f.filename).replace('/', '_')
            filename = iid + '_' + safe
            f.save(os.path.join(UPLOAD_DIR, filename))
            rec = {'id': iid, 'expenseId': eid, 'name': safe,
                   'type': f.mimetype or '', 'kind': kind, 'filename': filename,
                   'createdAt': datetime.datetime.now().isoformat()}
            c.execute('INSERT INTO invoices VALUES(?,?,?,?,?,?,?)',
                      (iid, eid, safe, rec['type'], kind, filename, rec['createdAt']))
            out.append(rec)
    return jsonify({'invoices': out})


@app.route('/api/invoices/<iid>', methods=['DELETE'])
def del_invoice(iid):
    with db() as c:
        row = c.execute('SELECT filename FROM invoices WHERE id=?', (iid,)).fetchone()
        if row:
            try:
                os.remove(os.path.join(UPLOAD_DIR, row['filename']))
            except Exception:
                pass
            c.execute('DELETE FROM invoices WHERE id=?', (iid,))
    return jsonify(ok=True)


@app.route('/api/invoices/<iid>/kind', methods=['PUT'])
def set_invoice_kind(iid):
    kind = (request.json or {}).get('kind')
    if kind not in ('invoice', 'other'):
        return jsonify(error='类型错误'), 400
    with db() as c:
        c.execute('UPDATE invoices SET kind=? WHERE id=?', (kind, iid))
    return jsonify(ok=True)


@app.route('/api/settings/header', methods=['POST'])
def save_header():
    d = request.json or {}
    val = {'name': d.get('name', ''), 'dept': d.get('dept', ''), 'remark': d.get('remark', '')}
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES('header',?)",
                  (json.dumps(val, ensure_ascii=False),))
    return jsonify(ok=True, header=val)


# ---------------- 结算：生成报销单 + 打包 ----------------
@app.route('/api/settle')
def settle():
    month = request.args.get('month', '')
    if not month:
        return jsonify(error='请选择月份'), 400
    with db() as c:
        trips = {t['id']: t for t in rows(c, 'SELECT * FROM trips')}
        expenses = [e for e in rows(c, 'SELECT * FROM expenses') if (e['date'] or '').startswith(month)]
        invoices = rows(c, 'SELECT * FROM invoices')
        header_row = c.execute("SELECT value FROM settings WHERE key='header'").fetchone()
        header = loads_safe(header_row['value']) if header_row else {}

    # 即使本月没有消费，只要有跨月行程的补贴落在本月，也应生成报销单
    has_cross_subsidy = any(
        t.get('startDate') and subsidy_month(t) == month
        and month_of_date(t['startDate']) != month
        for t in trips.values()
    )
    if not expenses and not has_cross_subsidy:
        return jsonify(error='该月没有消费记录'), 400

    # 按事项分组：出差按行程，本地按 客户+日期
    # 与手机版一致：每组记录补贴归属月份，跨月行程补贴只算在返回月份
    order, gmap = [], {}
    for e in expenses:
        if e['mode'] == 'trip':
            t = trips.get(e['tripId'])
            if not t:
                continue
            key = 'T|' + t['id']
            region, start, end = t['region'], t['startDate'], t['endDate'] or t['startDate']
            sub_month = subsidy_month(t)
            is_trip = True
        else:
            key = 'L|' + e['region'] + '|' + e['date']
            region, start, end = e['region'], e['date'], e['date']
            sub_month = month_of_date(e['date'])
            is_trip = False
        if key not in gmap:
            gmap[key] = {'region': region, 'start': start, 'end': end,
                         'isTrip': is_trip, 'subMonth': sub_month,
                         'descs': [], 'cats': {}, 'ids': []}
            order.append(key)
        g = gmap[key]
        if e['description'] and e['description'] not in g['descs']:
            g['descs'].append(e['description'])
        g['cats'][e['category']] = round(g['cats'].get(e['category'], 0) + e['amount'], 2)
        g['ids'].append(e['id'])

    # 跨月行程：若本月是其返回月、但本月没有该行程的消费，也单独补一行（只含补贴）
    for t in trips.values():
        if not t.get('startDate'):
            continue
        if subsidy_month(t) != month:
            continue
        if month_of_date(t['startDate']) == month:  # 同月行程，由消费行带出
            continue
        key = 'T|' + t['id']
        if key in gmap:
            continue
        gmap[key] = {'region': t['region'], 'start': t['startDate'],
                     'end': t['endDate'] or t['startDate'], 'isTrip': True,
                     'subMonth': month, 'descs': ['跨月行程补贴'], 'cats': {}, 'ids': []}
        order.append(key)

    groups = [gmap[k] for k in order]

    # 填模板
    with zipfile.ZipFile(TEMPLATE) as z:
        xml = z.read('xl/worksheets/sheet1.xml').decode('utf-8')
        other = {n: z.read(n) for n in z.namelist() if n != 'xl/worksheets/sheet1.xml'}

    n = min(len(groups), DETAIL_END - DETAIL_START + 1)
    for i in range(n):
        g = groups[i]
        r = DETAIL_START + i
        # 补贴只计入归属月份；跨月行程归返回月份，出发月不计（避免两个月重复算）
        subsidy = (nights(g['start'], g['end']) * SUBSIDY_PER_NIGHT) if (g['isTrip'] and g['subMonth'] == month) else 0
        xml = set_cell(xml, 'A' + str(r), g['region'], 's')
        xml = set_cell(xml, 'B' + str(r), date_range(g['start'], g['end']), 's')
        xml = set_cell(xml, 'C' + str(r), '、'.join(g['descs']), 's')
        subtotal = subsidy + sum(g['cats'].values())
        xml = set_cell(xml, 'D' + str(r), subtotal, 'n')
        for cat in CATEGORIES:
            v = g['cats'].get(cat)
            xml = set_cell(xml, CAT_COL[cat] + str(r), (v if v else '-'), 'n' if v else 's')
        xml = set_cell(xml, 'I' + str(r), (subsidy if subsidy else '-'), 'n' if subsidy else 's')

    # 表头
    xml = set_cell(xml, 'A2', '员工姓名：' + (header.get('name') or ''), 's')
    xml = set_cell(xml, 'C2', datetime.date.today().strftime('%y-%m-%d'), 's')
    xml = set_cell(xml, 'E2', header.get('dept') or '', 's')
    used_ids = set()
    for g in groups[:n]:
        used_ids.update(g['ids'])
    inv_count = sum(1 for v in invoices if v['kind'] != 'other' and v['expenseId'] in used_ids)
    xml = set_cell(xml, 'H2', str(inv_count) + '张', 's')
    if header.get('remark'):
        xml = set_cell(xml, 'C27', header['remark'], 's')

    # 打包 zip：报销单 + 发票 + 其他凭证
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in other.items():
            z.writestr(name, data)
        z.writestr('xl/worksheets/sheet1.xml', xml)
        # 发票文件（内容直接放在最终 zip 的 发票/ 或 其他凭证/ 目录）
    xlsx_bytes = buf.getvalue()

    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('科希家报销单_' + month + '.xlsx', xlsx_bytes)
        idx = oidx = 0
        for e in expenses:
            for iv in [v for v in invoices if v['expenseId'] == e['id']]:
                fp = os.path.join(UPLOAD_DIR, iv['filename'])
                if not os.path.exists(fp):
                    continue
                ext = (iv['name'].split('.')[-1] or 'png').lower()
                base = (e['region'] or '').replace('/', '_').replace('\\', '_') + '_' + e['date']
                if iv['kind'] == 'other':
                    oidx += 1
                    z.write(fp, '其他凭证/%02d_%s_%d.%s' % (oidx, base, oidx, ext))
                else:
                    idx += 1
                    z.write(fp, '发票/%02d_%s_%d.%s' % (idx, base, idx, ext))
    out.seek(0)
    return send_file(out, mimetype='application/zip', as_attachment=True,
                     download_name='报销包_' + month + '.zip')


# ---------------- 备份 / 恢复 / 清空 ----------------
@app.route('/api/export')
def export_backup():
    buf = io.BytesIO()
    with db() as c:
        data = {
            'trips': rows(c, 'SELECT * FROM trips'),
            'expenses': rows(c, 'SELECT * FROM expenses'),
            'invoices': rows(c, 'SELECT * FROM invoices'),
            'settings': rows(c, 'SELECT * FROM settings'),
        }
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('data.json', json.dumps(data, ensure_ascii=False))
        for iv in data['invoices']:
            fp = os.path.join(UPLOAD_DIR, iv['filename'])
            if os.path.exists(fp):
                z.write(fp, 'uploads/' + iv['filename'])
    buf.seek(0)
    return send_file(buf, mimetype='application/zip', as_attachment=True,
                     download_name='报销助手备份_' + datetime.date.today().isoformat() + '.zip')


@app.route('/api/import', methods=['POST'])
def import_backup():
    f = request.files.get('file')
    if not f:
        return jsonify(error='没有文件'), 400
    try:
        with zipfile.ZipFile(f) as z:
            data = json.loads(z.read('data.json').decode('utf-8'))
            # 恢复文件
            for name in z.namelist():
                if name.startswith('uploads/'):
                    fn = os.path.basename(name)
                    with open(os.path.join(UPLOAD_DIR, fn), 'wb') as out:
                        out.write(z.read(name))
        with db() as c:
            for tbl in ('expenses', 'invoices', 'trips', 'settings'):
                c.execute('DELETE FROM ' + tbl)
            for t in data.get('trips', []):
                c.execute('INSERT INTO trips VALUES(?,?,?,?,?)',
                          (t['id'], t['region'], t['startDate'], t['endDate'], t['createdAt']))
            for e in data.get('expenses', []):
                c.execute('INSERT INTO expenses VALUES(?,?,?,?,?,?,?,?,?)',
                          (e['id'], e['mode'], e['region'], e['date'], e['category'],
                           e['tripId'], e['amount'], e['description'], e['createdAt']))
            for v in data.get('invoices', []):
                c.execute('INSERT INTO invoices VALUES(?,?,?,?,?,?,?)',
                          (v['id'], v['expenseId'], v['name'], v['type'], v['kind'],
                           v['filename'], v['createdAt']))
            for s in data.get('settings', []):
                c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (s['key'], s['value']))
        return jsonify(ok=True)
    except Exception as ex:
        return jsonify(error='恢复失败：' + str(ex)), 400


@app.route('/api/reset', methods=['POST'])
def reset_all():
    with db() as c:
        for tbl in ('expenses', 'invoices', 'trips', 'settings'):
            c.execute('DELETE FROM ' + tbl)
    for fn in os.listdir(UPLOAD_DIR):
        try:
            os.remove(os.path.join(UPLOAD_DIR, fn))
        except Exception:
            pass
    return jsonify(ok=True)


if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
