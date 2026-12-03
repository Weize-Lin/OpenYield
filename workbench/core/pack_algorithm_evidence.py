"""Export a small, read-only snapshot of existing algorithm evidence.

Only root-level whitelisted files are copied. There is no simulator invocation,
array deserialization, recursive directory traversal, or waveform collection.
Linux directory descriptors and O_NOFOLLOW prevent symlink-based path escape.
"""
import argparse
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import uuid
import zipfile


FIXED_NAMES = frozenset({
    'run_summary.json', 'run_config.json', 'initialization.json',
    'estimation_draws.csv', 'samples.csv', 'proposals.json', 'proposals.jsonl',
})
ARRAY_NAME = re.compile(r'(?:estimation|request)_\d+\.npz\Z')
REQUIRED_FILES = ('run_summary.json', 'run_config.json', 'initialization.json',
                  'estimation_draws.csv', 'samples.csv')
CHUNK_BYTES = 1024 * 1024


class PacketError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _absolute(path):
    path = Path(path).expanduser()
    if '..' in path.parts:
        raise PacketError('parent_component', 'Paths containing .. must be normalized explicitly before export')
    return Path(os.path.abspath(path))


def _open_directory(path, create=False, exclusive_leaf=False):
    """Walk from / with O_NOFOLLOW on every path component, not only the leaf."""
    if os.name != 'posix' or not hasattr(os, 'O_NOFOLLOW') or os.open not in os.supports_dir_fd:
        raise PacketError('secure_open_unavailable', 'This exporter requires Linux directory-descriptor support')
    descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    parts = path.parts[1:]
    try:
        for index, part in enumerate(parts):
            leaf = index == len(parts)-1
            if exclusive_leaf and leaf:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    raise PacketError('output_exists', 'Choose a new output directory; existing outputs are preserved')
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    raise PacketError('directory_missing', 'Directory does not exist: '+str(path))
                os.mkdir(part, mode=0o700, dir_fd=descriptor)
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                dir_fd=descriptor)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise PacketError('unsafe_directory', 'A directory component is a symbolic link or is not a directory')
                raise
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _open_source(root_fd, name):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                     dir_fd=root_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PacketError('source_symlink', 'Whitelisted file is a symbolic link: '+name)
        raise
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise PacketError('source_not_regular', 'Whitelisted input is not a regular file: '+name)
    return fd, info


def _selected_names(root_fd):
    selected = []
    omitted = []
    for name in sorted(os.listdir(root_fd)):
        if name in FIXED_NAMES or ARRAY_NAME.fullmatch(name):
            selected.append(name)
        else:
            # Names only: no recursive traversal or reads of omitted files.
            omitted.append(name)
    return selected, omitted


def _inspect_npz(fd, name):
    """Inspect keys only; never execute pickle or decompress NumPy payloads."""
    try:
        with os.fdopen(os.dup(fd), 'rb') as stream, zipfile.ZipFile(stream) as archive:
            members = archive.infolist()
            if len(members) > 1000:
                return [], ['array_member_limit']
            if any('/' in m.filename or '\\' in m.filename or m.filename.startswith('.') for m in members):
                return [], ['unsafe_array_member_name']
            return sorted(m.filename[:-4] for m in members if m.filename.endswith('.npy')), []
    except (OSError, zipfile.BadZipFile, ValueError):
        return [], ['npz_member_directory_unreadable']
    finally:
        os.lseek(fd, 0, os.SEEK_SET)


def _inventory(root_fd, limit):
    names, omitted = _selected_names(root_fd)
    if len(names) > 50000:
        raise PacketError('file_count_limit', 'More than 50000 whitelisted files; split the source run explicitly')
    entries = []
    total = 0
    for name in names:
        fd, info = _open_source(root_fd, name)
        os.close(fd)
        total += info.st_size
        entries.append(dict(path=name, bytes=info.st_size, signature=_signature(info)))
    if total > limit:
        raise PacketError('size_limit', 'Whitelisted uncompressed bytes '+str(total)+' exceed limit '+str(limit))
    for entry in entries:
        fd, before = _open_source(root_fd, entry['path'])
        try:
            if _signature(before) != entry['signature']:
                raise PacketError('source_changed', 'Source changed before hashing: '+entry['path'])
            digest = hashlib.sha256()
            size = 0
            while True:
                block = os.read(fd, CHUNK_BYTES)
                if not block:
                    break
                size += len(block)
                digest.update(block)
                if size > entry['bytes']:
                    raise PacketError('source_changed', 'Source grew while reading: '+entry['path'])
            if size != entry['bytes'] or _signature(os.fstat(fd)) != entry['signature']:
                raise PacketError('source_changed', 'Source changed while reading: '+entry['path'])
            entry['sha256'] = digest.hexdigest()
            os.lseek(fd, 0, os.SEEK_SET)
            entry['inspection_errors'] = []
            if entry['path'].endswith('.npz'):
                entry['array_keys'], entry['inspection_errors'] = _inspect_npz(fd, entry['path'])
            elif entry['path'].endswith('.json'):
                try:
                    with os.fdopen(os.dup(fd), 'r', encoding='utf-8') as stream:
                        value = json.load(stream)
                    entry['json_keys'] = sorted(value) if isinstance(value, dict) else []
                except (OSError, ValueError, UnicodeError):
                    entry['json_keys'] = []
                    entry['inspection_errors'] = ['json_unreadable_or_not_object']
        finally:
            os.close(fd)
    return entries, omitted, total


