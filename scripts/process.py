"""Read Aspen native records and build an evidence-bearing process model."""

from __future__ import annotations

from collections import defaultdict, deque
import re

from aspen_bkp_readonly import (
    PROCESS_SUFFIXES, backup_digest, backup_path, export_backup, model_path, open_model_copy,
)
from review_evidence import check_project_review
from cad_layer_standard import PIPE_ROLES


WORD = r'"(?:[^"\r\n]|"")*"|[^\s()=\\?;]+'
FLOW = re.compile(r'\?\s*(?:%M\s+)?FLOWSHEET\s+([^?]+?)\s*\?', re.I)
BLOCK_START = re.compile(r'\bBLOCK\s+BLKID\s*=\s*', re.I)
BLOCK_HEADER = re.compile(r'\?\s+BLOCK\s+(' + WORD + r')\s+(' + WORD + r')\s+\?', re.I)
STREAM_HEADER = re.compile(r'\?\s+STREAM\s+(MATERIAL|HEAT|WORK|INFORMATION|SIGNAL)\s+(' + WORD + r')\s+\?', re.I)


def unquote(token):
    return token.strip('"').replace('""', '"')


def read_text(path):
    content = path.read_bytes()
    for encoding in ('utf-8-sig', 'gb18030', 'cp1252'):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode('latin1')


def fields(text):
    pattern = r'(?<![\w-])(' + WORD + r')\s*=\s*(' + WORD + ')'
    return {unquote(k).upper(): unquote(v) for k, v in re.findall(pattern, text)}


def port_list(row, side):
    match = re.search(r'\b' + side + r'\s*=\s*\((.*?)\)', row, re.S | re.I)
    if not match:
        if re.search(r'\b' + side + r'\s*=', row, re.I):
            raise ValueError(f'无法读取 Aspen {side} 端口记录: {row[:120]}')
        return []
    tokens = [unquote(token) for token in re.findall(WORD, match[1])]
    if len(tokens) % 2:
        raise ValueError(f'Aspen {side} 流股与内部端口字段未配对: {row[:120]}')
    return [{'stream': tokens[i], 'native_port': tokens[i+1]} for i in range(0, len(tokens), 2)]


def section_end(text, start):
    return next((match.start() for match in re.compile(r'"(?:[^"\r\n]|"")*"|\?').finditer(text, start)
                 if match[0] == '?'), len(text))


def enclosed(inner, outer):
    x,y,u,v = inner
    X,Y,U,V = outer
    return X <= x <= u <= U and Y <= y <= v <= V


def graphic_regions(graphic, positions):
    """Recognize named display rectangles in an Aspen PFD without flattening overlaps."""
    records = re.split(r'(?m)^DISPLAY[^\S\r\n]*\r?$', graphic)[1:]
    named = []
    for box, caption in zip(records, records[1:]):
        if not re.search(r'(?m)^Type:\s+b\b',box) or not re.search(r'(?m)^Type:\s+T\b',caption):
            continue
        dimension = re.search(r'(?m)^Dim:[^\S\r\n]+([^\r\n]+)',box)
        origin = re.search(r'(?m)^Base:[^\S\r\n]+([^\r\n]+)',caption)
        label = re.search(r'(?m)^Text:[^\r\n]*\r?\n([^\r\n]+)',caption)
        if not (dimension and origin and label):
            continue
        try:
            x,y,u,v = map(float,dimension[1].split())
            a,b = map(float,origin[1].split())
        except ValueError:
            continue
        bounds = [min(x,u),min(y,v),max(x,u),max(y,v)]
        if not enclosed((a,b,a,b),bounds):
            continue
        members = [tag for tag,(p,q) in positions.items() if enclosed((p,q,p,q),bounds)]
        if members:
            named.append({'id':f'BKP-Z{len(named)+1:02}','name':label[1].strip(),'bounds':bounds,
                          'caption_origin':[a,b],'blocks':members,'index':len(named)})
    from display_partitions import partition_regions, _caption
    partitioned = partition_regions(graphic, positions)
    if partitioned:
        named = partitioned
        for index, item in enumerate(named):
            item.update(id=f'BKP-Z{index+1:02}', index=index)
    for region in named:
        region['name'] = _caption(region['name'])
        region['containers'] = [other['id'] for other in named if region['bounds'] != other['bounds']
                                and enclosed(region['bounds'],other['bounds'])]
    return named


