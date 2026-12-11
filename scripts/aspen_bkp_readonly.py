"""Shared read-only Aspen Plus COM operations for CAD workflows."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import warnings
from zipfile import ZipFile, is_zipfile


ASPEN_BACKUP_FORMAT = 1
PROCESS_SUFFIXES = frozenset({'.bkp', '.apw', '.apwz', '.inp'})
PROPERTY_SUFFIXES = frozenset({'.aprop', '.apropz', '.aprbkp', '.aprinp', '.aprt'})
MODEL_SUFFIXES = PROCESS_SUFFIXES | PROPERTY_SUFFIXES | {'.apt'}


def backup_path(path):
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != '.bkp' or not path.is_file():
        raise ValueError('此入口需要 Aspen Plus .bkp 文件')
    return path


def model_path(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in MODEL_SUFFIXES:
        expected = ', '.join(sorted(MODEL_SUFFIXES))
        raise ValueError(f'Aspen COM 原生打开入口需要以下格式之一: {expected}')
    return path


def backup_digest(path):
    fingerprint = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            fingerprint.update(chunk)
    return fingerprint.hexdigest()


def selected_progid(suffix=''):
    if suffix.lower() in PROPERTY_SUFFIXES:
        return os.getenv('ASPEN_CAD_PROPERTIES_PROGID', '').strip() or 'AspenProperties.Document'
    return os.getenv('ASPEN_CAD_PROGID', '').strip() or 'Apwn.Document'


@contextmanager
def open_model_copy(source, fingerprint):
    try:
        from win32com.client import DispatchEx
        from pywintypes import com_error
    except ImportError as exc:
        raise RuntimeError('Aspen COM 回读需要 Windows 本机 Aspen Plus 和当前 Python 的 pywin32') from exc

    with TemporaryDirectory(prefix='aspen-cad-read-', ignore_cleanup_errors=True) as directory:
        work = Path(directory) / source.name
        archive_suffix = {'.apw': '.apwz', '.aprop': '.apropz'}.get(source.suffix.lower())
        if archive_suffix and is_zipfile(source):
            with ZipFile(source) as package:
                if any(name.lower().endswith(('.bkp', '.bkp.backup', '.apw', '.aprbkp', '.aprop'))
                       for name in package.namelist()):
                    work = work.with_suffix(archive_suffix)
        shutil.copyfile(source, work)
        if backup_digest(work) != fingerprint:
            raise ValueError('Aspen 文件在复制期间发生变化')
        if work.suffix.lower() in {'.apw', '.aprop'}:
            sidecar = source.with_suffix('.appdf')
            if sidecar.is_file():
                shutil.copyfile(sidecar, work.with_suffix('.appdf'))

        progid = selected_progid(source.suffix)
        try:
            app = DispatchEx(progid)
        except com_error as exc:
            raise RuntimeError(f'COM 激活 {progid} 失败，请核对本机 ProgID 与 LocalServer32 注册: {exc}') from exc
        try:
            try:
                app.SuppressDialogs = 1
                if work.suffix.lower() in {'.apt', '.aprt'}:
                    app.InitFromTemplate2(str(work))
                else:
                    app.InitFromFile2(str(work), True)
            except com_error as exc:
                raise RuntimeError(f'{progid} 已激活，打开 Aspen 副本 {source.name} 失败。'
                                   f'请核对文件版本和许可，2040 时检查 LSHOST / LSFORCEHOST: {exc}') from exc
            yield app, work
        finally:
            try:
                app.Quit()
            except com_error as exc:
                warnings.warn(f'关闭本次 Aspen COM 会话时返回错误: {exc}', RuntimeWarning)
    if backup_digest(source) != fingerprint:
        raise ValueError('原始 Aspen 文件在回读期间发生变化，应重新读取')


def open_backup_copy(source, fingerprint):
    return open_model_copy(backup_path(source), fingerprint)


def export_backup(app, destination):
    from pywintypes import com_error

    try:
        app.Export(ASPEN_BACKUP_FORMAT, str(destination))
    except com_error as exc:
        raise RuntimeError(f'Aspen 已打开，原生 BKP 导出失败: {exc}') from exc
    if not destination.is_file() or destination.stat().st_size == 0:
        raise RuntimeError('Aspen 未写出可读取的原生 BKP 导出文件')
