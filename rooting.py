"""Model-specific, opt-in root flow. Never reset or flash on discovery."""
import base64,hashlib,json,os,re,shlex,shutil,subprocess,sys,time,urllib.request,uuid,zipfile,zlib
from pathlib import Path
import paramiko
from Crypto.PublicKey import RSA
from core import ADB,Q,WizardError,require,save,sha,validate_host,disable_launch,verify_package,open_official,open_firmware,mirror_url,official_url
from ota_format import validate_ota
from root_health import assess,process_alive,reachable,HELPER_REVISION,readiness_message
from windows_ics import lease_status,launcher_failure

from paths import PACKAGE
ASSETS=PACKAGE/'vendor/root';CATALOG=json.loads((ASSETS/'manifest.json').read_text(encoding='utf-8'))

def extract_checked(archive,dest):
    require(sha(archive)==CATALOG['lite_kit_sha256'],'Исходники Root-стенда не совпали с закреплённой ревизией.')
    dest.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            if item.is_dir():continue
            parts=Path(item.filename).parts;require(len(parts)>1 and '..' not in parts and not Path(item.filename).is_absolute(),'Неверный путь в исходном ZIP.')
            target=(dest/Path(*parts[1:])).resolve();require(target.is_relative_to(dest.resolve()),'Путь выходит из каталога стенда.')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(item))

def image_urls(model):
    urls=[u for u in [model.get('url'),model.get('fallback_url'),*(model.get('mirrors') or [])] if u]
    require(urls,'Для образа Root не задана официальная ссылка.')
    return list(dict.fromkeys(mirror_url(u) for u in urls))

def download_image(dest,platform,model,host='',event=None,verify=True):
    dest=Path(dest);dest.parent.mkdir(parents=True,exist_ok=True);part=dest.with_suffix('.part');urls=image_urls(model);errors=[];emit=event or (lambda *args:None)
    try:
        for url in urls:
            received=0
            try:
                with open_firmware(url,timeout=90) as r,part.open('wb') as out:
                    total=int(r.headers.get('Content-Length') or 0);require(not total or total==model['bytes'],'Сервер отдал образ Root неожиданного размера.')
                    while chunk:=r.read(512*1024):
                        received+=len(chunk);require(received<=model['bytes'],'Образ Root больше ожидаемого размера.');out.write(chunk);emit('download',{'received':received,'total':model['bytes'],'host':host})
                require(received==model['bytes'] and sha(part)==model['sha256'],'Размер или SHA-256 образа Root не совпал. Запись заблокирована.')
                try:validate_ota(part)
                except ValueError as error:raise WizardError('Образ Root повреждён: '+str(error)) from None
                if verify:verify_package(part,platform)
                os.replace(part,dest);return url
            except Exception as error:
                errors.append(str(error)[:200])
                if part.exists():part.unlink()
        raise WizardError('Не удалось скачать образ Root: '+'; '.join(errors[-2:]))
    finally:
        if part.exists():part.unlink()

