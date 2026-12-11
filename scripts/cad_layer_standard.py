"""Apply the approved PFD or P&ID layer definitions to a generated sheet."""

from collections import Counter


VALVE_BLOCKS = {'REF_VALVE', 'REF_CONTROL_VALVE', 'REF_ISOLATION_VALVE', 'REF_CHECK_VALVE'}
PIPE_ROLES = {
    'main': 'PIPE', 'secondary': 'PIPE_SECONDARY', 'auxiliary': 'PIPE_AUXILIARY',
    'molten_salt': 'PIPE_SALT', 'hot_utility': 'PIPE_HOT', 'cold_utility': 'PIPE_COLD',
    'gas_utility': 'PIPE_GAS_UTILITY', 'fire_service': 'PIPE_FIRE',
}


def apply_layer_standard(diagram, profile):
    doc = diagram.doc
    for name, properties in profile['linetypes'].items():
        if name not in doc.linetypes:
            doc.linetypes.new(name, dxfattribs=properties)
    for name, properties in profile['layers'].items():
        layer = doc.layers.get(name) if name in doc.layers else doc.layers.new(name)
        layer.update_dxf_attribs(properties)
    doc.header['$LTSCALE'] = profile['ltscale']
    mapping = {**profile['roles'], 'REVIEW': profile['roles']['ANNOTATION']}
    used = set()
    for block in doc.blocks:
        for entity in block:
            layer = entity.dxf.layer
            role = diagram.standard_roles.get(entity.dxf.handle, layer)
            if entity.dxftype() == 'INSERT' and entity.dxf.name in VALVE_BLOCKS:
                role = 'VALVE'
            elif entity.dxftype() == 'INSERT' and entity.dxf.name == 'REF_FLOW_ARROW':
                role = 'ARROW'
            entity.dxf.layer = mapping.get(role, layer)
            used.add(entity.dxf.layer)
    for old_layer in mapping:
        if old_layer in doc.layers and old_layer not in used:
            doc.layers.remove(old_layer)
    return dict(Counter(entity.dxf.layer for entity in diagram.sheet))
