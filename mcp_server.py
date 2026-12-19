# -*- coding: utf-8 -*-
"""滞回曲线分析 MCP 服务（stdio JSON-RPC 2.0，纯标准库，无第三方依赖）。

暴露工具：
- analyze(file, L, levels, cycles) -> 全流程计算结果 JSON
- export_csv(file, L, levels, cycles, out_dir) -> 导出各环节 CSV
- render_charts(file, L, levels, cycles, out_dir) -> 渲染 4 张标准样式图表 PNG
"""
import sys
import os
import json
import subprocess
import math
import shutil
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hysteresis

SERVER_INFO = {'name': 'hystflow', 'version': '0.2.0'}


def _chrome():
    import shutil
    for p in [
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        '/usr/bin/google-chrome',
        '/usr/bin/chromium',
        '/usr/bin/chromium-browser',
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    ]:
        if os.path.exists(p):
            return p
    for c in ('google-chrome', 'chrome', 'chromium', 'chromium-browser', 'msedge', 'microsoft-edge'):
        p = shutil.which(c)
        if p:
            return p
    return None


def _nice_step(raw):
    """取 1/2/5×10^n 的刻度间隔，使坐标轴适配实际数据。"""
    exp = math.floor(math.log10(raw))
    frac = raw / (10 ** exp)
    nice = 1 if frac <= 1.5 else 2 if frac <= 3 else 5 if frac <= 7 else 10
    return nice * (10 ** exp)


def _axis_format(step):
    decimals = max(0, -int(math.floor(math.log10(step) + 1e-12)))
    return lambda v: '0' if abs(v) < step * 1e-9 else ('%%.%df' % decimals) % v


def _symmetric_axis(values, target_ticks=5):
    """以 0 为中心、留出约 8% 余量，返回 (下界, 上界, 主刻度)。"""
    peak = max(abs(v) for v in values) if values else 0.0
    padded = max(peak * 1.08, 1e-12)
    step = _nice_step(2 * padded / target_ticks)
    top = math.ceil(padded / step - 1e-12) * step
    return -top, top, step


def _positive_axis(values, target_ticks=5):
    """从 0 起、留出约 8% 余量，返回 (0, 上界, 主刻度)。"""
    peak = max([max(v for _, v in pts) for pts, _ in values] or [0.0])
    padded = max(peak * 1.08, 1e-12)
    step = _nice_step(padded / target_ticks)
    top = math.ceil(padded / step - 1e-12) * step
    return 0.0, top, step


def _remove_tree(path):
    """Windows 上浏览器子进程可能稍后才释放临时目录，短暂重试清理。"""
    for _ in range(10):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            break
        time.sleep(0.2)


