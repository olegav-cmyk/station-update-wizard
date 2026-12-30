"""Read-only discovery diagnostics; a closed port never means 'no root'."""
import concurrent.futures,hashlib,base64,json,re,socket,time,urllib.error,urllib.parse,urllib.request
from pathlib import Path
import paramiko
from core import Device,ADB,Q,MODELS,SPACE_RESERVE,WizardError,require,open_official,official_url,validate_host,archival_binary
from paths import PACKAGE

MODEL_NAMES={'YNDX-00020':'Станция Мини 2 с часами','YNDX-00021':'Станция Мини 2 без часов','YNDX-00051':'Станция 2'}
def thumbnail(info):
    model=info.get('model_id','')
    if model=='YNDX-00020':return '/assets/mini2-clock.png'
    if model=='YNDX-00021':return '/assets/mini2.png'
    if model=='YNDX-00051' or info.get('platform')=='yandexmidi':return '/assets/station2.png'
    if info.get('platform')=='yandexmini_2':return '/assets/mini2.png'
    return ''

def credentials_summary(config,chat_auth,expert_auth,expert_status,api_providers=None):
    rules=config.get('routing',{}).get('rules',[])
    chat=bool(chat_auth) or any(r.get('name')=='ask_chat' for r in rules)
    expert=bool(expert_auth) or any(r.get('name')=='ask_expert' for r in rules)
    result=[{'id':'chatgpt','name':'ChatGPT','installed':chat,'authorized':bool(chat_auth.get('refresh_token') or chat_auth.get('access_token'))},
            {'id':'expert','name':'Алиса-Эксперт','installed':expert,'authorized':expert_status.get('state')=='signed_in' or any(c.get('Name')=='Session_id' for c in expert_auth.get('cookies',[]))}]
    for provider,name in [('deepseek','DeepSeek'),('gemini','Google Gemini')]:
        cfg=api_providers.get(provider,{}) if isinstance(api_providers,dict) else {};cfg=cfg if isinstance(cfg,dict) else {}
        result.append({'id':provider,'name':name,'installed':bool(cfg) or any(r.get('name')=='ask_'+provider for r in rules),'authorized':bool(cfg.get('api_key') or cfg.get('refresh_token') or cfg.get('account_token')),'model':cfg.get('model',''),'auth_mode':cfg.get('auth_mode','api_key'),'base_url':cfg.get('base_url',''),'reasoning_effort':cfg.get('reasoning_effort',''),'web_search':bool(cfg.get('web_search'))})
    return result

def read_json(d,path):
    raw=d.run('if test -f '+path+'; then cat '+path+'; fi')
    try:return json.loads(raw) if raw else {}
    except ValueError:return {}

