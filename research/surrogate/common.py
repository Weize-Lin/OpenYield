"""Small file/identity helpers for the fixed Hold SNM study."""
import hashlib,json,os
from pathlib import Path

MEANS=[.4106,.045,-.13,.4106,.045,-.13,.4106,.045,-.13,
       -.3842,.02,-.126,.4106,.045,-.13,-.3842,.02,-.126]
THRESHOLD_V=.32765

def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def input_sha(x):
    import numpy as np
    return hashlib.sha256(np.asarray(x,dtype='<f8').tobytes()).hexdigest()

def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf8')
    os.replace(tmp,path)

def load_json(path):return json.loads(Path(path).read_text(encoding='utf8'))

def read_records(path):
    with Path(path).open(encoding='utf8') as f:return [json.loads(s) for s in f if s.strip()]

def verify_files(root,manifest):
    root=Path(root).resolve()
    for rel,digest in manifest.items():
        p=(root/rel).resolve()
        if root not in p.parents or not p.is_file() or file_sha(p)!=digest:
            raise ValueError('Frozen material changed: '+rel)

def wilson(k,n):
    from statistics import NormalDist
    if not n:return None
    z=NormalDist().inv_cdf(.975);p=k/n;d=1+z*z/n
    c=(p+z*z/(2*n))/d;h=z*((p*(1-p)/n+z*z/(4*n*n))**.5)/d
    return [max(0.,c-h),min(1.,c+h)]


def chinese_plot_family():
    """Use an explicit font, an installed CJK font, or the WSL Windows font."""
    import os
    from matplotlib import font_manager
    chosen=os.environ.get('OPENYIELD_PLOT_FONT')
    candidates=([Path(chosen)] if chosen else [])+[Path('/mnt/c/Windows/Fonts/msyh.ttc')]
    for path in candidates:
        if path.is_file():
            font_manager.fontManager.addfont(str(path))
            return font_manager.FontProperties(fname=str(path)).get_name()
    names={f.name for f in font_manager.fontManager.ttflist}
    for name in ['Noto Sans CJK SC','WenQuanYi Zen Hei','Microsoft YaHei','SimHei']:
        if name in names:return name
    raise RuntimeError('Install a CJK font or set OPENYIELD_PLOT_FONT to a local font file')


def verify_historical_sources(root, manifest, revision):
    """Verify saved execution bytes, even when the live checkout has evolved."""
    import subprocess
    root=Path(root);result={}
    for rel,digest in manifest.items():
        if file_sha(root/rel)==digest:
            result[rel]='current checkout matches executed bytes';continue
        data=subprocess.check_output(['git','show',str(revision)+':'+rel],cwd=root)
        if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('Historical source mismatch: '+rel)
        result[rel]='verified Git blob at recorded revision; current checkout differs'
    return result
