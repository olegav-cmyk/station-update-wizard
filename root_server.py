"""Elevated, target-restricted wrapper around a pinned third-party root server."""
import argparse,importlib.util,json,os,re,socket,ssl,subprocess,sys,threading,time,urllib.parse
from pathlib import Path
from core import save,require,sha,validate_host
from rooting import CATALOG,ASSETS
from root_health import HELPER_REVISION,process_alive,service_checks
from root_diagnostics import record_failure,merge_observed

NTP_DNS_NAMES={b'ntp.yantp.net',b'pool.ntp.org',*[f'{i}.ru.pool.ntp.org'.encode() for i in range(4)]}

def update_control_payload(path):
    path=urllib.parse.urlsplit(path).path.lower()
    if 'allow_update' in path:return b'{"allow":true}'
    if 'confirm_update' in path:return b'true'
    return None

def ntp_reply(data,now=None):
    if not isinstance(data,(bytes,bytearray)) or len(data)<48:return None
    now=time.time() if now is None else now
    version=(data[0]>>3)&7
    if version not in (1,2,3,4):version=4
    stamp=(int(now)+2208988800).to_bytes(4,'big')+(int((now-int(now))*(1<<32))%(1<<32)).to_bytes(4,'big')
    reply=bytearray(48)
    reply[0]=(version<<3)|4;reply[1]=1;reply[2]=data[2] or 6;reply[3]=0xEC
    reply[12:16]=b'LOCL';reply[16:24]=stamp;reply[24:32]=data[40:48];reply[32:40]=stamp;reply[40:48]=stamp
    return bytes(reply)

def start_ntp(publish):
    try:
        udp=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);udp.bind(('0.0.0.0',123))
    except OSError as error:
        publish(ntp_ready=False,ntp_error=type(error).__name__+': '+str(error)[:120]);return None
    def loop():
        while True:
            try:data,addr=udp.recvfrom(128)
            except OSError:time.sleep(.2);continue
            reply=ntp_reply(data)
            if reply:
                try:udp.sendto(reply,addr)
                except OSError:pass
    threading.Thread(target=loop,daemon=True).start();publish(ntp_ready=True,ntp_error='');return udp

def no_root_chain(cert_path,dest):
    from cryptography import x509
    blocks=re.findall(rb'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----',Path(cert_path).read_bytes(),re.S)
    kept=[]
    for block in blocks:
        cert=x509.load_pem_x509_certificate(block)
        if cert.subject==cert.issuer:continue
        kept.append(block)
    require(kept,'В сертификате стенда нет цепочки без самоподписанного корня.')
    Path(dest).write_bytes(b'\n'.join(kept)+b'\n');return str(dest)

def request_policy(session,client,path):
    """Pure guard, also exercised without a station or privileged ports."""
    parsed=urllib.parse.urlsplit(path);q=urllib.parse.parse_qs(parsed.query)
    if client!=session['station_ip']:return 'deny'
    if q.get('device_id') and q['device_id']!=[session['device_id']]:return 'deny'
    if q.get('platform') and q['platform']!=[session['platform']]:return 'deny'
    if any(k in parsed.path for k in ('allow_update','confirm_update')):
        if session.get('mode')=='adb-only':return 'no-update'
        if session.get('mode')=='rollback':return 'allow' if session.get('rollback_ack') is True else 'deny'
        return 'allow' if session.get('approved_factory') else 'no-update'
    if session.get('mode')=='adb-only':
        if 'check_updates' in parsed.path or 'allow_update' in parsed.path:return 'no-update'
        if parsed.path.startswith('/ota/'):return 'deny'
        if 'get_sync_info' in parsed.path and q.get('device_id')!=[session['device_id']]:return 'deny'
        return 'allow'
    if session.get('mode')=='rollback':
        if session.get('rollback_ack') is not True:return 'deny'
        path=parsed.path
        if 'check_updates' in path:
            if q.get('device_id')!=[session['device_id']] or q.get('platform')!=[session['platform']]:return 'no-update'
            if q.get('version',[''])[0]==session['version']:return 'no-update'
            return 'allow'
        prefix='/'+session['platform']+'/ota/'
        if path.startswith(prefix):return 'allow' if path[len(prefix):]==session['version']+'.zip' else 'deny'
        if 'get_sync_info' in path and (q.get('device_id')!=[session['device_id']] or (q.get('platform') and q.get('platform')!=[session['platform']])):return 'deny'
        return 'allow'
    if 'check_updates' in parsed.path:
        if q.get('device_id')!=[session['device_id']] or q.get('platform')!=[session['platform']]:return 'no-update'
        version=q.get('version',[''])[0]
        if version==session['version']:return 'no-update'
        if not session.get('approved_factory') or version!=session['approved_factory']:return 'observe'
        if version not in CATALOG['models'][session['platform']]['known_factory'] and not session.get('factory_ack'):return 'no-update'
    if 'get_sync_info' in parsed.path and q.get('device_id')!=[session['device_id']]:return 'deny'
    if parsed.path.startswith('/ota/') and not session.get('approved_factory'):return 'deny'
    return 'allow'

