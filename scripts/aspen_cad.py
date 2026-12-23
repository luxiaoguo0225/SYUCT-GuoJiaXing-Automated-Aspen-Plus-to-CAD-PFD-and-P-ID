"""BKP and DWG native inspection, CAD symbol libraries, and P&ID module references."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from controls import control_plan
from instrument_review import bind_results, review_instruments, write_review
from drawing import make_library
from native_entities import inspect_native
from process import interpret, read_backup, read_model
from reference_geometry import read_reference


ASSETS = Path(__file__).resolve().parents[1] / 'assets'


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def find_console(explicit):
    if explicit:
        return explicit.resolve(strict=True)
    base = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Autodesk'
    choices = sorted(base.glob('AutoCAD */accoreconsole.exe'), reverse=True)
    if not choices:
        raise FileNotFoundError('未找到本地 AutoCAD Core Console，请传入 --console 的完整程序路径')
    return choices[0]


def core_run(console, directory, drawing, script):
    command = directory / 'cad.scr'
    command.write_text(script + '\n', encoding='ascii')
    result = subprocess.run([str(console), '/i', str(directory / drawing), '/s', str(command)], cwd=directory,
                            capture_output=True, timeout=120, check=False,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    raw = result.stdout + result.stderr
    log = raw.decode('utf-16-le', errors='replace') if raw[:100].count(b'\0') > 8 else raw.decode('utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError(f'AutoCAD Core Console 返回 {result.returncode}\n{log[-2000:]}')
    return log


def convert_dwg(dxf, console, expected):
    target = dxf.with_suffix('.dwg')
    with TemporaryDirectory(prefix='aspen-cad-console-') as temporary:
        directory = Path(temporary)
        shutil.copy2(dxf, directory / 'input.dxf')
        output = directory / 'output.dwg'
        log = core_run(console, directory, 'input.dxf', '_.FILEDIA\n0\n_.SAVEAS\n2018\noutput.dwg\n_.QUIT')
        if not output.exists() or output.read_bytes()[:6] != b'AC1032':
            raise RuntimeError(f'AutoCAD 未写出可识别的 DWG\n{log[-2000:]}')
        validate = '(progn (setq s (ssget "_X" (list (cons 410 "Model")))) (princ "CAD_MODEL_COUNT=") (princ (if s (sslength s) 0)) (princ))'
        reopened = core_run(console, directory, 'output.dwg', validate+'\n_.QUIT')
        match = re.search(r'CAD_MODEL_COUNT=\s*(\d+)', reopened)
        if not match or int(match[1]) != expected:
            raise RuntimeError(f'{target.name} 重开后的对象数与 DXF 不一致，预期 {expected}\n{reopened[-2000:]}')
        shutil.copy2(output, target)
    return {'file':target.name,'model_entities_reopened':int(match[1]),'console':str(console)}


def inspect_dwg(dwg, out, console):
    import ezdxf

    source = dwg.resolve(strict=True)
    if source.suffix.lower() != '.dwg':
        raise ValueError('inspect-dwg 需要 DWG 原图')
    fingerprint = sha256(source.read_bytes()).hexdigest()
    records = []
    with TemporaryDirectory(prefix='aspen-cad-ref-') as temporary:
        directory = Path(temporary)
        copy = directory / 'input.dwg'
        shutil.copy2(source,copy)
        if sha256(copy.read_bytes()).hexdigest() != fingerprint:
            raise ValueError('DWG 在复制期间发生变化')
        log = core_run(console,directory,'input.dwg','_.FILEDIA\n0\n_.DXFOUT\nreadback.dxf\n16\n_.QUIT')
        dxf = directory / 'readback.dxf'
        if not dxf.exists():
            raise RuntimeError(f'AutoCAD 未导出 DXF 回读文件\n{log[-1800:]}')
        doc = ezdxf.readfile(dxf)
        summary = {'name':source.name,'sha256':fingerprint,'layouts':{},'linetypes':{},'layers':{}}
        for layer in doc.layers:
            summary['layers'][layer.dxf.name] = {'aci':layer.dxf.color,'linetype':layer.dxf.linetype,
                                             'lineweight':layer.dxf.lineweight}
        for style in doc.linetypes:
            summary['linetypes'][style.dxf.name] = style.dxf.description
        for layout in doc.layouts:
            entities, layers, inserts = Counter(), Counter(), Counter()
            for entity in layout:
                kind = entity.dxftype()
                entities[kind] += 1
                layers[entity.dxf.layer] += 1
                tags = [entity] if kind in {'TEXT','MTEXT','ATTDEF'} else []
                if kind == 'INSERT':
                    inserts[entity.dxf.name] += 1
                    tags = entity.attribs
                for tag in tags:
                    value = tag.plain_text() if hasattr(tag,'plain_text') else tag.dxf.text
                    anchor = tag.dxf.insert
                    records.append([layout.name,tag.dxf.handle,tag.dxftype(),tag.dxf.layer,anchor.x,anchor.y,
                                    tag.dxf.get('tag','') if tag.dxftype() in {'ATTRIB','ATTDEF'} else '',value])
            summary['layouts'][layout.name] = {'entities':dict(entities),'layers':dict(layers),'inserts':dict(inserts)}
    if sha256(source.read_bytes()).hexdigest() != fingerprint:
        raise ValueError('DWG 在读取期间发生变化')
    summary['text_records'] = len(records)
    save_json(out/'cad-inventory.json',summary)
    with (out/'cad-labels.tsv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer = csv.writer(handle,delimiter='\t')
        writer.writerow(['layout','handle','type','layer','x','y','attribute','text'])
        writer.writerows(records)
    print(f'{len(summary["layouts"])} layouts, {len(records)} text or attribute records')


def preview(diagram, path):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext, config
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    middle_x,middle_y,height = diagram.viewport
    from ezdxf import bbox
    extents = bbox.extents(diagram.sheet)
    width = extents.size.x + 10
    fig = plt.figure(figsize=(min(20, max(9,width/22)), min(12,max(4.8,height/24))), dpi=130)
    ax = fig.add_axes([0.015,0.02,0.97,0.96])
    backend = MatplotlibBackend(ax, adjust_figure=False)
    settings = config.Configuration(background_policy=config.BackgroundPolicy.WHITE)
    Frontend(RenderContext(diagram.doc), backend, config=settings).draw_layout(diagram.sheet, finalize=True)
    ax.set_xlim(middle_x-width/2,middle_x+width/2)
    ax.set_ylim(middle_y-height/2,middle_y+height/2)
    ax.set_aspect('equal', adjustable='box')
    fig.savefig(path, facecolor='white')
    plt.close(fig)


def save_diagram(diagram, out, name, use_png, console):
    import ezdxf

    path = out / (name + '.dxf')
    diagram.doc.saveas(path)
    check = ezdxf.readfile(path)
    expected = len(diagram.sheet)
    if check.audit().has_errors or len(check.modelspace()) != expected:
        raise RuntimeError(f'{path.name} DXF 回读校验失败')
    record = {'file':path.name,'model_entities_reopened':expected}
    if use_png:
        preview(diagram, path.with_suffix('.png'))
    if console:
        record['dwg'] = convert_dwg(path,console,expected)
    return record


def connection_reason(stream, model):
    roles = {'FHOT':'进入换热器热侧，作为热源','FCOLD':'进入换热器冷侧，接受热量',
             'HOT-SID':'从换热器热侧流出，保留热侧物料身份',
             'COLD-SID':'从换热器冷侧流出，保留冷侧物料身份'}
    description = []
    sid = stream['id']
    for side in ('from','to'):
        for edge in stream[side]:
            block = model['blocks'][edge['block']]
            known = block['port_roles'].get(sid)
            if known in roles:
                description.append(f'{block["id"]} {roles[known]}')
            elif known:
                description.append(f'{block["id"]} Aspen 产品位置 {known}')
            flash = block.get('flash_outlet_roles',{})
            if flash.get('VAPOR')==sid:
                description.append(f'{block["id"]} 气相出口候选，由气相空间引出')
            if flash.get('LIQUID')==sid:
                description.append(f'{block["id"]} 液相出口候选，由液体库存区引出')
    if stream['boundary']=='FEED':
        description.append('进料边界沿原生入口进入设备')
    if stream['boundary']=='EXIT':
        description.append('引至模型边界，实际去向待项目资料确认')
    return '；'.join(description) if description else '依据原生设备连接，实体管口按项目管口表确认'


def write_report(path, model, loops, unresolved, sheets):
    source = model['source']
    lines = ['# 流程判读与制图审阅', '', f'源文件 `{source["name"]}`。{source["method"]}。', '',
             f'SHA-256 `{source["sha256"]}`。', '']
    if model['title']:
        lines += [f'Aspen 标题为 {model["title"]}。', '']
    if model['component_ids']:
        lines += [f'原生组分位号为 {"、".join(model["component_ids"])}。', '']
    if model['simulator_features']:
        lines += [f'BKP 出现的模拟功能记录有 {"、".join(model["simulator_features"])}。启用状态及与物理控制的关联需核查。', '']
    lines += ['## 工段和设备职责', '']
    section_evidence = Counter(block['section_evidence'] for block in model['blocks'].values())
    evidence_names = {'project': '项目审阅', 'native_graphic': '原生框图', 'inferred': '流程初分', 'unresolved': '待判读'}
    lines += ['设备工段依据为 ' + '、'.join(f'{evidence_names[key]} {value} 台' for key, value in section_evidence.items()) + '。', '']
    for area, section in model['sections'].items():
        lines += [f'### {area} {section["name"]}', '', '| 位号 | Aspen 模块 | 工艺职责 | 进料 → 出料 | 工段依据 |',
                  '|---|---|---|---|---|']
        for tag in section['blocks']:
            b = model['blocks'][tag]
            io = ' → '.join('、'.join(p['stream'] for p in b[side]) or '—' for side in ('in','out'))
            lines.append(f'| {tag} | {b["type"]} | {b["duty"]} | {io} | {b["section_basis"]} |')
        lines.append('')
    if model.get('aspen_regions'):
        lines += ['## 原生 PFD 框图', '', '| 编号 | 名称 | 框内设备数 | 外层框 |', '|---|---|---:|---|']
        for region in model['aspen_regions']:
            lines.append(f'| {region["id"]} | {region["name"]} | {len(region["blocks"])} | '
                         f'{"、".join(region["containers"]) or "—"} |')
        lines += ['', '同台设备可以同时位于多个专题子框，具体成员见 `process.json`。', '']
    references = {tag:value for sheet in sheets for tag,value in sheet.get('reference_blocks',{}).items()}
    if references:
        lines += ['## 设备图块来源', '', '| 设备 | 参考图 | 原图对象句柄 |', '|---|---|---|']
        for tag,value in references.items():
            lines.append(f'| {tag} | {value["source"]} `{value["block"]}` | {"、".join(value["handles"])} |')
        lines.append('')
    lines += ['## 流股和接口', '', '| 流股 | 类别 | 上游设备 / 原生端口 | 下游设备 / 原生端口 | 工段接口 | 连到这里的依据 |',
              '|---|---|---|---|---|---|']
    for sid, s in model['streams'].items():
        src,dst = ('、'.join(f'{end["block"]} `{end["native_port"]}`' for end in s[side]) or '图边'
                   for side in ('from','to'))
        interface = ' → '.join('、'.join(group) or '边界' for group in s['interface'])
        hint = '，含回流边' if s.get('back_edge') else ''
        lines.append(f'| {sid} | {s["kind"]} | {src} | {dst} | {interface} | {connection_reason(s,model)}。'
                     f'{s["kind_source"]}{hint} {s["service"]} |')
    lines += ['', '## 仪表预审', '',
              '查看 [逐设备仪表预审](逐设备仪表预审.csv) 和 instrument-review.json。按模型块列候选测点与条件，'
              '制图时另核设备合并、塔系附机展开和实际控制权。以下仅列回路计划。']
    lines += ['', '## 控制回路', '', '| 编号 | 回路 | 测点 | 操纵线 | 目标和依据 | 状态 | 信号 / 失效位 |',
              '|---|---|---|---|---|---|---|']
    drawn = {entry for sheet in sheets for entry in sheet['drawn_loops']}
    for loop in loops:
        sensor = loop['sensor']
        name = sensor.get('equipment', sensor.get('stream'))
        placement = '冲突待核' if loop.get('pending_conflict') else '已绘图' if loop['id'] in drawn else '未绘图'
        lines.append(f'| {loop["drawing_number"]} | {loop["id"]} | {name} {sensor.get("tap", "")} | '
                     f'{loop["actuator_stream"]} | {loop["objective"]}。{loop["evidence"]} | '
                     f'{loop["status"]}，{placement} | {loop["signal"]} / {loop["fail_action"]} |')
    if any(loop.get('mechanism') for loop in loops):
        lines += ['', '### 测点与执行器的工艺依据', '']
        for loop in loops:
            if loop.get('mechanism'):
                lines.append(f'- **{loop["id"]}**。{loop["mechanism"]}。{loop.get("prerequisites", "")}。')
    if model['review_conflicts']:
        domains = {'topology': '模型拓扑', 'section': '工段', 'value': '数值', 'symbol': '图例',
                   'connection': '工程连接', 'control': '控制'}
        lines += ['', '## 跨来源冲突', '']
        for entry in model['review_conflicts']:
            lines.append(f'### {domains[entry["domain"]]} {entry["subject"]}')
            lines.append('')
            for row in entry['observations']:
                lines.append(f'- {row["source"]}，{row["reference"]}。{row["finding"]}')
            lines.append('')
            decision = entry.get('decision')
            lines += ([decision['conclusion'], '', f'取舍依据为 {decision["basis"]}。', ''] if decision else ['待核。', ''])
    lines += ['', '## 待审阅事项', '']
    lines += [f'- {issue}' for issue in model['issues'] + unresolved]
    lines += [f'- {sheet["sheet"]}。{issue}' for sheet in sheets for issue in sheet['review']]
    lines += ['- 依据项目资料补齐设备管口、管线规格、阀组、排凝放空、仪表信号和安全功能。',
              '- 当前版本为拓扑与控制概念图，接管方位及施工细节由项目审阅确认。', '']
    path.write_text('\n'.join(lines), encoding='utf-8')


def print_pid_modules(keys, parser):
    """Read module headings and their drawing instructions from the skill."""
    modules = {}
    directory = ASSETS.parent / 'references' / 'pid-modules'
    for path in sorted(directory.glob('*.md')):
        text = path.read_text(encoding='utf-8')
        for entry in re.split(r'^## ', text, flags=re.MULTILINE)[1:]:
            heading, _, body = entry.partition('\n')
            key, _, title = heading.partition(' — ')
            if not title or not body.strip() or key in modules:
                raise ValueError(f'P&ID 模块标题无效或重复: {path.name}: {heading}')
            modules[key] = (title, body.strip())
    if not modules:
        raise ValueError('找不到 P&ID 模块说明')
    if not keys:
        for key, (title, _) in sorted(modules.items()):
            print(f'{key}\t{title}')
        return
    keys = [key.strip().lower() for key in keys]
    unknown = sorted(set(keys) - modules.keys())
    if unknown:
        parser.error(f'未知的 P&ID 模块: {", ".join(unknown)}。运行 pid-module 查看可用名称。')
    for key in dict.fromkeys(keys):
        title, body = modules[key]
        print(f'## {key} — {title}\n\n{body}\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    bkp_inspect = sub.add_parser('inspect-bkp', help='读取工段、设备、流股和控制建议，便于和参考图对照')
    bkp_inspect.add_argument('bkp',type=Path)
    bkp_inspect.add_argument('--out',type=Path,required=True)
    bkp_inspect.add_argument('--native-com',action='store_true')
    bkp_inspect.add_argument('--review',type=Path)
    model_inspect = sub.add_parser('inspect-aspen', help='用本机 Aspen Plus 只读回读 APWZ、APW、BKP 或 INP 工程')
    model_inspect.add_argument('model', type=Path)
    model_inspect.add_argument('--out', type=Path, required=True)
    model_inspect.add_argument('--review', type=Path)
    for inspector in (bkp_inspect, model_inspect):
        inspector.add_argument('--saved-results', type=Path, help='同一源文件的保存结果 JSON，供仪表审查核压力与相态')
    cad_inspect = sub.add_parser('inspect-dwg', help='只读提取参考 DWG 的布局、图层、图块及标注')
    cad_inspect.add_argument('dwg',type=Path)
    cad_inspect.add_argument('--out',type=Path,required=True)
    cad_inspect.add_argument('--console',type=Path)
    native_inspect = sub.add_parser('inspect-native-dwg', help='在 AutoCAD 数据库逐对象回读句柄、几何和属性')
    native_inspect.add_argument('dwg',type=Path)
    native_inspect.add_argument('--out',type=Path,required=True)
    native_inspect.add_argument('--console',type=Path)
    legend = sub.add_parser('legend', help='生成可复用的 CAD 图例库')
    modules = sub.add_parser('pid-module', help='列出或读取分设备的 P&ID 阀门、取点和控制组态')
    modules.add_argument('keys', nargs='*', metavar='模块名')
    legend.add_argument('--out', type=Path, required=True)
    legend.add_argument('--png', action='store_true')
    legend.add_argument('--dwg', action='store_true')
    legend.add_argument('--console', type=Path)
    args = parser.parse_args()
    if args.action == 'pid-module':
        print_pid_modules(args.keys, modules)
        return
    library = read_reference(load(ASSETS / 'symbols.json'),ASSETS)
    console = find_console(args.console) if args.action in {'inspect-dwg','inspect-native-dwg'} or getattr(args,'dwg',False) else None
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        raise ValueError(f'输出路径需要是新建或空目录，以免覆盖现有图纸: {args.out}')
    if args.action == 'inspect-dwg':
        inspect_dwg(args.dwg,args.out,console)
        return
    if args.action == 'inspect-native-dwg':
        summary = inspect_native(args.dwg,args.out,console,core_run)
        print(f'{summary["records"]["ENTITY"]} native entities, {summary["records"].get("ATTRIB",0)} attached attributes')
        return
    if args.action == 'legend':
        record = save_diagram(make_library(library),args.out,'LEG-REFERENCE',args.png,console)
        print(json.dumps(record,ensure_ascii=False))
        return
    review = load(args.review) if args.review else {}
    topology = (read_model(args.model) if args.action == 'inspect-aspen'
                else read_backup(args.bkp, args.native_com))
    model = interpret(topology, library, review)
    snapshot = load(args.saved_results) if args.saved_results else None
    if args.saved_results and snapshot is None:
        raise ValueError('保存结果不能为空')
    results = bind_results(model, snapshot)
    loops, missing = control_plan(model,review)
    records = review_instruments(model,loops,results)
    loop_index = {}
    for loop in loops:
        area = loop['section']
        loop_index[area] = loop_index.get(area,0)+1
        loop['drawing_number'] = f'{area}{loop_index[area]:02}'
    save_json(args.out / 'process.json', model)
    save_json(args.out / 'instrument-review.json', {
        'source_sha256': model['source']['sha256'], 'saved_streams': len(results),
        'scope': '模型块候选审查，尚未确认实物、安装或控制性能', 'blocks': records})
    write_review(args.out / '逐设备仪表预审.csv', records)
    save_json(args.out / 'control-plan.json', {'loops':loops,'review':missing})
    write_report(args.out/'流程判读与审阅.md',model,loops,missing,[])
    print(f'{len(model["blocks"])} blocks, {len(model["streams"])} streams, {len(model["sections"])} sections')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(error,file=sys.stderr)
        raise SystemExit(1) from error
