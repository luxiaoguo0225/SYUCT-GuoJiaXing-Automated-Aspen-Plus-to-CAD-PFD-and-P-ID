"""Cross-check the drawing manifest and native inline symbols after DWG export."""
from collections import defaultdict

def check_links(links, pages, streams):
    """Rows are page, stream, in/out, remote page or boundary, remote equipment."""
    by_id=defaultdict(list)
    for page,key,side,peer,tag in links:
        if page not in pages or key not in streams or side not in ('入','出'):
            raise ValueError(f'Unknown page, stream or direction: {page} {key} {side}')
        by_id[key].append((page,side,peer,tag))
    for key,items in by_id.items():
        stream=streams[key]
        for page,side,peer,tag in items:
            end='from' if side=='入' else 'to'
            if peer=='界区':
                if stream[end] or len(items)!=1 or not stream['from' if end=='to' else 'to']:
                    raise ValueError(f'{key}: not a unique boundary')
            else:
                if (peer==page or peer not in pages or len(items)!=2 or
                    not any(p==peer and s!=side and r==page for p,s,r,_ in items) or
                    [e['block'] for e in stream[end]]!=[tag]):
                    raise ValueError(f'{key}: unpaired or wrong remote endpoint {page} {peer} {tag}')
    missing=[k for k,v in streams.items() if bool(v['from'])!=bool(v['to']) and k not in by_id]
    if missing:raise ValueError(f'Missing external streams: {missing}')
    return dict(boundaries=sum(len(items)==1 for items in by_id.values()),
                pairs=sum(len(items)==2 for items in by_id.values()))

def check_saved_marks(modelspace, expected, pipe_layer):
    """Expected maps the page-specific identity to (display number, saved scalar fields)."""
    from pfd_standard import verify_inline_stream_mark,status_rows,APPID
    found=defaultdict(lambda:defaultdict(list))
    pipes=[]
    for ent in modelspace:
        if ent.dxftype()=='LINE' and ent.dxf.layer==pipe_layer:
            pipes.append((tuple(ent.dxf.start)[:2],tuple(ent.dxf.end)[:2]))
        if ent.has_xdata(APPID):
            role,identity=[x.value for x in ent.get_xdata(APPID)[:2]]
            if role in ('stream-label','stream-mark','stream-state'):
                found[identity][role].append(ent)
    if not expected or set(found)!=set(expected):
        raise ValueError(f'Inline symbol identity mismatch: {set(found)^set(expected)}')
    for identity,(key,record) in expected.items():
        label,=found[identity]['stream-label']
        diamond,=found[identity]['stream-mark']
        verify_inline_stream_mark(key,diamond,label,found[identity]['stream-state'],
                                  pipes,status_rows(record))
    return len(found)