def _svg(series, xlabel, xunit, ylabel, yunit, xmin, xmax, xmaj, ymin, ymax, ymaj, xfmt, yfmt):
    W, H = 1600, 1140
    ml, mr, mt, mb = 185, 50, 60, 140
    pw, ph = W - ml - mr, H - mt - mb
    x0, x1 = -0.10, 0.10
    X = lambda v: ml + (v - x0) / (x1 - x0) * pw
    Y = lambda v: mt + ph - (v - ymin) / (ymax - ymin) * ph
    s = []
    s.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H))
    s.append('<rect width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    nx = int(round((xmax - xmin) / xmaj))
    for i in range(nx + 1):
        v = xmin + i * xmaj
        gx = X(v)
        s.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#cccccc" stroke-width="1.2" stroke-dasharray="6 5"/>' % (gx, mt, gx, mt + ph))
        s.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="1.6"/>' % (gx, mt + ph, gx, mt + ph + 10))
        if v + xmaj / 2 <= xmax + 1e-12:
            s.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="1.2"/>' % (X(v + xmaj / 2), mt + ph, X(v + xmaj / 2), mt + ph + 6))
        s.append('<text x="%.2f" y="%.2f" font-family="Times New Roman,serif" font-size="40" text-anchor="middle" fill="#000000">%s</text>' % (gx, mt + ph + 52, xfmt(v)))
    ny = int(round((ymax - ymin) / ymaj))
    for i in range(ny + 1):
        yv = ymin + i * ymaj
        gy = Y(yv)
        s.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#cccccc" stroke-width="1.2" stroke-dasharray="6 5"/>' % (ml, gy, ml + pw, gy))
        s.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="1.6"/>' % (ml, gy, ml - 10, gy))
        if yv + ymaj / 2 <= ymax + 1e-12:
            s.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="1.2"/>' % (ml, Y(yv + ymaj / 2), ml - 5, Y(yv + ymaj / 2)))
        s.append('<text x="%.2f" y="%.2f" font-family="Times New Roman,serif" font-size="40" text-anchor="end" fill="#000000">%s</text>' % (ml - 20, gy + 13, yfmt(yv)))
    for pts, marker in series:
        ps = ' '.join('%.2f,%.2f' % (X(x), Y(y)) for x, y in pts)
        s.append('<polyline points="%s" fill="none" stroke="#FF0000" stroke-width="3" stroke-linejoin="round"/>' % ps)
        if marker:
            for x, y in pts:
                s.append('<circle cx="%.2f" cy="%.2f" r="6.5" fill="#FF0000"/>' % (X(x), Y(y)))
    s.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="none" stroke="#000000" stroke-width="2"/>' % (ml, mt, pw, ph))
    s.append('<text x="%.2f" y="%.2f" font-family="Times New Roman,serif" font-size="48" text-anchor="middle" fill="#000000"><tspan font-style="italic">%s</tspan> <tspan>%s</tspan></text>' % (ml + pw / 2, H - 22, xlabel, xunit))
    s.append('<text x="26" y="%.2f" font-family="Times New Roman,serif" font-size="48" text-anchor="middle" fill="#000000" transform="rotate(-90 26 %.2f)"><tspan font-style="italic">%s</tspan>%s</text>' % (mt + ph / 2, mt + ph / 2, ylabel, (' <tspan>%s</tspan>' % yunit) if yunit else ''))
    s.append('</svg>')
    return ''.join(s)


def render_charts(file, L_mm, levels, cycles, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    disp, load, _, _ = hysteresis.read_xlsx(file)
    th, mo = hysteresis.compute_theta_moment(disp, load, L_mm)
    pos_idx, neg_idx = hysteresis.detect_peaks(disp, load, levels, cycles)
    pos_sk, neg_sk = hysteresis.skeleton_points(th, mo, pos_idx, neg_idx, levels, cycles)
    stiff_p, stiff_n = hysteresis.stiffness(pos_sk, neg_sk)
    cap_p, cap_n, _, _ = hysteresis.capacity(pos_sk, neg_sk)
    charts = [
        ('chart1.html', [([(th[i], mo[i]) for i in range(len(th))], False)], 'θ', '(rad)', 'M', '(kN·m)', 'moment'),
        ('chart2.html', [(pos_sk, True), (neg_sk, True)], 'θ', '(rad)', 'M', '(kN·m)', 'moment'),
        ('chart3.html', [(stiff_p, True), (stiff_n, True)], 'θ', '(rad)', 'K', '(kN·m/rad)', 'positive'),
        ('chart4.html', [(cap_p, True), (cap_n, True)], 'θ', '(rad)', 'λ', '', 'positive'),
    ]
    svg_paths, png_paths = [], []
    chrome = _chrome()
    errors = []
    profile_dir = tempfile.mkdtemp(prefix='hystflow-render-')
    try:
        for name, series, xlabel, xunit, ylabel, yunit, ykind in charts:
            xs = [x for pts, _ in series for x, _ in pts]
            xmin, xmax, xmaj = _symmetric_axis(xs)
            if ykind == 'positive':
                ymin, ymax, ymaj = _positive_axis(series)
            else:
                ys = [y for pts, _ in series for _, y in pts]
                ymin, ymax, ymaj = _symmetric_axis(ys)
            svg = _svg(series, xlabel, xunit, ylabel, yunit, xmin, xmax, xmaj, ymin, ymax, ymaj,
                       _axis_format(xmaj), _axis_format(ymaj))
            svg_path = os.path.join(out_dir, name.replace('.html', '.svg'))
            with open(svg_path, 'w', encoding='utf-8') as f:
                f.write(svg)
            html = '<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;padding:0;background:#fff}</style></head><body>' + svg + '</body></html>'
            html_path = os.path.join(out_dir, name)
            with open(html_path, 'w', encoding='utf-8') as f:
                f.write(html)
            png_path = os.path.join(out_dir, name.replace('.html', '.png'))
            if chrome:
                args = [chrome, '--headless=new', '--disable-gpu', '--hide-scrollbars',
                        '--force-device-scale-factor=2', '--window-size=1600,1140',
                        '--no-first-run', '--no-default-browser-check', '--disable-extensions',
                        '--disable-background-networking', '--disable-crash-reporter',
                        '--user-data-dir=' + profile_dir, '--screenshot=' + png_path, Path(html_path).as_uri()]
                try:
                    proc = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
                    if proc.returncode != 0 or not os.path.isfile(png_path) or os.path.getsize(png_path) == 0:
                        detail = proc.stderr.decode('utf-8', 'replace').strip().replace('\r', ' ').replace('\n', ' ')
                        errors.append('%s: exit=%s %s' % (name, proc.returncode, detail[-300:]))
                except (OSError, subprocess.TimeoutExpired) as exc:
                    errors.append('%s: %s' % (name, exc))
            svg_paths.append(svg_path)
            png_paths.append(png_path if os.path.isfile(png_path) and os.path.getsize(png_path) > 0 else None)
    finally:
        _remove_tree(profile_dir)
    return {'svg': svg_paths, 'png': png_paths, 'browser': any(png_paths), 'errors': errors}


def call_tool(name, args):
    if name == 'analyze':
        r = hysteresis.analyze(args['file'], hysteresis.parse_length(args.get('L', 'mm')),
                               int(args['levels']), int(args['cycles']))
        return json.dumps(r, ensure_ascii=False)
    if name == 'export_csv':
        r = hysteresis.analyze(args['file'], hysteresis.parse_length(args.get('L', 'mm')),
                               int(args['levels']), int(args['cycles']))
        return json.dumps(hysteresis.export_csv(r, args['out_dir']), ensure_ascii=False)
    if name == 'export_xlsx':
        return json.dumps(hysteresis.export_xlsx(args['file'], hysteresis.parse_length(args.get('L', 'mm')),
                                                 int(args['levels']), int(args['cycles']), args['out_path']), ensure_ascii=False)
    if name == 'render_charts':
        return json.dumps(render_charts(args['file'], hysteresis.parse_length(args.get('L', 'mm')),
                                        int(args['levels']), int(args['cycles']), args['out_dir']), ensure_ascii=False)
    raise ValueError('unknown tool: ' + name)


TOOLS = [
    {'name': 'analyze', 'description': '对滞回曲线数据做完整分析：θ/M 计算、峰值点、骨架曲线、刚度退化、承载力退化、特征参数（屈服/峰值/破坏/延性）。',
     'inputSchema': {'type': 'object', 'properties': {
         'file': {'type': 'string', 'description': 'Excel 文件路径（第1列位移mm，第2列荷载kN）'},
         'L': {'type': 'string', 'description': '有效长度，如 1350 或 1.35m 或 50cm，纯数字默认 mm'},
         'levels': {'type': 'integer', 'description': '加载级数'},
         'cycles': {'type': 'integer', 'description': '每级循环次数'}}, 'required': ['file', 'L', 'levels', 'cycles']}},
    {'name': 'export_csv', 'description': '导出峰值点、骨架、刚度、承载力、特征参数为 CSV 文件。',
     'inputSchema': {'type': 'object', 'properties': {
         'file': {'type': 'string'}, 'L': {'type': 'string'},
         'levels': {'type': 'integer'}, 'cycles': {'type': 'integer'},
         'out_dir': {'type': 'string', 'description': '输出目录'}}, 'required': ['file', 'L', 'levels', 'cycles', 'out_dir']}},
    {'name': 'export_xlsx', 'description': '用纯 Python 生成多工作表 Excel（原始数据、峰值点、骨架、刚度、承载力、特征参数），无需第三方库。',
     'inputSchema': {'type': 'object', 'properties': {
         'file': {'type': 'string'}, 'L': {'type': 'string'},
         'levels': {'type': 'integer'}, 'cycles': {'type': 'integer'},
         'out_path': {'type': 'string', 'description': '输出 .xlsx 文件路径'}}, 'required': ['file', 'L', 'levels', 'cycles', 'out_path']}},
    {'name': 'render_charts', 'description': '渲染滞回曲线、骨架曲线、刚度退化、承载力退化 4 张标准样式图表 PNG。',
     'inputSchema': {'type': 'object', 'properties': {
         'file': {'type': 'string'}, 'L': {'type': 'string'},
         'levels': {'type': 'integer'}, 'cycles': {'type': 'integer'},
         'out_dir': {'type': 'string', 'description': '输出目录'}}, 'required': ['file', 'L', 'levels', 'cycles', 'out_dir']}},
]


def _reply(o, rid=None, result=None, error=None):
    msg = {'jsonrpc': '2.0', 'id': rid}
    if error is not None:
        msg['error'] = error
    else:
        msg['result'] = result
    o.write(json.dumps(msg, ensure_ascii=False) + '\n')
    o.flush()


def main():
    # MCP stdio is UTF-8. On a Chinese Windows install Python otherwise uses
    # GBK for pipes, which makes Chinese tool descriptions and results invalid
    # JSON for the client and can break startup/handshaking.
    sys.stdin.reconfigure(encoding='utf-8', errors='strict')
    sys.stdout.reconfigure(encoding='utf-8', errors='strict', newline='\n')
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method = msg.get('method')
        rid = msg.get('id')
        params = msg.get('params') or {}
        if method == 'initialize':
            # 工具协议在下列版本间兼容；回显客户端请求的版本以兼容新版 MCP 客户端。
            version = params.get('protocolVersion')
            if not isinstance(version, str) or not version.strip():
                version = '2024-11-05'
            _reply(sys.stdout, rid, {'protocolVersion': version.strip(), 'capabilities': {'tools': {}}, 'serverInfo': SERVER_INFO})
        elif method == 'notifications/initialized':
            pass
        elif method == 'ping':
            _reply(sys.stdout, rid, {})
        elif method == 'tools/list':
            _reply(sys.stdout, rid, {'tools': TOOLS})
        elif method == 'tools/call':
            try:
                text = call_tool(params.get('name'), params.get('arguments') or {})
                _reply(sys.stdout, rid, {'content': [{'type': 'text', 'text': text}], 'isError': False})
            except Exception as e:
                _reply(sys.stdout, rid, {'content': [{'type': 'text', 'text': 'error: %s' % e}], 'isError': True})
        elif rid is not None:
            _reply(sys.stdout, rid, None, {'code': -32601, 'message': 'method not found: ' + method})


if __name__ == '__main__':
    main()
