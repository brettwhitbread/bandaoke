"""Operator console bridge for the Bandaoke SQ mixer tab."""
import base64
import struct
import json
import math
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
import pad_access as ms

POOL = ThreadPoolExecutor(max_workers=8)
VIEW_POOL = ThreadPoolExecutor(max_workers=3)
LOCK = threading.RLock()
CACHE = {}
RTA = {}
RTA_BINDINGS = {}
MEMBERSHIPS = {}
LEVEL = r'ch\.(?:[0-9]|[1-3][0-9]|4[0-7])\.'
SEND = r'mix\.sends\.(?:[0-9]|1[01])\.'
RULES = [(LEVEL + r'(?:mix\.lvl|' + SEND + 'lvl)', -90, 10),
         (LEVEL + r'(?:mix\.on|' + SEND + 'on)', False, True),
         (LEVEL + r'headamp\.gain', 0, 40),
         (r'ch\.\d+\.peq\.bands\.[0-3]\.freq', 20, 20000),
         (r'ch\.\d+\.peq\.bands\.[0-3]\.gain', -15, 15),
         (r'ch\.\d+\.peq\.bands\.[0-3]\.q', .1, 30),
         (r'ch\.\d+\.peq\.on', False, True)]
def read(port, path):
    try:
        v = ms.mix_value(port, path)
        if isinstance(v,str) and path.rsplit('.',1)[-1] in ('freq','gain','q','lvl','trim'):
            number=re.fullmatch(r'\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(k?hz|db)?\s*',v,re.I)
            if number: v=float(number[1])*(1000 if (number[2] or '').lower()=='khz' else 1)
        return None if isinstance(v, float) and not math.isfinite(v) else v
    except ms.MixError:
        return None

def parallel(fn, seq):
    return list(POOL.map(fn, seq))

def leaves(node, prefix=''):
    for key in node.get('val', []):
        yield prefix + str(key)
    for key, child in node.get('child', {}).items():
        yield from leaves(child, prefix + key + '.')

def freq_axis(obj):
    if isinstance(obj, dict):
        for key, v in obj.items():
            if ('freq' in key.lower() or 'rta' in key.lower()) and isinstance(v, list) and len(v)>8:
                if all(type(f) in (int,float) and 0<f<100000 for f in v) and all(a<b for a,b in zip(v,v[1:])):
                    return v
            axis = freq_axis(v)
            if axis: return axis
    if isinstance(obj,list):
        for entry in obj:
            axis=freq_axis(entry)
            if axis: return axis
    return []

def catalogue(port, refresh=False):
    with LOCK:
        old = CACHE.get(port)
        if old and not refresh: return old[1]
    targets = ms.mix_get(port,'mixTargets')['targets']
    buses = [dict(id=x['id'],name=x['name'],index=x['channelIndex']) for x in targets
             if x.get('isChannel') and (x.get('channelType') or {}).get('name')=='Mix' and x['id'] in range(12)]
    if not buses: raise ValueError('Connect Mixing Station to the SQ and retry.')
    with ms.MIX_OPENER.open(f'http://127.0.0.1:{port}/console/data/paths',timeout=8) as res:
        tree=json.load(res)
    branches = tree.get('child',{})
    ch = branches.get('ch',{}).get('child',{})
    available = [i for i in range(48) if str(i) in ch] if ch else list(range(48))
    def item(i):
        if read(port,f'ch.{i}.info.isActive') in (False,0,'false','off','0'): return None
        return dict(index=i,name=read(port,f'ch.{i}.cfg.name') or f'Input {i+1:02}')
    channels = [c for c in parallel(item,available) if c]
    paths=set()
    for key,node in branches.items():
        if key not in ('ch','routing','headamp','fx'):
            paths.update(leaves(node,key+'.'))
    groups=[]; views=[]
    for p in sorted(paths):
        # Only group master switches, never channel membership bits.
        group_key=r'(?:muteGroups?|muteGrps?|muteG|mgrp|mg|mute|grp\.mute|groups\.mute)'
        switch=r'(?:on|mute|muted|active|state)'
        m=re.fullmatch(r'((?:[\w.]*\.)?'+group_key+r')\.(\d+)(?:\.'+switch+r')?',p,re.I)
        if not m:
            m=re.fullmatch(r'((?:[\w.]*\.)?'+group_key+r')\.'+switch+r'\.(\d+)',p,re.I)
        if m:
            root,idx=m.groups()
            namepath=next((k for k in (f'{root}.{idx}.name',f'{root}.name.{idx}') if k in paths),None)
            name=(read(port,namepath) if namepath else None) or f'Mute group {int(idx)+1}'
            groups.append(dict(path=p,name=name,index=int(idx),namePath=namepath))
    # Surface/view banks that the console actually publishes, in strip order.
    for root in sorted({p.rsplit('.',1)[0] for p in paths if p.endswith('.name')}):
        if not re.search('view|layer|bank',root,re.I): continue
        members=[p for p in paths if re.fullmatch(re.escape(root)+r'\.(?:(?:strips?|channels?|members?)\.)?\d+(?:\.(?:channelIndex|channel))?',p,re.I)]
        members.sort(key=lambda p:int(re.findall(r'\d+',p)[-1]))
        ids=parallel(lambda p:read(port,p),members)
        known={c['index'] for c in channels}
        ids=list(dict.fromkeys(i for i in ids if type(i) is int and i in known))
        if ids: views.append(dict(name=read(port,root+'.name') or root,ids=ids))
    info=ms.mix_get(port,'information')
    def types(obj):
        if isinstance(obj,dict):
            if 'offset' in obj and 'count' in obj: yield obj
            for v in obj.values(): yield from types(v)
        if isinstance(obj,list):
            for v in obj: yield from types(v)
    main=next((v['offset'] for v in types(info) if str(v.get('name','')).lower() in ('main','main lr','lr','lr mix','main mix','stereo master','main stereo')),None)
    dca=next((v['offset'] for v in types(info) if str(v.get('name','')).lower()=='dca'),None)
    result=dict(dca=dca,channels=channels,buses=buses,main=main,groups=groups,views=views,axis=freq_axis(info))
    # Global channel indices and mix-target IDs occupy different namespaces.
    fx_targets=[dict(id=t['id'],index=t['channelIndex'],name=t['name'],fx=True)
                for t in targets if t.get('isChannel') and
                (t.get('channelType') or {}).get('name','').casefold()=='fx send']
    fx_returns={}
    for kind in types(info):
        labels={re.sub(r'[^a-z]', '', str(kind.get(k,'')).lower()) for k in ('name','shortName')}
        if not labels.intersection({'fxreturn','fxreturns','fxret','fxrtn','effectreturn'}): continue
        for n in range(kind['count']):
            i=kind['offset']+n
            if str(i) not in ch or i in fx_returns: continue
            c=item(i)
            if c:
                fx_returns[i]=dict(c,fx='return',label='FX RTN '+str(n+1))
    fx_masters=[dict(index=t['index'],name=t['name'],fx='master',label='FX SEND '+str(n+1))
                for n,t in enumerate(fx_targets)]
    result.update(fxTargets=fx_targets,fxChannels=[*fx_returns.values(),*fx_masters])
    routes=set()
    for i in list(available)+list(fx_returns):
        node=ch.get(str(i),{}).get('child',{}).get('levelData',{}).get('child',{})
        for t in fx_targets:
            for leaf in node.get(str(t['id']),{}).get('val',[]):
                if leaf in ('lvl','on'): routes.add(f"ch.{i}.levelData.{t['id']}.{leaf}")
    result['fxRoutes']=sorted(routes)
    mixes={b['index'] for b in buses}
    if main is None:
        # Identify the LR channel by the published strip name among GEQ outputs.
        for key,node in ch.items():
            if key.isdecimal() and int(key) not in mixes and 'geq' in node.get('child',{}):
                if str(read(port,f'ch.{key}.cfg.name')).lower() in ('lr','lr mix','main','main lr'):
                    main=result['main']=int(key); break
    result['mainName']=(read(port,f'ch.{main}.cfg.name') or 'Main LR') if main is not None else 'Main LR'
    result['geq']=geq_controls(ch,mixes|{main})
    options={}
    sample=available[0] if available else None
    if sample is not None:
        for b in (0,3):
            path=f'ch.{sample}.peq.bands.{b}.type'
            try: options[str(b)]=enum_values(ms.mix_get(port,'data/definitions2/'+path))
            except ms.MixError: options[str(b)]={}
            current=read(port,path)
            if isinstance(current,str) and current.lower() in ('bell','shelf','hpf','lpf'):
                options[str(b)].update({k:k if not current.islower() else k.lower() for k in ('Bell','Shelf','HPF' if b==0 else 'LPF')})
    result['hpf']=[i for i in available if 'freq' in ch.get(str(i),{}).get('child',{}).get('preamp',{}).get('child',{}).get('filter',{}).get('child',{}).get('0',{}).get('val',[])]
    result['dynamicsChannels']={int(k):[kind for kind in ('gate','dyn') if 'on' in node.get('child',{}).get(kind,{}).get('val',[])]
                                for k,node in ch.items() if k.isdecimal()}
    result['membershipPaths']={}
    for idx,node in ch.items():
        if not idx.isdecimal():continue
        group_node=node.get('child',{}).get('grp',{})
        result['membershipPaths'][int(idx)]=[(kind,int(num),f'ch.{idx}.grp.{path}')
            for path in leaves(group_node)
            if (match:=re.fullmatch(r'([\w-]+)\.(\d+)(?:\.on)?',path))
            for kind,num in [match.groups()]]
    result['rtaPaths']=sorted(p for p in paths if 'rta' in p.lower())[:48]
    # Only bind a shared analyser automatically when the console exposes an
    # explicit analyser number and a global channel-index source readback.
    source_paths={}
    for path in result['rtaPaths']:
        source=re.fullmatch(r'(?:.*\.)?rta\.([01])\.(?:source\.|src\.)?channelIndex',path,re.I)
        if source: source_paths[int(source[1])]=path
    result['rtaSources']=source_paths
    result['types']=options
    with LOCK: CACHE[port]=(time.monotonic(),result)
    return result