def read_device(d,info,jobs=None,private=None):
    uid=d.run('id -u').decode().strip();info['root']=uid=='0' if uid.isdigit() else None;info['access']='ssh';info['ssh_connected']=True
    compatible=d.read('/proc/device-tree/compatible').decode(errors='replace')
    info['platform']='yandexmini_2' if ('mini2' in compatible or 'mini-2' in compatible) else 'yandexmidi' if 'station-midi' in compatible and 'cucumber' not in compatible else info.get('platform','')
    from model_adapters import detect,MODELS as EXPERIMENTAL
    detected=detect(compatible)
    if detected:info.update(platform=detected,experimental_detected=detected,model=EXPERIMENTAL[detected]['name'])
    fw=d.read(Q+'/version_full').decode().strip();info['firmware']=fw
    cmd=d.read('/proc/cmdline').decode();m=re.search(r'(?:^|\s)androidboot\.deviceid=([A-Za-z0-9_-]+)',cmd)
    if m:info['device_id']=m[1]
    if info['root'] is not True:info['programs_verified']=False;return info
    cfg=read_json(d,'/data/opt/quasar-bridge/config.json');chat=read_json(d,'/data/opt/quasar-bridge/chatgpt-auth.json');expert=read_json(d,'/data/opt/alice-expert/auth.json');expert_status=read_json(d,'/data/opt/alice-expert/auth-status.json')
    info['programs']=credentials_summary(cfg,chat,expert,expert_status,read_json(d,'/data/opt/quasar-bridge/api-providers.json'));info['programs_verified']=True
    info['bridge']=d.run('if test -f /data/opt/quasar-bridge/app/VERSION; then cat /data/opt/quasar-bridge/app/VERSION; fi').decode().strip()
    info['chatgpt_model']=cfg.get('llm_model','');info['chatgpt_reasoning']=cfg.get('llm_reasoning_effort','')
    env=d.run('if test -f /data/opt/quasar-bridge/runtime.env; then cat /data/opt/quasar-bridge/runtime.env; fi').decode()
    modes=re.findall(r'^\s*(?:export\s+)?QUASAR_EXPERT_MODE=(expert|act)\s*$',env,re.M);info['expert_mode']=modes[-1] if modes else 'expert'
    manifest=json.loads((PACKAGE/'vendor/expert/manifest.json').read_text(encoding='utf-8'))
    from bridge_build import selected_package
    selected=selected_package(private,info.get('device_id'))
    if d.p.get('experimental_adapter')=='mango':
        manifest=json.loads((PACKAGE/'vendor/armv7/manifest.json').read_text(encoding='utf-8'));selected=None
    target_manifest=json.loads((selected/'manifest.json').read_text(encoding='utf-8')) if selected else manifest
    digest=d.run('if test -f /data/opt/quasar-bridge/app/bin/quasar-bridge; then sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge; fi').decode().split()
    matched=next((m for m in [target_manifest,manifest] if digest and m['binary_sha256']==digest[0]),None)
    info['act_supported']=bool(matched and matched.get('act_support_revision')==1)
    info['expert_chat_supported']=bool(matched and matched.get('expert_chat_revision')==1)
    info['chatgpt_chat_supported']=bool(matched and matched.get('chatgpt_chat_revision')==1)
    info['expert_chat_settings']=read_json(d,'/data/opt/alice-expert/chats-settings.json') or {'mode':'station'}
    info['expert_integration_version']=matched.get('package_version') if matched else None
    info['expert_update_available']=bool(digest and digest[0]!=target_manifest['binary_sha256'])
    info['free_bytes']=int(d.run('df -k /data').decode().splitlines()[-1].split()[3])*1024
    facts=d.run('for p in /data/opt/bin/dropbear /data/opt/amneziawg/amneziawg-chatgpt-proxy /data/opt/bin/opkg; do if test -f "$p"; then echo "$p"; fi; done; if test -f /data/opt/amneziawg/disabled-by-owner; then echo VPN_DISABLED; fi').decode()
    info['additional_programs']=[{'name':p['name'],'id':p['id']} for p in info['programs'] if p['installed']]
    info['ssh_installed']='bin/dropbear' in facts
    if info['bridge']:info['additional_programs'].insert(0,{'id':'bridge','name':'Quasar Bridge '+info['bridge']})
    for marker,label,id_ in [('bin/dropbear','SSH (Dropbear)','ssh'),('amneziawg-chatgpt-proxy','AmneziaWG'+(' — выключена' if 'VPN_DISABLED' in facts else ''),'amnezia'),('bin/opkg','Entware','entware')]:
        if marker in facts:info['additional_programs'].append({'id':id_,'name':label})
    info['ota_blocked']=b'--updatesd' not in d.read(Q+'/launch.json')
    from model_adapters import readonly_root,application_identity
    info['rootfs_ro']=readonly_root(d.read('/proc/mounts'))
    info['experimental_program_ready']=False
    if d.p.get('experimental_adapter'):
        try:
            identity=application_identity(d);info.update(platform=identity['platform'],experimental_program_ready=True)
        except WizardError:pass
    info['architecture']=d.run('uname -m').decode().strip()
    try:
        from wifi_pairing import mac
        info['wifi_mac']=mac(d.read('/sys/class/net/wlan0/address').decode().strip())
        status=dict(line.split('=',1) for line in d.run('wpa_cli -i wlan0 status').decode().splitlines() if '=' in line)
        info['wifi_ssid']=status.get('ssid','');info['wifi_connected']=status.get('wpa_state')=='COMPLETED'
    except Exception:pass
    paths=d.run('find /data/opt /data/quasar/daemons_logs -maxdepth 5 -type f 2>/dev/null; true').decode().splitlines();info['archive_candidates_count']=sum(archival_binary(p) for p in paths)
    from cleanup import preview
    try:info['cleanup']=preview(d,info,jobs or [],paths)
    except (WizardError,OSError,ValueError):info['cleanup']={'files':[],'bytes':0,'error':'Не удалось оценить файлы для очистки.'}
    try:info['root_adb_port']=socket.create_connection((info['host'],5555),timeout=1).close() is None
    except OSError:info['root_adb_port']=False
    return info

