"""Prepare traceable control loop proposals and check reviewed loop bindings."""

from process import material, require_keys
from instrument_review import pump_at_end


FUNCTIONS = {'F': '流量', 'P': '压力', 'T': '温度', 'L': '液位', 'A': '成分'}
VALVES = {'VALVE','CONTROL_VALVE','ISOLATION_VALVE','CHECK_VALVE'}


def control_plan(model, review):
    loops, missing = [], []
    blocks, streams = model['blocks'], model['streams']
    pending_loops = {entry['subject'] for entry in model.get('review_conflicts', [])
                     if entry['domain'] == 'control' and 'decision' not in entry}
    for tag, block in blocks.items():
        outlets = [end['stream'] for end in block['out'] if material(streams[end['stream']])]
        flash_roles = block.get('flash_outlet_roles',{})
        if block.get('symbol_conflict'):
            missing.append(f'{tag}：设备符号依据尚有冲突，暂缓自动配回路。')
            continue
        if block['type'] == 'FLASH2' and len(outlets) == 2 and set(flash_roles) != {'VAPOR','LIQUID'}:
            missing.append(f'{tag}：先用 Aspen 出口相态或项目资料确认气相、液相，再决定压力与液位操纵点。')
        if block['type'] == 'FLASH2' and len(outlets) == 2 and set(flash_roles) == {'VAPOR','LIQUID'}:
            if set(flash_roles.values()) != set(outlets):
                missing.append(f'{tag}：气液角色与实际物料出口不一致，暂缓配阀。')
                continue
            for letter, sid, sense, objective, mechanism in [
                ('P', flash_roles['VAPOR'], 'vapor_space', '维持罐内气相压力',
                 '测点在气相空间。压差和去向允许时，增加排气通常减小气相积累并降压'),
                ('L', flash_roles['LIQUID'], 'liquid_inventory', '维持罐内液体库存',
                 '测点反映罐内液体库存。其他变量近似不变时，增加净排液通常使液位下降'),
            ]:
                stream = streams[sid]
                if letter == 'L' and pump_at_end(model, sid):
                    missing.append(f'{tag} / {sid}：排液直达泵，暂缓自动配吸入阀。核实机型与泵出口操纵点后再指定回路。')
                    continue
                if (stream['boundary'] in {'UNCONNECTED','MULTI_ENDPOINT'} or
                        any(blocks[end['block']]['symbol'] in VALVES
                            for end in stream['to'])):
                    missing.append(f'{tag} / {sid}：需核实端点或绑定已有阀块后确定 {FUNCTIONS[letter]}回路。')
                    continue
                loops.append({'id': f'{letter}-{tag}', 'variable': letter, 'sensor': {'equipment': tag, 'tap': sense},
                              'actuator_stream': sid, 'status': 'proposed', 'objective': objective,
                              'evidence': streams[sid].get('phase_evidence','FLASH2 原生出口与流股命名相符，角色待工艺确认'),
                              'mechanism': mechanism,
                              'prerequisites':'核实液相或气相实际形成、下游压力与去向、阀的调节余量和物理取点',
                              'signal': '未指定', 'fail_action': '未指定'})
        if block['symbol'] in {'COLUMN','PACKED_COLUMN','TRAY_COLUMN'}:
            missing.append(f'{tag}：核塔顶压力、回流罐与塔釜库存、回流及再沸量；根据外部回路和操作目标选控制配对。')
        if block['symbol'] == 'HEATER':
            missing.append(f'{tag}：核产品温度测点和可操纵公用工程支路；单个 Aspen 热负荷不能定位控制阀。')
        if block['symbol'] in {'HEATX', 'SHELL_TUBE', 'AGITATED', 'REACTOR', 'TUBULAR', 'PUMP', 'COMPRESSOR',
                               'DECANTER', 'HORIZONTAL_DRUM', 'MEMBRANE_ASSEMBLY'}:
            missing.append(f'{tag}：按设备职责核对所需的测量、操纵点和保护功能。')

    proposed_by_id = {loop['id']: loop for loop in loops}
    chosen = review.get('loops')
    if chosen is not None and not isinstance(chosen, list):
        raise ValueError('loops 必须是数组')
    if chosen is not None:
        loops = [({**proposed_by_id.get(entry['id'], {}), **entry}) for entry in chosen]
    loop_ids, valve_streams = set(), set()
    for loop in loops:
        require_keys(loop, {'id', 'variable', 'sensor', 'actuator_stream', 'status', 'objective', 'evidence',
                            'signal', 'fail_action', 'mechanism', 'prerequisites'}, '控制回路')
        required = {'id','variable','sensor','actuator_stream','status','objective','evidence'}
        if not required <= set(loop):
            raise ValueError(f'{loop.get("id", "未命名回路")} 缺少回路字段: {", ".join(sorted(required-set(loop)))}')
        name, sid, sensor = loop['id'], loop['actuator_stream'], loop['sensor']
        if not name or name in loop_ids:
            raise ValueError(f'控制回路位号重复或为空: {name}')
        loop_ids.add(name)
        if sid in valve_streams:
            raise ValueError(f'{sid} 出现多个独立操纵回路，先定义串级、选择或分程关系')
        valve_streams.add(sid)
        if loop['variable'] not in FUNCTIONS or loop['status'] not in {'proposed', 'reviewed'}:
            raise ValueError(f'{name} 的测量变量或审阅状态无效')
        if not loop.get('objective') or not loop.get('evidence'):
            raise ValueError(f'{name} 需要控制目标与证据')
        require_keys(loop['sensor'], {'equipment', 'tap', 'stream'}, f'{name} 的测点')
        if ('stream' in sensor) == ('equipment' in sensor):
            raise ValueError(f'{name} 需要指定一个设备或流股测点')
        if 'equipment' in sensor:
            if sensor['equipment'] not in blocks or sensor.get('tap') not in {'vapor_space', 'liquid_inventory', 'side'}:
                raise ValueError(f'{name} 的设备或接管位置无效')
            area = blocks[sensor['equipment']]['section']
        else:
            origin = streams.get(sensor['stream'])
            if not origin or not material(origin) or origin['boundary'] in {'UNCONNECTED', 'MULTI_ENDPOINT'}:
                raise ValueError(f'{name} 的测量流股无有效端点')
            area = (origin['interface'][0] or origin['interface'][1])[0]
        stream = streams.get(sid)
        if not stream or not material(stream) or stream['boundary'] in {'UNCONNECTED', 'MULTI_ENDPOINT'}:
            raise ValueError(f'{name} 的操纵流股无有效端点')
        if any(blocks[end['block']]['symbol'] in VALVES for end in stream['from'] + stream['to']):
            raise ValueError(f'{name} 的操纵流股相邻已有阀块，应核对并手动绑定该执行器')
        if loop['variable'] == 'L' and pump_at_end(model, sid):
            missing.append(f'{name} / {sid}：指定液控阀位于泵前，需复核吸入压力与可替代操纵点。')
        if area not in stream['interface'][0] + stream['interface'][1]:
            raise ValueError(f'{name} 跨图页，需定义跨页信号和执行器位置')
        loop['section'] = area
        loop['signal'] = loop.get('signal', '未指定')
        loop['fail_action'] = loop.get('fail_action', '未指定')
        if name in pending_loops:
            loop['pending_conflict'] = True
            missing.append(f'{name}：控制依据存在未结冲突，保留回路记录待核。')
    return loops, missing
