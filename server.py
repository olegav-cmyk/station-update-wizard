import argparse,copy,http.server,ipaddress,json,os,secrets,shutil,socket,subprocess,threading,time,traceback,urllib.parse,urllib.request,webbrowser,zipfile
from pathlib import Path
from core import Coordinator,WizardError,require,save,discover_mdns,scan_subnet,validate_host

from paths import PACKAGE
VERSION=json.loads((PACKAGE/'manifest.json').read_text(encoding='utf-8'))['version']
def secure_directory(path):
    path.mkdir(parents=True,exist_ok=True)
    if os.name=='nt':
        who=subprocess.check_output(['whoami'],text=True).strip()
        r=subprocess.run(['icacls',str(path),'/inheritance:r','/grant:r',who+':(OI)(CI)F'],capture_output=True)
        require(r.returncode==0,'Не удалось защитить каталог резервных копий Windows ACL.')
    else:path.chmod(0o700)
def subnets():
    rows=[]
    if os.name=='nt':
        try:
            result=subprocess.run(['powershell','-NoProfile','-Command','Get-NetIPConfiguration | Where-Object {$_.IPv4Address -and $_.NetAdapter.Status -eq "Up"} | ForEach-Object { [pscustomobject]@{InterfaceAlias=$_.InterfaceAlias;IPAddress=$_.IPv4Address.IPAddress;PrefixLength=$_.IPv4Address.PrefixLength;Gateway=$_.IPv4DefaultGateway.NextHop;Physical=$_.NetAdapter.HardwareInterface} } | ConvertTo-Json -Compress'],capture_output=True,text=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            records=json.loads(result.stdout);records=records if isinstance(records,list) else [records]
            for r in records:
                try:
                    ip=validate_host(r['IPAddress']);prefix=max(int(r['PrefixLength']),24)
                    rows.append({'name':r['InterfaceAlias'],'address':ip,'cidr':str(ipaddress.ip_network(f'{ip}/{prefix}',strict=False)),'gateway':r.get('Gateway',''),'physical':bool(r.get('Physical'))})
                except (WizardError,ValueError):pass
        except Exception:pass
    return rows

def network_gateway(networks):
    import re
    candidates=[n for n in networks if n.get('gateway')]
    preferred=[n for n in candidates if n.get('physical')] or [n for n in candidates if not re.search('vpn|tun|tap|wireguard|amnezia|wsl|hyper-v',n.get('name',''),re.I)] or candidates
    return preferred[0]['gateway'] if preferred else ''

class Application:
    def __init__(self,private,configuration_path=None):
        from configuration import Configuration
        from applications import ProviderManager
        from rooting import RootManager
        from wifi_pairing import WifiManager
        from bridge_build import BridgeBuilder
        from router_dns import RouterDNS
        from initial_setup import InitialSetup
        from experimental import ExperimentalModels
        from phone_manager import PhoneManager
        self.private=Path(private);secure_directory(self.private);self.configuration=Configuration(self.private,configuration_path);self.settings=self.configuration.data
        self.token=secrets.token_urlsafe(32);self.session_token=secrets.token_urlsafe(32);self.login_codes={};self.mutex=threading.RLock();self.busy=False;self.operation='';self.error='';self.warning='';self.progress={};self.discovered={};self.notice='Найдите станции — проверки выполнятся автоматически';self.networks=subnets()
        self.operation_host='';self.tracked_host=''
        operations=self.private/'station-operations.json'
        self.station_operations=json.loads(operations.read_text(encoding='utf-8')) if operations.exists() else {}
        for result in self.station_operations.values():
            if result.get('status')=='running':result.update(status='interrupted',message='Связь с предыдущим процессом мастера потеряна. Проверьте сохранённое задание перед продолжением.')
        self.coordinator=Coordinator(self.private,self.event,self.configuration);self.providers=ProviderManager(self);self.rooting=RootManager(self);self.wifi=WifiManager(self);self.builder=BridgeBuilder(self);self.router_dns=RouterDNS(self);self.initial_setup=InitialSetup(self);self.experimental=ExperimentalModels(self)
        self.phone=PhoneManager(self)
        if not self.settings['router'].get('address'):
            gateway=network_gateway(self.networks)
            if gateway:self.settings['router']['address']=gateway;self.configuration.write()
    def issue_login(self):
        code=secrets.token_urlsafe(24)
        with self.mutex:
            now=time.time();self.login_codes={k:v for k,v in self.login_codes.items() if v>now}
            require(len(self.login_codes)<20,'Слишком много ссылок входа; перезапустите мастер.')
            self.login_codes[code]=now+300
        return code
    def login_url(self,port):return 'http://127.0.0.1:'+str(port)+'/login/'+self.issue_login()
    def consume_login(self,code):
        with self.mutex:expiry=self.login_codes.pop(code,0)
        return bool(expiry and expiry>time.time())
    def event(self,kind,data):
        with self.mutex:
            self.progress={'kind':kind,**copy.deepcopy(data)}
            if self.tracked_host and data.get('host',self.tracked_host)==self.tracked_host:
                result=self.station_operations[self.tracked_host]
                result['progress']={k:v for k,v in self.progress.items() if k in ['kind','message','received','total','phase']}
                result['updated']=time.time()
                if data.get('message'):
                    result['message']=data['message']
                    steps=result['steps']
                    if not steps or steps[-1]['message']!=data['message']:
                        steps.append({'time':result['updated'],'message':data['message']});del steps[:-20]
    def remember_chatgpt(self,model,reasoning):
        self.configuration.merge({'chatgpt':{'model':model,'reasoning':reasoning}});self.configuration.write()
    def remember_api_options(self,application,options):
        from api_install import remember_options
        self.configuration.merge({'api_providers':{application:remember_options(application,options.get('auth_mode','api_key'),options.get('model',''),options.get('base_url',''),options.get('reasoning_effort',''),options.get('web_search',False))}});self.configuration.write()
    def state(self):
        from inventory import thumbnail
        from model_catalog import public as compatibility
        with self.mutex:
            devices={h:{**v} for h,v in self.discovered.items()}
            for h,p in list(self.coordinator.profiles.items()):devices.setdefault(h,{}).update({'host':h,'name':p.get('name',h),'profile':p})
            for h,v in list(self.coordinator.devices.items()):devices.setdefault(h,{}).update(v)
            for h,d in devices.items():
                d.setdefault('thumbnail',thumbnail(d));d.setdefault('suggested_profile',self.configuration.suggest(h,d.get('name','')))
            snapshot=copy.deepcopy({'version':VERSION,'graceful_shutdown':True,'busy':self.busy,'operation':self.operation,'operation_host':self.operation_host,'station_operations':self.station_operations,'error':self.error,'notice':self.notice,'progress':self.progress,'devices':list(devices.values()),'jobs':sorted(list(self.coordinator.jobs.values()),key=lambda j:j['created'],reverse=True),'networks':self.networks,'settings':self.configuration.public(),'private_directory':str(self.private),'config_path':str(self.configuration.path),'provider_sessions':self.providers.public(),'root_sessions':self.rooting.public(),'initial_setup':self.initial_setup.public(),'experimental':self.experimental.public(),'router_dns':self.router_dns.public(),'wifi_sessions':self.wifi.public(),'wifi_account':self.wifi.account.public(),'bridge_build':self.builder.public(),'compatibility':compatibility()})
            snapshot['phone']=self.phone.public() if getattr(self,'phone',None) else {'devices':[],'sessions':{}}
            from lifecycle import shutdown_status
            snapshot['close']=shutdown_status(snapshot);return snapshot
    def start(self,body):
        if body.get('action')=='cancel-native':
            with self.mutex:
                job=self.coordinator.jobs.get(body.get('job'),{})
                require(job.get('method')=='native-ota' and job.get('phase') in ['installing','waiting','interrupted','error'],'Нет загрузки штатного OTA, которую можно остановить.')
                if self.busy:
                    require(self.operation in ['update-station','native-install','resume'] and self.operation_host==job['host'] and job['phase'] in ['installing','waiting'],'Дождитесь окончания другой операции.')
                    require(not any(j['id']!=job['id'] and j.get('host')==job['host'] and j.get('phase') in ['installing','waiting','recovering'] for j in self.coordinator.jobs.values()),'Несколько незавершённых заданий: дождитесь окончания текущего.')
                    job['cancel_requested']=True;save(self.coordinator.jobdir(job)/'job.json',job)
                    self.event('stage',{'host':job['host'],'message':'Запрошена остановка загрузки OTA. Применение прошивки прерываться не будет.'});return
        if body.get('action')=='renew-wifi-login':
            with self.mutex:
                require(self.busy and self.operation=='wifi-login','Вход уже завершён. Нажмите «Получить новый код» ещё раз.')
                self.wifi.account.request_new_code();return
        if body.get('action')=='cancel-wifi-login':
            self.wifi.account.cancel.set();return
        if body.get('action')=='repeat-wifi':
            with self.mutex:
                require(self.busy and self.operation=='wifi-connect' and self.operation_host==body.get('host'),'Нет активной звуковой настройки этой колонки.')
                self.wifi.repeat(body.get('host'));return
        if body.get('action')=='cancel-wifi':
            self.wifi.sessions.get(body.get('host'),{})['cancel']=True;return
        if body.get('action')=='cancel-login':
            self.providers.sessions.get(body.get('host'),{})['cancel']=True;return
        with self.mutex:
            require(not self.busy and not getattr(self,'stopping',False),'Дождитесь окончания текущей операции или перезапуска сервера.')
            host=body.get('host') or body.get('profile',{}).get('host') or self.coordinator.jobs.get(body.get('job'),{}).get('host','')
            tracked=host and body.get('action') not in ['station-open','inspect','storage','check','folder']
            if tracked:
                result={'host':host,'action':body['action'],'application':body.get('application') if body.get('application') in ['bridge','ssh','chatgpt','expert','amnezia','deepseek','gemini'] else '', 'status':'running','message':'Начало операции…','error':'','started':time.time(),'updated':time.time(),'progress':{},'steps':[]}
                self.station_operations[host]=result;save(self.private/'station-operations.json',self.station_operations)
            self.busy=True;self.error='';self.operation=str(body.get('action',''));self.operation_host=host;self.tracked_host=host if tracked else '';self.progress={}
        threading.Thread(target=self.work,args=(copy.deepcopy(body),),daemon=True).start()
    def refresh(self,hosts):
        from inventory import refresh
        result=refresh(self,list(dict.fromkeys(hosts)))
        for provider in ['deepseek','gemini']:
            if provider in self.settings.get('api_providers',{}):continue
            for info in self.coordinator.devices.values():
                p=next((x for x in info.get('programs',[]) if x.get('id')==provider and x.get('installed') and x.get('model')),None)
                if not p:continue
                try:self.remember_api_options(provider,{'auth_mode':p.get('auth_mode','api_key'),'model':p.get('model'),'base_url':p.get('base_url',''),'reasoning_effort':p.get('reasoning_effort',''),'web_search':bool(p.get('web_search'))})
                except Exception:continue
                if provider in self.settings.get('api_providers',{}):break
        return result
    def work(self,b):
        c=self.coordinator;action=b['action'];host=b.get('host','');self.warning='';keep_awake=os.name=='nt' and action in ['install','native-install','update-station','resume','cancel-native','install-chatgpt','install-expert','install-application','update-expert','update-application','wifi-connect','expert-mode','remove-application','programs-batch','cleanup-station','root-finish','initial-prepare','initial-install','initial-resume','initial-finish-existing','experimental-ssh','experimental-root-boot','experimental-root-restore','experimental-ca-apply','experimental-ca-restore','experimental-ca-boot','experimental-prepare','experimental-rollback','phone-home-check','phone-stop','phone-recover','bridge-build','bridge-build-install']
        if keep_awake:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        try:
            if action in ['initial-install','root-approve','native-install','update-station','install'] and getattr(self,'phone',None):self.phone.flash_ready(host)
            if c.profiles.get(host,{}).get('experimental_adapter') and action in ['install-application','update-application','programs-batch','install-chatgpt','configure-chatgpt','expert-mode','update-expert','install-expert','remove-application','bridge-build-install']:
                from core import Device
                from model_adapters import application_identity
                require(b.get('application') not in ['amnezia','ssh'],'Обновление VPN/SSH этого маршрута пока не реализовано. Используйте модельный этап SSH.')
                with Device(c.profiles[host]) as checked:application_identity(checked)
            if action=='discover':
                found={}
                for d in discover_mdns():found[d['host']]=d
                if b.get('cidr'):
                    for d in scan_subnet(b['cidr']):found.setdefault(d['host'],d)
                self.discovered=found
                self.refresh([*found,*c.profiles])
                for h in list(c.devices):
                    if h not in found and h not in c.profiles:c.devices.pop(h,None)
                self.builder.check();self.notice='Поиск завершён. Прошивки, Root, программы и место проверены автоматически.'
            elif action=='bridge-check':self.builder.check();self.notice=self.builder.state.get('check_error') or self.builder.state.get('message','Проверка Bridge завершена.')
            elif action=='bridge-build':self.builder.build();self.notice=self.builder.state['message']
            elif action=='bridge-build-install':
                try:self.builder.install(host,b.get('candidate'));self.refresh([host]);self.notice='Новая сборка Bridge проверена и установлена.'
                except Exception:
                    self.builder.status('error','Проверка или установка сборки не завершена. Смотрите ошибку в карточке станции.');raise
            elif action in ['station-open','inspect','storage','check']:
                self.refresh([validate_host(host)]);self.notice='Сведения о станции обновлены.'
            elif action=='profile':
                c.profile(b['profile']);self.refresh([b['profile']['host']]);self.notice='Подключение сохранено, проверки выполнены.'
            elif action=='configuration':
                incoming_router=b['configuration'].get('router',{})
                if any(s.get('status') in ['applying','configured','restore_required'] for s in self.router_dns.sessions.values()):
                    require(all(str(incoming_router.get(k,self.settings['router'].get(k,default)))==str(self.settings['router'].get(k,default)) for k,default in [('address',''),('port',22),('type','openwrt')]),'Сначала верните DNS перед сменой роутера.')
                self.configuration.merge(b['configuration']);self.configuration.write();c.profiles=self.settings['profiles'];self.notice='Конфигурация сохранена. Пароль роутера защищён Windows DPAPI.'
            elif action=='configuration-auto':
                self.configuration.autofill();self.networks=subnets()
                if not self.settings['router'].get('address'):self.settings['router']['address']=network_gateway(self.networks)
                self.configuration.write();c.profiles=self.settings['profiles'];self.notice='Настройки из файла, SSH config и сетевых интерфейсов заполнены.'
            elif action=='archive-space':
                c.archive_space(host);self.refresh([host]);self.notice='Неактивные резервные копии перенесены на ПК с проверкой SHA-256.'
            elif action=='cleanup-station':
                from cleanup import clean
                try:result=clean(self,host,b.get('plan_id'),b.get('files'))
                except Exception:
                    try:self.refresh([host])
                    except Exception:pass
                    raise
                self.refresh([host]);self.notice=f'Очистка завершена: освобождено {result["freed_bytes"]/1048576:.1f} МиБ, файлов убрано {result["removed"]}, пропущено {result["skipped"]}. Копии сохранены на ПК.'
            elif action=='check-update-access':
                self.event('preflight',{'host':host,'message':'Проверка SSH и резервного Root ADB без запуска прошивки…'})
                c.check_adb(host,self.settings['adb']);self.refresh([host]);self.notice='SSH, Root ADB и идентификатор станции подтверждены. Прошивка не запускалась.'
            elif action=='update-station':
                c.assert_update_idle(host)
                experimental=bool(c.profiles.get(host,{}).get('experimental_adapter'))
                if experimental:
                    from model_adapters import MODELS as EXP
                    require(EXP.get(c.profiles[host]['experimental_adapter'],{}).get('full_cycle') is True,'Полный цикл для этой экспериментальной модели не включён.')
                self.event('stage',{'host':host,'message':'Проверка текущей и предлагаемой версии прошивки…'})
                park=b.get('park_bridge',False);require(isinstance(park,bool),'Неверная настройка переноса Bridge.')
                target=b.get('confirmation','');info=c.check_update(host);require(info.get('update',{}).get('hasUpdate') and target==info['update']['version'],'Предложение изменилось. Проверьте новую версию в карточке.')
                self.event('stage',{'host':host,'message':'Скачивание и проверка пакета на ПК…'})
                c.download(host);job=c.snapshot(host,self.settings['adb'])
                method=c.install if experimental or b.get('method','native')!='native' else c.install_native
                if park:method(job['id'],target,park_bridge=True)
                else:method(job['id'],target)
                self.refresh([host]);self.notice=job['message'] if job.get('phase')!='complete' or job.get('checks_failed') else 'Обновление и восстановление завершены. OTA выключено.'
            elif action=='cancel-native':
                from native_ota import cancel
                job=c.jobs[b['job']]
                require(cancel(c,b['job']),'Остановить OTA до применения нельзя. Используйте «Продолжить восстановление»; новая прошивка не запускается.')
                self.refresh([job['host']]);self.notice=job['message']
            elif action=='native-install':
                c.install_native(b['job'],b.get('confirmation',''));job=c.jobs[b['job']];self.refresh([job['host']]);self.notice=job['message'] if job.get('phase')!='complete' else 'Штатное OTA завершено.'
            elif action=='install':c.install(b['job'],b.get('confirmation',''));self.refresh([c.jobs[b['job']]['host']]);self.notice='Установка завершена.'
            elif action=='return-bridge':
                from bridge_parking import pending,return_before_apply
                require(b.get('job') in c.jobs,'Неизвестное задание.')
                job=c.jobs[b['job']];require(pending(job) and job['phase'] in ['prepared','upload_failed','native_failed','interrupted','error'],'Используйте продолжение штатного восстановления.')
                return_before_apply(c,job,remove_upload=job.get('method')=='pc-file')
                c.record(job,'upload_failed' if job.get('method')=='pc-file' else 'native_failed','Bridge возвращён с ПК и проверен. Новая прошивка не применена.');self.refresh([job['host']]);self.notice='Bridge возвращён и проверен.'
            elif action=='resume':
                c.resume(b['job']);job=c.jobs[b['job']];self.refresh([job['host']]);self.notice=job['message'] if job.get('phase')!='complete' or job.get('checks_failed') else 'Восстановление завершено.'
            elif action=='install-chatgpt':
                chat=self.settings['chatgpt'];model=b.get('model') or chat['model'];reasoning=b.get('reasoning') or chat['reasoning'];self.providers.chatgpt(host,model,reasoning);self.remember_chatgpt(model,reasoning);self.refresh([host]);self.notice='ChatGPT установлен и проверен.'
            elif action=='configure-chatgpt':self.providers.configure(host,b['model'],b['reasoning']);self.remember_chatgpt(b['model'],b['reasoning']);self.refresh([host]);self.notice='Модель и ожидание ChatGPT сохранены.'
            elif action=='expert-mode':
                from applications import install_act_support
                install_act_support(self,host,b.get('mode'));self.refresh([host]);self.notice='Режим '+('Действуй' if b['mode']=='act' else 'Эксперт')+' сохранён. Отдельный вызов «спроси у агента» также доступен.'
            elif action=='expert-chats':
                from expert_chats import configure
                configure(self,host,b.get('mode'),b.get('title',''));self.refresh([host]);self.notice='Режим выбора чата сохранён на колонке. Перезапуск Bridge не требуется.'
            elif action=='configure-expert':
                from applications import install_act_support
                from expert_chats import configure
                mode=b.get('mode');require(mode in ['expert','act'],'Выберите режим Эксперт или Действуй.')
                install_act_support(self,host,mode)
                configure(self,host,b.get('chat_mode'),b.get('chat_title',''))
                self.refresh([host]);self.notice='Настройки Алисы-Эксперта сохранены.'
            elif action=='update-expert':
                from applications import update_expert
                update_expert(self,host);self.refresh([host]);self.notice='Алиса-Эксперт обновлена из комплекта мастера. Выбранный режим и авторизации сохранены.'
            elif action=='update-application':
                from app_updates import update_application,NAMES
                application=b.get('application');update_application(self,host,application);self.refresh([host]);self.notice=NAMES[application]+': проверенный пакет установлен, настройки сохранены.'
            elif action=='install-application':
                from app_install import install_application
                from app_updates import NAMES
                application=b.get('application')
                try:install_application(self,host,application,b)
                except Exception:
                    try:self.refresh([host])
                    except Exception:pass
                    raise
                if application in ['deepseek','gemini']:self.remember_api_options(application,b)
                elif application=='chatgpt':
                    chat=self.settings['chatgpt'];self.remember_chatgpt(b.get('model') or chat['model'],b.get('reasoning') or chat['reasoning'])
                self.refresh([host]);self.notice=NAMES[application]+': установка и проверки завершены.'
            elif action=='programs-batch':
                from app_batch import run_batch
                try:result=run_batch(self,host,b.get('op'),b.get('applications'),b.get('confirmation',''))
                finally:
                    try:self.refresh([host])
                    except Exception:pass
                self.warning=result.get('warning','');self.notice='Операция с программами завершена с замечаниями.' if self.warning else result['message']
            elif action=='wifi-login':self.wifi.account.login();self.notice=self.wifi.account.public()['message']
            elif action=='wifi-logout':self.wifi.account.logout();self.notice=self.wifi.account.public()['message']
            elif action in ['wifi-connect','wifi-check']:
                if action=='wifi-connect':self.wifi.connect(host,b.get('ssid'),b.get('password'),b.get('cidr'),b.get('gain',.5),b.get('preroll',0),b.get('bind_account',True))
                else:require(self.wifi.check(host,b.get('ssid',''),b.get('cidr')),'Подключение выбранной Станции к домашней сети пока не подтверждено.')
                self.notice=self.wifi.sessions.get(host,{}).get('message','Проверка Wi-Fi завершена.')
            elif action=='remove-application':
                from removal import remove
                name=remove(self,host,b.get('application'),b.get('confirmation'));self.refresh([host]);self.notice='Удалено приложение «'+name+'». Резервная копия сохранена на ПК.'
            elif action=='expert-login':self.providers.expert_open(host);self.notice='Аккаунт Яндекса подтверждён автоматически.'
            elif action=='install-expert':self.providers.expert_install(host);self.refresh([host]);self.notice='Алиса-Эксперт установлена и проверена.'
            elif action=='initial-prepare':
                if b.get('network_method')=='phone-usb' or b.get('phone_serial'):self.phone.prepare(host,b.get('phone_serial',''))
                else:
                    if not b.get('manual_dns',False):self.router_dns.authorize(host,b.get('xiaomi_ack'))
                    self.initial_setup.prepare(host,b.get('lan_ip',''),b.get('manual_dns',False),b.get('stop_ics',False))
                self.notice=self.initial_setup.plans[host]['message']
            elif action=='root-ics-restore':self.rooting.restore_ics(host);self.notice='Служба ICS восстановлена.'
            elif action=='initial-install':self.initial_setup.install(host,b.get('factory'),b.get('confirmation'),b.get('ack'),b.get('factory_ack') is True);self.notice=self.initial_setup.plans[host]['message']
            elif action=='initial-resume':self.initial_setup.resume(host);self.notice=self.initial_setup.plans[host]['message']
            elif action=='initial-finish-existing':self.initial_setup.finish_existing(host);self.notice=self.initial_setup.plans[host]['message']
            elif action=='initial-check':
                self.refresh([host])
                setup=self.initial_setup.public().get(host,{})
                if not (setup.get('done') or setup.get('prepared') and setup.get('factory')):
                    root=self.rooting.public().get(host,{})
                    if root.get('ca_rejected') or setup.get('ca_rejected'):
                        raise WizardError(setup.get('ca_reason') or root.get('ca_reason') or 'Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA).')
                    if not setup.get('prepared'):
                        reason=setup.get('install_reason') or 'Повторите подготовку в шаге 1.'
                        raise WizardError(('Запрос станции получен, но локальный сервер подготовки не готов. ' if setup.get('factory') else 'Локальный сервер подготовки не готов. ')+reason)
                    if root.get('last_station_request'):raise WizardError('Запросы станции доходят до локального сервера, но запрос заводской прошивки не опознан. Проверьте IP, платформу и идентификатор станции в карточке и повторите проверку без нового сброса.')
                    if root.get('last_denied_request'):raise WizardError('Локальный сервер получал запросы, но отклонил их: адрес, платформа или идентификатор не совпали с выбранной станцией. Проверьте DNS и данные карточки, затем повторите проверку.')
                    require(False,'Запрос станции пока не получен. Проверьте подготовку в шаге 1. Если авторизация в приложении уже прошла, переподключите Wi-Fi и повторите проверку без нового сброса.')
                self.notice='Запрос выбранной станции получен. Можно перейти к шагу 3.' if not setup.get('done') else 'Root и SSH уже работают. Можно перейти к обновлению или установке программ.'
            elif action=='experimental-rollback':
                require(b.get('ack') is True,'Подтвердите, что откат на .46 может превратить колонку в кирпич; всё на ваш страх и риск.')
                if not b.get('manual_dns',False):self.router_dns.authorize(host,b.get('xiaomi_ack'))
                self.experimental.prepare_rollback(host,b.get('lan_ip',''),b.get('manual_dns',False),b.get('stop_ics',False),b.get('ack'))
                self.notice='Подготовлен откат Лайт 1 на .46; риск кирпича подтверждён.'
            elif action=='experimental-probe':self.experimental.probe(host);self.notice='Проверка экспериментальной модели завершена.'
            elif action=='experimental-prepare':
                if b.get('network_method')=='phone-usb' or b.get('phone_serial'):self.phone.prepare(host,b.get('phone_serial',''))
                else:
                    if not b.get('manual_dns',False):self.router_dns.authorize(host,b.get('xiaomi_ack'))
                    self.experimental.prepare_server(host,b.get('lan_ip',''),b.get('manual_dns',False),b.get('stop_ics',False))
                self.notice='Сервер ADB готов; прошивка не выдаётся.'
            elif action=='phone-scan':self.phone.scan();self.notice='USB-телефоны проверены. Разрешите отладку на экране телефона.'
            elif action=='phone-stop':self.phone.stop(host);self.notice=self.phone.sessions[host]['message']
            elif action=='phone-home-check':self.phone.home_check(host,b.get('home_host',''));self.notice=self.phone.sessions[host]['message']
            elif action=='phone-recover':self.phone.recover(host);self.notice=self.phone.sessions[host]['message']
            elif action=='experimental-ssh':self.experimental.install_ssh(host,b.get('confirmation'),b.get('ack'));self.notice='Экспериментальная установка SSH завершена.'
            elif action=='experimental-ota-off':self.experimental.disable_ota(host,b.get('confirmation'),b.get('ack'));self.notice='OTA отключена без установки SSH. Перезагрузите колонку и проверьте ADB.'
            elif action=='experimental-root-boot':
                from android_root import install
                install(self.experimental,host,b.get('confirmation'),b.get('ack'));self.notice='Root boot Станции 1 записан и проверен после перезагрузки.'
            elif action=='experimental-root-restore':
                from android_root import restore
                restore(self.experimental,host,b.get('confirmation'),b.get('ack'));self.notice='Исходный boot Станции 1 восстановлен и проверен после перезагрузки.'
            elif action in ['experimental-ca-prepare','experimental-ca-apply','experimental-ca-restore','experimental-ca-boot']:
                import retail_ca
                if action=='experimental-ca-prepare':retail_ca.prepare(self.experimental,host)
                elif action=='experimental-ca-boot':retail_ca.boot_retail(self.experimental,host,b.get('confirmation'),b.get('ack'))
                else:retail_ca.apply(self.experimental,host,b.get('confirmation'),b.get('ack'),restore=action=='experimental-ca-restore')
                self.notice='Операция CA завершена; состояние показано в шаге 3.'
            elif action=='experimental-verify':self.experimental.verify_boot(host);self.notice='Проверка после перезагрузки завершена.'
            elif action=='root-prepare':self.rooting.prepare(host,b['platform'],b['device_id'],b['lan_ip']);self.notice='Образ Root подготовлен и проверен.'
            elif action=='root-start':self.rooting.start(host);self.notice='Root-стенд запущен в режиме наблюдения.'
            elif action=='root-restart':self.rooting.restart_observation(host);self.notice='Наблюдение перезапущено, назначенный DNS сохранён. Прошивка не разрешена.'
            elif action=='root-approve':self.rooting.approve(host,b['factory'],b['confirmation'],b.get('ack'),b.get('factory_ack') is True);self.notice='Прошивка Root разрешена для выбранной колонки.'
            elif action=='root-finish':self.rooting.finish(host);self.refresh([host]);self.notice='Root и SSH проверены, OTA выключено.'
            elif action in ['router-dns-check','router-dns-apply','router-dns-restore']:
                self.event('router',{'host':host,'message':'Проверка OpenWrt и настройки DNS выбранной колонки…'})
                if action=='router-dns-check':self.router_dns.check(host)
                elif action=='router-dns-apply':self.router_dns.apply(host)
                else:self.router_dns.restore_if_active(host)
                self.notice=self.router_dns.sessions.get(host,{}).get('message','Проверка завершена.')
            elif action=='root-stop':self.rooting.stop(host);self.notice='Запрошена остановка Root-стенда. Верните обычный DNS.'
            elif action=='adb-tools':self.install_tools();self.configuration.write();self.notice='Platform-Tools установлены.'
            elif action=='folder':
                require(b['job'] in c.jobs,'Задание не найдено.');p=c.jobdir(c.jobs[b['job']])
                if os.name=='nt':os.startfile(p)
                self.notice='Открыта резервная копия.'
            else:raise WizardError('Неизвестная операция.')
        except Exception as e:
            from applications import expert
            self.error=str(e) if isinstance(e,(WizardError,expert.WizardError)) else 'Операция остановлена ('+type(e).__name__+'). Проверьте сведения в карточке станции.'
            if action in ['initial-prepare','experimental-prepare','root-prepare','root-start','root-restart','root-stop']:
                from root_diagnostics import record_operation_failure
                router=self.settings.get('router',{})
                log=record_operation_failure(self.private,e,action,{'station_ip':host,'lan_ip':b.get('lan_ip'),'manual_dns':b.get('manual_dns'),'router_address':router.get('address'),'router_type':router.get('type')})
                if log:self.error+=' Подробности: '+log
            if host in self.providers.sessions and self.providers.sessions[host].get('status')!='complete':self.providers.sessions[host].update(status='error',message=self.error);self.providers.sessions[host].pop('url',None)
            if action in ['update-station','check-update-access']:
                try:self.refresh([host])
                except Exception:pass
            if action=='initial-prepare':self.initial_setup.set(host,phase='error',message=self.error)
            self.notice='Операция не завершена; повторная прошивка не выполняется.'
        finally:
            if keep_awake:ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            if not self.error and self.warning:self.notice=(self.notice+' '+self.warning).strip()
            with self.mutex:
                try:
                    if self.tracked_host:
                        result=self.station_operations[self.tracked_host];result.update(status='error' if self.error else 'complete',error=self.error,warning=self.warning,message=self.error or self.notice,updated=time.time(),finished=time.time())
                        save(self.private/'station-operations.json',self.station_operations)
                finally:self.busy=False;self.operation='';self.operation_host='';self.tracked_host=''
    def install_tools(self):
        tools=self.private/'tools';tools.mkdir(exist_ok=True);archive=tools/'platform-tools.zip'
        with urllib.request.urlopen('https://dl.google.com/android/repository/platform-tools-latest-windows.zip',timeout=40) as r,archive.open('wb') as f:
            count=0
            while chunk:=r.read(512*1024):
                count+=len(chunk);require(count<100*1024*1024,'Архив Platform-Tools слишком большой.');f.write(chunk)
        with zipfile.ZipFile(archive) as z:
            require(z.testzip() is None,'Повреждён ZIP Platform-Tools.')
            for item in z.infolist():
                if item.is_dir():continue
                target=(tools/item.filename).resolve();require(target.is_relative_to(tools.resolve()) and item.filename.startswith('platform-tools/'),'Неверный путь в архиве.')
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(item))
        require((tools/'platform-tools/adb.exe').is_file(),'В архиве нет adb.exe.');self.settings['adb']=str(tools/'platform-tools/adb.exe');self.configuration.write()