GEQ_FREQ = (31.5,40,50,63,80,100,125,160,200,250,315,400,500,630,800,1000,1250,1600,2000,2500,3150,4000,5000,6300,8000,10000,12500,16000)

def geq_controls(channels, outputs):
    result = {}
    for idx in outputs:
        if idx is None: continue
        node = channels.get(str(idx), {}).get('child', {}).get('geq', {})
        branches = {}
        for path in leaves(node):
            match = re.fullmatch(r'((?:[\w]+\.)*)(\d+)(?:\.(?:gain|lvl|level|val))?', path)
            if match:
                branches.setdefault(match[1], {})[int(match[2])] = f'ch.{idx}.geq.{path}'
        for mapping in branches.values():
            keys = sorted(mapping)
            if keys in (list(range(28)), list(range(1,29))) or keys in ([int(x) for x in GEQ_FREQ],[round(x) for x in GEQ_FREQ]):
                result[str(idx)] = [mapping[k] for k in keys]
                break
    return result

def enum_values(obj):
    """Extract only explicitly labelled choices. Numeric codes vary by desk."""
    options = {}
    def add(label, code):
        if not isinstance(label,str) or type(code) not in (int,str): return
        name = re.sub('[^a-z]','',label.lower())
        for kind,aliases in {'HPF':('hpf','highpass','lowcut'), 'LPF':('lpf','lowpass','highcut'),
                             'Bell':('bell','peak','peq','parametric'), 'Shelf':('shelf','lowshelf','highshelf')}.items():
            if name in aliases: options[kind] = code
    def walk(value):
        if isinstance(value,list):
            for i,v in enumerate(value):
                if isinstance(v,str): add(v,i)
                elif isinstance(v,dict): add(v.get('name',v.get('label')),v.get('value',v.get('id',v.get('index',i))))
                walk(v)
        elif isinstance(value,dict):
            for k,v in value.items():
                if k.isdecimal(): add(v,int(k))
                if type(v) is int: add(k,v)
                if isinstance(v,(list,dict)): walk(v)
    walk(obj)
    return options

def decode_spectrum(body):
    if not isinstance(body,dict):
        return []
    if isinstance(body.get('b'),str):
        raw=body['b']
        data=base64.b64decode(raw+'='*(-len(raw)%4),validate=True)
        if len(data)%2: return []
        bins=[v/100 for v, in struct.iter_unpack('!h',data)]
    else:
        bins=body.get('v',[])
        if isinstance(bins,list) and bins and isinstance(bins[0],list):
            rows=bins
            if len(rows)==1:
                bins=rows[0]
            elif all(isinstance(row,list) and len(row)==1 for row in rows):
                bins=[row[0] for row in rows]
            else:
                return []
    return bins if isinstance(bins,list) and 8<=len(bins)<=500 and all(type(x) in (float,int) and math.isfinite(x) for x in bins) else []

