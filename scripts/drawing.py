"""Build a schematic CAD model from process topology using editable DXF entities."""

from collections import Counter, defaultdict
from heapq import heappop, heappush
from itertools import count
import math

import ezdxf
from ezdxf.enums import TextEntityAlignment as Align
from cad_layer_standard import PIPE_ROLES
from reference_geometry import geometry, reference_base, select_block


LAYERS = {'FRAME': 8, 'EQUIP': 7, 'PIPE': 7, 'ENERGY': 162, 'SIGNAL': 140,
          'CONTROL': 140, 'PROPOSED': 32, 'ANNOTATION': 7, 'REVIEW': 32, 'OFFPAGE': 152}
DIRECTIONS = ((2, 0), (-2, 0), (0, 2), (0, -2))


def point(a, b, scale=1):
    return (a[0] + scale*b[0], a[1] + scale*b[1])


def distance(a, b):
    return abs(a[0]-b[0]) + abs(a[1]-b[1])


def compact(path):
    out = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:]):
        if distance(a,b) + distance(b,c) == distance(a,c) and (a[0] == b[0] == c[0] or a[1] == b[1] == c[1]):
            continue
        out.append(b)
    if path[-1] != out[-1]:
        out.append(path[-1])
    return out


def inside(pos, bounds):
    x, y = pos
    return bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]


