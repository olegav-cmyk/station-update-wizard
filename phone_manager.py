"""User-started USB hotspot sessions. Credentials and process state stay private."""
import ipaddress,json,os,platform,re,secrets,subprocess,sys,threading,time,uuid
from pathlib import Path
from core import require,save,sha,WizardError,ADB
from phone_transport import register,unregister

PACKAGE=Path(__file__).resolve().parent;ASSETS=PACKAGE/'vendor/phone'
ACTIVE={'preparing','starting','running','stopping','recovery_required'}

def usb_devices(text):
    result=[]
    for line in text.splitlines():
        fields=line.split()
        if len(fields)<2 or not re.fullmatch(r'[A-Za-z0-9._-]{1,96}',fields[0]) or fields[0].startswith('emulator-') or fields[1] not in ['device','unauthorized','offline']:continue
        props=dict(v.split(':',1) for v in fields[2:] if ':' in v)
        result.append({'serial':fields[0],'state':fields[1],'model':props.get('model','Android').replace('_',' ')})
    return result

def assets_verified():
    m=json.loads((ASSETS/'manifest.json').read_text(encoding='utf-8'))
    for name,digest in m['sha256'].items():require((ASSETS/name).is_file() and sha(ASSETS/name)==digest,'Повреждён компонент USB-точки доступа: '+name)
    return m

def check_processes(phone,relay):
    require(relay.poll() is None,'USB-ретранслятор ПК остановился. Подробности в relay.PRIVATE.log; проверьте сборку мастера. Это не подтверждает неисправность телефона.')
    require(phone.poll() is None,'Телефон не подтвердил USB-сеть. Проверьте phone.PRIVATE.log: возможны неподдерживаемые Android API, отсутствие разрешений shell или уже включённая раздача. Выполните возврат сети перед новой попыткой.')

