"""Copy selected CAD legend objects into portable, editable block definitions."""

import argparse
import json
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.math import Matrix44


def pieces(entity):
    if entity.dxftype() == 'INSERT':
        for child in entity.virtual_entities():
            yield from pieces(child)
    else:
        yield entity


def copy_reference(recipe, files, output):
    doc = ezdxf.new('R2018')
    doc.layers.new('REF_INTERNAL', dxfattribs={'color': 5, 'lineweight': 18})
    manifest = {}
    for source in ('PFD','PID'):
        donor = ezdxf.readfile(files[source])
        for key, entry in recipe.items():
            if entry['source'] != source:
                continue
            originals = [donor.entitydb.get(handle) for handle in entry['handles']]
            if any(entity is None for entity in originals):
                raise ValueError(f'{key} 的图例对象句柄与参考源不一致')
            geometry = [child for entity in originals for child in pieces(entity)]
            extent = bbox.extents(geometry)
            origin = entry.get('origin', [extent.center.x,extent.center.y])
            target_width,target_height = entry['fit']
            scale = min(target_width/extent.size.x if extent.size.x else float('inf'),
                        target_height/extent.size.y if extent.size.y else float('inf'))
            transform = Matrix44.chain(Matrix44.translate(-origin[0],-origin[1],0),Matrix44.scale(scale))
            blockname = f'REF_{key}'
            block = doc.blocks.new(blockname)
            for entity in geometry:
                copy = entity.copy()
                copy.appdata = copy.xdata = copy.extension_dict = None
                copy.dxf.layer = 'REF_INTERNAL' if entity.dxf.layer.startswith('04-设备内') else '0'
                copy.dxf.color = 256
                copy.dxf.linetype = 'BYLAYER'
                copy.dxf.lineweight = -1
                copy.dxf.discard('true_color')
                if copy.dxftype() in {'TEXT','MTEXT'}:
                    copy.dxf.style = 'Standard'
                if copy.dxftype() == 'HATCH':
                    copy.remove_association()
                copy.transform(transform)
                block.add_entity(copy)
            limits = bbox.extents(block)
            manifest[key] = {**entry,'cad_block':blockname,'source_scale':scale,'source_origin':origin,
                             'actual_bounds':[limits.extmin.x,limits.extmin.y,limits.extmax.x,limits.extmax.y],
                             'entity_types':[entity.dxftype() for entity in block]}
    doc.saveas(output/'reference-blocks.dxf')
    (output/'reference-blocks.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pfd',type=Path,required=True)
    parser.add_argument('--pid',type=Path,required=True)
    parser.add_argument('--recipe',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    copy_reference(json.loads(args.recipe.read_text(encoding='utf-8-sig')),
                   {'PFD':args.pfd,'PID':args.pid},args.out)