def overlaps(a,b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def place_label(diagram, text, candidates, obstacles, height, align, *, role=None):
    width = sum(0.67 if ord(char) < 128 else 1 for char in text)*height
    for x,y in candidates:
        left = x-width if align == Align.MIDDLE_RIGHT else x-width/2
        box = (left-0.5,y-height*0.55,left+width+0.5,y+height*0.55)
        if not any(overlaps(box,other) for other in obstacles):
            diagram.label(text,(x,y),height,align=align,role=role)
            obstacles.append(box)
            return True
    return False


def unit(difference):
    return tuple((value > 0) - (value < 0) for value in difference)


def segment_grid(a, b):
    if a[0] != b[0] and a[1] != b[1]:
        raise ValueError(f'CAD 管段需要水平或垂直: {a}, {b}')
    step = unit((b[0]-a[0], b[1]-a[1]))
    return [point(a, step, i) for i in range(0, distance(a, b)+1, 2)]


class Router:
    def __init__(self, area, obstacles):
        self.area = area
        self.obstacles = obstacles
        self.nodes = set()
        self.edges = set()

    def reserve(self, path):
        for a, b in zip(path, path[1:]):
            vertices = segment_grid(a, b)
            self.edges.update(frozenset((p, q)) for p, q in zip(vertices, vertices[1:]))
            self.nodes.update(vertices)

    def route(self, start, finish):
        if start == finish:
            return [start]
        order = count()
        origin = (start, None)
        parent, cost = {}, {origin: 0}
        agenda = [(distance(start, finish), next(order), 0, origin)]
        while agenda:
            _, _, elapsed, state = heappop(agenda)
            if elapsed != cost[state]:
                continue
            p, previous = state
            if p == finish:
                path = [p]
                while state in parent:
                    state = parent[state]
                    path.append(state[0])
                return compact(path[::-1])
            for delta in DIRECTIONS:
                q = point(p, delta)
                if not inside(q, self.area) or (q != finish and any(inside(q, box) for box in self.obstacles)):
                    continue
                if frozenset((p, q)) in self.edges:
                    continue
                turns = 0 if previous in (None, delta) else 7
                candidate = elapsed + 2 + turns + (20 if q in self.nodes else 0)
                next_state = (q, delta)
                if candidate < cost.get(next_state, math.inf):
                    parent[next_state], cost[next_state] = state, candidate
                    heappush(agenda, (candidate+distance(q, finish), next(order), candidate, next_state))
        return None


class Diagram:
    def __init__(self, library, title):
        self.library = library['symbols']
        self.reference = library['reference']
        self.source_blocks = library['reference_doc'].blocks
        self.doc = ezdxf.new('R2018')
        self.sheet = self.doc.modelspace()
        self.title = title
        self.standard_roles = {}
        self.doc.units = 4
        self.doc.styles.new('PROCESS_CN', dxfattribs={'font': 'simhei.ttf'})
        self.doc.layers.new('REF_INTERNAL', dxfattribs={'color': 5, 'lineweight': 18})
        self.doc.layers.new('PFD_VALVE', dxfattribs={'color': 3, 'lineweight': 18})
        self.doc.linetypes.new('SCHEMATIC_SIGNAL', dxfattribs={'description': 'Schematic signal',
                                                               'pattern': [3.2, 2.2, -1.0]})
        for layer, color in LAYERS.items():
            self.doc.layers.new(layer, dxfattribs={'color': color, 'lineweight': 50 if layer == 'PIPE' else 18})
        for layer in PIPE_ROLES.values():
            if layer not in self.doc.layers:
                self.doc.layers.new(layer, dxfattribs={'color': LAYERS['PIPE'], 'lineweight': 40})
        self.doc.layers.get('SIGNAL').dxf.linetype = 'SCHEMATIC_SIGNAL'
        self.doc.layers.get('ENERGY').dxf.linetype = 'SCHEMATIC_SIGNAL'

    def label(self, content, at, height=2.8, layer='ANNOTATION', align=Align.MIDDLE_CENTER, *, role=None):
        entity = self.sheet.add_text(str(content), dxfattribs={'height': height, 'layer': layer,
                                                              'style': 'PROCESS_CN'}).set_placement(at, align=align)
        if role:
            self.standard_roles[entity.dxf.handle] = role

    def path(self, points, layer='PIPE'):
        if len(points) > 1:
            self.sheet.add_lwpolyline(points, dxfattribs={'layer': layer})

    def arrow(self, tip, vector, layer='PIPE'):
        self.insert('FLOW_ARROW',tip,layer,math.degrees(math.atan2(vector[1],vector[0])))

    def insert(self, symbol, at, layer='EQUIP', rotation=0):
        name = self.reference[reference_base(symbol)]['cad_block']
        if name not in self.doc.blocks:
            block = self.doc.blocks.new(name)
            for entity in self.source_blocks[name]:
                block.add_entity(entity.copy())
        self.sheet.add_blockref(name, at, dxfattribs={'layer': layer, 'rotation': rotation})

    def frame(self, area, key, subtitle, footer):
        x, y, u, v = area
        x, y, u, v = x-9, y-18, u+9, v+29
        self.path([(x,y),(u,y),(u,v),(x,v),(x,y)], 'FRAME')
        self.path([(x,v-21),(u,v-21)], 'FRAME')
        self.path([(x,y+12),(u,y+12)], 'FRAME')
        self.label(self.title, (x+5,v-7), 4.6, align=Align.MIDDLE_LEFT, role='TITLE')
        self.label(subtitle, (x+5,v-15), 2.8, 'REVIEW', Align.MIDDLE_LEFT, role='TITLE')
        self.label(key, (u-5,v-7), 3.8, align=Align.MIDDLE_RIGHT, role='TITLE')
        self.label(footer, (x+5,y+6), 2.7, align=Align.MIDDLE_LEFT)
        self.viewport = ((x+u)/2, (y+v)/2, v-y+10)
        self.doc.set_modelspace_vport(self.viewport[2], center=self.viewport[:2])


def arrange(blocks):
    rows = defaultdict(list)
    ranks = {rank: index for index, rank in enumerate(sorted({b['rank'] for b in blocks.values()}))}
    for tag, block in blocks.items():
        rows[ranks[block['rank']]].append(tag)
    result = {}
    for column, tags in rows.items():
        for index, tag in enumerate(tags):
            pos = tuple(blocks[tag].get('position', [column*94, (len(tags)-1-index*2)*34]))
            if any(value % 2 for value in pos):
                raise ValueError(f'{tag} 的 CAD 坐标需要落在 2 mm 布置网格')
            result[tag] = tuple(int(value) for value in pos)
    return result


def assign_ports(block, symbol, side, streams):
    items = block[side]
    ports = symbol[side]
    port_roles = block['port_roles']
    if block['symbol'] in {'HEATX', 'SHELL_TUBE'}:
        order = {'FCOLD': 0, 'FHOT': 1, 'COLD-SID': 0, 'HOT-SID': 1}
        items = sorted(items, key=lambda item: order.get(port_roles.get(item['stream']), 2))
    column = block['symbol'] in {'COLUMN','PACKED_COLUMN','TRAY_COLUMN'}
    flash_roles = block.get('flash_outlet_roles',{}) if side=='out' else {}
    if flash_roles:
        flash_order = {sid:index for index,role in enumerate(('VAPOR','LIQUID')) if (sid:=flash_roles.get(role))}
        items = sorted(items,key=lambda item:flash_order.get(item['stream'],2))
    if column and side == 'out':
        def order(item):
            flag = port_roles.get(item['stream'], '')
            stages = block['settings'].get('NSTAGE')
            if flag.startswith('STAGE-1-'):
                return 0
            if stages and flag.startswith(f'STAGE-{stages}-'):
                return 1
            return 2
        items = sorted(items, key=order)
    material_ports = [p for p in items if streams[p['stream']]['kind'] not in {'HEAT', 'WORK', 'SIGNAL', 'INFORMATION'}]
    extra = [p for p in items if p not in material_ports]
    if len(material_ports)>len(ports) and ports and len(ports)==1:
        ports = []
    if block['type']=='FLASH2' and side=='out' and set(flash_roles)!={'VAPOR','LIQUID'}:
        ports = []
    assigned = {}
    used = set()
    for index, entry in enumerate(material_ports + extra):
        preferred = index
        if flash_roles and entry['stream'] in flash_order:
            preferred = flash_order[entry['stream']]
        if column and side == 'out' and port_roles.get(entry['stream']):
            preferred = order(entry)
        available_ports = [ports[i] for i in dict.fromkeys([preferred,*range(len(ports))]) if i < len(ports)
                           and tuple(ports[i]) not in used]
        schematic = not available_ports or index >= len(material_ports)
        if not schematic:
            port = tuple(available_ports[0])
        else:
            x, y, u, v = symbol['bounds']
            x = x-4 if side == 'in' else u+4
            sign = -1 if side == 'in' else 1
            position = next((n for n in range(y+2, v, 2) if (x, n, sign, 0) not in used
                             and (x, n, sign, 0) not in list(map(tuple, ports))), None)
            if position is None:
                raise ValueError(f'{block["id"]} 的 {side} 端口超出初版图块容量，需补图块或审阅布置')
            port = (x, position, sign, 0)
        used.add(port)
        assigned[entry['stream']] = (port, schematic)
    return assigned


def pipe_layer(stream):
    if stream['kind'] in {'HEAT', 'WORK'}:
        return 'ENERGY'
    if stream['kind'] in {'SIGNAL', 'INFORMATION'}:
        return 'SIGNAL'
    return PIPE_ROLES.get(stream.get('cad_layer_role'), 'PIPE')


def horizontal(path, minimum):
    return sorted(((a, b) for a, b in zip(path, path[1:]) if a[1] == b[1] and distance(a,b) >= minimum),
                  key=lambda pair: distance(*pair), reverse=True)


def midpoint(a, b):
    return tuple(2*round((p+q)/4) for p, q in zip(a,b))


def stub(p, outward):
    tip = point(p,outward,8)
    q = tuple(2*round(c/2) for c in tip)
    turn = (q[0],p[1]) if outward[0] else (p[0],q[1])
    return [p,turn,q]


def put_loop(diagram, loop, routes, positions, geometries, router):
    sid, sensor = loop['actuator_stream'], loop['sensor']
    path = routes.get(sid, [])
    segments = horizontal(path, 24)
    if not segments:
        return None, '没有足够长的直管段放置控制阀'
    a,b = segments[0]
    valve = midpoint(a,b)
    if 'equipment' in sensor:
        tag = sensor['equipment']
        if tag not in positions:
            return None, '设备测点与阀门分属图页'
        lo,hi = sorted((a[0],b[0]))
        reach = hi if valve[0]>=positions[tag][0] else lo
        favored = 2*round((valve[0] + (reach-valve[0])*0.48)/2)
        valve = (max(2*math.ceil((lo+8)/2),min(2*math.floor((hi-8)/2),favored)),valve[1])
        symbol = geometries[tag]
        if 'actual_bounds' not in symbol:
            return None, '设备构型待确认，保留测点安排'
        _, low, right, high = symbol['actual_bounds']
        y = (high//4)*2 if sensor['tap'] == 'vapor_space' else (low//4)*2 if sensor['tap'] == 'liquid_inventory' else 0
        tap = point(positions[tag], (right,y))
        tx = tuple(2*round(value/2) for value in point(tap,(12,0)))
        start = point(tx,(-4,0))
        pickup = [tap,start]
    else:
        measure = horizontal(routes.get(sensor['stream'], []), 20)
        if not measure:
            return None, '测量流股缺少可布点的直管段'
        tap = midpoint(*measure[0])
        if sensor['stream'] == sid and distance(tap,valve) < 8:
            tap = point(valve,(1,0), -10 if a[0]<b[0] else 10)
        tx = point(tap,(0,12))
        pickup = [tap,point(tx,(0,-4))]
    ck = point(valve,(0,20))
    ck_signal = point(ck,(-4,0))
    if ck[0]-tx[0]>=10:
        wire = router.route(point(tx,(4,0)),ck_signal)
    else:
        tx_signal = point(tx,(-4,0))
        waypoint = (min(tx_signal[0],ck_signal[0])-6,ck_signal[1])
        first_signal = router.route(tx_signal,waypoint)
        last_signal = router.route(waypoint,ck_signal)
        wire = compact(first_signal+last_signal[1:]) if first_signal and last_signal else None
    if not wire:
        return None, '仪表信号排线失败，需调整图块布置'
    router.reserve(wire)
    layer = 'PROPOSED' if loop['status'] == 'proposed' else 'CONTROL'
    diagram.path(pickup, 'CONTROL')
    diagram.insert('FIELD', tx, layer)
    diagram.insert('CONTROLLER', ck, layer)
    diagram.insert('CONTROL_VALVE', valve, layer)
    diagram.path(wire, 'SIGNAL')
    crown = diagram.reference['CONTROL_VALVE']['actual_bounds'][3]
    tail = [point(ck,(0,-4)), point(valve,(0,crown))]
    diagram.path(tail, 'SIGNAL')
    number = loop['drawing_number']
    variable = loop['variable']
    diagram.label(f'{variable}T', point(tx,(0,1.6)), 2.0, layer)
    diagram.label(number, point(tx,(0,-1.6)), 1.65, layer)
    diagram.label(f'{variable}IC', point(ck,(0,1.65)), 1.8, layer)
    diagram.label(number, point(ck,(0,-1.65)), 1.65, layer)
    diagram.label(f'{variable}V-{number}', point(valve,(0,-5)), 2.2, layer)
    halfwidth = diagram.reference['CONTROL_VALVE']['actual_bounds'][2]
    first, last = point(valve, unit((a[0]-b[0],0)), halfwidth), point(valve, unit((b[0]-a[0],0)), halfwidth)
    index = path.index(a)
    return (path[:index+1] + [first], [last] + path[index+1:]), None


def make_library(library):
    diagram = Diagram(library,'设备与仪表图例库 / CAD SYMBOLS')
    for index,(symbol,data) in enumerate(library['reference'].items()):
        x,y = (index%4)*78, -(index//4)*70
        diagram.insert(symbol,(x,y))
        diagram.label(data['label'],(x,y-30),2.9)
        diagram.label(f'{data["source"]} / {symbol}',(x,y-36),2.2)
    diagram.frame((-37,y-43,271,30),'LEG-REF','由用户参考 DWG 中的原始 CAD 实体提取',
                  '图块保留原图几何。管口和构型随当前项目核对。')
    return diagram