def spectrum(port,index,kind=10):
    key=(port,index,kind)
    with LOCK:
        now=time.monotonic()
        if key not in RTA:
            feed=RTA[key]={'until':now+3,'stamp':0,'bins':[], 'frames':0,
                           'attempts':0,'changes':0,'note':'Connecting to SQ RTA','route':'',
                           'packet':{},'index':index,'binary':False,'lastChange':0}
            threading.Thread(target=rta_worker,args=(key,feed),daemon=True).start()
        feed=RTA[key]
        feed['until']=now+3
        fresh=now-feed['stamp']<1 and feed['frames']>0
        details={k:feed[k] for k in ('index','attempts','frames','changes','note','route','packet','binary')}
        details['ageMs']=round(1000*(now-feed['stamp'])) if feed['frames'] else None
        details['steadySeconds']=round(now-feed['lastChange'],1) if fresh else None
        return (feed['bins'] if fresh else [], feed['note'],details)

def decode_channel_meter(body):
    if not isinstance(body,dict):
        return []
    encoded=body.get('b')
    if isinstance(encoded,str):
        try:
            raw=base64.b64decode(encoded+'='*(-len(encoded)%4),validate=True)
        except ValueError:
            return []
        if len(raw) not in (2,4):
            return []
        values=[value/100 for value, in struct.iter_unpack('!h',raw)]
    else:
        values=body.get('v')
        if isinstance(values,list) and len(values)==1:
            values=values[0]
    peak=ms.meter_group_peak(values)
    return [] if peak is None else [peak]

def decode_dynamics(body):
    if not isinstance(body,dict):return []
    raw=body.get('b')
    if isinstance(raw,str):
        try:data=base64.b64decode(raw+'='*(-len(raw)%4),validate=True)
        except ValueError:return []
        if len(data)%2:return []
        values=[x/100 for x, in struct.iter_unpack('!h',data)]
    else:
        values=body.get('v')
        if isinstance(values,list) and len(values)==1:values=values[0]
    return values if isinstance(values,list) and 3<=len(values)<=6 and all(type(x) in (float,int) and math.isfinite(x) for x in values) else []

def rta_worker(key,feed):
    port,index,kind=key
    attempt=0
    try:
        while time.monotonic()<feed['until']:
            binary=bool(attempt%2)
            with LOCK:feed.update(attempts=attempt+1,binary=binary)
            try:
                with ms.meter_connection(port,'/' if attempt%4<2 else '/ws') as (sock,stream,route):
                    with LOCK:feed['route']=route
                    msg={'method':'POST','path':'/console/metering2/subscribe','body':{'id':7,'interval':65,'binary':binary,'params':[{'type':kind,'index':index}]}}
                    ms.meter_send_frame(sock,1,json.dumps(msg).encode())
                    last=time.monotonic()
                    for raw in ms.meter_messages(sock,stream):
                        if time.monotonic()>feed['until']:return
                        if time.monotonic()-last>2:raise OSError('No frequency bands received')
                        if not raw:continue
                        pkt=json.loads(raw)
                        if not isinstance(pkt,dict):continue
                        route=str(pkt.get('path',''))
                        if '/metering' not in route:continue
                        body=pkt.get('body')
                        problem=pkt.get('error') or (body.get('errorMsg') if isinstance(body,dict) else '')
                        if problem:raise ValueError(str(problem)[:220])
                        if route!='/console/metering2/7':continue
                        if kind==10:
                            bins=decode_spectrum(body)
                        elif kind==1:
                            bins=decode_dynamics(body)
                        else:
                            bins=decode_channel_meter(body)
                        with LOCK:
                            feed['packet']={'keys':sorted(body) if isinstance(body,dict) else [],'bands':len(bins)}
                            if bins:
                                last=time.monotonic()
                                if feed['bins']!=bins:
                                    feed['changes']+=1
                                    feed['lastChange']=last
                                feed.update(stamp=last,bins=bins,note='Live',frames=feed['frames']+1)
            except (OSError,ValueError) as error:
                with LOCK:feed['note']='SQ RTA '+str(index)+' · '+(str(error) or type(error).__name__)
            attempt+=1
            time.sleep(.25)
    finally:
        with LOCK:RTA.pop(key,None)

INPUT_LOCKS = [threading.Lock() for _ in range(48)]

def switch(value):
    if isinstance(value,str): value=value.strip().lower()
    if value in (True, 1, '1', 'true', 'on'): return True
    if value in (False, 0, '0', 'false', 'off'): return False
    return None

def input_controls(port, i):
    path = f'ch.{i}.'
    pad = switch(read(port, path+'headamp.pad'))
    phantom = switch(read(port, path+'headamp.+48v'))
    gain = read(port, path+'headamp.gain')
    trim = read(port, path+'preamp.trim')
    # Some desks expose the common headamp switch paths on digital strips.
    # Prefer a published source label when the SQ supplies one.
    source = read(port,path+'routing.srcCfg.0')
    if isinstance(source,str) and re.search(r'\b(?:USB|Dante|MADI|Waves|AES(?:3|67)?|S/?PDIF|SQ[ -]?Drive|I/O\s*Port)(?=\d|\b)',source,re.I):
        pad = phantom = None
    analog = pad is not None or phantom is not None
    if type(gain) not in (int, float): gain = None
    if type(trim) not in (int, float): trim = None
    if analog:
        level = None if gain is None else gain + (trim or 0) - (20 if pad else 0)
    else:
        level = trim
    return dict(i=i, level=level, gain=gain, trim=trim, pad=pad, phantom=phantom, analog=analog, on=None)

def set_stage(port, path, target, previous):
    if previous == target: return
    ms.mix_write_post(port, path, target)
    for delay in (0, .04, .08, .15):
        if delay: time.sleep(delay)
        actual = read(port, path)
        if type(target) is bool:
            if switch(actual) is target: return
        elif type(actual) in (int,float) and abs(actual-target) <= .51: return
    raise ValueError('SQ did not confirm '+path+'. Check the strip readback.')

