"""Read AutoCAD database records by handle, then index straight CAD strokes."""

from collections import Counter, defaultdict, deque
from hashlib import sha256
import json
from math import cos, hypot, sin
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory


# Evaluated by AutoCAD Core Console against an owned copy of the source DWG.
NATIVE_SCRIPT = r'''
(defun pdftab () (chr 9))
(defun pdfscalar (v / h)
  (cond ((eq (type v) 'REAL) (rtos v 2 12))
        ((eq (type v) 'INT) (itoa v))
        ((eq (type v) 'STR) (vl-string-translate (strcat (chr 9) (chr 10) (chr 13)) "   " v))
        ((eq (type v) 'ENAME) (if (setq h (cdr (assoc 5 (entget v)))) h ""))
        (T "")))
(defun pdfvalue (v / s a)
  (if (listp v)
      (progn (setq s "") (foreach a v (setq s (strcat s (if (= s "") "" ",") (pdfscalar a)))) s)
      (pdfscalar v)))
(defun pdfemit (label data / row p c v a s)
  (setq row label)
  (foreach p data
    (setq c (car p) v (cdr p))
    (cond ((= c -3)
           (foreach a v
             (setq row (strcat row (pdftab) "xapp=" (car a)))
             (foreach s (cdr a)
               (setq row (strcat row (pdftab) "xdata=" (car a) ":" (itoa (car s)) ":" (pdfvalue (cdr s)))))))
          ((or (member c '(0 1 2 3 5 6 7 8 48 49 50 51 62 66 67 70 71 73 74 90 100 102 210 330 340 350 360 370 410))
               (and (>= c 10) (<= c 18)) (and (>= c 38) (<= c 47)))
           (setq row (strcat row (pdftab) (itoa c) "=" (pdfvalue v))))))
  (write-line row pdfout))
(defun pdftable (table / item en)
  (setq item (tblnext table T))
  (while item
    (setq en (tblobjname table (cdr (assoc 2 item))))
    (pdfemit table (if en (entget en) item))
    (setq item (tblnext table))))
(defun pdfwalk (/ sel i e d item next child label dn dx pointer)
  (pdfemit "NOD" (entget (namedobjdict)))
  (pdftable "APPID") (pdftable "LAYER") (pdftable "LTYPE")
  (setq sel (ssget "_X") i 0)
  (if sel (repeat (sslength sel)
    (setq e (ssname sel i) d (entget e '("*")) i (+ i 1))
    (pdfemit "ENTITY" d)
    (if (and (member '(102 . "{ACAD_XDICTIONARY") d) (setq pointer (cdr (assoc 360 d))))
      (progn (setq dx (entget pointer))
             (pdfemit (strcat "EXTDICT:" (cdr (assoc 5 d))) dx)))
    (if (and (= (cdr (assoc 0 d)) "INSERT") (= (cdr (assoc 66 d)) 1))
        (progn (setq child (entnext e))
               (while (and child (= (cdr (assoc 0 (entget child))) "ATTRIB"))
                 (pdfemit (strcat "ATTRIB:" (cdr (assoc 5 d))) (entget child '("*")))
                 (setq child (entnext child)))))))
  (setq item (tblnext "BLOCK" T))
  (while item
    (pdfemit "BLOCK" item)
    (setq label (cdr (assoc 2 item)))
    (if (not (wcmatch (strcase label) "`*MODEL_SPACE*,`*PAPER_SPACE*"))
        (progn (setq next (cdr (assoc -2 item)))
               (while (and next (/= (cdr (assoc 0 (entget next))) "ENDBLK"))
                 (pdfemit (strcat "BLOCK-ENTITY:" label) (entget next '("*")))
                 (setq next (entnext next)))))
    (setq item (tblnext "BLOCK")))
  (pdfemit "COMPLETE" nil) (princ "CAD_NATIVE_READ_COMPLETE"))
(setq pdfout (open "native.tsv" "w" "utf8"))
(pdfwalk)
(close pdfout)
(princ)
_.QUIT
_Y
'''.lstrip()


