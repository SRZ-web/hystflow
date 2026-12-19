# -*- coding: utf-8 -*-
"""滞回曲线分析核心库：纯 Python 标准库实现，无第三方依赖。

口径（与本项目论文/比赛流程一致）：
- 单位：位移 δ(mm)，荷载 F(kN)，转角 θ=δ/L(rad)，弯矩 M=F·L/1000(kN·m)。
- 有效长度 L：统一转 mm；纯数字默认 mm，支持 mm/cm/m/um/μm。
- 峰值点：按位移转向点划分半循环，取每个半循环内荷载(弯矩)极值。
- 骨架曲线：每级取第 1 个循环的正、负峰值点，自原点串联。
- 刚度 K=M/θ (kN·m/rad)；承载力 λ=M/M_max（无量纲，带 0 点）。
- 屈服点：等能量法；破坏点：峰值弯矩 85%（下降段）；延性 μ=破坏转角/屈服转角。
"""
import zipfile
import xml.etree.ElementTree as ET
import csv
import os
import json
import math
import re

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'

UNIT_TO_MM = {'mm': 1.0, 'cm': 10.0, 'm': 1000.0, 'um': 0.001, 'μm': 0.001, 'µm': 0.001}


def parse_length(s):
    """把有效长度输入转成 mm。纯数字默认 mm。"""
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip().replace(' ', '')
    if not s:
        raise ValueError('有效长度不能为空')
    m = re.match(r'^(-?\d+(?:\.\d+)?)\s*(mm|cm|m|um|μm|µm)?$', s, re.IGNORECASE)
    if not m:
        raise ValueError('无法识别的长度: %s（支持纯数字/mm/cm/m/um）' % s)
    val = float(m.group(1))
    unit = (m.group(2) or 'mm').lower()
    if val <= 0:
        raise ValueError('有效长度必须为正数')
    return val * UNIT_TO_MM[unit]


def _shared_strings(z):
    # openpyxl/XlsxWriter and some Excel exports use inline strings (or no
    # strings at all), in which case this optional part is absent.
    try:
        raw = z.read('xl/sharedStrings.xml')
    except KeyError:
        return []
    root = ET.fromstring(raw)
    out = []
    for si in root.findall(NS + 'si'):
        out.append(''.join(t.text or '' for t in si.iter(NS + 't')))
    return out


def _cellval(c, shared):
    t = c.get('t')
    v = c.find(NS + 'v')
    val = v.text if v is not None else None
    if t == 's' and val is not None:
        return shared[int(val)]
    if t == 'inlineStr':
        return ''.join(x.text or '' for x in c.iter(NS + 't'))
    return val


def read_xlsx(path):
    """读取第 1 列位移、第 2 列荷载。含字母的表头自动跳过。"""
    z = zipfile.ZipFile(path)
    shared = _shared_strings(z)
    sheet = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
    rows = sheet.find(NS + 'sheetData').findall(NS + 'row')
    disp, load = [], []
    disp_str, load_str = [], []
    for row in rows:
        vals = {}
        for c in row.findall(NS + 'c'):
            ref = c.get('r')
            col = ''.join(ch for ch in ref if ch.isalpha())
            vals[col] = _cellval(c, shared)
        a, b = vals.get('A'), vals.get('B')
        try:
            disp.append(float(a))
            load.append(float(b))
        except (TypeError, ValueError):
            continue
        disp_str.append(a)
        load_str.append(b)
    return disp, load, disp_str, load_str


def compute_theta_moment(disp, load, L_mm):
    th = [d / L_mm for d in disp]
    mo = [f * L_mm / 1000.0 for f in load]
    return th, mo


