"""Per-user model configuration. No secrets in the project, browser storage or GET responses."""
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import secrets
import threading

from ai_provider import choose, configuration, list_models

lock=threading.Lock()


class Blob(ct.Structure):
    _fields_=[('length',wt.DWORD),('data',ct.c_void_p)]


def protect(data,*,decrypt=False):
    if os.name!='nt':
        raise ValueError('本机保存仅支持 Windows，请在诊断页按次填写。')
    dll=ct.WinDLL('crypt32',use_last_error=True)
    fn=dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    fn.argtypes=[ct.POINTER(Blob),ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_void_p,wt.DWORD,ct.POINTER(Blob)]
    fn.restype=wt.BOOL
    buf=ct.create_string_buffer(data)
    src=Blob(len(data),ct.cast(buf,ct.c_void_p))
    dst=Blob()
    if not fn(ct.byref(src),None,None,None,None,1,ct.byref(dst)):
        raise ValueError('Windows 无法读取或保护本用户的配置，请重新填写。')
    try:
        return ct.string_at(dst.data,dst.length)
    finally:
        free=ct.WinDLL('kernel32').LocalFree
        free.argtypes=[ct.c_void_p]
        free.restype=ct.c_void_p
        free(dst.data)


def path():
    return Path(os.environ.get('LOCALAPPDATA',Path.home()))/'RC-Lab'/'api.bin'


def read():
    try:
        return json.loads(protect(path().read_bytes(),decrypt=True))
    except FileNotFoundError:
        return None


def public(saved):
    if not saved:return {'configured':False}
    return dict(configured=True,base=saved['base'],model=saved['model'],has_key=bool(saved['key']),
                share=saved['share'],identifier=saved['identifier'])


def active(*,mcp=False,identifier=None):
    saved=read()
    if mcp and (not saved or not saved['share']):return None
    if not saved or (identifier is not None and identifier!=saved['identifier']):
        raise ValueError('本机配置已变更，请刷新页面再选择。')
    return {k:saved[k] for k in ('base','model','key')}


def action(operation,data):
    if not isinstance(data,dict):raise ValueError('配置内容无效')
    with lock:
        saved=read()
        if operation=='status':return public(saved)
        if (saved or {}).get('identifier')!=data.get('identifier'):
            raise ValueError('其他窗口已更新此配置，请刷新后重试。')
        if operation=='clear':
            path().unlink(missing_ok=True)
            return public(None)
        if operation not in ('models','test','save'):raise ValueError('未知配置操作')
        if operation=='models':
            data=dict(data,model='')
        if not all(isinstance(data.get(k),str) for k in ('base','model','key')):
            raise ValueError('请填写 API 地址、模型和密钥')
        config={k:data[k].strip() for k in ('base','model','key')}
        if data.get('reuse') is True:
            if not saved or config['key'] or config['base']!=saved['base']:
                raise ValueError('更改地址后请重新输入密钥。')
            config['key']=saved['key']
        if operation!='models':configuration(config)
        if config['key'] and any(config['key'] in config[k] for k in ('base','model')):
            raise ValueError('服务地址和模型名不能含密钥。')
        if operation=='save':
            record=dict(**config,share=data.get('share') is True,identifier=secrets.token_hex(12))
            target=path()
            target.parent.mkdir(parents=True,exist_ok=True)
            tmp=target.with_suffix('.'+secrets.token_hex(8)+'.tmp')
            try:
                tmp.write_bytes(protect(json.dumps(record).encode()))
                tmp.replace(target)
            finally:
                tmp.unlink(missing_ok=True)
            return public(record)
    if operation=='models':
        return list_models(config)
    result=choose('要测量 RC 低通截止频率，应该选哪一项？',['RC 滤波与截止频率','三极管直流偏置'],config)
    info=result['api']
    return dict(model=result['model'],elapsed_ms=info['elapsed_ms'],correct=info['option']=='A')
