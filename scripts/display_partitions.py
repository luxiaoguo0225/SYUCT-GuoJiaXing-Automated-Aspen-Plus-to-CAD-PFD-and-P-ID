"""Read partitioned PFSVData displays. Keep ambiguous cells unassigned."""
import re

def _caption(text):
    if not re.search(r'[\u4e00-\u9fff]', text):
        for code in ('latin1','cp1252'):
            try:
                decoded=text.encode(code).decode('gb18030')
            except UnicodeError:
                continue
            if len(re.findall(r'[\u4e00-\u9fff]', decoded)) >= 2:
                return decoded
    return text

def _cells(rect, lines):
    x,y,u,v=rect
    dx,dy=.01*(u-x),.01*(v-y)
    for a,b,c,d in lines:
        if b==d and y+dy<b<v-dy and abs(x-a)<=dx and abs(u-c)<=dx:
            return _cells((x,b,u,v),lines)+_cells((x,y,u,b),lines)
        if a==c and x+dx<a<u-dx and abs(y-b)<=dy and abs(v-d)<=dy:
            return _cells((x,y,a,v),lines)+_cells((a,y,u,v),lines)
    return [rect]

def partition_regions(graphic, positions):
    records=[]
    for raw in re.split(r'(?m)^DISPLAY[ \t]*$',graphic.replace('\r',''))[1:]:
        fields=dict(re.findall(r'(?m)^(Type|Dim|Base):[ \t]*(.*)$',raw))
        try:
            kind=fields['Type'].split()[0]
            a,b,c,d=map(float,fields['Dim'].split())
            bounds=(min(a,c),min(b,d),max(a,c),max(b,d))
            name,base='',None
            if kind=='T':
                base=list(map(float,fields['Base'].split()))
                name=_caption(re.search(r'(?m)^Text:.*\n(.+)',raw)[1].strip())
        except (AttributeError,ValueError,IndexError,KeyError,TypeError):
            continue
        records.append((kind,bounds,name,base))
    lines=[r[1] for r in records if r[0]=='l']
    labels=[r for r in records if r[0]=='T' and re.search(r'工段$|工区$|^section\b',r[2],re.I)]
    def inside(rect,pt):
        x,y,u,v=rect
        return x<=pt[0]<=u and y<=pt[1]<=v
    def close(rect,other,limit):
        x,y,u,v=rect
        a,b,c,d=other
        return x<=(a+c)/2<=u and max(y-d,b-v,0)<=limit*(v-y)
    def members(rect):
        return [k for k,p in positions.items() if inside(rect,p)]
    if len(labels)<2 or not lines or not positions:
        return []
    for kind,outer,_,_ in records:
        if kind!='b' or len(members(outer))!=len(positions):continue
        cells=_cells(outer,lines)
        if len(cells)!=len(labels):continue
        result=[]
        for rect in cells:
            hits=[r for r in labels if close(rect,r[1],.12)]
            if len(hits)!=1 or not members(rect):break
            _,_,name,base=hits[0]
            result.append(dict(bounds=list(rect),name=name,caption_origin=base,
                               blocks=members(rect),evidence='display_partition'))
        if len({r['name'] for r in result})!=len(cells):continue
        if sum(len(r['blocks']) for r in result)!=len(positions):continue
        for first,second in zip(records,records[1:]):
            key,rect,_,_=first
            tag,extent,name,base=second
            if key!='b' or rect==outer or tag!='T' or second in labels:continue
            if members(rect) and (inside(rect,base) or close(rect,extent,.3)):
                result.append(dict(bounds=list(rect),name=name,caption_origin=base,
                                   blocks=members(rect),evidence='adjacent_caption'))
        return result
    return []