def parse_backup(text):
    blocks = {}
    definitions = {unquote(m[2]): (unquote(m[1]).upper(), text[m.end():section_end(text, m.end())])
                   for m in BLOCK_HEADER.finditer(text)}
    for flow in FLOW.finditer(text):
        name = unquote(flow[1].strip())
        content = text[flow.end():section_end(text, flow.end())]
        starts = list(BLOCK_START.finditer(content))
        for index, start in enumerate(starts):
            end = starts[index+1].start() if index+1 < len(starts) else len(content)
            row = content[start.end():end]
            tag_match = re.match(WORD, row)
            if not tag_match:
                raise ValueError('BKP 中的设备位号无法读取')
            tag = unquote(tag_match[0])
            if tag in blocks:
                raise ValueError(f'多层流程中存在重名设备 {tag}，需先提供限定后的层级拓扑')
            block_type, body = definitions.get(tag, ('', ''))
            row_fields = fields(row)
            native_type = row_fields.get('BLKTYPE', block_type or row_fields.get('MDLTYPE', 'UNKNOWN')).upper()
            blocks[tag] = {'id': tag, 'type': native_type, 'flowsheet': name,
                           'in': port_list(row, 'IN'), 'out': port_list(row, 'OUT'),
                           'settings': {k: v for k, v in fields(body).items() if k in {
                               'CONDENSER', 'REBOILER', 'SPEC', 'SPEC-OPT', 'VFRAC', 'NSTAGE', 'FHOT', 'FCOLD',
                               'HOT-SID', 'COLD-SID', 'DUTY', 'TEMP', 'COMP-TYPE'}},
                           'reaction_section': bool(re.search(r'\bREAC-STAGES\b', body, re.I)),
                           'port_roles': {target: role for role, target in fields(body).items()
                                          if role in {'FHOT', 'FCOLD', 'HOT-SID', 'COLD-SID'}},
                           'evidence': f'FLOWSHEET {name} / BLOCK BLKID={tag}'}
            for product in re.finditer(r'PROD-STREAM\s*=\s*(' + WORD + r')\s+PROD-STAGE\s*=\s*(\d+)'
                                      r'\s+PROD-PHASE\s*=\s*(' + WORD + r')', body, re.I):
                blocks[tag]['port_roles'][unquote(product[1])] = f'STAGE-{product[2]}-{unquote(product[3])}'
    if not blocks:
        raise ValueError('BKP 缺少可识别的 FLOWSHEET/BLOCK 原生连接记录，可尝试 --native-com')

    streams = {unquote(m[2]): {'id': unquote(m[2]), 'kind': m[1].upper(),
               'kind_source': 'BKP STREAM 定义', 'from': [], 'to': []} for m in STREAM_HEADER.finditer(text)}
    for block in blocks.values():
        for side, key in [('in', 'to'), ('out', 'from')]:
            for port in block[side]:
                sid = port['stream']
                stream = streams.setdefault(sid, {'id': sid, 'kind': 'UNSPECIFIED', 'kind_source': '待识别',
                                                   'from': [], 'to': []})
                stream[key].append({'block': block['id'], 'native_port': port['native_port']})
    graphic = text.partition('PFSVData')[2]
    positions = {}
    for m in re.finditer(r'(?m)^BLOCK\s*\nID:\s*(.*?)\s*$([\s\S]*?)^At\s+([-\d.eE+]+)\s+([-\d.eE+]+)', graphic):
        if m[1] in blocks and not re.search(r'(?m)^(?:BLOCK|STREAM)\s*$', m[2]):
            positions[m[1]] = [float(m[3]), float(m[4])]
    for stream in streams.values():
        if stream['kind'] == 'UNSPECIFIED':
            ports = [end['native_port'].upper() for end in stream['from'] + stream['to']]
            kind_by_port = {'M': 'MATERIAL', 'Q': 'HEAT', 'H': 'HEAT', 'W': 'WORK'}
            known = {kind_by_port.get(port[0]) for port in ports if re.fullmatch(r'[MQHW]\d+-\d+', port)}
            if len(known) == 1:
                stream['kind'] = known.pop()
                stream['kind_source'] = 'BKP 端口编码推断'
            elif ports and all(port == 'X' for port in ports):
                stream['kind'] = 'MATERIAL_INFERRED'
                stream['kind_source'] = 'X 端口暂作物料，需核对'
        if not (stream['from'] or stream['to']):
            stream['boundary'] = 'UNCONNECTED'
        elif len(stream['from']) > 1 or len(stream['to']) > 1:
            stream['boundary'] = 'MULTI_ENDPOINT'
        elif not stream['from']:
            stream['boundary'] = 'FEED'
        elif not stream['to']:
            stream['boundary'] = 'EXIT'
        else:
            stream['boundary'] = 'INTERNAL'
    title_match = re.search(r'\bTITLE\s+TITLE\s*=\s*(' + WORD + r')', text, re.I)
    component_slots = re.search(r'\?\s+COMPONENTS\s+(?:MAIN|"COMP-LIST"\s+GLOBAL)\s+\?', text, re.I)
    component_ids = []
    if component_slots:
        body = text[component_slots.end():section_end(text,component_slots.end())]
        component_ids = list(dict.fromkeys(unquote(word) for word in re.findall(r'\bCID\s*=\s*(' + WORD + r')',body,re.I)))
    simulator_features = sorted({unquote(kind).upper() for kind in re.findall(
        r'\?\s+("?(?:DESIGN-SPEC|CALCULATOR|CONVERGENCE|SENSITIVITY|DYN-OPTIONS)"?)\s+',text,re.I)})
    result = {'title':unquote(title_match[1]) if title_match else '', 'component_ids':component_ids,
              'simulator_features':simulator_features,'blocks': blocks, 'streams': streams, 'aspen_positions': positions,
              'aspen_regions':graphic_regions(graphic,positions)}
    return result