def offer_error(error,info):
    if isinstance(error,urllib.error.HTTPError):detail='HTTP '+str(error.code)
    elif isinstance(error,urllib.error.URLError):detail=str(error.reason or '')
    else:detail=str(error or '')
    detail=' '.join((detail or type(error).__name__).split())[:160]
    if 'timed out' in detail.lower():detail='тайм-аут запроса к серверу обновлений'
    device_id=str(info.get('device_id') or '')
    if device_id:detail=detail.replace(device_id,'…')
    return 'Ошибка проверки обновлений: '+detail

def check_offer(info,private):
    if not all(info.get(k) for k in ['device_id','platform','firmware']):return
    query=urllib.parse.urlencode({'device_id':info['device_id'],'platform':info['platform'],'version':info['firmware']})
    with open_official('https://quasar.yandex.net/check_updates?'+query,timeout=12) as r:offer=json.load(r)
    require(isinstance(offer.get('hasUpdate'),bool),'Неизвестный ответ Яндекса.')
    safe={k:offer[k] for k in ['hasUpdate','version','critical'] if k in offer};info['update']=safe
    if offer['hasUpdate']:
        url=official_url(offer['downloadUrl']);size=0
        cached=Path(private)/'downloads'/info['platform']/(str(offer['version'])+'.json')
        if cached.exists():size=int(json.loads(cached.read_text(encoding='utf-8')).get('bytes',0))
        if not size:
            try:
                from core import OfficialRedirect
                req=urllib.request.Request(url,method='HEAD')
                with urllib.request.build_opener(OfficialRedirect()).open(req,timeout=10) as r:size=int(r.headers.get('Content-Length','0'))
            except Exception:size=0
        safe['bytes']=size or None
        if info.get('free_bytes') is not None and size:info['space_enough']=info['free_bytes']>=size+SPACE_RESERVE;info['required_bytes']=size+SPACE_RESERVE