def check_instruments(entities, instruments, signals, stations, *, taps=(),
                      signal_layer='SIGNAL', lead_layer='INSTR', tolerance=1e-4):
    """Compare reopened entities to a separately recorded drawing manifest.

    See references/control-loops.md for units, coordinate system and field definitions.
    Pass only the entities on the reviewed sheets, excluding legends.
    """
    from math import dist, isfinite

    if not isfinite(tolerance) or tolerance <= 0:
        raise ValueError('Invalid CAD tolerance')

    def xy(p):
        a, b = float(p[0]), float(p[1])
        if not isfinite(a) or not isfinite(b):
            raise ValueError('Non-finite CAD coordinates')
        return a, b

    def close(p, q):
        return dist(p, q) <= tolerance

    def match(pool, test, label):
        hits = [j for j, obj in enumerate(pool) if test(obj)]
        if len(hits) != 1:
            raise ValueError(f'{label}: expected one match, found {len(hits)}')
        return pool.pop(hits[0])

    inserts, lines, texts = defaultdict(list), defaultdict(list), defaultdict(list)
    for e in entities:
        d = e.dxf
        if e.dxftype() == 'INSERT':
            inserts[d.name].append(e)
        elif e.dxftype() == 'LINE':
            lines[d.layer].append((xy(d.start), xy(d.end)))
        elif e.dxftype() == 'TEXT':
            texts[d.text].append(xy(d.align_point if d.halign or d.valign else d.insert))

    instruments, signals, stations, taps = map(list, (instruments, signals, stations, taps))
    if not instruments:
        raise ValueError('Empty instrument manifest')
    ends = {layer: [p for pair in pairs for p in pair] for layer, pairs in lines.items()}
    signal_ends = ends.get(signal_layer, [])
    leads = ends.get(lead_layer, [])
    fields, used_blocks, radii = {}, set(), {}
    for item in instruments:
        tag, name = item['tag'], item['block']
        center, radius = xy(item['center']), float(item['radius'])
        if not tag or tag in fields or not isfinite(radius) or radius <= tolerance:
            raise ValueError(f'{tag}: invalid or duplicate tag or invalid radius')
        fields[tag] = center
        radii[tag] = radius
        used_blocks.add(name)
        match(inserts[name], lambda e: close(xy(e.dxf.insert), center), f'{tag} {name} {center}')
        labels = item['labels']
        if not labels or ''.join(str(t) for t, _ in labels) != tag:
            raise ValueError(f'{tag}: label parts do not spell tag')
        for text, point in labels:
            match(texts[str(text)], lambda p: close(p, xy(point)), f'{tag} text {text} at {point}')
        if not any(abs(dist(center, p)-radius) <= tolerance for p in leads + signal_ends):
            raise ValueError(f'{tag}: disconnected symbol at {center}')
    actual = list(lines[signal_layer])
    for start, end in signals:
        a, b = xy(start), xy(end)
        if close(a, b):
            raise ValueError(f'Degenerate signal at {a}')
        match(actual, lambda pair: any(close(p, a) and close(q, b)
                                       for p, q in (pair, pair[::-1])), f'Signal {a} to {b}')
    if actual:
        raise ValueError(f'Unexpected signal segments: {actual[:3]}')
    for item in stations:
        name, target = item['block'], xy(item['tip'])
        used_blocks.add(name)
        local = (*xy(item['local_tip']), 0)
        match(inserts[name], lambda e: close(xy(e.matrix44().transform(local)), target),
              f'{name} actuator {target}')
        if not any(close(target, p) for p in signal_ends):
            raise ValueError(f'{name}: disconnected actuator at {target}')
    for name in used_blocks:
        if inserts[name]:
            raise ValueError(f'{name}: {len(inserts[name])} undeclared inserts')
    for item in taps:
        tag, pt = item['tag'], xy(item['point'])
        if tag not in fields or not any(close(pt, p) for p in leads):
            raise ValueError(f'{tag}: missing tap lead at {pt}')
        if 'lead' in item:
            # Explicit ordered segments allow a documented gap across a root valve.
            pieces = [(xy(a), xy(b)) for a, b in item['lead']]
            if (not pieces or not close(pt, pieces[0][0])
                    or abs(dist(pieces[-1][1], fields[tag])-radii[tag]) > tolerance):
                raise ValueError(f'{tag}: lead does not end at its own instrument')
            for a, b in pieces:
                matches = [(c, d) for c, d in lines[lead_layer]
                           if (close(a, c) and close(b, d)) or (close(a, d) and close(b, c))]
                if len(matches) != 1:
                    raise ValueError(f'{tag}: missing or duplicate lead {a} to {b}')
        layer = item.get('layer')
        if layer and not any(close(pt, p) for p in ends.get(layer, [])):
            raise ValueError(f'{tag}: missing {layer} endpoint at {pt}')
    return dict(symbols=len(fields), signals=len(signals), stations=len(stations), taps=len(taps))


def check_equipment_coverage(blocks, drawn, register, *, mapping=None, omitted=None):
    """Reconcile one-to-many and many-to-one model/equipment identities before delivery.

    blocks: model block IDs. drawn: unique physical equipment tags.
    register: iterable of (tag, measurement or documented review decision).
    mapping: block ID -> list of equipment tags. omitted: block ID -> basis.
    Unspecified block IDs use identity mapping. Do not infer from tag prefixes.
    """
    mapping, omitted = mapping or {}, omitted or {}
    model = set(blocks)
    equipment = list(drawn)
    if not model or not equipment or len(set(equipment)) != len(equipment):
        raise ValueError('Empty inventory or duplicate equipment tags')
    unexpected = (set(mapping) | set(omitted)) - model
    if unexpected or set(mapping) & set(omitted):
        raise ValueError(f'Unknown or conflicting block decisions: {unexpected | (set(mapping) & set(omitted))}')
    linked = defaultdict(list)
    for key in sorted(model):
        if key in omitted:
            if not isinstance(omitted[key], str) or not omitted[key].strip():
                raise ValueError(f'{key}: missing omission basis')
            continue
        tags = mapping.get(key, [key])
        if not isinstance(tags, (tuple, list)) or not tags or len(set(tags)) != len(tags):
            raise ValueError(f'{key}: invalid equipment mapping')
        for tag in tags:
            linked[tag].append(key)
    if set(linked) != set(equipment):
        raise ValueError(f'Equipment inventory mismatch: {set(linked) ^ set(equipment)}')
    checked = set()
    for tag, decision in register:
        if tag in checked or not isinstance(decision, str) or not decision.strip():
            raise ValueError(f'{tag}: duplicate or empty instrument decision')
        checked.add(tag)
    if checked != set(equipment):
        raise ValueError(f'Unmatched instrument review: {checked ^ set(equipment)}')
    return dict(blocks=len(model), equipment=len(equipment), omitted=len(omitted),
                expanded=sum(len(tags) > 1 for tags in mapping.values()),
                merged=sum(len(keys) > 1 for keys in linked.values()))