def set_input(port, i, control, value):
    with INPUT_LOCKS[i]:
        state = input_controls(port,i)
        gain,trim,pad = (state[k] for k in ('gain','trim','pad'))
        new_gain,new_trim,new_pad = gain,trim,pad
        if control == 'phantom':
            if type(value) is not bool or state['phantom'] is None: raise ValueError('Phantom power unavailable.')
            set_stage(port,f'ch.{i}.headamp.+48v',value,state['phantom'])
        elif control == 'padPreset':
            if type(value) is not int or value not in (-40,-20,0) or pad is None:
                raise ValueError('SQ pad unavailable.')
            if value == -40 and trim is None: raise ValueError('The −40 dB preset needs input trim.')
            new_pad = value != 0
            if trim is not None: new_trim = -20 if value == -40 else 0
        elif control == 'inputGain':
            if type(value) not in (float,int) or not -40 <= value <= 40 or state['level'] is None:
                raise ValueError('Input gain unavailable or out of range.')
            if not state['analog']:
                if trim is None: raise ValueError('Input trim unavailable.')
                new_trim = max(-24,min(24,value))
            else:
                # Retain the current pad unless the requested attenuation needs it.
                if value < (-24 if trim is not None else 0) and pad is not None: new_pad = True
                total = value + (20 if new_pad else 0)
                new_gain = max(0,min(60,total-(trim or 0)))
                if trim is not None: new_trim = max(-24,min(24,total-new_gain))
        else: raise ValueError('Unknown input control.')
        stages = [('headamp.pad',pad,new_pad,-20),('preamp.trim',trim,new_trim,1),('headamp.gain',gain,new_gain,1)]
        changes = [(weight*(new-old),key,new,old) for key,old,new,weight in stages
                   if new is not None and old is not None and new != old]
        # Attenuate first when moving between analogue and digital gain stages.
        for _,key,new,old in sorted(changes):
            set_stage(port,f'ch.{i}.'+key,new,old)
        return input_controls(port,i)


def host_routes(data):
    path=Path(data)/'sq_spectrum_returns.json'
    with LOCK:
        return json.loads(path.read_text('utf-8-sig')) if path.exists() else {}

def save_host_route(data,key,route):
    path=Path(data)/'sq_spectrum_returns.json'
    with LOCK:
        routes=host_routes(data)
        if route: routes[key]=route
        else: routes.pop(key,None)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
            json.dump(routes,f)
        Path(f.name).replace(path)

def capture_request(action,**args):
    import native_audio_bridge
    try: reply=native_audio_bridge.request(dict(action=action,**args))
    except Exception as error: raise ValueError('Show-PC capture unavailable: '+str(error)) from error
    if not isinstance(reply,dict): raise ValueError('No native audio response.')
    if reply.get('error'): raise ValueError(str(reply['error']))
    return reply

def selection_identity(value):
    """Extract an index or reported display name from a selected-channel reply."""
    if type(value) is int: return value
    if isinstance(value,str):
        value=value.strip()
        return int(value) if value.isdecimal() else value or None
    if isinstance(value,dict):
        for key in ('channelIndex','index','selectedChannel','channel','value','name','channelName'):
            result=selection_identity(value.get(key))
            if result is not None:return result
    return None

RTA_SELECT_LOCK=threading.Lock()

def select_rta_source(port,index,paths):
    # The SQ's source enum reserves two entries ahead of the global strip indices.
    expected=index+2
    if 'rta.src' not in paths:
        raise ValueError('Mixing Station does not publish rta.src for the connected mixer.')
    def current():
        value=read(port,'rta.src')
        return value if type(value) in (float,int) and math.isfinite(value) else None
    actual=current()
    if actual is None: raise ValueError('SQ RTA source readback unavailable.')
    if actual==expected:return actual
    controls=[('rta.setSrcChIdx',index),('rta.src',expected)]
    errors=[]
    for path,value in controls:
        if path not in paths:continue
        try:
            ms.mix_write_post(port,path,value)
        except (OSError,ValueError) as exc:
            errors.append(f'{path}: {exc}')
        for delay in (0,.05,.10,.20,.30):
            if delay:time.sleep(delay)
            actual=current()
            if actual==expected:return actual
    detail='; '.join(errors)
    raise ValueError(f'SQ RTA reports {actual}, expected {expected}.'+(' '+detail if detail else ''))

def select_station(port,index,names,main):
    from urllib.parse import quote
    from urllib.error import HTTPError
    base=f'http://127.0.0.1:{port}/app/ui/selectedChannel'
    def get(suffix):
        with ms.MIX_OPENER.open(base+suffix,timeout=1.5) as res:
            raw=res.read(8192).decode('utf-8','replace').strip()
        try: result=json.loads(raw)
        except ValueError: result=raw
        if isinstance(result,dict) and (result.get('errorMsg') or result.get('error')):
            raise ValueError(str(result.get('errorMsg') or result['error'])[:180])
        return result
    label=names[index]
    unique=lambda name: bool(name and all(k==index or str(v).casefold()!=name.casefold() for k,v in names.items()))
    aliases=[label]
    if index==main:
        desk_label=read(port,f'ch.{index}.cfg.name')
        if isinstance(desk_label,str) and desk_label: aliases.insert(0,desk_label)
    aliases=[s for s in dict.fromkeys(aliases) if unique(s) and not s.isdecimal() and s not in ('.','..')]
    last='No selection readback'
    for selector in [str(index),*aliases]:
        try: get('/'+quote(selector,safe=''))
        except HTTPError as exc:
            if exc.code in (401,403):raise ValueError('Mixing Station denied channel selection. Check Web Access permissions.')
            last=str(exc);continue
        except ValueError as exc:
            last=str(exc);continue
        for delay in (.025,.075,.15):
            time.sleep(delay)
            try: actual=selection_identity(get(''))
            except (ValueError,OSError) as exc:
                last=str(exc);break
            if actual==index or (isinstance(actual,str) and actual.casefold() in {v.casefold() for v in aliases}):
                return dict(channel=index,verified=True,reported=actual)
            last='Mixing Station reports '+str(actual)[:90] if actual is not None else 'Unknown selected-channel response'
    return dict(channel=index,verified=False,detail=last)

