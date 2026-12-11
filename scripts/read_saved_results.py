"""Read saved Aspen results and native nodes from an isolated model copy."""

import argparse
import json
import math
from pathlib import Path

from aspen_bkp_readonly import backup_digest, model_path, open_model_copy


STREAM_FIELDS = {
    'temperature': 'RES_TEMP', 'pressure': 'RES_PRES', 'mole_flow': 'RES_MOLEFLOW',
    'mass_flow': 'RES_MASSFLOW', 'vapor_fraction': 'RES_VFRAC',
    'enthalpy_flow_mixed': r'HMX_FLOW\MIXED',
}


def read_signal(tree, path):
    try:
        node = tree.FindNode(path)
        if node is None:
            raise LookupError('Aspen result node not found')
        value, unit = node.Value, node.UnitString
        if value is None:
            raise ValueError('Aspen returned an empty value')
        if not isinstance(unit, str) or not isinstance(value, (float, int, bool, str)):
            raise ValueError('Expected a scalar and native unit string')
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError('Aspen returned a nonfinite value')
        return {'status': 'READ', 'value': value, 'unit': unit, 'path': path}
    except Exception as exc:
        return {'status': 'UNVERIFIED', 'path': path, 'reason': str(exc)}


def read_saved_results(source, streams=None, components=(), extra_nodes=()):
    source = model_path(source)
    source_hash = backup_digest(source)
    selected_components = list(dict.fromkeys(components))
    with open_model_copy(source, source_hash) as (app, _):
        tree = app.Tree
        collection = tree.FindNode(r'\Data\Streams')
        native_streams = [] if collection is None else [e.Name for e in collection.Elements if e.Name]
        selected = list(dict.fromkeys(streams or native_streams))
        missing = set(selected) - set(native_streams)
        if missing:
            raise ValueError('Unknown Aspen stream IDs: ' + ', '.join(sorted(missing)))
        results = {}
        for name in selected:
            prefix = rf'\Data\Streams\{name}\Output'
            fields = {key: read_signal(tree, prefix + '\\' + leaf) for key, leaf in STREAM_FIELDS.items()}
            if selected_components:
                for basis in ('MASSFLOW', 'MASSFRAC', 'MOLEFRAC'):
                    fields[basis] = {component: read_signal(tree, rf'{prefix}\{basis}\MIXED\{component}')
                                     for component in selected_components}
            results[name] = fields
        nodes = [r'\Data\Results Summary\Run-Status\Output\PER_ERROR', *extra_nodes]
        checks = {node: read_signal(tree, node) for node in dict.fromkeys(nodes)}
    return {'source': str(source), 'sha256': source_hash,
            'method': 'Aspen COM on isolated copy, saved results, no run', 'streams': results, 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path)
    parser.add_argument('--out', type=Path, required=True, help='Output JSON file')
    parser.add_argument('--stream', action='append', help='Repeat for selected streams, default is all streams')
    parser.add_argument('--component', action='append', default=[], help='Repeat for native component IDs')
    parser.add_argument('--node', action='append', default=[], help='Repeat for extra native result paths')
    args = parser.parse_args()
    source, out = args.model.resolve(), args.out.resolve()
    if out.suffix.lower() != '.json' or source == out:
        parser.error('Specify an Aspen source file and a separate JSON output')
    try:
        result = read_saved_results(source, args.stream, args.component, args.node)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'{error}\n')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
