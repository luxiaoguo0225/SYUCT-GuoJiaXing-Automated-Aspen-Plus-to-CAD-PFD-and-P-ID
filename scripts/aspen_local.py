"""Connect to local Aspen Plus and inspect native files without running a model."""

import argparse
import json
import os
import struct
import sys
from pathlib import Path
from zipfile import ZipFile, is_zipfile

from aspen_bkp_readonly import (
    MODEL_SUFFIXES, PROCESS_SUFFIXES, backup_digest, export_backup, model_path, open_model_copy,
    selected_progid,
)


TEXT_SUFFIXES = {'.rep', '.sum', '.his', '.out', '.cpm', '.log', '.txt', '.xml', '.csv',
                 '.bkp', '.inp', '.aprbkp', '.aprinp', '.aprrep', '.aprsum', '.aprhis', '.aprout'}


def registry_default(path):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, path) as key:
            return winreg.QueryValueEx(key, None)[0]
    except FileNotFoundError:
        return None


def registration(progid):
    current = registry_default(progid + r'\CurVer')
    clsid = registry_default(progid + r'\CLSID') or (current and registry_default(current + r'\CLSID'))
    server = clsid and registry_default(rf'CLSID\{clsid}\LocalServer32')
    return {'progid': progid, 'current_version': current, 'clsid': clsid, 'local_server': server}


def probe(path, tree_paths):
    if sys.platform != 'win32':
        raise RuntimeError('本机 Aspen Plus COM 接入需要 Windows')
    try:
        import win32com.client
    except ImportError as error:
        raise RuntimeError(f'当前解释器缺少 pywin32: {sys.executable}') from error
    source = model_path(path) if path is not None else None
    server = registration(selected_progid(source.suffix if source is not None else ''))
    details = {
        'python': sys.executable,
        'python_bits': struct.calcsize('P') * 8,
        'registration': server,
        'license_environment': {name: bool(os.getenv(name)) for name in ('LSHOST', 'LSFORCEHOST')},
    }
    if not server['local_server']:
        print(json.dumps(details, ensure_ascii=False, indent=2))
        raise RuntimeError('当前 Python 的 COM 注册视图没有此 ProgID 的 LocalServer32')
    details['status'] = 'REGISTERED'
    if source is not None:
        fingerprint = backup_digest(source)
        with open_model_copy(source, fingerprint) as (app, work):
            tree = app.Tree
            root = tree.FindNode(r'\Data')
            if root is None:
                raise RuntimeError('打开后没有找到 Aspen 数据树根节点 \\Data')
            details['opened_suffix'] = work.suffix.lower()
            details['data_children'] = [child.Name for child in root.Elements]
            if tree_paths:
                details['tree'] = {}
                for node_path in tree_paths:
                    node = tree.FindNode(node_path)
                    details['tree'][node_path] = ([child.Name for child in node.Elements]
                                                  if node is not None else None)
            if source.suffix.lower() in PROCESS_SUFFIXES:
                destination = work.parent / 'export' / 'readback.bkp'
                destination.parent.mkdir()
                export_backup(app, destination)
                details['native_backup_bytes'] = destination.stat().st_size
        details.update(status='MODEL_READ', model=source.name, sha256=fingerprint)
    print(json.dumps(details, ensure_ascii=False, indent=2))


def inspect_artifact(path):
    path = path.resolve(strict=True)
    with path.open('rb') as file:
        header = file.read(8)
    details = {'name': path.name, 'bytes': path.stat().st_size, 'sha256': backup_digest(path)}
    if sys.platform == 'win32' and path.suffix:
        kind = registry_default(path.suffix)
        if kind:
            details['registered_file_type'] = kind
            details['registered_open_command'] = registry_default(kind + r'\shell\open\command')
    if is_zipfile(path):
        with ZipFile(path) as package:
            details.update(storage='ZIP', entries=[{'name': member.filename, 'bytes': member.file_size}
                                                  for member in package.infolist()])
    elif header == bytes.fromhex('D0CF11E0A1B11AE1'):
        try:
            import pythoncom
            from pywintypes import com_error
            from win32com.storagecon import STGM_READ, STGM_SHARE_DENY_WRITE
        except ImportError as error:
            raise RuntimeError('读取 OLE 容器目录需要 Windows pywin32') from error
        try:
            storage = pythoncom.StgOpenStorage(str(path), None, STGM_READ | STGM_SHARE_DENY_WRITE)
            details.update(storage='OLE', entries=[{'name': entry[0], 'bytes': entry[2],
                                                   'kind': 'storage' if entry[1] == 1 else 'stream'}
                                                  for entry in storage.EnumElements()])
        except com_error as error:
            raise RuntimeError(f'OLE 容器目录读取失败: {error}') from error
    else:
        details['storage'] = 'TEXT_CANDIDATE' if path.suffix.lower() in TEXT_SUFFIXES else 'UNIDENTIFIED'
    print(json.dumps(details, ensure_ascii=False, indent=2))


def read_text(path, encoding):
    path = path.resolve(strict=True)
    if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
        raise ValueError('此入口只接受已识别的 Aspen 文本报告、日志与输入附件')
    raw = path.read_bytes()
    candidates = (encoding,) if encoding else ('utf-8-sig', 'gb18030', 'cp1252')
    if not encoding and raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        candidates = ('utf-16',)
    for candidate in candidates:
        try:
            decoded = raw.decode(candidate)
        except UnicodeDecodeError:
            continue
        if '\x00' in decoded:
            raise ValueError('文件包含二进制数据，请核实实际格式或指定 --encoding')
        sys.stdout.write(decoded)
        return
    raise ValueError('无法解码 Aspen 文本，请用 --encoding 指定源文件编码')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    check = commands.add_parser('probe', help='检查 COM 注册，或在副本上验证实际打开和回读')
    check.add_argument('model', type=Path, nargs='?', help=', '.join(sorted(MODEL_SUFFIXES)))
    check.add_argument('--tree', action='append', default=[], help='列出指定 Aspen 原生节点的直接子项，可重复')
    report = commands.add_parser('read-text', help='读取 Aspen 导出的文本报告、日志和表格')
    report.add_argument('file', type=Path)
    report.add_argument('--encoding')
    artifact = commands.add_parser('inspect-artifact', help='识别附件并查看 ZIP 或 OLE 容器目录')
    artifact.add_argument('file', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'probe':
            if args.tree and args.model is None:
                check.error('--tree 需要指定 Aspen 原生文件')
            probe(args.model, args.tree)
        elif args.action == 'read-text':
            read_text(args.file, args.encoding)
        else:
            inspect_artifact(args.file)
    except (OSError, LookupError, RuntimeError, ValueError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