def _evidence_assessment(entries):
    names = {entry['path'] for entry in entries}
    missing_files = [name for name in REQUIRED_FILES if name not in names]
    estimates = [e for e in entries if e['path'].startswith('estimation_') and e['path'].endswith('.npz')]
    requests = [e for e in entries if e['path'].startswith('request_') and e['path'].endswith('.npz')]
    if not estimates:
        missing_files.append('estimation_*.npz')
    if not requests:
        missing_files.append('request_*.npz')
    external_proposals = bool(names & {'proposals.json', 'proposals.jsonl'})
    missing_fields = {}
    json_requirements = {
        'run_summary.json': ('algorithm', 'status', 'git_revision'),
        'run_config.json': ('seed', 'budget'),
    }
    for entry in entries:
        required = json_requirements.get(entry['path'], ())
        missing = [key for key in required if key not in entry.get('json_keys', [])]
        if missing:
            missing_fields[entry['path']] = missing
    for entry in estimates:
        keys = set(entry.get('array_keys', []))
        missing = [key for key in ('samples', 'log_f', 'log_g', 'indicator') if key not in keys]
        if 'proposal_json' not in keys and not external_proposals:
            missing.append('proposal_json or external proposals')
        if missing:
            missing_fields[entry['path']] = missing
    for entry in requests:
        if 'samples' not in entry.get('array_keys', []):
            missing_fields[entry['path']] = ['samples']
    parse_errors = {e['path']: e['inspection_errors'] for e in entries if e['inspection_errors']}
    sufficient = not (missing_files or missing_fields or parse_errors)
    return dict(status='raw_files_present_not_validated' if sufficient else 'evidence_incomplete',
        missing_files=missing_files, missing_fields=missing_fields, inspection_errors=parse_errors,
        scope='Root-level file availability and NPZ member names only; density, shapes, array values and circuit correctness are not validated',
        array_deserialization_performed=False, algorithm_replay_performed=False)


def _write_atomic(directory_fd, name, data):
    temporary = '.stage-'+uuid.uuid4().hex
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory_fd)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass


def _copy_member(root_fd, entry, archive):
    fd, before = _open_source(root_fd, entry['path'])
    try:
        if _signature(before) != entry['signature']:
            raise PacketError('source_changed', 'Source changed before packing: '+entry['path'])
        digest = hashlib.sha256()
        size = 0
        with archive.open(entry['path'], 'w', force_zip64=True) as destination:
            while True:
                block = os.read(fd, CHUNK_BYTES)
                if not block:
                    break
                size += len(block)
                if size > entry['bytes']:
                    raise PacketError('source_changed', 'Source grew during packing: '+entry['path'])
                digest.update(block)
                destination.write(block)
        if (size != entry['bytes'] or digest.hexdigest() != entry['sha256']
                or _signature(os.fstat(fd)) != entry['signature']):
            raise PacketError('source_changed', 'Source changed during packing: '+entry['path'])
    finally:
        os.close(fd)