def strip_processing(port,index,has_hpf):
    p=f'ch.{index}.'
    fields={
        'eqOn':'peq.on','comp':'dyn.on','gate':'gate.on','invert':'preamp.inv',
    }
    if has_hpf:
        fields.update(hpfOn='preamp.filter.0.on',hpfFreq='preamp.filter.0.freq')
    for i in range(4):
        for k in ('freq','gain','q')+(('type',) if i in (0,3) else ()):
            fields[f'{i}.{k}']=f'peq.bands.{i}.{k}'
    values=dict(zip(fields,parallel(lambda path:read(port,p+path),fields.values())))
    return dict(i=index,on=values['eqOn'],comp=switch(values['comp']),gate=switch(values['gate']),
                invert=switch(values.get('invert')),hpf=dict(on=switch(values.get('hpfOn')),freq=values.get('hpfFreq')),
                bands=[{k.split('.',1)[1]:v for k,v in values.items() if k.startswith(f'{j}.')} for j in range(4)])

def pan_value(port,path):
    value=read(port,path)
    return value if type(value) in (int,float) and -100<=value<=100 else None

PROCESSING_FIELDS={
    'dyn.on':bool, 'dyn.thr':(-100,20), 'dyn.ratio':(1,100),
    'dyn.attack':(0,500), 'dyn.release':(0,5000), 'dyn.gain':(-30,30),
    'gate.on':bool, 'gate.thr':(-100,20), 'gate.range':(-100,100),
    'gate.attack':(0,500), 'gate.hold':(0,5000), 'gate.release':(0,5000),
    'preamp.inv':bool, 'delay.on':bool, 'delay.time':(0,682),
}

def processing_value(port,path,limits):
    value=read(port,path)
    if limits is bool:return switch(value)
    if isinstance(value,str):
        match=re.fullmatch(r'\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(dB|ms|s|:1)?\s*',value,re.I)
        if match:value=float(match[1])*(1000 if (match[2] or '').lower()=='s' else 1)
    return value if type(value) in (int,float) and limits[0]<=value<=limits[1] else None