def probe(host,hint,profile,adb,private,jobs=None):
    info={**hint,'host':validate_host(host),'root':None,'ssh_connected':False,'programs':[],'programs_verified':False,'additional_programs':[],'free_bytes':None,'space_enough':None,'required_bytes':None,'cleanup':None,'access':'','checked_at':time.time(),'observed_model_id':hint.get('model_id','')};errors=[]
    if profile:
        info['name']=profile.get('name') or info.get('name') or host;info['model_id']=profile.get('model_id') or info.get('model_id','')
        try:
            with Device(profile) as d:read_device(d,info,jobs,private)
        except Exception:errors.append('Нет подтверждённого SSH-доступа. Проверьте ключ и known_hosts в карточке.')
    if info['root'] is None and adb and Path(adb).is_file():
        try:
            a=ADB(adb,host);a.call('connect',a.serial,timeout=5);uid=a.shell('id -u',timeout=5).decode().strip()
            if uid.isdigit():
                info.update(root=uid=='0',access='adb',firmware=a.shell('cat '+Q+'/version_full',timeout=5).decode().strip())
                compatible=a.shell('cat /proc/device-tree/compatible',timeout=5).decode(errors='replace')
                if 'mini2' in compatible or 'mini-2' in compatible:info['platform']='yandexmini_2'
                elif 'station-midi' in compatible and 'cucumber' not in compatible:info['platform']='yandexmidi'
                cmd=a.shell('cat /proc/cmdline',timeout=5).decode();m=re.search(r'(?:^|\s)androidboot\.deviceid=([A-Za-z0-9_-]+)',cmd)
                if m:info['device_id']=m[1]
                if uid=='0':
                    def adb_json(path):
                        raw=a.shell('if test -f '+path+'; then cat '+path+'; fi',timeout=5)
                        try:return json.loads(raw) if raw else {}
                        except ValueError:return {}
                    info['programs']=credentials_summary(adb_json('/data/opt/quasar-bridge/config.json'),adb_json('/data/opt/quasar-bridge/chatgpt-auth.json'),adb_json('/data/opt/alice-expert/auth.json'),adb_json('/data/opt/alice-expert/auth-status.json'),adb_json('/data/opt/quasar-bridge/api-providers.json'));info['programs_verified']=True
                    info['bridge']=a.shell('if test -f /data/opt/quasar-bridge/app/VERSION; then cat /data/opt/quasar-bridge/app/VERSION; fi',timeout=5).decode().strip()
                    flags=a.shell('for p in /data/opt/bin/dropbear /data/opt/amneziawg/amneziawg-chatgpt-proxy; do if test -f "$p"; then echo "$p"; fi; done',timeout=5).decode()
                    info['ssh_installed']='/data/opt/bin/dropbear' in flags
                    info['additional_programs']=[{'id':p['id'],'name':p['name']} for p in info['programs'] if p['installed']]
                    if info['bridge']:info['additional_programs'].insert(0,{'id':'bridge','name':'Quasar Bridge '+info['bridge']})
                    if info['ssh_installed']:info['additional_programs'].append({'id':'ssh','name':'SSH (Dropbear)'})
                    if '/data/opt/amneziawg/amneziawg-chatgpt-proxy' in flags:info['additional_programs'].append({'id':'amnezia','name':'AmneziaWG'})
                    launch=a.shell('if test -r '+Q+'/launch.json; then cat '+Q+'/launch.json; fi',timeout=5)
                    if launch:info['ota_blocked']=b'--updatesd' not in launch
        except Exception:pass
    info['model']=MODEL_NAMES.get(info.get('model_id')) or MODELS.get(info.get('platform'),{}).get('name') or info.get('model') or 'Модель не определена'
    info['thumbnail']=thumbnail(info)
    info.pop('update',None);info.pop('update_error',None)
    try:check_offer(info,private)
    except Exception as error:
        note=offer_error(error,info);info['update_error']=note;errors.append(note)
    info['diagnostic_notes']=errors;return info

def refresh(app,hosts):
    c=app.coordinator;hosts=list(dict.fromkeys(hosts));hints={h:{**app.discovered.get(h,{}),**c.devices.get(h,{})} for h in hosts}
    with c.lock:
        for h in hosts:
            if h in app.discovered:c.adopt_profile(h,hints[h].get('device_id',''),hints[h].get('wifi_mac',''))
        hosts=[h for h in hosts if h in c.profiles or h in app.discovered]
        hints={h:hints[h] for h in hosts}
    results=[]
    def run(host):
        info=probe(host,hints[host],c.profiles.get(host) or app.configuration.suggest(host,hints[host].get('name','')),app.settings.get('adb'),app.private,list(c.jobs.values()))
        if not info.get('ssh_connected') and info.get('device_id'):
            with c.lock:migrated=c.adopt_profile(host,info['device_id'],info.get('wifi_mac',''))
            if migrated and c.profiles.get(host):
                info=probe(host,hints[host],c.profiles[host],app.settings.get('adb'),app.private,list(c.jobs.values()))
        return info
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(run,h):h for h in hosts}
        for future in concurrent.futures.as_completed(futures):
            info=future.result();host=info['host'];results.append(info)
            with app.mutex:
                c.devices[host]=info
                if info.get('ssh_connected'):
                    p=c.profiles.setdefault(host,app.configuration.suggest(host,info.get('name','')));p['device_id']=info.get('device_id','')
                    if info.get('wifi_mac'):p['wifi_mac']=info['wifi_mac']
            app.event('inventory',{'message':f'Проверено {len(results)} из {len(hosts)} станций'})
    c.persist_profiles();return results
