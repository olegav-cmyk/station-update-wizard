"""Pinned Root handler behind a per-session authenticated loopback ingress."""
import argparse,hmac,importlib.util,json,os,re,ssl,struct,threading,time,urllib.parse
from pathlib import Path
from core import require,save,sha,validate_host
from rooting import CATALOG
from root_server import request_policy,update_control_payload
from root_health import HELPER_REVISION

def read_exact(sock,size):
    result=b''
    while len(result)<size:
        value=sock.recv(size-len(result))
        if not value:raise OSError('USB ingress closed')
        result+=value
    return result

def peer_gate(path,epoch=None):
    try:
        state=json.loads(Path(path).read_text(encoding='utf-8'))
        return bool(state.get('admitted') is True and state.get('upstream') is True and 0<=time.time()-state.get('at',0)<12 and (epoch is None or hmac.compare_digest(str(state.get('epoch','')),str(epoch))))
    except (OSError,ValueError,TypeError):return False

def ingress(sock,token,gate_path):
    sock.settimeout(5);size=struct.unpack('!H',read_exact(sock,2))[0];require(0<size<=2048,'Неверный USB ingress.')
    value=json.loads(read_exact(sock,size));require(isinstance(value,dict) and isinstance(value.get('token'),str) and isinstance(value.get('epoch'),str) and 0<len(value['epoch'])<=200 and hmac.compare_digest(value['token'],token) and peer_gate(gate_path,value['epoch']),'USB-клиент не подтверждён.')
    sock.settimeout(None)

def write_status(path,state,optional=False):
    try:save(path,state);return True
    except PermissionError as error:
        if not optional:raise
        print('phone_status_write_deferred='+type(error).__name__,flush=True);return False

def run(path):
    path=Path(path);s=json.loads(path.read_text(encoding='utf-8'));require(s.get('transport')=='phone-usb','Не телефонный Root-сеанс.');validate_host(s['station_ip'])
    root=path.parent;kit=Path(s['kit']);cfg=json.loads((root/'phone-root.PRIVATE.json').read_text(encoding='utf-8'));gate=cfg['gate_path'];token=cfg['token'];lock=threading.RLock();active=0;status_initialized=False
    state={'pid':os.getpid(),'helper_revision':HELPER_REVISION,'transport':'phone-usb','listening':False,'streaming':False,'factory':'','message':'Запуск Root через USB.'}
    def publish(**data):
        nonlocal status_initialized
        with lock:
            state.update(data,heartbeat=time.time());status_initialized=write_status(root/'observed.json',state,optional=status_initialized) or status_initialized
    publish()
    helper=root/'lite-kit-oauth.py';require(sha(helper)==CATALOG['oauth_sha256'],'Изменился закреплённый OAuth-посредник.')
    spec=importlib.util.spec_from_file_location('phone_pinned_oauth',helper);oauth=importlib.util.module_from_spec(spec);spec.loader.exec_module(oauth)
    os.environ['LOCAL_IP']='10.254.254.2';os.environ['SYNC_PROXY']='1';module,source=oauth.load_kit(kit);module.LOCAL_IP='10.254.254.2';module.local_ips=lambda:['10.254.254.2'];oauth.install_oauth_proxy(module,s);Parent=module.EquasarHandler
    class Guard(Parent):
        def handle_request(self):
            current=json.loads(path.read_text(encoding='utf-8'))
            if not peer_gate(gate):self._send_json(b'{"error":"usb_peer_unconfirmed"}',code=403);return
            decision=request_policy(current,self.client_address[0],self.path)
            if decision=='deny':self._send_json(b'{"error":"not_selected"}',code=403);return
            publish(last_station_request=time.time())
            if decision=='observe':
                query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query);factory=query.get('version',[''])[0]
                if re.fullmatch(r'[A-Za-z0-9_.-]{5,150}',factory):publish(factory=factory,device_id=current['device_id'],platform=current['platform'],factory_supported=factory in CATALOG['models'].get(current['platform'],{}).get('known_factory',[]),message='Запрос выбранной колонки получен по USB. Запись пока не разрешена.')
                self._send_json(b'{"hasUpdate":false}');return
            if decision=='no-update':self._send_json(b'{"hasUpdate":false}');return
            control=update_control_payload(self.path)
            if control is not None:self._send_json(control);return
            super().handle_request()
        def serve_ota(self,*args,**kwargs):
            nonlocal active
            current=json.loads(path.read_text(encoding='utf-8'))
            with lock:
                if current.get('mode')=='adb-only' or (root/'stop.request').exists() or not current.get('approved_factory') or not peer_gate(gate):self._send_json(b'{"error":"ota_not_authorized"}',code=403);return True
                active+=1;publish(streaming=True,message='Колонка скачивает проверенную .369 через USB. Питание не отключать.')
            try:return super().serve_ota(*args,**kwargs)
            finally:
                with lock:active-=1;publish(streaming=active>0,message='Передача завершена или прервана. Ожидаем загрузку Root ADB.')
    if s.get('mode')!='adb-only':
        model=CATALOG['models'][s['platform']];fw=kit/'firmware'/s['platform']/(model['version']+'.zip');require(fw.stat().st_size==model['bytes'] and sha(fw)==model['sha256'],'Образ Root изменился после проверки.')
    cert,key=module.find_certificates();require(cert and key,'Не найдены закреплённые сертификаты Root.')
    context=ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    try:context.minimum_version=ssl.TLSVersion.TLSv1;context.set_ciphers('DEFAULT@SECLEVEL=0')
    except (ValueError,ssl.SSLError):pass
    context.load_cert_chain(cert,key);Path(module.LOG_DIR).mkdir(parents=True,exist_ok=True)
    class Server(module.ReusableServer):
        daemon_threads=True
        def get_request(self):
            conn,addr=self.socket.accept()
            try:
                ingress(conn,token,gate)
                if self.tls:
                    conn.settimeout(10);conn=context.wrap_socket(conn,server_side=True);conn.settimeout(None)
                return conn,(s['station_ip'],addr[1])
            except Exception as error:
                publish(last_ingress_error=type(error).__name__,last_ingress_reason=str(getattr(error,'reason',''))[:100],last_ingress_at=time.time(),last_ingress_peer=str(addr[0]));conn.close();raise OSError('Unauthorized phone ingress') from None
    servers=[]
    try:
        for tls in [False,True]:
            server=Server(('127.0.0.1',0),Guard);server.tls=tls;servers.append(server);threading.Thread(target=server.serve_forever,daemon=True).start()
        save(root/'phone-listeners.PRIVATE.json',{'http_port':servers[0].server_port,'https_port':servers[1].server_port,'token':token,'gate_path':gate,'domains':sorted(n.decode() for n in module.DNS_NAMES)})
        publish(listening=True,message='Root-сервер USB готов. Передача прошивки требует отдельного подтверждения.')
        while not (root/'stop.request').exists() or state['streaming']:publish();time.sleep(2)
    finally:
        for server in servers:server.shutdown();server.server_close()
        publish(listening=False,message='Root-сервер USB остановлен.')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--session',required=True);args=p.parse_args()
    try:run(args.session)
    except Exception as error:
        from root_diagnostics import record_failure
        record_failure(args.session,error);raise