def pack_evidence(run_dir, output, max_mib=20):
    if isinstance(max_mib, bool) or not isinstance(max_mib, (int, float)) or not math.isfinite(max_mib) or max_mib <= 0:
        raise PacketError('invalid_limit', 'max-mib must be positive and finite')
    limit = int(max_mib * 1024 * 1024)
    if limit < 1:
        raise PacketError('invalid_limit', 'max-mib corresponds to fewer than one byte')
    run_dir = _absolute(run_dir)
    output = _absolute(output)
    common = Path(os.path.commonpath([str(run_dir), str(output)]))
    if common == run_dir or common == output:
        raise PacketError('overlapping_paths', 'Input and output must not overlap in either direction')
    root_fd = _open_directory(run_dir)
    output_fd = None
    staged_archive = '.archive-'+uuid.uuid4().hex+'.tmp'
    published = []
    try:
        output_fd = _open_directory(output, create=True, exclusive_leaf=True)
        try:
            entries, omitted, total = _inventory(root_fd, limit)
            assessment = _evidence_assessment(entries)
            manifest = dict(schema_version=1, source_run_dir=str(run_dir),
                scope='portable algorithm-evidence snapshot; no simulator or circuit verification run',
                whitelist=sorted(FIXED_NAMES)+['estimation_<digits>.npz', 'request_<digits>.npz'],
                traversal='root_only_no_symlinks', max_bytes=limit, source_bytes=total,
                evidence=assessment, omitted_names=omitted,
                files=[{k: value for k, value in entry.items() if k != 'signature'} for entry in entries])
            manifest_bytes=(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode('utf-8')
            fd = os.open(staged_archive, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=output_fd)
            with os.fdopen(fd, 'w+b') as stream:
                with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                    for entry in entries:
                        _copy_member(root_fd, entry, archive)
                    archive.writestr('manifest.json', manifest_bytes)
                stream.flush()
                os.fsync(stream.fileno())
                archive_bytes = stream.tell()
                if archive_bytes > limit:
                    raise PacketError('archive_size_limit', 'Final ZIP including metadata exceeds limit '+str(limit))
                stream.seek(0)
                archive_sha = hashlib.sha256()
                while True:
                    block=stream.read(CHUNK_BYTES)
                    if not block:break
                    archive_sha.update(block)
            if _selected_names(root_fd)[0] != [e['path'] for e in entries]:
                raise PacketError('source_changed', 'Whitelisted source file inventory changed before publication')
            for entry in entries:
                check_fd, info = _open_source(root_fd, entry['path'])
                os.close(check_fd)
                if _signature(info) != entry['signature']:
                    raise PacketError('source_changed', 'Source changed before publication: '+entry['path'])
            os.replace(staged_archive, 'algorithm_evidence.zip', src_dir_fd=output_fd, dst_dir_fd=output_fd)
            published.append('algorithm_evidence.zip')
            _write_atomic(output_fd, 'manifest.json', manifest_bytes)
            published.append('manifest.json')
            feedback = dict(schema_version=1, status='packed', output=str(output),
                packet_file='algorithm_evidence.zip', file_count=len(entries), source_bytes=total,
                archive_bytes=archive_bytes, archive_sha256=archive_sha.hexdigest(),
                manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
                evidence_status=assessment['status'], missing_files=assessment['missing_files'],
                missing_fields=assessment['missing_fields'], inspection_errors=assessment['inspection_errors'],
                detail='已保存白名单文件与内容标记。原算法、原结果未改动；原仿真是否正确由独立核查确认。')
            _write_atomic(output_fd, 'feedback.json', (json.dumps(feedback,ensure_ascii=False,indent=2)+'\n').encode())
            published.append('feedback.json')
            _write_atomic(output_fd, 'READY', (feedback['archive_sha256']+'\n').encode())
            published.append('READY')
            os.fsync(output_fd)
            return feedback
        except (PacketError, OSError, zipfile.BadZipFile, ValueError) as exc:
            for name in [staged_archive]+published:
                try:os.unlink(name,dir_fd=output_fd)
                except FileNotFoundError:pass
            feedback=dict(schema_version=1,status='rejected',
                code=exc.code if isinstance(exc,PacketError) else type(exc).__name__,
                detail=str(exc),output=str(output),evidence_status='not_published')
            _write_atomic(output_fd,'feedback.json',(json.dumps(feedback,ensure_ascii=False,indent=2)+'\n').encode())
            return feedback
    finally:
        if output_fd is not None:os.close(output_fd)
        os.close(root_fd)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--max-mib',type=float,default=20)
    args=parser.parse_args(argv)
    try:
        result=pack_evidence(args.run_dir,args.output,args.max_mib)
    except (PacketError,OSError) as exc:
        result=dict(status='rejected',code=exc.code if isinstance(exc,PacketError) else type(exc).__name__,
                    detail=str(exc),evidence_status='not_published')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['status']=='packed' else 2


if __name__=='__main__':raise SystemExit(main())
