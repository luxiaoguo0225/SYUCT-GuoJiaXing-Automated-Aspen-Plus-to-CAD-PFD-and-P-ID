"""Prepare measurement locations and review questions from actual model ports."""
import csv
import math
import re

from process import material


def bind_results(model, snapshot):
    if snapshot is None:
        return {}
    digest = model['source']['sha256'].lower()
    if not (isinstance(snapshot, dict) and re.fullmatch('[a-f0-9]{64}', digest)
            and str(snapshot.get('sha256', '')).lower() == digest
            and isinstance(snapshot.get('streams'), dict)):
        raise ValueError('保存结果缺失、格式错误或 SHA-256 与当前模型不符')
    return snapshot['streams']


def reading(results, sid, field):
    record = results.get(sid)
    item = record.get(field) if isinstance(record, dict) else None
    if not isinstance(item, dict):
        return None, ''
    value = item.get('value')
    if (item.get('status') == 'READ' and type(value) in (float, int)
            and math.isfinite(value)):
        return value, str(item.get('unit', '')).strip()
    return None, ''


def pump_at_end(model, sid):
    return [end['block'] for end in model['streams'][sid]['to']
            if model['blocks'][end['block']]['symbol'] == 'PUMP']


def review_instruments(model, loops, results):
    """One review record per model block, with zero or more conditional tap candidates."""
    records = []
    streams = model['streams']
    for tag, block in model['blocks'].items():
        symbol = block['symbol']
        settings = block.get('settings', {})
        ports = {side: [p['stream'] for p in block[side] if material(streams[p['stream']])]
                 for side in ('in', 'out')}
        feed, product = ports['in'], ports['out']
        connected = set(feed + product)
        related = [loop['id'] for loop in loops if loop['sensor'].get('equipment') == tag
                   or loop['sensor'].get('stream') in connected or loop['actuator_stream'] in connected]
        points, checks = [], []
        state = '待核实物与控制需求'
        if block.get('symbol_conflict'):
            checks.append('先解决设备职责与符号冲突，再采用以下候选。')
        for sid in dict.fromkeys(feed + product):
            stream = streams[sid]
            if stream['boundary'] in ('UNCONNECTED', 'MULTI_ENDPOINT') or stream['kind'] != 'MATERIAL':
                checks.append(f'{sid} 核实物流类别和端点')

        def tap(code, where, purpose, side=None, ids=None):
            if side is None:
                points.append(dict(function=code, location=where, purpose=purpose, equipment=tag))
                return
            selected = ports[side] if ids is None else ids
            if not selected:
                checks.append(f'{where} 缺少可定位物料线')
            for sid in selected:
                stream = streams[sid]
                if stream['boundary'] in ('UNCONNECTED', 'MULTI_ENDPOINT'):
                    continue
                peer = 'from' if side == 'in' else 'to'
                other = [e['block'] for e in stream[peer]]
                points.append(dict(function=code, location=where, purpose=purpose,
                                   stream=sid, side=side, peers=other))

        if symbol in ('JUNCTION', 'LOGIC', 'UNKNOWN'):
            state = '节点或计算功能待辨识'
            checks.append('先确认物理设备、汇管或计算等效。无独立容积不配液控。')
            if len(feed) > 1:
                checks.append('核各支路流量、有效组分及主从配比，避免重复计量。')
            if len(product) > 1:
                checks.append('核各支路分配自由度与净采出，确认是否已有流量控制。')
        elif symbol in ('PUMP', 'LIQUID_TURBINE'):
            turbine = symbol == 'LIQUID_TURBINE'
            if len(feed) == len(product) == 1:
                pin, ui = reading(results, feed[0], 'pressure')
                pout, uo = reading(results, product[0], 'pressure')
                if ui and ui == uo and pin is not None and pout is not None:
                    checks.append(f'保存压力 {feed[0]} {pin:g} → {product[0]} {pout:g} {ui}')
                    if pout <= pin and not turbine:
                        state = '压升非正，先核机型'
                        checks.append('核降压回收、旁通及实际机型，暂缓套用增压泵阀组。')
                        turbine = True
                else:
                    checks.append('缺少可直接比较的同单位进出口压力，核泵或降压回收设备。')
            if turbine:
                tap('PI', '机组进口', '核入口状态', 'in')
                tap('PI', '机组出口', '核压降与闪蒸', 'out')
                checks.append('若为透平，核转速、超速保护、允许含气量与可分配压头。')
            else:
                tap('PI', '近吸入口，若有过滤器则在其后', '判别入口供液不足', 'in')
                tap('PI', '近排出口，止回及调节元件之前', '核泵压升与下游阻力', 'out')
                checks.append('核最小连续流量、气蚀余量及驱动保护。调流先确认下游阀或调速权限。')
        elif symbol == 'COMPRESSOR':
            for side, loc in [('in','吸气口'),('out','排气口，后冷器前')]:
                tap('PI', loc, '核吸排压力与压比', side)
                tap('TI' if side == 'in' else 'TT', loc, '复核吸气状态或排气温升', side)
            checks.append('核入口带液、排温及机组监测。离心机防喘振另核性能图和回流路径。')
        elif symbol in ('HEATX','SHELL_TUBE','HEATER','COOLER'):
            for side, prefix, keys in [('in','进口',('FHOT','FCOLD')),('out','出口',('HOT-SID','COLD-SID'))]:
                for sid in ports[side]:
                    labels = [name for key,name in zip(keys,('热侧','冷侧')) if settings.get(key) == sid]
                    tap('TI', ''.join(labels) + prefix, '核热负荷和端差，先查共用测点', side, [sid])
            checks.append('先核冷热侧、相变与公用工程。终温可调且有独立执行器时评估 TT → TIC → 介质阀。')
            for sid in product:
                vf, unit = reading(results, sid, 'vapor_fraction')
                if vf is None or unit not in ('', '1', 'frac', 'fraction') or not 0 <= vf <= 1:
                    checks.append(f'{sid} 汽相分率待核，不能由模块名称推断相态。')
                elif 0 < vf < 1:
                    checks.append(f'{sid} 保存汽相分率 {vf:.6g}，核两相及温度灵敏度，必要时改评介质流量控制。')
        elif symbol in ('COLUMN','TRAY_COLUMN','PACKED_COLUMN'):
            tap('PT','塔顶气相','核塔压与冷凝或背压调节')
            tap('PI','塔下部','对照塔顶压力，差压测量需两端取点')
            tap('TT','候选灵敏区','根据组成与温度剖面选位置')
            tap('LT','塔底有效持液区','核净液库存与再沸器连通')
            for key, label, duty in [('CONDENSER','冷凝','冷凝量、回流罐液位、回流和净采'),
                                     ('REBOILER','再沸','热源、返塔和净出料室液位')]:
                mode = settings.get(key,'待核')
                checks.append(f'{label}配置 {mode}，核{duty}。按实物展开附机，核外接或共享设备。')
        elif symbol in ('TUBULAR','REACTOR','AGITATED'):
            tap('TI','混合进料或反应物入口','核进料热状态','in')
            tap('TI','反应物流出口','核反应温升','out')
            if symbol == 'TUBULAR':
                tap('PI','反应器进口','对照出口压力','in')
                tap('PI','反应器出口','核阻力变化','out')
                tap('TT','反应区轴向多点','跟踪温度分布，数量据热点分析')
            elif symbol == 'AGITATED':
                tap('TT','有效混合液相','核温度调节与测温插深')
                tap('PT','有气相空间时取顶部','核压力变化')
                tap('LT','实际持液区','核釜间溢流或泵送方式')
                tap('SI','实际搅拌轴','复核转速反馈')
                tap('FSL','有冷媒时，阀后夹套或盘管入口前','核失冷检测需求')
            else:
                checks.append('先辨别实物、分解脱气或计算反应，再决定本体测量。')
            checks.append('核反应区实物边界、有效进料配比与热移除。另评失冷、断料等保护，勿从稳态指定动作。')
        elif symbol in ('FLASH','HORIZONTAL_DRUM','VERTICAL_DRUM','DECANTER'):
            tap('LT','总液位有效量程','核出料库存')
            if symbol == 'DECANTER':
                tap('LT','两液相界面','界位与总液位分开，核轻重相出口和乳化')
            else:
                tap('PT','有效气相空间','核背压及气体去向')
            checks.append('按相态、净采出和受液端压力选执行器。' + str(block.get('flash_outlet_roles') or '出口角色待核'))
            for sid in product:
                for pump in pump_at_end(model, sid):
                    after = [x['stream'] for x in model['blocks'][pump]['out'] if material(streams[x['stream']])]
                    checks.append(f'{sid} 进入 {pump}，先核吸入条件，液控候选移至泵后 {"/".join(after) or "待核"}，检查跨页与压差。')
        elif symbol in ('MEMBRANE_ASSEMBLY','FILTER','CYCLONE','VALVE','CONTROL_VALVE','CHECK_VALVE','ISOLATION_VALVE'):
            tap('PI','上游','核入口压力','in')
            tap('PI','下游各支路','核压力变化','out')
            if symbol == 'MEMBRANE_ASSEMBLY':
                tap('AI','按分离目标选择出口','核产品或尾气组成','out')
                checks.append('核渗透方向、允许跨膜压差和露点。')
            elif 'VALVE' in symbol:
                checks.append('核既有阀用途、驱动与闪蒸，避免重复配阀。')
            else:
                checks.append('核堵塞和差压监测，先确认两端取点。')
        else:
            checks.append('按实际构型核物料、能量及库存变化，补充测点或记录豁免依据。')
        if block.get('symbol_conflict'):
            state = '设备符号依据冲突，暂缓落图'
        records.append(dict(tag=tag, section=block.get('section'), symbol=symbol, duty=block.get('duty'),
                            ports=ports, status=state, candidates=points, related_loops=related,
                            checks=list(dict.fromkeys(checks))))
    return records


def write_review(path, records):
    def safe(value):
        text = str(value)
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text

    with path.open('w', encoding='utf-8-sig', newline='') as fp:
        writer = csv.writer(fp)
        writer.writerow(['工段','模型块','符号','职责','入口','出口','状态','候选测点及依据','关联计划回路','待核条件'])
        for rec in records:
            labels = [' '.join([p['function'], p.get('stream',rec['tag']), p['location'], p['purpose']])
                      for p in rec['candidates']]
            writer.writerow(map(safe, [rec['section'],rec['tag'],rec['symbol'],rec['duty'],
                            '、'.join(rec['ports']['in']),'、'.join(rec['ports']['out']),rec['status'],
                            '｜'.join(labels),'、'.join(rec['related_loops']),'｜'.join(rec['checks'])]))