def publish_state(path,lock,state,data):
    """Keep runtime status in memory when Windows briefly locks observed.json."""
    with lock:
        state.update(merge_observed(state,data));state.pop('state_save_error',None)
        try:save(path,state)
        except OSError as error:state['state_save_error']=type(error).__name__
        return state

def master_alive(instance):
    """The elevated stand lives only as long as the master named in instance.json."""
    try:pid=json.loads(Path(instance).read_text(encoding='utf-8')).get('pid')
    except (OSError,ValueError):return False
    return process_alive(pid) is not False

def check_ports(publish,dhcp=False):
    for port,kind in [(53,socket.SOCK_DGRAM),(80,socket.SOCK_STREAM),(443,socket.SOCK_STREAM)]+([(67,socket.SOCK_DGRAM)] if dhcp else []):
        publish(startup_stage='проверка привязки порта',startup_port=port,startup_protocol='UDP' if kind==socket.SOCK_DGRAM else 'TCP')
        with socket.socket(socket.AF_INET,kind) as sock:sock.bind(('0.0.0.0',port))

def run(path):
    path=Path(path);session=json.loads(path.read_text(encoding='utf-8'));validate_host(session['station_ip']);validate_host(session['lan_ip'],'этого ПК');from model_adapters import MODELS as EXPERIMENTAL
    require(session['platform'] in (EXPERIMENTAL if session.get('mode') in ['adb-only','rollback'] else CATALOG['models']),'Неизвестная модель Root.')
    kit=Path(session['kit']);root=path.parent;lock=threading.RLock();state={'factory':'','streaming':False,'listening':False,'message':'Запуск стенда','helper_revision':HELPER_REVISION,'dhcp_requested':bool(session.get('target_dhcp')),'heartbeat':time.time()}
    def publish(**data):publish_state(root/'observed.json',lock,state,data)
    publish(startup_stage='загрузка проверенных файлов сервера')
    helper=root/'lite-kit-oauth.py';require(sha(helper)==CATALOG['oauth_sha256'],'Изменился OAuth-посредник.')
    spec=importlib.util.spec_from_file_location('pinned_root_oauth',helper);oauth=importlib.util.module_from_spec(spec);spec.loader.exec_module(oauth)
    os.environ['LOCAL_IP']=session['lan_ip'];os.environ['BUILTIN_DNS']='1';os.environ['SYNC_PROXY']='1'
    module,source=oauth.load_kit(kit);oauth.install_oauth_proxy(module,session);Parent=module.EquasarHandler;active=0
    module.DNS_NAMES.update(NTP_DNS_NAMES)
    cert,key=module.find_certificates();require(cert and key,'Не найдены закреплённые сертификаты Root.')
    chain=no_root_chain(cert,root/'fullchain-no-root.pem');module.find_certificates=lambda:(chain,key)
    class Guarded(Parent):
        def handle_request(self):
            try:current=json.loads(path.read_text(encoding='utf-8'))
            except Exception:self._send_json(b'{"error":"configuration_unavailable"}',code=503);return
            parsed=urllib.parse.urlsplit(self.path)
            if parsed.path in ('/generate_204','/gen_204'):publish(last_generate_204=time.time())
            decision=request_policy(current,self.client_address[0],self.path)
            if decision=='deny':
                publish(last_denied_request=time.time())
                self._send_json(b'{"error":"not_selected"}',code=403);return
            publish(last_station_request=time.time())
            q=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if decision=='observe':
                value=q.get('version',[''])[0]
                if re.fullmatch(r'[A-Za-z0-9_.-]{5,150}',value):publish(factory=value,device_id=current['device_id'],platform=current['platform'],factory_supported=value in CATALOG['models'][current['platform']]['known_factory'],message='Обнаружен запрос выбранной колонки. Запись пока не разрешена.')
                self._send_json(b'{"hasUpdate":false}');return
            if decision=='no-update':self._send_json(b'{"hasUpdate":false}');return
            control=update_control_payload(self.path)
            if control is not None:self._send_json(control);return
            super().handle_request()
        def serve_ota(self,*args,**kwargs):
            nonlocal active
            current=json.loads(path.read_text(encoding='utf-8'))
            rollback=current.get('mode')=='rollback' and current.get('rollback_ack') is True
            with lock:
                if current.get('mode')=='adb-only' or (current.get('mode')=='rollback' and not rollback) or (root/'stop.request').exists() or self.client_address[0]!=current['station_ip'] or (not rollback and not current.get('approved_factory')):self._send_json(b'{"error":"ota_not_authorized"}',code=403);return True
                active+=1;publish(streaming=True,message=('Колонка скачивает образ отката '+current.get('version','')+'. Не выключайте питание.' if rollback else 'Колонка скачивает проверенный образ Root. Не выключайте питание.'))
            try:return super().serve_ota(*args,**kwargs)
            finally:
                with lock:active-=1;publish(streaming=active>0,message='Передача завершена или прервана клиентом. Дождитесь загрузки и проверьте Root ADB.')
    module.EquasarHandler=Guarded
    def run_https_logged(cert_file,key_file,port=443):
        try:
            ctx=ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            try:ctx.minimum_version=ssl.TLSVersion.TLSv1;ctx.set_ciphers('DEFAULT@SECLEVEL=0')
            except (AttributeError,ValueError,ssl.SSLError):pass
            ctx.load_cert_chain(certfile=cert_file,keyfile=key_file)
            class TLSServer(module.ReusableServer):
                def get_request(self):
                    sock,addr=self.socket.accept()
                    try:
                        sock.settimeout(10);conn=ctx.wrap_socket(sock,server_side=True);conn.settimeout(None);return conn,addr
                    except Exception as error:
                        publish(last_ingress_error=type(error).__name__,last_ingress_reason=str(getattr(error,'reason',''))[:100],last_ingress_at=time.time(),last_ingress_peer=str(addr[0]))
                        sock.close();raise OSError('TLS handshake failed') from None
            httpd=TLSServer((module.BIND_IP,port),module.EquasarHandler);httpd.serve_forever()
        except Exception as error:
            print('[!] Ошибка запуска HTTPS на порту',port,':',error,flush=True)
    module.run_https=run_https_logged
    # The kit is dedicated to one session, containing only the pinned model image.
    mode=session.get('mode')
    if mode=='rollback':
        rb=CATALOG.get('rollback',{}).get(session['platform'])
        require(rb and session.get('rollback_ack') is True and session.get('version')==rb['version'],'Сессия отката не подтверждена.')
        fw=kit/'firmware'/session['platform']/(rb['version']+'.zip')
        require(fw.is_file() and fw.stat().st_size==rb['bytes'] and sha(fw)==rb['sha256'],'Образ отката изменился после проверки.')
    elif mode!='adb-only':
        model=CATALOG['models'][session['platform']];fw=kit/'firmware'/session['platform']/(model['version']+'.zip')
        require(fw.stat().st_size==model['bytes'] and sha(fw)==model['sha256'],'Образ Root изменился после проверки.')
    rule='StationWizardRoot-'+session['session_id']
    publish(startup_stage='запуск SNTP для часов колонки',startup_port=123,startup_protocol='UDP')
    ntp_socket=start_ntp(publish)
    def firewall(delete=False):
        if os.name!='nt':return
        rules=[('TCP','TCP','53,80,443'),('UDP','UDP','53')]+([('DHCP','UDP','67')] if session.get('target_dhcp') else [])+([('NTP','UDP','123')] if ntp_socket else [])
        for label,proto,ports in rules:
            args=['netsh','advfirewall','firewall',('delete' if delete else 'add'),'rule','name='+rule+'-'+label]
            if not delete:args+=['dir=in','action=allow','protocol='+proto,'localport='+ports,'localip='+('any' if label=='DHCP' else session['lan_ip']),'remoteip='+('any' if label=='DHCP' else session['station_ip']),'profile=any']
            result=subprocess.run(args,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if not delete and result.returncode:
                firewall(delete=True);require(False,'Не удалось создать адресное правило брандмауэра.')
    check_ports(publish,bool(session.get("target_dhcp")))
    publish(startup_stage='настройка адресных правил брандмауэра',startup_port=None,startup_protocol=None)
    firewall();publish(listening=False,pid=os.getpid(),message='Проверка слушающих портов. Запись до подтверждения запрещена.')
    def thread_error(args):
        details=record_failure(path,args.exc_value,{'startup_stage':'сетевой поток сервера'})
        publish(**details);(root/'stop.request').touch()
    threading.excepthook=thread_error
    if session.get('target_dhcp'):
        publish(startup_stage='запуск временного DHCP',startup_port=67,startup_protocol='UDP')
        from target_dhcp import start as start_dhcp
        try:start_dhcp(path,publish)
        except Exception:firewall(delete=True);raise
    def check_ready():
        checks={}
        for _ in range(60):
            if state.get('error_type'):return
            checks=service_checks(session['lan_ip'])
            if checks['listening'] and (not session.get('target_dhcp') or state.get('dhcp_ready')):
                publish(**checks,message='Стенд готов. Запись до подтверждения запрещена.');return
            publish(**{**checks,'listening':False})
            time.sleep(.2)
        port=53 if not checks.get('dns_ready') else next((int(p) for p,ok in checks.get('tcp_ready',{}).items() if not ok),67)
        details=record_failure(path,TimeoutError('Local readiness: '+str(checks)),{'startup_stage':'проверка DNS/HTTP/DHCP на LAN-адресе ПК','startup_port':port,'startup_protocol':'UDP' if port in [53,67] else 'TCP'})
        publish(**details);(root/'stop.request').touch()
    threading.Thread(target=check_ready,daemon=True).start()
    master=path.parents[2]/'instance.json' if len(path.parents)>2 else path.parent/'instance.json'
    def stop_loop():
        misses=0
        while True:
            time.sleep(.5)
            with lock:
                misses=0 if master_alive(master) else misses+1
                if ((root/'stop.request').exists() or misses>=3) and not state['streaming']:
                    firewall(delete=True);publish(listening=False,message='Стенд остановлен. Верните обычный DNS.');os._exit(0)
    threading.Thread(target=stop_loop,daemon=True).start();sys.argv=[str(source),'--dns']
    def heartbeat():
        while True:
            time.sleep(5);publish(heartbeat=time.time())
    threading.Thread(target=heartbeat,daemon=True).start()
    if os.name=='nt':
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    publish(startup_stage='запуск сетевых слушателей',startup_port=None,startup_protocol=None)
    try:module.main()
    finally:
        firewall(delete=True);publish(listening=False)
        if os.name=='nt':ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--session',required=True);args=parser.parse_args()
    try:run(args.session)
    except Exception as error:
        record_failure(args.session,error);raise