def read_backup(path, native_com=False):
    return read_model(backup_path(path), native_com)


def read_model(path, native_com=True):
    path = model_path(path) if native_com else backup_path(path)
    if path.suffix.lower() not in PROCESS_SUFFIXES:
        raise ValueError('Aspen 模板和物性工程请用 aspen_local.py probe 或 read_saved_results.py --node 回读')
    fingerprint = backup_digest(path)
    if native_com:
        with open_model_copy(path, fingerprint) as (app, work):
            normalized = work.parent / 'export' / 'readback.bkp'
            normalized.parent.mkdir()
            export_backup(app, normalized)
            result = parse_backup(read_text(normalized))
    else:
        result = parse_backup(read_text(path))
        if backup_digest(path) != fingerprint:
            raise ValueError('BKP 在读取期间发生变化，应重新读取')
    result['source'] = {'name': path.name, 'sha256': fingerprint,
                        'method': 'Aspen COM 副本重开后原生导出' if native_com else '原生文本 BKP 只读'}
    return result


def material(stream):
    return stream['kind'] in {'MATERIAL', 'MATERIAL_INFERRED', 'UNSPECIFIED'}


def flash_outlets(block, streams):
    """Return unique vapor/liquid candidates with actual source roles or explicit names."""
    candidates = defaultdict(list)
    for end in block['out']:
        ident = end['stream']
        role = streams[ident].get('phase_role')
        if not role and re.fullmatch(r'VAP(?:OR)?(?:[-_]?\d+)?',ident,re.I):
            role = 'VAPOR'
        if not role and re.fullmatch(r'LIQ(?:UID)?(?:[-_]?\d+)?',ident,re.I):
            role = 'LIQUID'
        if role:
            candidates[role].append(ident)
    return {role:names[0] for role,names in candidates.items() if len(names) == 1}


def edges(model):
    return [(stream['from'][0]['block'], stream['to'][0]['block'], sid)
            for sid, stream in model['streams'].items() if material(stream) and stream['boundary'] == 'INTERNAL']


def graph(model, exclude=()):
    forward, reverse = defaultdict(list), defaultdict(list)
    for a, b, sid in edges(model):
        if sid in exclude:
            continue
        forward[a].append((b, sid))
        reverse[b].append((a, sid))
    return forward, reverse


def flow_ranks(model):
    """Order the main flow while preserving recorded back edges for drawing."""
    forward, reverse = graph(model)
    starts = [s['to'][0]['block'] for s in model['streams'].values()
              if material(s) and s['boundary'] == 'FEED']
    finished, active, back = set(), set(), set()
    order = []

    def visit(node):
        if node in finished:
            return
        active.add(node)
        for other, sid in forward[node]:
            if other in active:
                back.add(sid)
            else:
                visit(other)
        active.remove(node)
        finished.add(node)
        order.append(node)

    for node in dict.fromkeys(starts + list(model['blocks'])):
        visit(node)
    ranks = {}
    for node in reversed(order):
        ranks[node] = max((ranks[other]+1 for other, sid in reverse[node] if sid not in back), default=0)
    return ranks, back


def nearest(start, links, anchors):
    visited = {start}
    queue = deque([(start, 0)])
    matches = []
    while queue:
        node, distance = queue.popleft()
        if matches and distance > matches[0][0]:
            break
        if node != start and node in anchors:
            matches.append((distance, node))
            continue
        for other, _ in links[node]:
            if other not in visited:
                queue.append((other, distance+1))
                visited.add(other)
    return matches