def detect_peaks(disp, load, levels, cycles):
    """位移转向点划分半循环 + 半循环内取荷载极值。返回 (pos_idx, neg_idx)。"""
    n = len(disp)
    expected = int(levels) * int(cycles)
    if expected <= 0:
        raise ValueError('加载级数和每级循环数必须为正整数')
    pos_turn, neg_turn = [], []
    for i in range(1, n - 1):
        if disp[i] >= disp[i - 1] and disp[i] > disp[i + 1]:
            pos_turn.append(i)
        if disp[i] <= disp[i - 1] and disp[i] < disp[i + 1]:
            neg_turn.append(i)
    # 试验常在最后一个位移极值处结束、不再回到零；如果缺少末端的
    # 转向点，则把最后一点补作对应方向的半循环终点（只在数量不足时）。
    if n >= 2 and disp[-1] < disp[-2] and len(neg_turn) < expected:
        neg_turn.append(n - 1)
    elif n >= 2 and disp[-1] > disp[-2] and len(pos_turn) < expected:
        pos_turn.append(n - 1)

    if len(pos_turn) < expected or len(neg_turn) < expected:
        raise ValueError('位移转向点不足：需要每方向 %d 个峰，实际正向 %d 个、负向 %d 个；'
                         '请检查数据列、级数和每级循环数' % (expected, len(pos_turn), len(neg_turn)))

    # 逐点配对：每个转向点与其前一个转向点之间构成一个半循环。
    # 这样也能正确处理从负向开始加载的数据。
    turns = sorted([(i, 'pos') for i in pos_turn] + [(i, 'neg') for i in neg_turn])
    previous = 0
    pos_idx = []
    neg_idx = []
    for b, kind in turns:
        a = previous
        previous = b
        if kind == 'pos':
            pos_idx.append(max(range(a, b + 1), key=lambda i: load[i]))
        else:
            neg_idx.append(min(range(a, b + 1), key=lambda i: load[i]))
    return pos_idx[:expected], neg_idx[:expected]


def skeleton_points(th, mo, pos_idx, neg_idx, levels, cycles=3):
    """每级第 1 循环峰值点（含原点）。"""
    pos_sk = [(0.0, 0.0)]
    neg_sk = [(0.0, 0.0)]
    for l in range(levels):
        pi = pos_idx[l * cycles]
        ni = neg_idx[l * cycles]
        pos_sk.append((th[pi], mo[pi]))
        neg_sk.append((th[ni], mo[ni]))
    return pos_sk, neg_sk


def stiffness(pos_sk, neg_sk):
    pos = [(p[0], p[1] / p[0]) for p in pos_sk[1:]]
    neg = [(p[0], p[1] / p[0]) for p in neg_sk[1:]]
    return pos, neg


def capacity(pos_sk, neg_sk):
    pmax = max(p[1] for p in pos_sk[1:])
    nmin = min(p[1] for p in neg_sk[1:])
    pos = [(p[0], p[1] / pmax) for p in pos_sk]
    neg = [(p[0], 0.0 if p[1] == 0 else p[1] / nmin) for p in neg_sk]
    return pos, neg, pmax, nmin


def _cumA(xp, yp, t):
    s = 0.0
    for i in range(len(xp) - 1):
        t0, t1 = xp[i], xp[i + 1]
        if t <= t0:
            break
        hi = min(t, t1)
        f = (hi - t0) / (t1 - t0)
        mi = yp[i] + f * (yp[i + 1] - yp[i])
        s += (yp[i] + mi) * (hi - t0) * 0.5
    return s


def _M_at(xp, yp, t):
    for i in range(len(xp) - 1):
        if xp[i] <= t <= xp[i + 1]:
            f = (t - xp[i]) / (xp[i + 1] - xp[i])
            return yp[i] + f * (yp[i + 1] - yp[i])
    return yp[-1]


def _yield_equal_energy(xp, yp):
    A = _cumA(xp, yp, xp[-1])
    tp = xp[-1]

    def g(t):
        return 2 * _cumA(xp, yp, t) + _M_at(xp, yp, t) * (tp - 1.5 * t) - A

    lo, hi = 0.0, tp
    for _ in range(200):
        mid = (lo + hi) / 2
        if g(mid) > 0:
            hi = mid
        else:
            lo = mid
    ty = (lo + hi) / 2
    return ty, _M_at(xp, yp, ty)


def _fail_85(xp, yp, pk):
    mf = 0.85 * yp[pk]
    for i in range(pk, len(yp) - 1):
        if (yp[i] - mf) * (yp[i + 1] - mf) <= 0:
            f = (mf - yp[i]) / (yp[i + 1] - yp[i])
            return xp[i] + f * (xp[i + 1] - xp[i]), False
    t0, t1 = xp[-2], xp[-1]
    m0, m1 = yp[-2], yp[-1]
    sl = (m1 - m0) / (t1 - t0)
    return t1 + (mf - m1) / sl, True


def features(pts):
    xp = [abs(p[0]) for p in pts]
    yp = [abs(p[1]) for p in pts]
    pk = max(range(len(yp)), key=lambda i: yp[i])
    ty, My = _yield_equal_energy(xp[:pk + 1], yp[:pk + 1])
    tf, extrap = _fail_85(xp, yp, pk)
    return {'yield_theta': ty, 'yield_M': My, 'peak_theta': xp[pk], 'peak_M': yp[pk],
            'fail_theta': tf, 'fail_M': 0.85 * yp[pk], 'ductility': tf / ty, 'extrapolated': extrap}