def handler(app):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def reply(self,code,data,ctype='application/json; charset=utf-8'):
            body=data.encode() if isinstance(data,str) else json.dumps(data,ensure_ascii=False).encode()
            self.send_response(code);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'");self.end_headers();self.wfile.write(body)
        def host_ok(self):
            expected='127.0.0.1:'+str(self.server.server_port)
            if self.headers.get('Host')!=expected:return False
            origin=self.headers.get('Origin')
            return not origin or origin=='http://'+expected
        def session_ok(self):
            for part in self.headers.get('Cookie','').split(';'):
                name,sep,value=part.strip().partition('=')
                if sep and name=='wizard_session':return secrets.compare_digest(value,app.session_token)
            return False
        def authorised(self,root=False):
            if not self.host_ok():return False
            if root:return self.session_ok()
            return secrets.compare_digest(self.headers.get('X-Wizard-Token',''),app.token) or self.session_ok()
        def login(self,code):
            if not self.host_ok() or not app.consume_login(code):return self.reply(403,{'error':'Ссылка входа недействительна. Запустите мастер заново.'})
            body=b'';self.send_response(303);self.send_header('Location','/');self.send_header('Content-Length','0');self.send_header('Cache-Control','no-store');self.send_header('Set-Cookie','wizard_session='+app.session_token+'; HttpOnly; SameSite=Strict; Path=/');self.end_headers();return
        def do_GET(self):
            route=urllib.parse.urlsplit(self.path).path
            if route.startswith('/login/'):return self.login(route[7:])
            if route=='/' and self.authorised(root=True):
                html=(PACKAGE/'web/index.html').read_text(encoding='utf-8');return self.reply(200,html,'text/html; charset=utf-8')
            if route=='/api/state' and self.authorised():return self.reply(200,app.state())
            if route=='/api/login-url' and self.authorised():return self.reply(200,{'url':app.login_url(self.server.server_port)})
            if route=='/api/test-report' and self.authorised():
                try:return self.reply(200,app.experimental.report(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('host',[''])[0]))
                except WizardError as e:return self.reply(400,{'error':str(e)})
            if route=='/api/diagnostics.zip' and self.authorised():
                from diagnostics_export import build_zip
                data=build_zip(app);self.send_response(200);self.send_header('Content-Type','application/zip');self.send_header('Content-Disposition','attachment; filename="station-wizard-diagnostics.zip"');self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(data);return
            if route.startswith('/assets/'):
                p=(PACKAGE/'web'/route.lstrip('/')).resolve()
                if p.is_relative_to((PACKAGE/'web/assets').resolve()) and p.is_file() and p.suffix in ['.js','.css','.png','.svg']:
                    import mimetypes
                    data=p.read_bytes();self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(str(p))[0] or 'application/octet-stream');self.send_header('Content-Length',str(len(data)));self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(data);return
            return self.reply(403,{'error':'Откройте локальную ссылку из окна запуска мастера.'})
        def do_POST(self):
            if self.path!='/api/action' or not self.authorised():return self.reply(403,{'error':'Нет доступа.'})
            try:
                size=int(self.headers.get('Content-Length','0'));require(0<size<=262144,'Слишком большой запрос.');body=json.loads(self.rfile.read(size));require(isinstance(body,dict),'Неверный запрос.')
                if body.get('action') in ['restart-server','shutdown-server']:
                    from lifecycle import idle
                    with app.mutex:idle(app.state());app.stopping=True
                    self.reply(202,{'accepted':True});threading.Thread(target=self.server.shutdown,daemon=True).start()
                else:app.start(body);self.reply(202,{'accepted':True})
            except (WizardError,ValueError,KeyError) as e:self.reply(400,{'error':str(e)})
    return Handler

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=18976);parser.add_argument('--private',type=Path,default=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'StationUpdateWizard');parser.add_argument('--no-browser',action='store_true');parser.add_argument('--config',type=Path);args=parser.parse_args()
    app=Application(args.private,args.config);server=http.server.ThreadingHTTPServer(('127.0.0.1',args.port),handler(app));base=f'http://127.0.0.1:{server.server_port}/';login=app.login_url(server.server_port)
    save(app.private/'instance.json',{'pid':os.getpid(),'url':base,'token':app.token,'server_path':str(PACKAGE/'server.py'),'version':VERSION})
    print('Мастер обновления Яндекс Станций\n'+base+'\nВо время прошивки не выключайте компьютер и колонки. Закрытие вкладки не останавливает сервер.',flush=True)
    if not any(j['phase'] in ['installing','waiting','recovering','interrupted','verify_failed'] for j in app.coordinator.jobs.values()):app.start({'action':'discover'})
    if not args.no_browser:
        from bootstrap import open_interface
        open_interface(login)
    try:server.serve_forever()
    except KeyboardInterrupt:print('Сервер остановлен. Незавершённое задание сохранено; продолжите его после запуска.')
    finally:
        for session in app.providers.sessions.values():session['cancel']=True
        if app.providers.browser:
            try:app.providers.browser.submit(app.providers.browser.close()).result(15)
            except Exception:pass
        instance=app.private/'instance.json'
        try:
            if json.loads(instance.read_text(encoding='utf-8')).get('pid')==os.getpid():instance.unlink()
        except (OSError,ValueError):pass
        server.server_close()
if __name__=='__main__':main()
