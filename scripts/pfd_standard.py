"""Editable PFD inline stream symbols and verification after CAD reopen."""

from math import isclose
from ezdxf.enums import TextEntityAlignment as Align

APPID = 'ASPEN_PFD'
DIAMOND_HALF_WIDTH = 8.0
DIAMOND_HALF_HEIGHT = 6.5
STATE_FIELDS = (
    ('°C', 'temperature', 'C', '.2f'),
    ('bar', 'pressure', 'bar', '.2f'),
    ('kg/h', 'mass_flow', 'kg/hr', '.2f'),
)
STATE_WIDTH = 34
STATE_OFFSET = 21
STATE_ROW_HEIGHT = 6



def stamp(entity, role, key):
    doc = entity.doc
    if APPID not in doc.appids:
        doc.appids.new(APPID)
    entity.set_xdata(APPID, [(1000, role), (1000, key)])
    return entity


def status_rows(saved_stream):
    for caption, key, unit, fmt in STATE_FIELDS:
        item = saved_stream.get(key, {})
        if item.get('status') == 'READ' and item.get('unit') == unit:
            value = format(item['value'], fmt)
        else:
            value = '待核'
        yield caption, value


def add_inline_stream_mark(sheet, key, center, saved_stream, *, style, identity=None):
    """Place editable number, yellow diamond and three-row state box over a prepared gap."""
    identity = identity or key
    x, y = center
    a, b = DIAMOND_HALF_WIDTH, DIAMOND_HALF_HEIGHT
    points = [(x-a,y),(x,y+b),(x+a,y),(x,y-b)]
    diamond = sheet.add_lwpolyline(points,close=True,dxfattribs={'layer':'STREAM_MARK','color':2})
    stamp(diamond, 'stream-mark', identity)
    number = sheet.add_text(key, dxfattribs={'style':style,'height':3.1,'layer':'STREAM_MARK','color':7})
    number.set_placement(center, align=Align.MIDDLE_CENTER)
    stamp(number, 'stream-label', identity)
    layer = 'STREAM_INFO'
    left, right = x, x+STATE_WIDTH
    separator = x+12
    base = y + STATE_OFFSET
    row_height = STATE_ROW_HEIGHT
    rows = tuple(status_rows(saved_stream))
    top = base + len(rows)*row_height
    entities = [
        sheet.add_lwpolyline([(left,base),(right,base),(right,top),(left,top)],close=True,dxfattribs={'layer':layer}),
        sheet.add_line((separator,base),(separator,top),dxfattribs={'layer':layer}),
        sheet.add_line((x,y+b),(x,base),dxfattribs={'layer':layer}),
    ]
    for index,(caption,value) in enumerate(rows):
        height = top - (index+.5)*row_height
        if index:
            yy = top-index*row_height
            entities.append(sheet.add_line((left,yy),(right,yy),dxfattribs={'layer':layer}))
        for text, at in [(caption,((left+separator)/2,height)),(value,((separator+right)/2,height))]:
            entity = sheet.add_text(text,dxfattribs={'style':style,'height':2.75,'layer':layer})
            entities.append(entity.set_placement(at, align=Align.MIDDLE_CENTER))
    for entity in entities:
        stamp(entity, 'stream-state', identity)


def stream_symbol_gaps(center, route):
    """Return segment index and flow-ordered diamond tips for a horizontal pipe run."""
    x, y = center
    a = DIAMOND_HALF_WIDTH
    options = [(i, start, end) for i,(start,end) in enumerate(zip(route,route[1:]))
               if start[1] == end[1] == y and min(start[0],end[0])+a < x < max(start[0],end[0])-a]
    if len(options) != 1:
        raise ValueError(f'物流号需位于有足够净长的水平管段 {center}')
    index, start, end = options[0]
    limits = (x-a,x+a) if start[0] < end[0] else (x+a,x-a)
    return index, ((limits[0],y),(limits[1],y))


def verify_inline_stream_mark(key, diamond, number, states, pipe_segments, expected_rows):
    """Check native CAD geometry, pipe interruption, tag color and stored state values."""
    tol = 1e-5
    x, y, _ = number.dxf.align_point
    a, b = DIAMOND_HALF_WIDTH, DIAMOND_HALF_HEIGHT
    actual = list(diamond.get_points('xy'))
    tips = [(x-a,y),(x+a,y)]
    expected = [tips[0],(x,y+b),tips[1],(x,y-b)]
    match = lambda p,q: all(isclose(u,v,abs_tol=tol,rel_tol=0) for u,v in zip(p,q))
    expected_rows = tuple(expected_rows)
    state_text = [e for e in states if e.dxftype() == 'TEXT']
    state_boxes = [e for e in states if e.dxftype() == 'LWPOLYLINE']
    state_values_ok = len(state_text) == 2*len(expected_rows)
    for i, row in enumerate(expected_rows):
        yy = y + STATE_OFFSET + (len(expected_rows)-i-.5)*STATE_ROW_HEIGHT
        cells = sorted((e for e in state_text if abs(e.dxf.align_point.y-yy)<=tol),
                       key=lambda e:e.dxf.align_point.x)
        state_values_ok &= tuple(e.dxf.text for e in cells) == row
    state_position_ok = (len(state_boxes) == 1
                         and all(v[1] > y+b for v in state_boxes[0].get_points('xy'))
                         and all(e.dxf.align_point.y > y+b for e in state_text))
    leader_ok = any(e.dxftype()=='LINE' and ((match(e.dxf.start,(x,y+b)) and match(e.dxf.end,(x,y+STATE_OFFSET)))
                    or (match(e.dxf.end,(x,y+b)) and match(e.dxf.start,(x,y+STATE_OFFSET)))) for e in states)
    state_position_ok &= leader_ok and any(
        match(p,(x,y+STATE_OFFSET)) for box in state_boxes for p in box.get_points('xy'))
    if (diamond.dxf.color != 2 or number.dxf.color != 7 or number.dxf.text != key
            or not diamond.closed or len(actual) != len(expected)
            or any(not match(p,q) for p,q in zip(actual,expected))
            or not state_values_ok or not state_position_ok):
        raise ValueError(f'{key} 的黄色随线物流号或上方状态框不符合标准')
    for tip, outward in zip(tips,(-1,1)):
        connected = any(match(tip,point) and isclose(other[1],y,abs_tol=tol,rel_tol=0)
                        and (other[0]-tip[0])*outward > tol
                        for p,q in pipe_segments for point,other in ((p,q),(q,p)))
        if not connected:
            raise ValueError(f'{key} 管端没有水平接到物流菱形尖端 {tip}')
    for p,q in pipe_segments:
        if match((p[1],q[1]),(y,y)):
            left, right = sorted((p[0],q[0]))
            if min(right,x+a) - max(left,x-a) > tol:
                raise ValueError(f'{key} 的管线穿过了物流号')

