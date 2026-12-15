"""Read original saved bytes, transparently handling a gzip sibling.

No solver or classifier imports. Never extracts into an evidence directory.
"""
import gzip
from pathlib import Path

class SavedPath(type(Path())):
    def _packed(self):
        p=Path(str(self)+'.gz')
        if p.is_symlink():raise ValueError('Compressed evidence must not be an external symlink')
        return p

    def is_file(self):
        return super().is_file() or self._packed().is_file()

    def exists(self):
        return super().exists() or self._packed().is_file()

    def open(self,mode='r',buffering=-1,encoding=None,errors=None,newline=None):
        if super().is_file() or any(c in mode for c in 'wax+'):
            return super().open(mode,buffering,encoding,errors,newline)
        if self._packed().is_file():
            if 'b' in mode:return gzip.open(self._packed(),mode)
            return gzip.open(self._packed(),mode.replace('t','')+'t',encoding=encoding,errors=errors,newline=newline)
        return super().open(mode,buffering,encoding,errors,newline)