def analyze(file, L_mm, levels, cycles):
    disp, load, disp_str, load_str = read_xlsx(file)
    th, mo = compute_theta_moment(disp, load, L_mm)
    pos_idx, neg_idx = detect_peaks(disp, load, levels, cycles)
    pos_sk, neg_sk = skeleton_points(th, mo, pos_idx, neg_idx, levels, cycles)
    stiff_p, stiff_n = stiffness(pos_sk, neg_sk)
    cap_p, cap_n, pmax, nmin = capacity(pos_sk, neg_sk)
    fp = features(pos_sk)
    fn = features(neg_sk)
    fp['direction'] = '+'
    fn['direction'] = '-'
    avg_mu = (fp['ductility'] + fn['ductility']) / 2
    return {
        'n': len(disp),
        'L_mm': L_mm,
        'levels': levels,
        'cycles': cycles,
        'theta_range': [min(th), max(th)],
        'M_range': [min(mo), max(mo)],
        'peaks': {
            'pos_idx': pos_idx, 'neg_idx': neg_idx,
            'pos': [[th[i], mo[i]] for i in pos_idx],
            'neg': [[th[i], mo[i]] for i in neg_idx],
        },
        'skeleton': {'pos': pos_sk, 'neg': neg_sk},
        'stiffness': {'pos': stiff_p, 'neg': stiff_n},
        'capacity': {'pos': cap_p, 'neg': cap_n, 'M_max_pos': pmax, 'M_max_neg': nmin},
        'features': {'positive': fp, 'negative': fn, 'avg_ductility': avg_mu},
    }


def _f(x, d):
    return ('%%.%df' % d) % x