class PhoneManager:
    def __init__(self,app):
        self.app=app;self.root=app.private/'phone';self.root.mkdir(exist_ok=True);self.path=self.root/'sessions.PRIVATE.json';self.lock=threading.RLock();self.runtime={};self.devices=[]
        self.sessions=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
        for s in self.sessions.values():
            if s.get('phase') in ACTIVE:s.update(phase='recovery_required',message='Предыдущий USB-сеанс прерван. Подключите тот же телефон и проверьте возврат его сети. Запись прошивки автоматически не возобновляется.')
        self.persist()
    def persist(self):save(self.path,self.sessions)
    def update(self,host,**values):
        with self.lock:self.sessions.setdefault(host,{}).update(values,updated=time.time());self.persist()
        if values.get('message'):self.app.event('phone',{'host':host,'message':values['message']})
    def command(self,*args,serial=None,timeout=20):
        exe=self.app.settings.get('adb','');require(Path(exe).is_file(),'Установите Platform-Tools в настройках мастера.')
        cmd=[exe,'-P','5037']+(['-s',serial] if serial else [])+list(args)
        return subprocess.run(cmd,capture_output=True,timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    def scan(self):
        if not Path(self.app.settings.get('adb','')).is_file():self.app.install_tools()
        r=self.command('devices','-l');require(r.returncode==0,'Не удалось получить список USB-телефонов.');self.devices=usb_devices(r.stdout.decode(errors='replace'));return self.devices
    def gate(self,host):
        s=self.sessions.get(host,{})
        for attempt in range(4):
            try:return json.loads((Path(s['directory'])/'gate.PRIVATE.json').read_text(encoding='utf-8'))
            except PermissionError:
                if attempt<3:time.sleep(.01*(attempt+1));continue
            except (KeyError,OSError,ValueError):pass
            return {}
        return {}
    def live(self,host):
        r=self.runtime.get(host,{});s=self.sessions.get(host,{})
        return bool(s.get('phase')=='running' and r.get('relay') and r['relay'].poll() is None and r.get('phone') and r['phone'].poll() is None)
    def admitted(self,host):
        g=self.gate(host);return self.live(host) and self.sessions.get(host,{}).get('hotspot_present') is not False and g.get('admitted') is True and g.get('upstream') is True and 0<=time.time()-g.get('at',0)<12
    def public(self):
        out={}
        for host,s in list(self.sessions.items()):
            item={k:s[k] for k in ['phase','message','serial','model','ssid','password','duration','network_probe','hotspot_ready','hotspot_present','adb_available','cleanup_verified','ap_cidr','home_host','peer_count','peer_reason'] if k in s};g=self.gate(host);item.update(ready=self.live(host) and s.get('network_probe') is True and s.get('hotspot_ready') is True and s.get('hotspot_present') is not False and g.get('upstream') is True and 0<=time.time()-g.get('at',0)<12,peer_verified=self.admitted(host),peer_ip=g.get('ip',''),peer_mac=g.get('mac',''),proof_url='http://test.test/')
            if s.get('phase')=='running' and not item['ready']:item['message']='Временная сеть или USB-маршрут телефона больше не готовы. Нажмите «Остановить USB-сеть», затем подготовьте подключение заново.'
            item['remaining_seconds']=max(0,int(s.get('duration',0)-(time.time()-s.get('started',s.get('created',0))))) if s.get('phase') in ACTIVE else 0
            out[host]=item
        return {'devices':list(self.devices),'sessions':out}
    def _assets(self,host):
        from rooting import CATALOG,extract_checked
        from root_diagnostics import download_asset
        p=self.app.coordinator.profiles.get(host,{});d=self.app.coordinator.devices.get(host,{});_,_,stable,identity=self.app.initial_setup.target(host)
        require(re.fullmatch(r'[A-Za-z0-9_-]{4,80}',identity or ''),'Сначала сохраните настоящий идентификатор станции.')
        adapter=p.get('experimental_adapter','');require(stable in CATALOG['models'] or adapter,'Сохраните точную модель колонки.')
        existing=self.app.rooting.sessions.get(host)
        if stable in CATALOG['models']:
            model=CATALOG['models'][stable]
            if existing and existing.get('device_id')==identity and existing.get('platform')==stable:
                kit=Path(existing['kit']);fw=kit/'firmware'/stable/(model['version']+'.zip')
                helper=Path(existing['directory'])/'lite-kit-oauth.py'
                if fw.is_file() and helper.is_file() and fw.stat().st_size==model['bytes'] and sha(fw)==model['sha256'] and sha(helper)==CATALOG['oauth_sha256']:return existing
            self.app.rooting.prepare(host,stable,identity,'10.254.254.2');return self.app.rooting.sessions[host]
        from model_adapters import MODELS
        require(p.get('experimental_consent') is True and MODELS[adapter]['route'] in ['dns','dns-usb','ca'],'USB-подготовка не поддерживает внешний USB/Android-маршрут этой модели.')
        folder=self.app.private/'root'/uuid.uuid4().hex;folder.mkdir(parents=True);archive=folder/'lite-kit.zip';download_asset(CATALOG['lite_kit_url'],archive,5*1024*1024,'загрузка Root-kit');extract_checked(archive,folder/'kit');helper=folder/'lite-kit-oauth.py';download_asset(CATALOG['oauth_url'],helper,128*1024,'загрузка OAuth-посредника');require(sha(helper)==CATALOG['oauth_sha256'],'Изменился закреплённый посредник.')
        s={'session_id':folder.name,'host':host,'station_ip':host,'device_id':identity,'platform':adapter,'mode':'adb-only','version':'adb-only','lan_ip':'10.254.254.2','directory':str(folder),'kit':str(folder/'kit'),'phase':'prepared','approved_factory':''};self.app.rooting.sessions[host]=s;return s
    def hotspot_credentials(self):
        from configuration import unprotect
        config=self.app.configuration;settings=config.data.get('phone_hotspot',{});ssid=settings.get('ssid') or 'Alice-Test';protected=settings.get('password_protected')
        if protected:return ssid,unprotect(protected)
        previous=sorted(self.sessions.values(),key=lambda s:s.get('updated',s.get('created',0)),reverse=True)
        password=next((s['password'] for s in previous if s.get('ssid')==ssid and isinstance(s.get('password'),str) and 8<=len(s['password'])<=63),None) or f'{secrets.randbelow(100000000):08d}'
        config.merge({'phone_hotspot':{'ssid':ssid,'password':password}});config.write();return ssid,password
    def prepare(self,host,serial):
        require(os.name=='nt','USB-точка доступа этого комплекта предназначена для Windows.')
        require(host in self.app.coordinator.profiles,'Сначала сохраните настройки станции.');require(not any(s.get('phase') in ACTIVE for s in self.sessions.values()),'Сначала остановите или восстановите прежний USB-сеанс.')
        roots=self.app.rooting.public();require(not any(r.get('listening') or r.get('streaming') for r in roots.values()),'Сначала остановите прежнюю подготовку станции.');require(not any(s.get('status') in ['applying','configured','restore_required'] for s in self.app.router_dns.sessions.values()),'Сначала верните временные настройки роутера.')
        devices=self.scan();phone=next((p for p in devices if p['serial']==serial),{});require(phone.get('state')=='device','Разблокируйте телефон и подтвердите USB-отладку для этого ПК.')
        r=self.command('shell','id','-u',serial=serial);require(r.returncode==0 and r.stdout.strip()==b'2000','Нужен обычный ADB shell телефона, UID 2000.')
        assets_verified();folder=self.root/uuid.uuid4().hex;folder.mkdir();remote='/data/local/tmp/station-wizard-phone-'+folder.name
        _,_,_,identity=self.app.initial_setup.target(host);self.app.coordinator.profiles[host]['device_id']=identity;self.app.coordinator.persist_profiles()
        ssid,password=self.hotspot_credentials()
        self.update(host,phase='preparing',created=time.time(),directory=str(folder),remote=remote,serial=serial,model=phone['model'],ssid=ssid,password=password,duration=3600,cleanup_verified=False,phone_started=False,adb_available=False,network_probe=False,hotspot_ready=False,hotspot_present=None,hotspot_stopped=False,hotspot_original_configuration_restored=False,normal_upstream_preference_restored=False,message='Подготавливаем образ и USB-компоненты. Запись прошивки ещё не разрешена.')
        self.app.initial_setup.set(host,phase='preparing',network_method='phone-usb',message='Подготовка через USB-телефон; роутер не изменяется.')
        try:
            s=self._assets(host);s.update(transport='phone-usb',phase='prepared',approved_factory='',lan_ip='10.254.254.2',manual_dns=False);save(Path(s['directory'])/'session.json',s)
            self.start(host);self.app.initial_setup.set(host,phase='prepared',network_method='phone-usb',message='Телефонная сеть готова. Подключите только выбранную колонку через приложение или настоящий звуковой код Яндекса. Запись .369 требует отдельной кнопки.')
        except Exception:
            try:self.stop(host,failed=True)
            except Exception:self.update(host,phase='recovery_required',message='USB-подготовка не завершилась. Подключите телефон и выполните возврат сети. Подробности в приватном журнале.')
            raise
    def start_root(self,host):
        s=self.app.rooting.sessions[host];session=self.sessions[host];folder=Path(session['directory']);root=Path(s['directory']);require(not self.runtime.get(host,{}).get('root') or self.runtime[host]['root'].poll() is not None,'USB Root-сервер уже запущен.')
        for name in ['stop.request','observed.json','phone-listeners.PRIVATE.json']:(root/name).unlink(missing_ok=True)
        save(root/'phone-root.PRIVATE.json',{'token':secrets.token_hex(32),'gate_path':str(folder/'gate.PRIVATE.json')})
        log=(root/'phone-root.PRIVATE.log').open('ab');process=subprocess.Popen([sys.executable,str(PACKAGE/'phone_root.py'),'--session',str(root/'session.json')],stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));log.close();self.runtime.setdefault(host,{})['root']=process
        for _ in range(100):
            require(process.poll() is None,'Root-сервер USB не запущен. Проверьте phone-root.PRIVATE.log.')
            target=root/'phone-listeners.PRIVATE.json'
            if target.exists():save(folder/'root-target.PRIVATE.json',json.loads(target.read_text(encoding='utf-8')));return
            time.sleep(.1)
        raise WizardError('Не подтверждён запуск локального Root-сервера USB.')
    def _event(self,host,value):
        if value.get('type')=='status':
            key=value.get('name');v=value.get('value')
            if key in ['network_probe','hotspot_ready','hotspot_present','hotspot_stopped','hotspot_original_configuration_restored','normal_upstream_preference_restored','active_network_unchanged_after_test'] and isinstance(v,bool):self.update(host,**{key:v})
            if key=='network_details' and isinstance(v,dict):
                try:
                    net=ipaddress.IPv4Interface(str(v['address'])+'/'+str(v['prefix']));require(net.ip.is_private,'Неверная сеть телефона.');self.update(host,ap_cidr=str(net.network))
                except (KeyError,ValueError,WizardError):pass
        elif value.get('type')=='peer':
            self.update(host,peer_count=value.get('count'),peer_reason=value.get('reason',''))
            message='Выбранная колонка подключена к телефону.' if value.get('admitted') else 'Ожидаем единственную выбранную колонку в сети телефона; другие клиенты блокируют доступ.'
            if self.sessions[host].get('message')!=message:self.update(host,message=message)
    def start(self,host):
        s=self.sessions[host];folder=Path(s['directory']);serial=s['serial'];remote=s['remote'];self.runtime[host]={'stop':threading.Event()};r=self.runtime[host]
        self.start_root(host);token=secrets.token_hex(32);profile=self.app.coordinator.profiles[host];expected=profile.get('wifi_mac','').replace('-',':').lower();require(not expected or re.fullmatch(r'[0-9a-f]{2}(:[0-9a-f]{2}){5}',expected),'Некорректный сохранённый MAC станции.')
        save(folder/'relay.PRIVATE.json',{'token':token,'gate_path':str(folder/'gate.PRIVATE.json'),'root_file':str(folder/'root-target.PRIVATE.json'),'stop_path':str(folder/'stop.request'),'expected_mac':expected,'session_id':folder.name})
        arch='arm64' if platform.machine().lower() in ['arm64','aarch64'] else 'amd64';err=(folder/'relay.PRIVATE.log').open('ab');relay=subprocess.Popen([str(ASSETS/('phone-relay-windows-'+arch+'.exe')),'--config',str(folder/'relay.PRIVATE.json')],stdout=subprocess.PIPE,stderr=err,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));err.close();r['relay']=relay
        ready={};done=threading.Event()
        def events():
            for line in relay.stdout:
                try:
                    value=json.loads(line)
                    if value.get('type')=='ready':ready.update(value);done.set()
                    else:self._event(host,value)
                except (ValueError,OSError):continue
        threading.Thread(target=events,daemon=True).start();require(done.wait(8) and relay.poll() is None,'USB-ретранслятор не запустился.')
        r['ports']={'adb':ready['adb_port'],'ssh':ready['ssh_port']};r['reverse_port']=37000+secrets.randbelow(15000);self.update(host,reverse_port=r['reverse_port'])
        # --no-rebind never takes another program's port mapping.
        reverse=self.command('reverse','--no-rebind','tcp:'+str(r['reverse_port']),'tcp:'+str(ready['port']),serial=serial);require(reverse.returncode==0,'Не удалось создать USB-канал к ПК.')
        phone_config={'schema':1,'port':r['reverse_port'],'token':token,'ssid':s['ssid'],'password':s['password'],'duration':s['duration'],'expected_mac':expected};save(folder/'config.PRIVATE.json',phone_config)
        require(re.fullmatch('/data/local/tmp/station-wizard-phone-[0-9a-f]{32}',remote),'Неверный временный каталог телефона.')
        require(self.command('shell','umask 077; mkdir '+remote,serial=serial).returncode==0,'Не удалось создать приватный каталог телефона.')
        for local,name in [(ASSETS/'phone-bridge.dex','classes.dex'),(folder/'config.PRIVATE.json','config.json')]:
            require(self.command('push',str(local),remote+'/'+name,serial=serial).returncode==0,'Не удалось передать компонент на телефон.');require(sha(local).encode() in self.command('shell','sha256sum',remote+'/'+name,serial=serial).stdout,'Хеш компонента телефона не совпал.');self.command('shell','chmod','400',remote+'/'+name,serial=serial)
        self.update(host,phone_started=True)
        log=(folder/'phone.PRIVATE.log').open('ab');phone=subprocess.Popen([self.app.settings['adb'],'-P','5037','-s',serial,'shell','CLASSPATH='+remote+'/classes.dex','app_process','/system/bin','PhoneBridge','--session',remote+'/config.json'],stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));log.close();r['phone']=phone;self.update(host,phase='starting',message='Проверяем DNS и HTTP через USB и запускаем временную точку доступа.')
        for _ in range(180):
            check_processes(phone,relay)
            if s.get('network_probe') is True and s.get('hotspot_ready') is True:
                self.update(host,phase='running',started=time.time(),message='USB-сеть готова. Подключите только выбранную колонку к '+s['ssid']+'.');register(host,profile['device_id'],r['ports'],lambda:self.admitted(host),s['directory']);self.app.rooting.sessions[host]['phase']='running';save(Path(self.app.rooting.sessions[host]['directory'])/'session.json',self.app.rooting.sessions[host]);threading.Thread(target=self._adb_probe,args=(host,),daemon=True).start();threading.Thread(target=self._awake,args=(host,),daemon=True).start();return
            time.sleep(.2)
        raise WizardError('За 36 секунд готовность телефонной сети не подтверждена.')
    def _awake(self,host):
        if os.name!='nt':return
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        try:
            while self.live(host) and not self.runtime[host]['stop'].wait(5):pass
        finally:ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    def flash_ready(self,host):
        s=self.sessions.get(host,{})
        if s.get('phase') in ACTIVE:
            require(self.admitted(host),'USB-сеть и выбранная колонка не подтверждены. Прошивка не запускается.')
            require(self.public()['sessions'][host]['remaining_seconds']>=1200,'До окончания USB-сеанса меньше 20 минут. Верните станцию в домашнюю сеть и начните новый USB-сеанс перед прошивкой.')
    def _adb_probe(self,host):
        r=self.runtime[host]
        while not r['stop'].wait(3):
            ok=False
            if self.admitted(host):
                try:
                    adb=ADB(self.app.settings['adb'],host);adb.call('connect',adb.serial,timeout=3);ok=adb.shell('id -u',timeout=3).strip()==b'0'
                except Exception:pass
            if self.sessions[host].get('adb_available')!=ok:self.update(host,adb_available=ok)
    def adb_available(self,host):return self.admitted(host) and self.sessions.get(host,{}).get('adb_available') is True
    def observe(self,host,ssid,cidr):
        if not self.admitted(host) or ssid!=self.sessions[host]['ssid']:return None
        state=self.app.rooting.public().get(host,{})
        identity=self.app.coordinator.profiles[host]['device_id'];verified=state.get('device_id')==identity and state.get('last_station_request',0)>=self.sessions[host].get('created',float('inf'))
        if not verified and self.adb_available(host):
            try:
                adb=ADB(self.app.settings['adb'],host);cmd=adb.shell('cat /proc/cmdline',timeout=4).decode();verified=bool(re.search(r'(?:^|\s)androidboot\.deviceid='+re.escape(identity)+r'(?:\s|$)',cmd))
            except Exception:return None
        if not verified:return None
        g=self.gate(host);return {'host':g['ip'],'ssid_verified':True,'evidence':'единственный клиент USB-точки доступа и проверенный device_id выбранной станции'}
    def stop_root(self,host):
        s=self.app.rooting.sessions[host];folder=Path(self.sessions[host]['directory']);state=self.app.rooting.public().get(host,{})
        require(not state.get('streaming'),'Идёт передача прошивки. Дождитесь её завершения.')
        (Path(s['directory'])/'stop.request').touch();save(folder/'root-target.PRIVATE.json',{})
        process=self.runtime.get(host,{}).get('root')
        if process:
            try:process.wait(timeout=12)
            except subprocess.TimeoutExpired:raise WizardError('Root-сервер USB ещё останавливается; повторный запуск запрещён.')
        s.update(phase='stopped',approved_factory='');save(Path(s['directory'])/'session.json',s)
    def stop(self,host,failed=False):
        s=self.sessions[host];folder=Path(s['directory']);r=self.runtime.get(host,{})
        require(failed or self.app.initial_setup.plans.get(host,{}).get('phase')!='installing','Установка ещё выполняется. Дождитесь закрепления SSH или завершите восстановление.')
        if self.app.rooting.sessions.get(host,{}).get('transport')=='phone-usb':self.stop_root(host)
        self.update(host,phase='stopping',message='Останавливаем USB-сеть и проверяем возврат настроек телефона.');r.get('stop',threading.Event()).set();(folder/'stop.request').touch()
        phone=r.get('phone');relay=r.get('relay')
        for process in [phone,relay]:
            if process:
                try:process.wait(timeout=18)
                except subprocess.TimeoutExpired:self.update(host,phase='recovery_required',message='Остановка телефона не подтверждена. Подключите USB и выполните возврат сети.');return
        self.recover(host)
    def recover(self,host):
        s=self.sessions[host];serial=s['serial'];remote=s['remote'];folder=Path(s['directory']);runtime=self.runtime.get(host,{})
        if runtime.get('phone') and runtime['phone'].poll() is None:raise WizardError('Помощник ещё работает. Используйте штатную остановку.')
        if self.app.rooting.sessions.get(host,{}).get('transport')=='phone-usb':self.stop_root(host)
        # The previous desktop process may have died while its child processes
        # survived. Stop them through their own session files, never a saved PID.
        (folder/'stop.request').touch()
        model=self.command('shell','getprop','ro.product.model',serial=serial);require(model.returncode==0,'Подключите тот же телефон и разрешите USB-отладку.')
        if self.command('shell','test','-f',remote+'/config.json',serial=serial).returncode==0:
            require(sha(ASSETS/'phone-bridge.dex').encode() in self.command('shell','sha256sum',remote+'/classes.dex',serial=serial).stdout,'Компонент восстановления на телефоне изменился. Проверьте сеть вручную.')
            if s.get('phase')=='recovery_required':
                for _ in range(18):
                    if self.command('shell','test','-f',remote+'/done',serial=serial).returncode==0:break
                    time.sleep(1)
            # A watchdog may already have recovered the exact request; the action is idempotent.
            done=self.command('shell','test','-f',remote+'/done',serial=serial).returncode==0
            normal=done and all(s.get(k) is True for k in ['hotspot_stopped','hotspot_original_configuration_restored','normal_upstream_preference_restored'])
            if not normal:
                r=self.command('shell','CLASSPATH='+remote+'/classes.dex','app_process','/system/bin','PhoneBridge','--recover',remote+'/config.json',serial=serial,timeout=25);require(r.returncode==0,'Возврат сети телефона не подтверждён. Подробности в приватном журнале.')
            clean=self.command('shell','cat',remote+'/cleanup.json',serial=serial);require(clean.returncode==0,'Не получен отчёт возврата сети телефона.');report=json.loads(clean.stdout);save(folder/'phone-cleanup.PRIVATE.json',report)
            require(all(report.get(k) is True for k in ['hotspot_stopped','test_interface_removed','normal_upstream_preference_restored']),'Телефон не подтвердил отключение своей временной сети. Данные восстановления сохранены; повторите возврат сети.')
            time.sleep(2)
            for name in ['classes.dex','config.json','heartbeat','heartbeat.tmp','stop.request','request.parcel','watchdog.PRIVATE.log','interface','network-handle','boot-id','preference.claim','cleanup.json','done']:self.command('shell','rm','-f',remote+'/'+name,serial=serial)
            self.command('shell','rmdir',remote,serial=serial)
        elif s.get('phone_started') and not s.get('cleanup_verified'):raise WizardError('На телефоне отсутствует запись своего USB-сеанса. Проверьте отключение временной точки доступа; возврат не подтверждён.')
        port=runtime.get('reverse_port') or s.get('reverse_port')
        if port:self.command('reverse','--remove','tcp:'+str(port),serial=serial)
        unregister(host,s['directory']);self.update(host,phase='stopped',cleanup_verified=True,hotspot_ready=False,adb_available=False,message='Временная сеть выключена, настройки телефона возвращены. Если колонка осталась в Alice-Test, подключите её к домашней сети без заводского сброса.')
    def home_check(self,host,home_host):
        from core import Device,validate_host
        home_host=validate_host(home_host or host,'колонки в домашней сети');profile=dict(self.app.coordinator.profiles[host],host=home_host)
        # This check must bypass the USB routing table: a proxy connection would
        # falsely prove that the station has returned to its home network.
        with Device(profile,direct=True) as dev:require(dev.run('id -u').strip()==b'0','Root в домашней сети не подтверждён.')
        self.update(host,home_host=home_host);self.stop(host)
        if home_host!=host:
            self.app.coordinator.profiles[home_host]=profile;self.app.coordinator.persist_profiles()
        self.update(host,message='Root и SSH подтверждены в домашней сети '+home_host+'. Временная сеть телефона выключена.')