def require_keys(mapping, valid, label):
    unknown = set(mapping) - set(valid)
    if unknown:
        raise ValueError(f'{label} 引用了未知对象: {", ".join(sorted(unknown))}')


def interpret(model, library, review):
    blocks, streams = model['blocks'], model['streams']
    require_keys(review, {'source_sha256', 'conflicts', 'blocks', 'streams', 'sections', 'loops'}, '审阅文件')
    conflicts = check_project_review(review, model.get('source', {}))
    pending_symbols = {entry['subject'] for entry in conflicts if entry['domain'] == 'symbol' and 'decision' not in entry}
    block_reviews, stream_reviews = review.get('blocks', {}), review.get('streams', {})
    require_keys(block_reviews, blocks, '设备修订')
    require_keys(stream_reviews, streams, '流股修订')
    issues = []
    for sid, stream in streams.items():
        update = stream_reviews.get(sid, {})
        require_keys(update, {'kind', 'service', 'phase_role', 'cad_layer_role', 'evidence'}, f'流股 {sid}')
        if 'kind' in update:
            if update['kind'] not in {'MATERIAL', 'HEAT', 'WORK', 'SIGNAL', 'INFORMATION'} or not update.get('evidence'):
                raise ValueError(f'{sid} 的流股类型及证据需要一起填写')
            stream['kind'], stream['kind_source'] = update['kind'], update['evidence']
        if stream['boundary'] in {'UNCONNECTED', 'MULTI_ENDPOINT'} or stream['kind'] in {'UNSPECIFIED', 'MATERIAL_INFERRED'}:
            issues.append(f'{sid}：{stream["boundary"]}，{stream["kind_source"]}')
        stream['service'] = update.get('service', '')
        if 'cad_layer_role' in update:
            role = update['cad_layer_role']
            if not isinstance(role, str) or role not in PIPE_ROLES or not material(stream) or not update.get('evidence'):
                raise ValueError(f'{sid} 需要有效的物料图层角色及介质证据')
            stream['cad_layer_role'] = role
            stream['cad_layer_evidence'] = update['evidence']
        if 'phase_role' in update:
            if update['phase_role'] not in {'VAPOR','LIQUID'} or not update.get('evidence'):
                raise ValueError(f'{sid} 的相态角色需要明确相态及证据')
            stream['phase_role'] = update['phase_role']
            stream['phase_evidence'] = update['evidence']

    ranks, back = flow_ranks(model)
    forward, reverse = graph(model, back)
    regions = {area['id']:area for area in model.get('aspen_regions',[])}
    section_boxes = {name:area for name,area in regions.items() if len(area['blocks']) >= 2 and not (
        len(area['blocks']) == len(blocks) and re.search(r'全(?:流程|厂|装置)|总览|总图|overview',area['name'],re.I))}
    primary = {name:area for name,area in section_boxes.items() if not any(
        parent in section_boxes for parent in area['containers'])}
    anchors = {}
    for tag, block in blocks.items():
        update = block_reviews.get(tag, {})
        require_keys(update, {'symbol', 'duty', 'section', 'evidence', 'position'}, f'设备 {tag}')
        entry = library['models'].get(block['type'], ['UNKNOWN', '设备或模拟功能待确认', ''])
        symbol, duty, anchor = entry
        settings = block['settings']
        if symbol == 'COLUMN' and block['reaction_section']:
            duty, anchor = '反应精馏', '反应精馏'
        elif symbol == 'COLUMN' and settings.get('CONDENSER') == 'NONE' and settings.get('REBOILER') == 'NONE':
            duty = '传质塔，需核外接冷凝、再沸或洗涤回路'
        elif symbol == 'COLUMN' and settings.get('CONDENSER', 'NONE') != 'NONE':
            duty, anchor = '设塔顶冷凝的多级分离，核实冷凝器与回流罐配置', '精馏及冷凝'
        if symbol == 'HEATER' and settings.get('VFRAC') in {'0', '.0', '0.0'}:
            duty = '液化或冷却候选，核相态和热负荷方向'
        elif symbol == 'HEATER' and any(library['models'].get(blocks[a]['type'], ['', '', ''])[2] == '反应'
                                        for a,_ in forward[tag]):
            duty = '反应进料热调节，核实预热温度、相态与热源'
        if block['type'] == 'FSPLIT' and any(end['stream'] in back for end in block['out']):
            duty = '将上游流股分作循环与外送支路，核实实体分支形式'
        if symbol == 'UNKNOWN':
            issues.append(f'{tag}：{block["type"]} 模块职责与设备映射待确认')
        if symbol in {'LOGIC', 'JUNCTION'}:
            issues.append(f'{tag}：核查模拟块是否对应实体设备、汇流点或分支点')
        if symbol in {'UNKNOWN', 'LOGIC'}:
            anchor = ''
        if anchor:
            anchors[tag] = anchor
        if set(update) & {'symbol', 'duty', 'section'} and not update.get('evidence'):
            raise ValueError(f'{tag} 的设备职责、图块或工段修订必须注明依据')
        symbol = update.get('symbol', symbol)
        if symbol not in library['symbols']:
            raise ValueError(f'{tag} 使用了未知设备图块 {symbol}')
        block.update(symbol=symbol, duty=update.get('duty', duty), rank=ranks[tag],
                     symbol_reviewed='symbol' in update,
                     role_source=update.get('evidence', block['evidence'] + ' / 模块规则'))
        if tag in pending_symbols:
            block['symbol_conflict'] = True
        if block['type']=='FLASH2':
            block['flash_outlet_roles'] = flash_outlets(block,streams)
        if 'position' in update:
            position = update['position']
            if len(position) != 2 or any(type(value) not in (int, float) for value in position):
                raise ValueError(f'{tag} 的 position 需要是两个模型空间坐标')
            block['position'] = position

    for tag, block in blocks.items():
        update = block_reviews.get(tag, {})
        block['graphic_regions'] = [key for key,area in regions.items() if tag in area['blocks']]
        if 'section' in update:
            block['section_key'], block['section_basis'] = update['section'], update['evidence']
            block['section_evidence'] = 'project'
            continue
        containing = [key for key in block['graphic_regions'] if key in primary]
        if len(containing) == 1:
            key = containing[0]
            block['section_key'], block['section_basis'] = key, f'BKP 原生 PFD 框图「{primary[key]["name"]}」'
            block['section_evidence'] = 'native_graphic'
            continue
        if len(containing) > 1:
            issues.append(f'{tag}：多个原生主工段框重叠，工段暂按物料拓扑判断')
        if tag in anchors:
            block['section_key'], block['section_basis'] = tag, f'{anchors[tag]}核心设备 {tag}'
            block['section_evidence'] = 'inferred'
            continue
        upstream = nearest(tag, reverse, anchors)
        downstream = nearest(tag, forward, anchors)
        preferred = (downstream or upstream) if block['symbol'] in {'HEATER', 'PUMP', 'COMPRESSOR'} else (upstream or downstream)
        if len(preferred) == 1:
            anchor = preferred[0][1]
            block['section_key'] = anchor
            block['section_basis'] = f'按物料连接暂归 {anchor}，距离 {preferred[0][0]} 台设备'
            block['section_evidence'] = 'inferred'
            if upstream and downstream and upstream[0][1] != downstream[0][1]:
                issues.append(f'{tag}：位于核心设备 {upstream[0][1]} 和 {downstream[0][1]} 之间，工段归属待核')
        else:
            block['section_key'] = '_REVIEW'
            block['section_basis'] = '并列候选或缺少相连核心设备，待判读'
            block['section_evidence'] = 'unresolved'
    section_titles = review.get('sections', {})
    require_keys(section_titles, {b['section_key'] for b in blocks.values()}, '工段名称')
    keys = sorted({b['section_key'] for b in blocks.values()}, key=lambda k: (k == '_REVIEW', k not in primary,
                  primary[k]['index'] if k in primary else min(b['rank'] for b in blocks.values() if b['section_key'] == k), k))
    sections = {}
    for index, key in enumerate(keys, 1):
        section_id = f'{index:02}'
        default_label = (primary[key]['name'] if key in primary else f'{anchors[key]}工段（{key}）' if key in anchors
                         else '待判读工段' if key == '_REVIEW' else key)
        label = section_titles.get(key,default_label)
        sections[section_id] = {'name': label, 'key': key, 'blocks': []}
        for tag, block in blocks.items():
            if block['section_key'] == key:
                block['section'] = section_id
                sections[section_id]['blocks'].append(tag)
    for sid in back:
        streams[sid]['back_edge'] = True
    for stream in streams.values():
        stream['interface'] = [[blocks[end['block']]['section'] for end in stream[side]] for side in ('from', 'to')]
    model.update(sections=sections, issues=issues, back_edges=sorted(back), review_conflicts=conflicts)
    return model