class RootManager:
    def __init__(self,app):
        self.app=app;self.sessions={};self.loaded_observed={}
        for path in sorted((app.private/'root').glob('*/session.json')):
            try:
                s=json.loads(path.read_text(encoding='utf-8'));state=path.parent/'observed.json'
                try:
                    if state.exists() and json.loads(state.read_text(encoding='utf-8')).get('listening'):s['phase']='running'
                except (OSError,ValueError):pass
                self.sessions[s['host']]=s
                try:self.loaded_observed[s['host']]=(state,state.stat().st_mtime_ns)
                except OSError:pass
            except (ValueError,KeyError,OSError):continue
    def public(self):
        result={}
        for host,s in self.sessions.items():
            item={k:v for k,v in s.items() if k in ['phase','message','platform','version','lan_ip','manual_dns','session_id','approved_factory','transport']}
            state=Path(s['directory'])/'observed.json'
            try:stat=state.stat()
            except OSError:stat=None
            stale=stat is not None and getattr(self,'loaded_observed',{}).get(host)==(state,stat.st_mtime_ns)
            if stat is not None:
                try:
                    observed=json.loads(state.read_text(encoding='utf-8'))
                    if s.get('transport')=='phone-usb':
                        phone=getattr(self.app,'phone',None);ready=phone.public()['sessions'].get(host,{}) if phone else {}
                        alive=process_alive(observed.get('pid')) is not False
                        item.update({k:v for k,v in observed.items() if k!='heartbeat'});item.update(listening=bool(observed.get('listening') and ready.get('ready') and alive),streaming=bool(observed.get('streaming') and alive),helper_current=observed.get('helper_revision')==HELPER_REVISION,adb_available=phone.adb_available(host) if phone else False)
                        item['ca_rejected']='UNKNOWN_CA' in str(item.get('last_ingress_reason','')).upper() or 'TLSV1_ALERT_UNKNOWN_CA' in str(item.get('last_ingress_error','')).upper()
                        result[host]=item;continue
                    cache=getattr(self,'health_cache',{});key=(observed.get('pid'),observed.get('listening'),stat.st_mtime)
                    previous=cache.get(host,{})
                    if previous.get('key')!=key or time.monotonic()-previous.get('at',0)>3:
                        previous={'key':key,'at':time.monotonic(),'health':assess(observed,s['lan_ip'],stat.st_mtime),'adb_available':reachable(host,5555)};cache[host]=previous;self.health_cache=cache
                    item.update({k:v for k,v in observed.items() if k!='heartbeat'});item.update(previous['health']);item['adb_available']=previous['adb_available'];item['helper_current']=observed.get('helper_revision')==HELPER_REVISION
                    if stale:item.pop('ics_conflict',None);item.pop('port_conflicts',None)
                    if previous['health'].get('process_dead'):s['phase']='stopped';item['phase']='stopped'
                    if observed.get('listening') is False and s.get('phase')=='running':s['phase']='stopped';item['phase']='stopped'
                    if s.get('approved_factory') and item.get('listening') and not observed.get('streaming'):item['message']='Передача проверенного образа разрешена. Дождитесь загрузки новой системы и затем закрепите SSH.'
                except (OSError,ValueError):pass
            item['ca_rejected']='UNKNOWN_CA' in str(item.get('last_ingress_reason','')).upper() or 'TLSV1_ALERT_UNKNOWN_CA' in str(item.get('last_ingress_error','')).upper()
            item['ics']=lease_status(s['directory'])
            failure=launcher_failure(s['directory'])
            if failure:item['message']=failure
            result[host]=item
        return result
    def prepare(self,host,platform,device_id,lan_ip):
        require(not hasattr(self.app,'router_dns') or not any(s.get('status') in ['applying','configured','restore_required'] for s in self.app.router_dns.sessions.values()),'Сначала верните прежний DNS колонки.')
        require(not any(s.get('ics',{}).get('restore_required') for s in self.public().values()),'Сначала восстановите ICS предыдущей операции.')
        validate_host(host);validate_host(lan_ip,'этого ПК');require(platform in CATALOG['models'],'Root этой модели не реализован.')
        # Preparing files/observation before a physical reset never authorizes flashing.
        detected=self.app.coordinator.devices.get(host,{}).get('platform')
        model_id=self.app.coordinator.profiles.get(host,{}).get('model_id') or self.app.coordinator.devices.get(host,{}).get('model_id')
        if detected:require(detected==platform,'Выбранная платформа не совпала с обнаруженной моделью.')
        else:require(model_id in (['YNDX-00020','YNDX-00021'] if platform=='yandexmini_2' else ['YNDX-00051']),'Сначала укажите точную поддерживаемую модель в подключении и сохраните её.')
        require(re.fullmatch(r'[A-Za-z0-9_-]{4,80}',device_id),'Для Root нужен настоящий device_id из обнаружения или маркировки устройства.')
        require(not any(s.get('listening') or s.get('streaming') or s.get('phase')=='running' for s in self.public().values()),'Сначала дождитесь остановки другого Root-стенда.')
        folder=self.app.private/'root'/uuid.uuid4().hex;folder.mkdir(parents=True);kit=folder/'kit';archive=folder/'lite-kit.zip'
        self.app.event('root',{'host':host,'message':'Подготовка закреплённых исходников Root'})
        with urllib.request.urlopen(CATALOG['lite_kit_url'],timeout=40) as r:archive.write_bytes(r.read(5*1024*1024))
        extract_checked(archive,kit);model=CATALOG['models'][platform];fw=kit/'firmware'/platform/(model['version']+'.zip');fw.parent.mkdir(parents=True,exist_ok=True)
        helper=folder/'lite-kit-oauth.py'
        with urllib.request.urlopen(CATALOG['oauth_url'],timeout=30) as r:helper.write_bytes(r.read(128*1024))
        require(sha(helper)==CATALOG['oauth_sha256'],'OAuth-посредник не совпал с закреплённой версией.')
        download_image(fw,platform,model,host,self.app.event)
        crc=0
        with fw.open('rb') as f:
            while chunk:=f.read(1024*1024):crc=zlib.crc32(chunk,crc)
        save(fw.parent/'manifest.json',{'platform':platform,'version':model['version'],'filename':fw.name,'size':model['bytes'],'sha256':model['sha256'],'crc32':crc&0xffffffff})
        session={'session_id':folder.name,'host':host,'station_ip':host,'device_id':device_id,'platform':platform,'version':model['version'],'lan_ip':lan_ip,'directory':str(folder),'kit':str(kit),'phase':'prepared','message':'Образ проверен. Перед запуском закрепите IP колонки и направьте её DNS на LAN-адрес этого ПК.','approved_factory':''}
        save(folder/'session.json',session);self.sessions[host]=session
    def stop_leftovers(self):
        """Stop our own Root servers left alive by an earlier run before launching another one."""
        private=getattr(getattr(self,'app',None),'private',None)
        if not private:return []
        pids=[]
        for path in sorted(Path(private,'root').glob('*/session.json')):
            try:
                session=json.loads(path.read_text(encoding='utf-8'));pid=json.loads((path.parent/'observed.json').read_text(encoding='utf-8')).get('pid')
            except (OSError,ValueError):continue
            if session.get('transport')=='phone-usb' or not isinstance(pid,int) or pid<=1 or process_alive(pid) is not True:continue
            (path.parent/'stop.request').touch();pids.append(pid)
        alive=list(pids)
        for _ in range(40):
            alive=[pid for pid in alive if process_alive(pid) is not False]
            if not alive:break
            time.sleep(.1)
        return pids
    def start(self,host,stop_ics=False):
        require(isinstance(stop_ics,bool),'Неверное подтверждение остановки ICS.')
        s=self.sessions[host];require(s['phase'] in ['prepared','stopped'],'Сначала подготовьте образ Root.');require(os.name=='nt','Root-стенд этой версии запускается из Windows.')
        if s.get('transport')=='phone-usb':
            require(self.app.phone.live(host),'Сначала запустите USB-сеть телефона в шаге 1.');self.app.phone.start_root(host);s.update(phase='running',approved_factory='');save(Path(s['directory'])/'session.json',s);return
        require(not self.public().get(host,{}).get('listening'),'Предыдущий стенд ещё останавливается.')
        require(not any(x.get('listening') or x.get('streaming') for x in self.public().values()),'Сначала дождитесь остановки другого Root-стенда.')
        if self.stop_leftovers():
            for _ in range(50):
                if not any(lease_status(x['directory']).get('restore_required') for x in self.sessions.values()):break
                time.sleep(.1)
        require(not any(lease_status(x['directory']).get('restore_required') for x in self.sessions.values()),'Сначала восстановите ICS после предыдущего запуска.')
        folder=Path(s['directory']);fw=Path(s['kit'])/'firmware'/s['platform']/(s['version']+'.zip')
        if s.get('mode') in ['adb-only','rollback']:
            from model_adapters import MODELS as EXPERIMENTAL
            require(s['platform'] in EXPERIMENTAL and not s.get('approved_factory'),'Неверная сессия ADB без прошивки.' if s.get('mode')=='adb-only' else 'Неверная сессия отката.')
            if s.get('mode')=='rollback':
                rb=CATALOG.get('rollback',{}).get(s['platform']);require(rb and s.get('rollback_ack') is True and s.get('version')==rb['version'],'Сессия отката не подтверждена.')
                require(fw.is_file() and fw.stat().st_size==rb['bytes'] and sha(fw)==rb['sha256'],'Образ отката изменился. Повторно подготовьте его.')
        else:require(sha(fw)==CATALOG['models'][s['platform']]['sha256'],'Образ Root изменился. Повторно подготовьте его.')
        if s.get('manual_dns'):
            require(not s.get('target_dhcp'),'В ручном режиме DNS не должно быть задания временного DHCP. Остановите прежнюю подготовку.')
        elif getattr(self,'app',None) and hasattr(self.app.router_dns,'plan_helper'):self.app.router_dns.plan_helper(host)
        s['approved_factory']='';save(folder/'session.json',s)
        for old in ['stop.request','observed.json','launcher-error.json','dhcp-stop.request']:(folder/old).unlink(missing_ok=True)
        # Fixed helper and a private JSON path; no credentials are put on the command line.
        ps=PACKAGE/'start-root.ps1';args=['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ps),'-Python',sys.executable,'-Session',str(Path(s['directory'])/'session.json')]+(['-Frozen'] if getattr(sys,'frozen',False) else [])
        if stop_ics:args.append('-StopICS')
        r=subprocess.run(args,capture_output=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW);require(r.returncode==0,'Root-стенд не запущен. Проверьте запрос UAC и свободные порты 53/80/443.')
        self.wait_ready(host)
        s.update(phase='running',message='Стенд в режиме наблюдения. Выполните модельный сброс и настройте Wi-Fi в «Доме с Алисой». Прошивка пока не разрешена.')
        save(Path(s['directory'])/'session.json',s)
    def wait_ready(self,host,attempts=120):
        s=self.sessions[host];folder=Path(s['directory']);wants_dhcp=bool(s.get('target_dhcp'));live={}
        for _ in range(attempts):
            failure=launcher_failure(folder);require(not failure,failure)
            state=Path(s['directory'])/'observed.json'
            if state.exists():
                observed=json.loads(state.read_text(encoding='utf-8'))
                require(not observed.get('error_type'),observed.get('message') or 'Root-стенд остановился: '+str(observed.get('error_type')))
                if observed.get('listening'):s['phase']='running'
                live=self.public().get(host,{})
                if live.get('listening') and live.get('helper_current') and (not wants_dhcp or live.get('dhcp_ready')):return
                if live.get('process_dead'):raise WizardError(readiness_message(live,wants_dhcp))
            time.sleep(.5)
        save(folder/'readiness.PRIVATE.json',{'expected_dhcp':wants_dhcp,'live':live})
        save(folder/'session.json',s)
        raise WizardError(readiness_message(live,wants_dhcp))
    def restore_ics(self,host):
        s=self.sessions[host];lease=lease_status(s['directory'])
        require(lease.get('restore_required'),'Нет временно остановленной мастером ICS.')
        live=self.public().get(host,{})
        require(not live.get('listening') and not live.get('streaming'),'Сначала остановите локальный сервер и верните DNS.')
        require(process_alive(lease.get('owner_pid')) is False,'Дождитесь завершения повышенного процесса Root: он сам восстанавливает ICS.')
        require(process_alive(live.get('pid')) is False,'Не подтверждена остановка процесса Root. Восстановление ICS отложено.')
        args=['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(PACKAGE/'start-root.ps1'),'-Python',sys.executable,'-Session',str(Path(s['directory'])/'session.json'),'-RestoreICS']+(['-Frozen'] if getattr(sys,'frozen',False) else [])
        r=subprocess.run(args,capture_output=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
        require(r.returncode==0,'Восстановление ICS не запущено. Подтвердите UAC.')
        for _ in range(90):
            if lease_status(s['directory']).get('phase')=='restored':return
            time.sleep(.5)
        raise WizardError('Восстановление ICS не подтверждено. Проверьте launcher.PRIVATE.log; можно повторить кнопку восстановления.')
    def approve(self,host,factory,confirmation,ack,factory_ack=False):
        s=self.sessions[host];require(s.get('mode') not in ['adb-only','rollback'],'Этот сервер не выдаёт прошивки.');require(s['phase']=='running','Root-стенд не запущен.');observed=json.loads((Path(s['directory'])/'observed.json').read_text(encoding='utf-8'))
        live=self.public().get(host,{});require(live.get('listening') and live.get('helper_current'),'Перезапустите наблюдение: нужен работающий стенд текущей версии.')
        if s.get('transport')=='phone-usb':require(self.app.phone.admitted(host),'Единственная выбранная колонка и USB-маршрут не подтверждены. Запись запрещена.')
        require(ack is True and confirmation==s['version'],'Подтвердите последствия сброса и полную версию образа.')
        require(factory==observed.get('factory') and observed.get('device_id')==s['device_id'] and observed.get('platform')==s['platform'],'Нет подтверждённого запроса выбранной колонки.')
        known=factory in CATALOG['models'][s['platform']]['known_factory']
        require(known or factory_ack is True,'Эта заводская версия не проверена. Для записи подтвердите риск отдельной галочкой.')
        s['approved_factory']=factory;s['factory_ack']=not known;save(Path(s['directory'])/'session.json',s);s['message']=('Разрешена передача проверенного образа только выбранной колонке. Не выключайте питание.' if known else 'Разрешена передача .369 для НЕПРОВЕРЕННОЙ заводской сборки: только выбранной колонке и на ваш риск. Не выключайте питание.')
    def stop(self,host):
        s=self.sessions[host];observed=self.public().get(host,{})
        require(not observed.get('streaming'),'Передача прошивки идёт: остановка стенда сейчас запрещена.')
        if s.get('transport')=='phone-usb':self.app.phone.stop_root(host);return
        if hasattr(self.app,'router_dns'):self.app.router_dns.restore_if_active(host)
        s.update(phase='stopped',approved_factory='',message='Стенд остановлен. Верните штатный DNS колонки на роутере.');save(Path(s['directory'])/'session.json',s);(Path(s['directory'])/'stop.request').touch()
    def restart_observation(self,host,stop_ics=False):
        s=self.sessions[host];observed=self.public().get(host,{})
        if s.get('transport')=='phone-usb':
            require(not s.get('approved_factory') and not observed.get('streaming'),'Перезапуск после разрешения прошивки запрещён.');self.stop(host);self.start(host);return
        if getattr(self,'app',None):require(self.app.router_dns.sessions.get(host,{}).get('mode') not in ['xiaomi-stock','zte-stock'] or self.app.router_dns.sessions[host].get('status') not in ['applying','configured','restore_required'],'Сначала верните DHCP роутера кнопкой остановки подготовки, затем подготовьте заново.')
        require(not s.get('approved_factory') and not observed.get('streaming'),'Перезапуск наблюдения запрещён после разрешения прошивки.')
        folder=Path(s['directory']);lease=lease_status(folder)
        stop_ics=stop_ics or lease.get('phase') in ['pending','stopped']
        (folder/'stop.request').touch()
        for _ in range(100):
            if process_alive(observed.get('pid')) is False:break
            time.sleep(.1)
        else:require(not self.public().get(host,{}).get('listening'),'Процесс стенда ещё не завершился; второй экземпляр не запускается.')
        s.update(phase='stopped',approved_factory='');save(folder/'session.json',s)
        if lease.get('restore_required') and process_alive(observed.get('pid')) is False:
            for _ in range(100):
                if lease_status(folder).get('phase')=='restored':break
                time.sleep(.2)
            else:raise WizardError('Дождитесь восстановления ICS или выполните возврат службы перед повторной подготовкой.')
        if stop_ics:self.start(host,stop_ics=True)
        else:self.start(host)
    def restore_station_dns(self,host,profile):
        """Keep the helper alive until the station has stopped using its temporary DNS."""
        if self.sessions.get(host,{}).get('transport')=='phone-usb':return
        dns=getattr(self.app,'router_dns',None);s=self.sessions.get(host)
        if not dns or not s:return
        active=dns.sessions.get(host,{}).get('status') in ['applying','configured','restore_required']
        if not active and not s.get('dns_renew_pending'):return
        pc=validate_host(s['lan_ip']);s['dns_renew_pending']=True;save(Path(s['directory'])/'session.json',s)
        dns.restore_if_active(host)
        from core import Device
        with Device(profile) as d:d.run('dhcpcd -n wlan0')
        for _ in range(20):
            try:
                with Device(profile) as d:
                    addresses=re.findall(r'forward-addr:\s*"([^"\s]+)"',d.read('/tmp/unbound/unbound.conf').decode())
                    if addresses and pc not in addresses:
                        d.run('nslookup quasar.yandex.net',timeout=10)
                        s.pop('dns_renew_pending',None);save(Path(s['directory'])/'session.json',s);return
            except Exception:pass
            time.sleep(2)
        raise WizardError('DNS на роутере возвращён, но колонка ещё использует временный DNS или не разрешает имена. Стенд оставлен включённым; проверьте подключение перед его остановкой.')
    def finish(self,host):
        phone=getattr(self,'sessions',{}).get(host,{}).get('transport')=='phone-usb'
        require(self.app.phone.adb_available(host) if phone else reachable(host,5555),'ADB колонки пока недоступен. Сначала завершите установку проверенного Root-образа и дождитесь включения ADB; одно подключение к Wi-Fi Root не устанавливает.')
        app=self.app;s=self.sessions.get(host);adb=ADB(app.settings['adb'],host);adb.connect();cmd=adb.shell('cat /proc/cmdline').decode();m=re.search(r'(?:^|\s)androidboot\.deviceid=([A-Za-z0-9_-]+)',cmd);require(m is not None,'Не прочитан ID колонки.')
        if s:require(m[1]==s['device_id'],'ADB принадлежит другой колонке.')
        expected=app.coordinator.profiles.get(host,{}).get('device_id')
        if expected:require(m[1]==expected,'IP принадлежит другой Станции; установка SSH остановлена.')
        fw=adb.shell('cat '+Q+'/version_full').decode().strip();compat=adb.shell('cat /proc/device-tree/compatible').decode(errors='replace')
        platform='yandexmini_2' if ('mini2' in compat or 'mini-2' in compat) else 'yandexmidi' if 'station-midi' in compat and 'cucumber' not in compat else ''
        require(platform in CATALOG['models'],'Модель не поддержана для закрепления Root и SSH.')
        require(adb.shell('uname -m').strip()==b'aarch64','Инструменты SSH предназначены только для ARM64.')
        require(adb.shell('fw_printenv -n boot_to_recovery').strip()==b'0','Recovery ещё не завершился.')
        folder=app.private/'root-backups'/uuid.uuid4().hex;folder.mkdir(parents=True);native=folder/'native';native.mkdir()
        for name,remote in {'launch.json':Q+'/launch.json','device_ota_update.sh':Q+'/device_ota_update.sh','ota_script.pub':Q+'/ota_script.pub','apply_packed_ota':'/usr/bin/apply_packed_ota','version_full':Q+'/version_full'}.items():
            data=adb.shell('cat '+remote);require(data,'Не прочитаны оригиналы системы.');(native/name).write_bytes(data)
        current_launch=(native/'launch.json').read_bytes()
        if b'fw_setenv boot_to_recovery 1' not in (native/'apply_packed_ota').read_bytes():
            # Repair an existing root only using its own version-bound original bundle.
            source='/data/opt/ota-native-current';require(adb.shell('cat '+source+'/version_full').decode().strip()==fw,'Для восстановления SSH нужен комплект собственных оригиналов текущей версии в /data/opt/ota-native-current.')
            for name in ['launch.json','device_ota_update.sh','ota_script.pub','apply_packed_ota']:
                data=adb.shell('cat '+source+'/'+name);require(data,'Не прочитан комплект оригиналов.');(native/name).write_bytes(data)
        require(b'fw_setenv boot_to_recovery 1' in (native/'apply_packed_ota').read_bytes(),'Не подтверждён оригинальный applier текущей версии.')
        old_hook=adb.shell('if test -f /etc/init.d/S99zdropbear; then cat /etc/init.d/S99zdropbear; fi')
        require(not old_hook or b'/data/opt/bin/dropbear' in old_hook,'Обнаружен другой вариант SSH. Автоматическая замена его автозапуска запрещена.')
        config=app.configuration.data['default_ssh'];key=Path(os.path.expandvars(os.path.expanduser(str(config.get('key') or app.private/'station-client-key'))))
        if not key.is_file():
            key=app.private/'station-client-key';paramiko.RSAKey.generate(3072).write_private_key_file(str(key));config['key']=str(key)
        # PKey.public_blob can be absent for OpenSSH private keys; derive the public part directly.
        public_file=Path(str(key)+'.pub')
        if public_file.exists():
            public_line=public_file.read_text(encoding='utf-8').strip();require(bool(re.fullmatch(r'(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp\d+) [A-Za-z0-9+/=]+(?: .*)?',public_line)),'Некорректный открытый SSH-ключ.')
        else:
            pkey=paramiko.PKey.from_path(key);public_line=pkey.get_name()+' '+pkey.get_base64()+' station-wizard'
        (folder/'authorized_keys').write_text(public_line+'\n',encoding='utf-8')
        (folder/'launch.disabled.json').write_bytes(disable_launch(current_launch));(folder/'ota.stub.sh').write_bytes(b'#!/bin/sh\nexit 1\n');(folder/'ota.blocked.pub').write_bytes(RSA.generate(2048).public_key().export_key())
        stage='/data/opt/wizard-root-'+folder.name;adb.shell('umask 077; mkdir -p '+stage)
        for name,digest in CATALOG['assets_sha256'].items():require(sha(ASSETS/name)==digest,'Повреждён файл Root: '+name)
        for name in ['dropbear','dropbearkey','S99zdropbear.fixed']:adb.put(ASSETS/name,stage+'/'+name)
        for name in ['authorized_keys','launch.disabled.json','ota.stub.sh','ota.blocked.pub']:adb.put(folder/name,stage+'/'+name)
        for name in ['launch.json','device_ota_update.sh','ota_script.pub','apply_packed_ota','version_full']:adb.put(native/name,stage+'/native-'+name)
        script=f'''set -eu
test "$(id -u)" = 0
test "$(fw_printenv -n boot_to_recovery)" = 0
trap 'sync; mount -o remount,ro / || true' EXIT
mkdir -p /data/quasar /data/opt/bin /data/opt/etc/dropbear /data/opt/ota-native-current
for p in /data/quasar/activate_adb_quasmodrom /data/quasar/activate_network_adb; do test -f "$p" || touch "$p"; chattr +i "$p"; done
for f in launch.json device_ota_update.sh ota_script.pub apply_packed_ota version_full; do cp {stage}/native-$f /data/opt/ota-native-current/$f; done
cp {stage}/dropbear /data/opt/bin/dropbear
cp {stage}/dropbearkey /data/opt/bin/dropbearkey
chmod 755 /data/opt/bin/dropbear /data/opt/bin/dropbearkey
if test ! -s /data/opt/etc/dropbear/hk_ed25519; then /data/opt/bin/dropbearkey -t ed25519 -f /data/opt/etc/dropbear/hk_ed25519; fi
mount -o remount,rw /
mkdir -p /root/.ssh
chmod 700 /root/.ssh
cat {stage}/authorized_keys >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
cp {stage}/S99zdropbear.fixed /etc/init.d/S99zdropbear
chmod 755 /etc/init.d/S99zdropbear
cp {stage}/launch.disabled.json {Q}/launch.json
cp {stage}/ota.blocked.pub {Q}/ota_script.pub
cp {stage}/ota.stub.sh {Q}/device_ota_update.sh
cp {stage}/ota.stub.sh /usr/bin/apply_packed_ota
chmod 755 {Q}/device_ota_update.sh /usr/bin/apply_packed_ota
sync
mount -o remount,ro / || true
echo ROOT_WRITTEN
'''
        (folder/'setup.sh').write_text(script,encoding='utf-8',newline='\n');adb.put(folder/'setup.sh',stage+'/setup.sh');require(b'ROOT_WRITTEN' in adb.shell('sh '+stage+'/setup.sh',timeout=90),'Закрепление Root не подтверждено; сохранена резервная копия.')
        public=adb.shell('/data/opt/bin/dropbearkey -y -f /data/opt/etc/dropbear/hk_ed25519').decode();line=next((l for l in public.splitlines() if l.startswith('ssh-ed25519 ')),'');require(line,'Не прочитан открытый SSH-ключ колонки.')
        alias='station-'+m[1];known=app.private/'station-known_hosts';hostkeys=paramiko.HostKeys(str(known)) if known.exists() else paramiko.HostKeys();hostkey=paramiko.Ed25519Key(data=base64.b64decode(line.split()[1]));hostkeys.add(alias,'ssh-ed25519',hostkey);hostkeys.save(str(known))
        profile=app.coordinator.profiles.get(host) or app.configuration.suggest(host);profile.update(device_id=m[1],key=str(key),known_hosts=str(known),alias=alias,port=2222,username='root');app.coordinator.profile(profile)
        adb.shell('sync; reboot',timeout=15)
        from core import Device
        time.sleep(10)
        for _ in range(35):
            try:
                with Device(profile) as d:
                    require(d.run('id -u').strip()==b'0' and b'ubi0:rootfs / ubifs ro,' in d.read('/proc/mounts'),'Root/RO не подтверждены.')
                    require(b'--updatesd' not in d.read(Q+'/launch.json'),'OTA осталось включённым.')
            except Exception:time.sleep(3);continue
            if s:
                self.restore_station_dns(host,profile);self.stop(host)
            app.event('root',{'host':host,'message':'Root, SSH по ключу и блокировка OTA проверены после перезагрузки. Автоматическая настройка DNS возвращена; ручную настройку верните самостоятельно.'});return
        raise WizardError('Не подтверждён SSH после перезагрузки. Root ADB и резервные копии оставлены для восстановления.')
