"""Full, lossless waveform storage for newly created run directories."""
import csv,gzip,hashlib,json,shutil,math
from pathlib import Path

def normalize_storage(value):
    if value is None:value={}
    if not isinstance(value,dict) or set(value)-{'mode','compress_waveforms','boundary_fraction'}:
        raise ValueError('storage accepts mode and compress_waveforms')
    if value.get('mode','full') not in ('full','compact'):raise ValueError('Choose full or compact storage')
    flag=value.get('compress_waveforms',True)
    if type(flag) is not bool:raise ValueError('compress_waveforms must be boolean')
    band=value.get('boundary_fraction',.01)
    if type(band) not in (int,float) or not math.isfinite(band) or not 0<=band<=1:raise ValueError('boundary_fraction must be between 0 and 1')
    return dict(mode=value.get('mode','full'),compress_waveforms=flag,boundary_fraction=band)

def digest(stream):
    h=hashlib.sha256()
    for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def compact_selection(root,settings):
    """Select batches using original labels, not a new electrical criterion."""
    if settings['mode']=='full':return set(),set(),'Full: every waveform retained losslessly'
    try:
        config=json.loads((root/'run_config.json').read_text())
        from .outcomes import MeasurementRule
        rule=MeasurementRule(config['circuit']['operation'],config)
        with (root/'samples.csv').open(newline='') as stream:rows=list(csv.DictReader(stream))
        known={r['batch'] for r in rows};keep={rows[0]['batch']} if rows else set()
        for row in rows:
            if row['outcome']!='pass':keep.add(row['batch']);continue
            try:value=float(row[rule.column])
            except (KeyError,ValueError):keep.add(row['batch']);continue
            if not math.isfinite(value) or abs(value-rule.threshold)<=settings['boundary_fraction']*rule.threshold:keep.add(row['batch'])
        return keep,known,'First batch, every non-pass/unknown batch and original-threshold band; numeric records all retained'
    except (OSError,ValueError,KeyError,IndexError):
        return set(),set(),'Compact prerequisites missing: keep all waveforms, do not guess labels'


def finalize_storage(root,settings):
    """Called only by the owner of a new task, after its solver/records close."""
    root=Path(root).resolve();settings=normalize_storage(settings)
    prior=root/'storage_index.json'
    index=json.loads(prior.read_text()) if prior.exists() else dict(schema_version=1,policy=settings,files=[],errors=[])
    index['policy']=settings
    keep,known,reason=compact_selection(root,settings)
    index['waveform_selection']=dict(keep_batches=sorted(keep),known_batches=sorted(known),note=reason)
    index.setdefault('omitted_waveforms',[])
    if settings['compress_waveforms'] or settings['mode']=='compact':
        for path in sorted(root.rglob('*.prn')):
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                index['errors'].append(dict(file=str(path),error='Waveform path escapes task'));continue
            relative=path.relative_to(root)
            batch=relative.parts[0] if len(relative.parts)>1 else None
            omit=settings['mode']=='compact' and batch in known and batch not in keep
            if not omit and not settings['compress_waveforms']:continue
            packed=path.with_name(path.name+'.gz');tmp=packed.with_name(packed.name+'.tmp')
            try:
                if packed.exists():raise FileExistsError('Existing gzip sibling; original retained')
                before=path.stat()
                with path.open('rb') as source:sha=digest(source)
                if omit:
                    index['omitted_waveforms'].append(dict(original=str(relative),sha256=sha,bytes=before.st_size,reason='compact: passing batch outside saved boundary band; not independently waveform-verifiable'))
                    path.unlink()
                    continue
                with path.open('rb') as source,tmp.open('wb') as raw:
                    with gzip.GzipFile(filename='',mode='wb',fileobj=raw,mtime=0,compresslevel=6) as dest:shutil.copyfileobj(source,dest)
                with gzip.open(tmp,'rb') as source:
                    if digest(source)!=sha:raise ValueError('Compressed content hash differs')
                after=path.stat()
                with path.open('rb') as source:
                    if before.st_mtime_ns!=after.st_mtime_ns or digest(source)!=sha:raise ValueError('Waveform changed while packing')
                tmp.replace(packed)
                index['files'].append(dict(original=str(path.relative_to(root)),archive=str(packed.relative_to(root)),
                    original_sha256=sha,original_bytes=before.st_size,archive_bytes=packed.stat().st_size))
                path.unlink()  # Original bytes remain in the verified gzip, not discarded.
            except (OSError,ValueError) as e:
                index['errors'].append(dict(file=str(path.relative_to(root)),error=str(e)))
    (root/'storage_index.json').write_text(json.dumps(index,indent=2)+'\n')
    return index

def record_storage(summary,root,settings):
    import sys
    try:summary['storage']=finalize_storage(root,settings)
    except OSError as exc:summary['storage']=dict(errors=[dict(error=str(exc))])
    if summary['storage'].get('errors'):
        print('WARNING: full waveform storage: '+str(summary['storage']['errors']),file=sys.stderr)