def native_rows(path):
    with path.open(encoding='utf-8-sig') as raw:
        for line in raw:
            marker, *parts = line.rstrip('\r\n').split('\t')
            fields = defaultdict(list)
            for part in parts:
                key, separator, value = part.partition('=')
                if separator:
                    fields[key].append(value)
            yield marker, dict(fields)


def first(fields, key, default=''):
    return fields.get(key, [default])[0]


def inspect_native(dwg, out, console, run_console):
    """Keep object IDs, group codes and ownership from AutoCAD's open database."""
    source = dwg.resolve(strict=True)
    if source.suffix.lower() != '.dwg':
        raise ValueError('inspect-native-dwg 需要 DWG 原图')
    fingerprint = sha256(source.read_bytes()).hexdigest()
    objects, classes, layers, xdata, spaces = (Counter() for _ in range(5))
    table, linetypes, dictionary = {}, {}, []
    with TemporaryDirectory(prefix='aspen-cad-native-') as temporary:
        working = Path(temporary)
        copy = working/'source.dwg'
        shutil.copy2(source,copy)
        if sha256(copy.read_bytes()).hexdigest() != fingerprint:
            raise ValueError('源 DWG 在复制期间发生变化')
        output = run_console(console,working,copy.name,NATIVE_SCRIPT)
        raw = working/'native.tsv'
        if not raw.is_file():
            raise RuntimeError(f'AutoCAD 对象导出没有完成\n{output[-2500:]}')
        with (out/'native-objects.jsonl').open('w',encoding='utf-8') as index:
            for record, fields in native_rows(raw):
                objects[record.split(':',1)[0]] += 1
                if record == 'ENTITY':
                    classes[first(fields,'0')] += 1
                    layers[first(fields,'8')] += 1
                    spaces[first(fields,'410')] += 1
                    xdata.update(fields.get('xapp',[]))
                if record == 'LAYER':
                    table[first(fields,'2')] = {'linetype':first(fields,'6'),'color':first(fields,'62'),
                                                 'lineweight':first(fields,'370')}
                if record == 'LTYPE':
                    linetypes[first(fields,'2')] = {'pattern':fields.get('49',[]),'description':first(fields,'3')}
                if record == 'NOD':
                    dictionary = fields.get('3',[])
                index.write(json.dumps({'record':record,'codes':fields},ensure_ascii=False)+'\n')
        if not objects['ENTITY'] or objects['COMPLETE'] != 1:
            raise RuntimeError(f'AutoCAD 对象导出未到完成标记\n{output[-2500:]}')
    if sha256(source.read_bytes()).hexdigest() != fingerprint:
        raise ValueError('源 DWG 在读取期间发生变化')
    report = {'file':source.name,'sha256':fingerprint,'records':objects,'entities':classes,'spaces':spaces,
              'entity_layers':layers,'layer_properties':table,'linetypes':linetypes,'xdata_applications':xdata,
              'named_dictionary_keys':dictionary}
    (out/'native-inventory.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return report


def xy(value):
    return tuple(float(coord) for coord in value.split(',')[:2])


def insert_xy(fields, local_point, base_point=(0,0)):
    """Transform a point in a single planar block reference to sheet coordinates."""
    if first(fields,'0') != 'INSERT' or [float(v) for v in first(fields,'210','0,0,1').split(',')] != [0.,0.,1.]:
        raise ValueError('本转换限于平面 INSERT')
    if any(int(first(fields,code,'1')) > 1 for code in ('70','71')):
        raise ValueError('阵列 INSERT 需要逐实例展开')
    x,y = (float(first(fields,code,'1'))*(p-b) for code,p,b in zip(('41','42'),local_point,base_point))
    a,b = xy(first(fields,'10'))
    angle = float(first(fields,'50','0'))
    return (a+x*cos(angle)-y*sin(angle),b+x*sin(angle)+y*cos(angle))


def strokes(fields):
    """Straight XY equivalents, leaving bulged and non-planar curves unclassified."""
    kind = first(fields,'0')
    if kind == 'LINE':
        a,b = [tuple(map(float,first(fields,code).split(','))) for code in ('10','11')]
        return [(a[:2],b[:2])] if all(abs(p[2]) < 1e-9 for p in (a,b)) else []
    if kind != 'LWPOLYLINE' or float(first(fields,'38','0')) or any(float(v) for v in fields.get('42',[])):
        return []
    normal = first(fields,'210','0,0,1')
    if normal != '0,0,1' and [float(n) for n in normal.split(',')] != [0.,0.,1.]:
        return []
    points = [xy(v) for v in fields.get('10',[])]
    if points and int(first(fields,'70','0')) & 1:
        points.append(points[0])
    return list(zip(points,points[1:]))


def point_gap(a,b):
    return hypot(a[0]-b[0],a[1]-b[1])


def parallel_pipe_runs(segments, min_spacing, min_overlap, axis_tolerance=1e-6):
    """Find close aligned pipe segments on one page, in final drawing units.

    Each segment is (pipe_id, native_handle, start_xy, end_xy). The caller
    establishes pipe identities and works per page. Curves and diagonal lines
    need their own checks. A true crossing has no common parallel projection.
    """
    if min(min_spacing,min_overlap,axis_tolerance) <= 0 or min_overlap <= axis_tolerance:
        raise ValueError('间距、重合长度和轴向容差需要为正，重合长度须大于轴向容差')
    by_axis = [[],[]]
    for pipe,handle,a,b in segments:
        for axis in (0,1):
            other = 1-axis
            lo,hi = sorted((a[axis],b[axis]))
            if hi-lo >= min_overlap and abs(a[other]-b[other]) <= axis_tolerance:
                by_axis[axis].append((pipe,handle,lo,hi,(a[other]+b[other])/2))
    findings = []
    for axis,strokes_on_axis in enumerate(by_axis):
        for i,(pipe,handle,lo,hi,offset) in enumerate(strokes_on_axis):
            for other,other_handle,start,end,other_offset in strokes_on_axis[i+1:]:
                overlap_start,overlap_end = max(lo,start),min(hi,end)
                spacing = abs(offset-other_offset)
                overlap = overlap_end-overlap_start
                if other != pipe and spacing < min_spacing and overlap >= min_overlap:
                    findings.append({'pipes':[pipe,other],'handles':[handle,other_handle],
                                     'axis':'X' if axis==0 else 'Y','spacing':spacing,
                                     'overlap':overlap,'projection':[overlap_start,overlap_end]})
    return findings


def projection(p,a,b):
    x,y = b[0]-a[0],b[1]-a[1]
    length = x*x+y*y
    ratio = min(1,max(0,((p[0]-a[0])*x+(p[1]-a[1])*y)/length)) if length else 0
    return (a[0]+ratio*x,a[1]+ratio*y)


def trace_strokes(records, start, end, tolerance):
    """Find a straight-stroke path within the caller's filtered layer and sheet witness.

    Endpoints can meet segment interiors. Two interior crossings do not create a node.
    The caller supplies evidence-based anchors and an explicit drawing-unit tolerance.
    """
    if tolerance <= 0:
        raise ValueError('连线容差必须大于零')
    segments = [(first(fields,'5'),a,b) for fields in records for a,b in strokes(fields)
                if point_gap(a,b) > tolerance]
    neighbors = defaultdict(list)
    for i,(_,a,b) in enumerate(segments):
        for j in range(i):
            _,c,d = segments[j]
            gaps = [point_gap(p,projection(p,u,v)) for p,u,v in [(a,c,d),(b,c,d),(c,a,b),(d,a,b)]]
            if min(gaps) <= tolerance:
                neighbors[i].append((j,min(gaps)))
                neighbors[j].append((i,min(gaps)))
    starts = [i for i,(_,a,b) in enumerate(segments) if point_gap(start,projection(start,a,b)) <= tolerance]
    targets = {i for i,(_,a,b) in enumerate(segments) if point_gap(end,projection(end,a,b)) <= tolerance}
    previous = {i:(None,0) for i in starts}
    queue = deque(starts)
    while queue:
        i = queue.popleft()
        if i in targets:
            path = []
            while i is not None:
                handle,a,b = segments[i]
                parent,gap = previous[i]
                path.append({'handle':handle,'start':a,'end':b,'previous_gap':gap})
                i = parent
            return path[::-1]
        for j,gap in neighbors[i]:
            if j not in previous:
                previous[j] = (i,gap)
                queue.append(j)
    return []