def export_csv(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    cycles = result['cycles']
    # peaks.csv
    with open(os.path.join(out_dir, 'peaks.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['级', '循环', '+θ (rad)', '+M (kN·m)', '-θ (rad)', '-M (kN·m)'])
        for l in range(result['levels']):
            for c in range(result['cycles']):
                pi = result['peaks']['pos_idx'][l * cycles + c]
                ni = result['peaks']['neg_idx'][l * cycles + c]
                # 需要原始 θ/M；这里从 peaks.pos/neg 索引取
                pp = result['peaks']['pos'][l * cycles + c]
                nn = result['peaks']['neg'][l * cycles + c]
                w.writerow([l + 1, c + 1, _f(pp[0], 6), _f(pp[1], 3), _f(nn[0], 6), _f(nn[1], 3)])
    # skeleton.csv / stiffness.csv / capacity.csv / features.csv
    for name, pos, neg in [('skeleton', result['skeleton']['pos'], result['skeleton']['neg']),
                           ('stiffness', result['stiffness']['pos'], result['stiffness']['neg']),
                           ('capacity', result['capacity']['pos'], result['capacity']['neg'])]:
        with open(os.path.join(out_dir, name + '.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['级', '+θ (rad)', '+值', '-θ (rad)', '-值'])
            for l in range(len(pos)):
                w.writerow([l, _f(pos[l][0], 6), _f(pos[l][1], 3), _f(neg[l][0], 6), _f(neg[l][1], 3)])
    with open(os.path.join(out_dir, 'features.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['方向', '屈服弯矩 (kN·m)', '屈服转角 (rad)', '峰值弯矩 (kN·m)', '峰值转角 (rad)', '破坏转角 (rad)', '延性系数', '平均延性系数'])
        fp = result['features']['positive']
        fn = result['features']['negative']
        w.writerow(['+', _f(fp['yield_M'], 2), _f(fp['yield_theta'], 5), _f(fp['peak_M'], 2), _f(fp['peak_theta'], 5), _f(fp['fail_theta'], 5), _f(fp['ductility'], 2), _f(result['features']['avg_ductility'], 2)])
        w.writerow(['-', _f(fn['yield_M'], 2), _f(fn['yield_theta'], 5), _f(fn['peak_M'], 2), _f(fn['peak_theta'], 5), _f(fn['fail_theta'], 5), _f(fn['ductility'], 2), ''])
    return out_dir


def _col_letter(idx):
    s = ''
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def _xml_escape(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;'))


def _cell_xml(ref, value):
    if isinstance(value, bool):
        return '<c r="%s" t="b"><v>%d</v></c>' % (ref, 1 if value else 0)
    if isinstance(value, (int, float)):
        return '<c r="%s"><v>%s</v></c>' % (ref, repr(value))
    return '<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, _xml_escape(value))


def write_xlsx(path, sheets):
    """纯标准库写 xlsx。sheets = [(name, rows)]，rows 为单元格列表。"""
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    for i in range(len(sheets)):
        ct.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' % (i + 1))
    ct.append('</Types>')
    rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    wb_sheets, wb_rels = [], ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, (name, _) in enumerate(sheets):
        wb_rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (i + 1, i + 1))
        wb_sheets.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (_xml_escape(name), i + 1, i + 1))
    wb_rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>' % (len(sheets) + 1))
    wb_rels.append('</Relationships>')
    wb = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>%s</sheets></workbook>' % ''.join(wb_sheets)
    styles = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="1"><fill><patternFill patternType="none"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="1"><xf/></cellXfs></styleSheet>'
    sheet_xmls = []
    for _, rows in sheets:
        parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
        for ri, row in enumerate(rows, 1):
            cells = [_cell_xml(_col_letter(ci) + str(ri), val) for ci, val in enumerate(row) if val not in (None, '')]
            if cells:
                parts.append('<row r="%d">%s</row>' % (ri, ''.join(cells)))
        parts.append('</sheetData></worksheet>')
        sheet_xmls.append(''.join(parts))
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', ''.join(ct))
        z.writestr('_rels/.rels', rels)
        z.writestr('xl/workbook.xml', wb)
        z.writestr('xl/_rels/workbook.xml.rels', ''.join(wb_rels))
        z.writestr('xl/styles.xml', styles)
        for i, xml in enumerate(sheet_xmls):
            z.writestr('xl/worksheets/sheet%d.xml' % (i + 1), xml)
    return path


def export_xlsx(file, L_mm, levels, cycles, out_path):
    disp, load, disp_str, load_str = read_xlsx(file)
    th, mo = compute_theta_moment(disp, load, L_mm)
    pos_idx, neg_idx = detect_peaks(disp, load, levels, cycles)
    pos_sk, neg_sk = skeleton_points(th, mo, pos_idx, neg_idx, levels, cycles)
    stiff_p, stiff_n = stiffness(pos_sk, neg_sk)
    cap_p, cap_n, _, _ = capacity(pos_sk, neg_sk)
    fp, fn = features(pos_sk), features(neg_sk)
    avg_mu = (fp['ductility'] + fn['ductility']) / 2
    sheets = []
    sheets.append(('原始数据', [['δ (mm)', 'F (kN)', 'θ (rad)', 'M (kN·m)']] +
                   [[disp_str[i], load_str[i], round(th[i], 6), round(mo[i], 3)] for i in range(len(disp))]))
    sheets.append(('峰值点', [['级', '循环', '+θ (rad)', '+M (kN·m)', '-θ (rad)', '-M (kN·m)']] +
                   [[l + 1, c + 1, round(th[pos_idx[l * cycles + c]], 6), round(mo[pos_idx[l * cycles + c]], 3),
                     round(th[neg_idx[l * cycles + c]], 6), round(mo[neg_idx[l * cycles + c]], 3)]
                    for l in range(levels) for c in range(cycles)]))
    for shname, pos, neg, base, vlabel in [('骨架曲线', pos_sk, neg_sk, 0, 'M (kN·m)'),
                                             ('刚度退化', stiff_p, stiff_n, 1, 'K (kN·m/rad)'),
                                             ('承载力退化', cap_p, cap_n, 0, 'λ')]:
        sheets.append((shname, [['级', '+θ (rad)', '+' + vlabel, '-θ (rad)', '-' + vlabel]] +
                       [[l + base, round(pos[l][0], 6), round(pos[l][1], 3), round(neg[l][0], 6), round(neg[l][1], 3)] for l in range(len(pos))]))
    sheets.append(('特征参数', [['方向', '屈服弯矩 (kN·m)', '屈服转角 (rad)', '峰值弯矩 (kN·m)', '峰值转角 (rad)', '破坏转角 (rad)', '延性系数', '平均延性系数'],
                               ['+', round(fp['yield_M'], 2), round(fp['yield_theta'], 5), round(fp['peak_M'], 2), round(fp['peak_theta'], 5), round(fp['fail_theta'], 5), round(fp['ductility'], 2), round(avg_mu, 2)],
                               ['-', round(fn['yield_M'], 2), round(fn['yield_theta'], 5), round(fn['peak_M'], 2), round(fn['peak_theta'], 5), round(fn['fail_theta'], 5), round(fn['ductility'], 2), '']]))
    return write_xlsx(out_path, sheets)


if __name__ == '__main__':
    import sys
    # CLI: python hysteresis.py analyze <file> <L> <levels> <cycles>
    cmd = sys.argv[1]
    if cmd == 'analyze':
        f, Ls, levels, cycles = sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
        r = analyze(f, parse_length(Ls), levels, cycles)
        print(json.dumps(r['features'], ensure_ascii=False, indent=2))
