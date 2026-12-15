"""Historical import/CLI location; implementation lives in research.surrogate.

Production evaluation uses evaluation.backends and never imports this package.
"""
from pathlib import Path
__path__.append(str(Path(__file__).resolve().parents[3]/'research/surrogate'))
