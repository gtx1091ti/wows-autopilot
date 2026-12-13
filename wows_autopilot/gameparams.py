"""Data-only GameParams decoding with an explicit inert class allowlist."""
import io
import pickle


class ParameterRecord:
    def __new__(cls,*args):
        return object.__new__(cls)


class DataUnpickler(pickle.Unpickler):
    def find_class(self,module,name):
        if module=='GameParams' and name in ('GPData','TypeInfo'):
            return ParameterRecord
        raise pickle.UnpicklingError('unapproved pickle global: '+module+'.'+name)

    def persistent_load(self,pid):
        raise pickle.UnpicklingError('persistent references are unsupported')


def decode_parameters(payload):
    if len(payload)>256*1024*1024:
        raise ValueError('parameter payload too large')
    root=DataUnpickler(io.BytesIO(payload),encoding='utf-8',errors='strict').load()
    if isinstance(root,(list,tuple)) and root:root=root[0]
    if isinstance(root,dict) and '' in root:root=root['']
    if not isinstance(root,dict):raise ValueError('unrecognized parameter root')
    return root


def plain(value,depth=0):
    if depth>60:raise ValueError('parameter tree too deep')
    if isinstance(value,ParameterRecord):return plain(vars(value),depth+1)
    if isinstance(value,dict):return {str(k):plain(v,depth+1) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [plain(v,depth+1) for v in value]
    if value is None or isinstance(value,(str,bool,int,float)):return value
    raise ValueError('unsupported parameter value: '+type(value).__name__)
