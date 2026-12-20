"""Trusted in-repository algorithms: one registration, no uploaded-code loader."""
from importlib import import_module
from copy import deepcopy
ALGORITHMS={
    name:dict(module='yield_estimation.model_lib.'+name.upper(),runner='mc' if name=='mc' else 'importance',pilot_contributes=name in ('mnis','efial','fusis','opt'),learned=name in ('efial','fusis','opt'))
    for name in ('mc','mnis','ais','acs','hscs','efial','fusis','opt')
}
def definition(name):
    if name not in ALGORITHMS:raise ValueError('Unregistered algorithm: '+str(name))
    return ALGORITHMS[name]
def implementation(name):return import_module(definition(name)['module'])
def catalog():
    result=[]
    for name,entry in ALGORITHMS.items():
        m=implementation(name)
        result.append(dict(id=name,name=getattr(m,'DISPLAY_NAME',name.upper()),parameters=deepcopy(m.PARAMETER_SCHEMA),defaults=deepcopy(m.DEFAULT_PARAMETERS)))
    return result