def handle(h,data):
    if h.guest_host() or not h.mc_authorized() or getattr(h,'pad_role',None):
        return h.send(403,{'error':'Operator login required.'})
    if h.command!='POST' or urlsplit(h.headers.get('Origin','')).netloc.lower()!=h.headers.get('Host','').lower():
        return h.send(403,{'error':'Open Mixer from the operator workspace.'})
    try:
        body=ms.mix_body(h); op=body.get('op')
        port=int(ms.mix_load(Path(data)).get('port',8080))
        cat=catalogue(port, op=='catalogue'); inputs={v['index'] for v in cat['channels']}
        fx={c['index']:c for c in cat['fxChannels']}
        fx_ids={t['id'] for t in cat['fxTargets']}
        strips=inputs|set(fx)
        masters={b['index'] for b in cat['buses']}|{cat['main']}
        masters.discard(None)
        eqs=strips|masters
        names={c['index']:c['name'] for c in [*cat['channels'],*cat['fxChannels'],*cat['buses']]}
        if cat['main'] is not None: names[cat['main']]=cat['mainName']
        def view_slots(saved):
            stored=saved.get('',{})
            occupied=set()
            slots={}
            names=[n for n,ids in saved.items() if n and isinstance(ids,list)]
            for name in names:
                slot=stored.get(name) if isinstance(stored,dict) else None
                if type(slot) is int and 0<=slot<=4095 and slot not in occupied:
                    slots[name]=slot
                    occupied.add(slot)
            for name in names:
                if name not in slots:
                    slot=next(i for i in range(len(occupied)+1) if i not in occupied)
                    slots[name]=slot
                    occupied.add(slot)
            return slots
        def saved_views():
            path=Path(data)/'sq_desk_views.json'
            with LOCK: saved=json.loads(path.read_text('utf-8-sig')) if path.exists() else {}
            return [dict(name=n,slot=slot,ids=[i for i in saved[n] if type(i) is int and i in eqs],operator=True)
                    for n,slot in sorted(view_slots(saved).items(),key=lambda pair:pair[1])]
        def route_key(i):return f'{port}/{i}/{names[i]}'
        if op=='catalogue':
            with LOCK: MEMBERSHIPS.pop(port,None)
            saved=host_routes(data)
            return h.send(200,dict(cat,customViews=saved_views(),hostRoutes={i:saved[route_key(i)] for i in names if route_key(i) in saved}))
        if op=='hostDevices':return h.send(200,capture_request('desk-capture-devices'))
        if op=='hostMap':
            i=body.get('channel')
            if type(i)!=int or i not in names: raise ValueError('Unknown SQ target.')
            name,lanes=body.get('device'),body.get('lanes')
            route=None
            if name is not None:
                devices=capture_request('desk-capture-devices')['devices']
                d=next((x for x in devices if x['name']==name),None)
                if not d or not isinstance(lanes,list) or len(lanes) not in (1,2) or any(type(n)!=int or not 0<=n<d['channels'] for n in lanes):
                    raise ValueError('Choose an available SQ return.')
                route=dict(device=name,lanes=lanes)
            save_host_route(data,route_key(i),route)
            return h.send(200,{'route':route})
        ids=body.get('ids',[])
        allowed_ids=eqs if op in ('meters','stripHeaders','bank','saveView') else strips
        if not isinstance(ids,list) or len(ids)>len(allowed_ids) or any(type(i)!=int or i not in allowed_ids for i in ids): raise ValueError('Unknown SQ input.')
        bus=body.get('bus',-1)
        if bus!=-1 and bus not in fx_ids and bus not in [b['id'] for b in cat['buses']]: raise ValueError('Unknown SQ mix.')
        prefix='mix' if bus==-1 else f'mix.sends.{bus}'
        if bus in fx_ids: prefix=f'levelData.{bus}'
        if op=='stripHeaders':
            result={'headers':[strip_processing(port,i,i in cat['hpf']) for i in ids[:24]]}
        elif op=='bank':
            gain=body.get('gain') is True
            mute_groups=[] if gain else [g for g in cat['groups'] if switch(read(port,g['path'])) is True]
            dcas=[] if gain or cat['dca'] is None else [
                g for g in range(8) if switch(read(port,f"ch.{cat['dca']+g}.mix.on")) is False]
            def inherited(i):
                root=f'ch.{i}.'
                reasons=[g['name'] for g in mute_groups if switch(read(port,root+f"grp.mute.{g['index']}")) is True]
                reasons.extend(f'DCA {g+1}' for g in dcas if switch(read(port,root+f'grp.dca.{g}')) is True)
                return reasons
            cold=body.get('cold',[])
            cold={i for i in cold if type(i) is int} if isinstance(cold,list) else set()
            def strip(i):
                if gain and i in inputs: return input_controls(port,i)
                if gain: raise ValueError("FX channels have no input gain.")
                if i in cold:
                    path=f'ch.{i}.'+('mix' if i in masters else prefix)+'.lvl'
                    return dict(i=i,level=read(port,path),cold=True)
                p=f'ch.{i}.'; route='mix' if i in masters else prefix; f=route+'.lvl'
                row=dict(i=i,level=read(port,p+f),on=read(port,p+route+'.on'))
                linked=inherited(i)
                if route!='mix' and switch(read(port,p+'mix.on')) is False:
                    # A channel-wide mute applies even if this send is enabled.
                    if not linked or switch(read(port,p+'mix.rawOn')) is False:
                        linked.insert(0,'Channel mute')
                row['muteDependencies']=linked
                if body.get('pan') is True:row['pan']=pan_value(port,p+route+'.pan')
                return row
            result={'strips':parallel(strip,ids)}
            if not gain and body.get('master') is True:
                i=cat['main'] if bus==-1 else next((t['index'] for t in [*cat['buses'],*cat['fxTargets']] if t['id']==bus),None)
                if i is not None:
                    p=f'ch.{i}.mix.'
                    result['master']=dict(i=i,level=read(port,p+'lvl'),on=read(port,p+'on'),muteDependencies=inherited(i))
                    if body.get('pan') is True:result['master']['pan']=pan_value(port,p+'pan')
        elif op=='rtaReport':
            rpaths=cat.get('rtaPaths',[])
            result={'rtaControls':dict(zip(rpaths,parallel(lambda p:read(port,p),rpaths))),
                    'reportedFrequencyAxis':cat.get('axis',[])}
        elif op=='focus':
            i=body.get('channel')
            if type(i) is not int or i not in eqs:raise ValueError('Unknown SQ processing target.')
            with RTA_SELECT_LOCK:
                result=select_station(port,i,names,cat['main'])
                if result.get('verified'):
                    result['rtaSource']=select_rta_source(port,i,cat['rtaPaths'])
        elif op=='meters':
            idx=body.get('rtaIndex',0)
            if type(idx)!=int or idx not in ({0,1}|eqs): raise ValueError('Unknown RTA index.')
            regular=[i+1 for i in ids if i in inputs]
            selected=body.get('target')
            if body.get('rta') and type(selected) is int and selected in inputs and selected+1 not in regular:
                regular.append(selected+1)
            values,_=ms.meter_snapshot(port,regular) if regular else ({},'')
            levels={i-1:v for i,v in values.items()}
            for i in ids:
                if i in fx or i in masters:
                    samples,_,_=spectrum(port,i,0)
                    if samples: levels[i]=max(samples)
            if body.get('rta') and type(selected) is int and selected in eqs and selected not in levels and selected not in inputs:
                samples,_,_=spectrum(port,selected,0)
                if samples: levels[selected]=max(samples)
            result=dict(levels=levels,bins=[],note='',trace={})
            activity={}; dynamics_meters={}
            requested=body.get('dynamics',[])
            if isinstance(requested,list):
                for i in dict.fromkeys(x for x in requested[:24] if type(x) is int and x in ids):
                    fields=cat['dynamicsChannels'].get(i,[])
                    if not fields:continue
                    sample,_,_=spectrum(port,i,1)
                    count=len(fields)*2
                    if len(sample)-count not in (1,2):continue
                    dynamics_meters[i]={kind:dict(input=sample[-count+2*n],gr=sample[-count+2*n+1]) for n,kind in enumerate(fields)}
                    activity[i]={kind:meter['gr'] < -.5 for kind,meter in dynamics_meters[i].items()}
            result['dynamics']=activity
            result['dynamicsMeters']=dynamics_meters

            if body.get('host') and idx in names:
                route=host_routes(data).get(route_key(idx))
                if not route: result['note']='Choose the SQ recording endpoint and return for '+names[idx]
                else:
                    try:
                        sample=capture_request('desk-capture-spectrum',**route)
                        result.update(bins=sample['bins'],axis=sample['axis'],note=sample['note'],
                                      trace=dict(frames=sample['frames'],**route))
                    except ValueError as exc:result['note']=str(exc)
            elif body.get('rta'):
                bins,note,trace=spectrum(port,idx)
                trace['floor']=bool(bins) and max(bins)<=-109.9
                alternatives=[]
                if body.get('follow') and (not bins or trace['floor']):
                    for analyser in (0,1):
                        if analyser==idx: continue
                        shared,_,detail=spectrum(port,analyser)
                        if shared and max(shared)>-109.9:
                            source_path=cat['rtaSources'].get(analyser)
                            source_idx=read(port,source_path) if source_path else None
                            confirmed=False
                            if source_path:
                                now=time.monotonic()
                                with LOCK:
                                    key=(port,analyser)
                                    previous,since,seen=RTA_BINDINGS.get(key,(None,now,0))
                                    if previous!=source_idx or now-seen>1:since=now
                                    RTA_BINDINGS[key]=(source_idx,since,now)
                                age=detail.get('ageMs')
                                confirmed=type(source_idx) is int and source_idx==idx and age is not None and now-age/1000>since+.08
                            if confirmed:
                                # Require a fresh frame captured after the binding was observed.
                                bins,note,trace=shared,'Live',dict(detail,boundIndex=analyser,floor=False)
                                break
                            alternatives.append(dict(index=analyser,peak=max(shared),frames=detail['frames']))
                trace['targetLevelDb']=levels.get(selected)
                trace['targetIndex']=selected
                result.update(bins=bins,note=note,trace=trace,alternatives=alternatives)
        elif op=='eq':
            i=body['channel']
            if i not in eqs or i is None: raise ValueError('Unknown PEQ channel.')
            def band(b):
                p=f'ch.{i}.peq.bands.{b}.'
                return {k:read(port,p+k) for k in ('freq','gain','q','type') if k!='type' or b in (0,3)}
            result={'bands':parallel(band,range(4)),'on':read(port,f'ch.{i}.peq.on')}
            keys=list(PROCESSING_FIELDS)
            root=f'ch.{i}.'
            result['channelName']=read(port,root+'cfg.name')
            result['processing']=dict(zip(keys,parallel(lambda k:processing_value(port,root+k,(0,341) if k=='delay.time' and i in inputs else PROCESSING_FIELDS[k]),keys)))
            if i in cat['hpf']:
                result['hpf']={k:read(port,f'ch.{i}.preamp.filter.0.{k}') for k in ('freq','on')}
        elif op=='geq':
            paths=cat['geq'].get(str(body.get('channel')),[])
            result={'values':parallel(lambda p:read(port,p),paths)}
        elif op=='shape':
            i=body.get('channel'); b=body.get('band'); kind=body.get('kind')
            options=cat['types'].get(str(b),{})
            if i is None or i not in eqs or b not in (0,3) or kind not in options: raise ValueError('This mode is unavailable.')
            p=f'ch.{i}.peq.bands.{b}.type'
            if read(port,p) is None: raise ValueError('Band mode unavailable.')
            ms.mix_write_post(port,p,options[kind])
            for _ in range(6):
                if str(read(port,p)).lower()==str(options[kind]).lower():break
                time.sleep(.05)
            else: raise ValueError('SQ did not confirm the filter mode.')
            result={'ok':True}
        elif op=='renameChannel':
            i=body.get('channel')
            value=body.get('name')
            if type(i) is not int or i not in eqs or not isinstance(value,str) or not 1<=len(value.strip())<=24:
                raise ValueError('Enter a valid channel name.')
            path=f'ch.{i}.cfg.name'
            if not isinstance(read(port,path),str):raise ValueError('This strip does not expose a writable name.')
            value=value.strip()
            ms.mix_write_post(port,path,value)
            for delay in (.03,.08,.15):
                time.sleep(delay)
                actual=read(port,path)
                if actual==value:break
            else:raise ValueError('SQ did not confirm the requested name. Current name: '+str(actual))
            with LOCK:
                CACHE.pop(port,None)
                MEMBERSHIPS.pop(port,None)
            route=host_routes(data).get(route_key(i))
            if route:save_host_route(data,f'{port}/{i}/{actual}',route)
            result={'name':actual}
        elif op=='editGroup':
            match=re.fullmatch(r'(dca|mute):(\d{1,2})',str(body.get('group','')))
            if not match: raise ValueError('Choose an SQ DCA or mute-group slot.')
            kind,n=match[1],int(match[2])
            group=next((g for g in cat['groups'] if g['index']==n),None) if kind=='mute' else None
            dca=cat['dca']
            if not 0<=n<=7: raise ValueError('Unknown SQ group slot.')
            if body.get('action')=='name':
                value=str(body.get('name','')).strip()
                path=(group or {}).get('namePath') if kind=='mute' else f'ch.{dca+n}.cfg.name' if dca is not None else None
                if not value or len(value)>24 or not path or not isinstance(read(port,path),str):
                    raise ValueError('This slot does not expose a writable name, or the name is invalid.')
                ms.mix_write_post(port,path,value)
                for delay in (.03,.08,.15):
                    time.sleep(delay)
                    actual=read(port,path)
                    if actual==value:break
                else:raise ValueError('SQ did not confirm the requested name. Current name: '+str(actual))
                with LOCK:CACHE.pop(port,None)
            elif body.get('action')=='member':
                i=body.get('channel'); value=body.get('enabled')
                if type(i) is not int or i not in eqs or type(value) is not bool:raise ValueError('Invalid group assignment.')
                path=next((p for k,j,p in cat['membershipPaths'].get(i,[]) if k==kind and j==n),f'ch.{i}.grp.{kind}.{n}')
                current=switch(read(port,path))
                if current is None:raise ValueError('The SQ does not expose this assignment.')
                set_stage(port,path,value,current)
            else:raise ValueError('Unknown group edit.')
            with LOCK: MEMBERSHIPS.pop(port,None)
            result={'ok':True}
        elif op=='viewGroups':
            catalog={}
            for g in cat['groups']:
                catalog[('mute',g['index'])]=g['name']
            dca_indices=set(range(8)) if cat['dca'] is not None else set()
            for i in eqs:
                dca_indices.update(n for kind,n,_ in cat['membershipPaths'].get(i,[]) if kind=='dca')
            if cat['dca'] is not None:
                order=sorted(dca_indices)
                labels=parallel(lambda n:read(port,f"ch.{cat['dca']+n}.cfg.name"),order)
                catalog.update({('dca',n):label or f'DCA {n+1}' for n,label in zip(order,labels)})
            def memberships(i):
                paths={(kind,n):p for kind,n,p in cat['membershipPaths'].get(i,[])}
                for kind,n in catalog:
                    paths.setdefault((kind,n),f'ch.{i}.grp.{kind}.{n}')
                return [(kind,n,value) for (kind,n),p in paths.items() if (value:=switch(read(port,p))) is not None]
            order=sorted(eqs)
            by_group={}; eligible={}
            for i,keys in zip(order,VIEW_POOL.map(memberships,order)):
                for kind,n,value in keys:
                    key=(kind,n)
                    eligible.setdefault(key,[]).append(i)
                    if value:by_group.setdefault(key,[]).append(i)
            for kind,n in eligible:
                label={'dca':'DCA','mute':'Mute Group'}.get(kind,kind.replace('_',' ').title())
                catalog.setdefault((kind,n),f'{label} {n+1}')
            renameable={('mute',g['index']) for g in cat['groups'] if g.get('namePath')}
            if dca_indices and cat['dca'] is not None:renameable.update(('dca',n) for n in dca_indices)
            result={'groups':[dict(key=f'{kind}:{n}',kind=kind,name=label,ids=by_group.get((kind,n),[]),
                                   eligible=eligible.get((kind,n),[]),renameable=(kind,n) in renameable)
                              for (kind,n),label in sorted(catalog.items())]}
        elif op=='customViews':
            result={'views':saved_views()}
        elif op in ('saveView','deleteView','renameView'):
            name=str(body.get('name','')).strip()
            if not name or len(name)>40 or (op=='saveView' and not ids and body.get('empty') is not True): raise ValueError('Choose channels and enter a view name (up to 40 characters).')
            path=Path(data)/'sq_desk_views.json'
            with LOCK:
                saved=json.loads(path.read_text('utf-8-sig')) if path.exists() else {}
                slots=view_slots(saved)
                if op=='deleteView':
                    saved.pop(name,None)
                    slots.pop(name,None)
                elif op=='renameView':
                    previous=body.get('previous')
                    if not isinstance(previous,str) or previous not in saved:raise ValueError('That saved view no longer exists.')
                    if previous!=name and name in saved:raise ValueError('That view name is already in use.')
                    saved={(name if k==previous else k):v for k,v in saved.items()}
                    slots[name]=slots.pop(previous)
                else:
                    if not ids and name not in saved:raise ValueError('Choose at least one channel for a new view.')
                    slot=body.get('slot')
                    if name not in slots and type(slot) is int:
                        if slot not in range(8) or slot in slots.values():raise ValueError('This view slot is already in use or out of range.')
                        slots[name]=slot
                    saved[name]=list(dict.fromkeys(ids))
                saved['']=slots
                with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
                    json.dump(saved,f,ensure_ascii=False)
                Path(f.name).replace(path)
            result={'ok':True}
        elif op=='views':
            saved=saved_views()
            with LOCK: previous=MEMBERSHIPS.get(port)
            if previous and time.monotonic()-previous[0]<60:
                return h.send(200,{'views':previous[1]+saved})
            views=list(cat['views'])
            def members(i):
                return [g for g in range(8) if read(port,f'ch.{i}.grp.dca.{g}') in (True,1,'true','on','1')]
            ordered=sorted(inputs)
            grouped=list(zip(ordered,VIEW_POOL.map(members,ordered)))
            for g in range(8):
                members_of_group=[i for i,groups in grouped if g in groups]
                if not members_of_group: continue
                label=read(port,f"ch.{cat['dca']+g}.cfg.name") if cat['dca'] is not None else None
                views.append(dict(name='DCA · '+(label or str(g+1)),ids=members_of_group))
            with LOCK: MEMBERSHIPS[port]=(time.monotonic(),views)
            result={'views':views+saved}
        elif op=='groups':
            result={'values':parallel(lambda g:read(port,g['path']),cat['groups'])}
        elif op=='write':
            p=body['path']; v=body['value']
            control=re.fullmatch(r'ch\.(\d+)\.(inputGain|padPreset|phantom)',p)
            if control:
                i=int(control[1])
                if i not in inputs: raise ValueError('Unknown SQ input.')
                row=set_input(port,i,control[2],v)
                return h.send(200,dict(value=row['level'],strip=row))
            pan=re.fullmatch(r'ch\.(\d+)\.(mix(?:\.sends\.(\d+))?)\.pan',p)
            if pan:
                i=int(pan[1])
                send=pan[3]
                allowed=(i in eqs if send is None else i in strips and int(send) in {b['id'] for b in cat['buses']})
                if not allowed or type(v) not in (int,float) or not -100<=v<=100:
                    raise ValueError('Unknown SQ balance control.')
                previous=pan_value(port,p)
                if previous is None: raise ValueError('This bus or channel does not expose balance.')
                set_stage(port,p,v,previous)
                return h.send(200,dict(value=pan_value(port,p)))
            processor=re.fullmatch(r'ch\.(\d+)\.(.+)',p)
            if processor and processor[2] in PROCESSING_FIELDS:
                i,key=int(processor[1]),processor[2]
                limits=(0,341) if key=='delay.time' and i in inputs else PROCESSING_FIELDS[key]
                valid=type(v) is bool if limits is bool else type(v) in (int,float) and limits[0]<=v<=limits[1]
                if i not in eqs or not valid or processing_value(port,p,limits) is None:
                    raise ValueError('SQ processing control unavailable or out of range.')
                ms.mix_write_post(port,p,v)
                for delay in (0,.05,.10,.20):
                    if delay: time.sleep(delay)
                    actual=processing_value(port,p,limits)
                    if actual is not None and (actual is v if limits is bool else abs(actual-v)<=.51):
                        return h.send(200,{'value':actual})
                raise ValueError('SQ did not confirm the processing change.')
            group=p in [g['path'] for g in cat['groups']]
            limits=next(((a,b) for regex,a,b in RULES if re.fullmatch(regex,p)),None)
            fx_path=p in cat['fxRoutes']
            match=re.fullmatch(r'ch\.(\d+)\.mix(?:\.sends\.(\d+))?\.(lvl|on)',p)
            if match and int(match[1]) in fx:
                send=match[2]
                fx_path=send is None or (fx[int(match[1])]['fx']=='return' and int(send) in [b['id'] for b in cat['buses']])
            if match and int(match[1]) in masters and match[2] is None: fx_path=True
            if fx_path: limits=(False,True) if p.endswith('.on') else (-90,10)
            if group: limits=(False,True)
            geq=any(p in paths for paths in cat['geq'].values())
            if geq: limits=(-12,12)
            for i in cat['hpf']:
                if p==f'ch.{i}.preamp.filter.0.freq': limits=(20,2000)
                if p==f'ch.{i}.preamp.filter.0.on': limits=(False,True)
            if not limits: raise ValueError('Unknown SQ control.')
            if not group and not geq and not fx_path:
                i=int(p.split('.')[1])
                if i not in (eqs if '.peq.' in p else inputs): raise ValueError('Unavailable SQ channel.')
                if '.sends.' in p and int(p.split('.')[4]) not in [b['id'] for b in cat['buses']]: raise ValueError('Unavailable send.')
            a,b=limits
            if type(a) is bool:
                if type(v) is not bool: raise ValueError('Expected on/off.')
            elif type(v) not in (float,int) or not a<=v<=b: raise ValueError('Value outside control range.')
            previous=read(port,p)
            if previous is None: raise ValueError('Control unavailable on the current patch.')
            ms.mix_write_post(port,p,v)
            actual=read(port,p)
            # Allow the SQ's quantised readback to reach Mixing Station.
            for delay in (.035,.075,.12):
                if actual is not None and (actual!=previous or actual==v): break
                time.sleep(delay)
                actual=read(port,p)
            if actual is None: raise ValueError('Readback unavailable. Check the console.')
            if type(v) is bool and (actual in (True,1,'true','on','1'))!=v:
                raise ValueError('The console did not confirm the switch change.')
            if type(v) is not bool:
                tolerance=(max(1,abs(v)*.05) if p.endswith('.freq') else
                           max(.1,abs(v)*.12) if p.endswith('.q') else .51)
                if abs(float(actual)-v)>tolerance:
                    raise ValueError('The mixer reports a different value. Check the channel and API write access.')
            result={'value':actual}
        else: raise ValueError('Unknown mixer action.')
        return h.send(200,result)
    except (ValueError,OSError,KeyError,TypeError) as e:
        return h.send(getattr(e,'status',400),{'error':str(e)})
