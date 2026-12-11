"""Select a reference-derived block and define the schematic connection anchors."""

import json
from math import ceil, floor

import ezdxf


def read_reference(library, assets):
    manifest = json.loads((assets/'reference-blocks.json').read_text(encoding='utf-8'))
    library['reference'] = manifest
    library['reference_doc'] = ezdxf.readfile(assets/'reference-blocks.dxf')
    pump = library['reference_doc'].blocks[manifest['PUMP']['cad_block']]
    if len(pump.query('CIRCLE')) != 1 or pump.query('LWPOLYLINE INSERT SOLID HATCH'):
        raise ValueError('泵图例含额外对象，请核查内部物流箭头')
    for key, entry in manifest.items():
        library['symbols'].setdefault(key, {'label':entry['label']})
    return library


def select_block(block, library):
    if block.get('symbol_conflict'):
        return None
    symbol = block['symbol']
    reviewed = block.get('symbol_reviewed',False)
    if symbol == 'FLASH' and not reviewed:
        # A FLASH2 calculation does not establish a mist eliminator.
        return 'VERTICAL_DRUM'
    if symbol == 'HEATER' and not reviewed:
        return 'THERMAL_DUTY'
    if symbol == 'AGITATED' and not reviewed:
        # The source contains a jacketed vessel. RCSTR alone establishes only the model.
        return None
    return symbol if symbol in library['reference'] else None


def reference_base(key):
    return 'HEATX' if key == 'THERMAL_DUTY' else key


def geometry(key, library, block):
    if key is None:
        return {'bounds':[-8,-8,8,8],'in':[],'out':[]}
    actual = library['reference'][reference_base(key)]
    left, bottom, right, top = actual['actual_bounds']
    bounds = [2*floor(left/2),2*floor(bottom/2),2*ceil(right/2),2*ceil(top/2)]
    port_key = 'thermal_duty_ports' if key == 'THERMAL_DUTY' else 'ports'
    ports = actual.get(port_key, {'in':[(left,0,-1,0)],'out':[(right,0,1,0)]})
    return {'bounds':bounds,'actual_bounds':actual['actual_bounds'],'in':ports['in'],'out':ports['out']}
