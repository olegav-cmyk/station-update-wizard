"""Guided initial installation. Preparation never authorizes a firmware write."""
import ipaddress,json,re,time
from pathlib import Path
from core import ADB,Q,WizardError,require,save,validate_host
from rooting import CATALOG

MODELS={'YNDX-00020':'yandexmini_2','YNDX-00021':'yandexmini_2','YNDX-00051':'yandexmidi'}
CA_REJECTED_MESSAGE='Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA): локальный HTTPS-метод на этой сборке не сработает. Если Root/ADB уже доступен, нажмите «Закрепить SSH без прошивки». Если часы колонки стоят на старой дате (factory после сброса), синхронизируйте время и повторите; также проверьте, что IPv6 DNS роутера не обходит ПК. Иначе нужна сборка, доверяющая цепочке eMudhra/AAA, или откат с уже полученным доступом.'
CA_REJECTED_FACTORY_MESSAGES={
 'yandexmini_2':'Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA): на сборках после 21.10.2026 (включая 0.372/0.380) локальный HTTPS-метод на этой сборке не сработает. Сделайте заводской сброс Мини 2 (кнопка отключения микрофона при включении питания): recovery загрузит factory-3/factory-4, который доверяет серверу, и мастер сам предложит .299. Если после сброса снова пришла эта сборка или OTA не принимает .299 — не повторяйте сброс, нажмите «Скачать диагностику ZIP» и остановитесь. Проверьте также часы колонки (после factory-сброса бывает 2023 год — синхронизируйте время) и IPv6 DNS роутера. Если Root/ADB уже доступен, нажмите «Закрепить SSH без прошивки».',
 'yandexmidi':'Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA): на сборках после 21.10.2026 (включая 0.380.1) локальный HTTPS-метод на этой сборке не сработает. Сделайте заводской сброс Станции 2 (кнопка отключения микрофона или центральная сенсорная кнопка при включении питания): recovery загрузит factory-4/factory-6, который доверяет серверу, и мастер сам предложит .295. Если после сброса снова пришла эта сборка или OTA не принимает .295 — не повторяйте сброс, нажмите «Скачать диагностику ZIP» и остановитесь. Проверьте также часы колонки (после factory-сброса бывает 2023 год — синхронизируйте время) и IPv6 DNS роутера. Если Root/ADB уже доступен, нажмите «Закрепить SSH без прошивки».',
}
def ca_rejected_message(platform=''):
 return CA_REJECTED_FACTORY_MESSAGES.get(platform,CA_REJECTED_MESSAGE)

class InitialSetup:
    def __init__(self,app):
        self.app=app;self.path=app.private/'initial-setup.json'
        self.plans=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
        for plan in self.plans.values():
            if plan.get('phase') in ['preparing','installing']:plan.update(phase='interrupted',message='Предыдущий процесс завершился. Проверьте подготовку или продолжите ранее разрешённую установку; новая запись автоматически не запускается.')
    def target(self,host):
        p=self.app.coordinator.profiles.get(host,{});d=self.app.coordinator.devices.get(host,{})
        model=p.get('model_id') or d.get('model_id');platform=MODELS.get(model,'') or (d.get('platform') if not model and d.get('platform') in CATALOG['models'] else '')
        return p,d,platform,p.get('device_id') or d.get('device_id','')
    def pc_address(self,host):
        try:
            matches=[n for n in self.app.networks if ipaddress.ip_address(host) in ipaddress.ip_network(n['cidr'],strict=False)]
            preferred=[n for n in matches if n.get('physical')] or matches
            return preferred[0]['address'] if preferred else ''
        except (KeyError,ValueError):return ''
    def public(self,roots=None):
        roots=self.app.rooting.public() if roots is None else roots;out={}
        for host in self.app.coordinator.profiles:
            p,d,platform,device_id=self.target(host);s=roots.get(host,{});factory=s.get('factory','')
            supported=platform in CATALOG['models'];version=CATALOG['models'][platform]['version'] if supported else ''
            done=d.get('root') is True and d.get('ssh_connected') is True
            if s.get('listening') and factory and factory!=s.get('version'):done=False
            identity=bool(re.fullmatch(r'[A-Za-z0-9_-]{4,80}',device_id or ''))
            prepare_reason=('Сначала сохраните модель, IP и идентификатор станции в шаге 1.' if not identity else 'Первичная установка Root для этой модели пока не поддержана.' if not supported else '')
            if s.get('approved_factory') or s.get('streaming'):prepare_reason='Установка уже разрешена. Используйте продолжение установки в шаге 3.'
            ca_rejected=bool(s.get('ca_rejected'));factory_unknown=bool(supported and factory and not s.get('factory_supported'))
            ca_message=ca_rejected_message(platform) if ca_rejected else ''
            reason=''
            if not supported or not identity:reason=prepare_reason
            elif done:reason='Root и SSH уже работают — этот шаг можно пропустить.'
            elif not s.get('listening'):reason='В шаге 1 нажмите «Подготовить установку .369»: мастер сам запустит передачу прошивки и настроит DNS.'
            elif not s.get('helper_current'):reason='Повторите подготовку в шаге 1, чтобы обновить локальный сервер.'
            elif s.get('approved_factory'):reason='Установка уже разрешена. Дождитесь загрузки или нажмите «Продолжить установку».'
            elif ca_rejected:reason=ca_message
            elif not factory:reason='Ожидается запрос заводской прошивки от станции. Завершите настройку в шаге 2. Если уже настроили её, переподключите Wi-Fi без нового заводского сброса.'
            elif factory_unknown:reason='Заводская прошивка '+factory+' не проверялась мастером. Установку .369 можно разрешить только отдельной галочкой о риске.'
            elif s.get('streaming'):reason='Идёт передача прошивки. Не отключайте питание.'
            wants_dhcp=s.get('transport')!='phone-usb' and self.app.settings.get('router',{}).get('type') in ['xiaomi-stock','zte-stock']
            network_ready=not wants_dhcp or bool(s.get('dhcp_ready') and self.app.router_dns.sessions.get(host,{}).get('status')=='configured')
            if wants_dhcp and s.get('listening') and not network_ready and not done and not s.get('approved_factory') and not s.get('streaming'):reason='Повторите подготовку в шаге 1: нужен локальный сервер с временным DHCP.'
            can_unknown_install=bool(factory_unknown and not ca_rejected and s.get('listening') and s.get('helper_current') and network_ready and not s.get('approved_factory') and not s.get('streaming') and not done)
            out[host]={'supported':supported,'platform':platform,'target':version,'pc_ip':self.pc_address(host),'network_method':self.plans.get(host,{}).get('network_method','router'),
                'done':done,'manual_dns':bool(self.plans.get(host,{}).get('manual_dns')),'prepare_reason':prepare_reason,'can_prepare':not prepare_reason,
                'install_reason':reason,'can_install':bool(not reason and not factory_unknown),'can_unknown_install':can_unknown_install,'factory_unknown':factory_unknown,
                'ca_rejected':ca_rejected,'ca_reason':ca_message, 'can_existing_finish':bool(ca_rejected and not s.get('streaming') and not done),
                'can_finish':bool(s.get('adb_available') and not s.get('streaming') and not done),
                'can_resume':bool(s.get('approved_factory') and not done),
                'prepared':bool(s.get('listening') and s.get('helper_current') and network_ready),'factory':factory,
                'message':self.plans.get(host,{}).get('message',''),'phase':self.plans.get(host,{}).get('phase','idle')}
        return out
    def set(self,host,**values):
        self.plans.setdefault(host,{}).update(values,updated=time.time());save(self.path,self.plans)
        if values.get('message'):self.app.event('setup',{'host':host,'message':values['message']})
    def prepare(self,host,lan_ip='',manual_dns=False,stop_ics=False,phone_serial=''):
        if phone_serial:return self.app.phone.prepare(host,phone_serial)
        require(isinstance(stop_ics,bool),'Неверное подтверждение остановки ICS.')
        app=self.app;p,d,platform,device_id=self.target(host);require(host in self.public(),'Сначала сохраните карточку станции.')
        require(not self.public()[host]['prepare_reason'],self.public()[host]['prepare_reason'])
        require(isinstance(manual_dns,bool),'Неверный способ настройки DNS.')
        require(not manual_dns or app.settings.get('router',{}).get('type') not in ['xiaomi-stock','zte-stock'],'Для штатного роутера выберите автоматическую подготовку, сняв ручной DNS.')
        lan_ip=validate_host(lan_ip or self.pc_address(host),'этого ПК')
        require(lan_ip in [n.get('address') for n in app.networks],'Выберите LAN-адрес этого компьютера из домашней сети станции.')
        if not manual_dns:require(app.settings.get('router',{}).get('address'),'Укажите роутер в настройках шага 1 или выберите ручную настройку DNS.')
        self.set(host,phase='preparing',message='Подготавливаем образ .369 и локальную передачу. Прошивка станции пока не разрешена.',manual_dns=manual_dns)
        s=app.rooting.sessions.get(host)
        if s and s.get('transport')=='phone-usb' and app.phone.sessions.get(host,{}).get('phase')=='stopped':
            app.rooting.sessions.pop(host);s=None
        if s:
            require(s['device_id']==device_id and s['platform']==platform and s['lan_ip']==lan_ip and s['version']==CATALOG['models'][platform]['version'],'Подготовленный образ относится к другому устройству или LAN-адресу. Остановите подготовку в дополнительных настройках.')
        else:app.rooting.prepare(host,platform,device_id,lan_ip)
        if not Path(app.settings.get('adb','')).is_file():app.install_tools()
        live=app.rooting.public().get(host,{})
        wants_dhcp=app.settings.get('router',{}).get('type') in ['xiaomi-stock','zte-stock']
        if not live.get('listening') or not live.get('helper_current') or (wants_dhcp and not live.get('dhcp_ready')):
            if app.rooting.sessions[host]['phase']=='running':
                if stop_ics:app.rooting.restart_observation(host,stop_ics=True)
                else:app.rooting.restart_observation(host)
            elif stop_ics:app.rooting.start(host,stop_ics=True)
            else:app.rooting.start(host)
        if not manual_dns:
            dns=app.router_dns.sessions.get(host,{})
            if dns.get('status')!='configured':
                app.router_dns.check(host);app.router_dns.apply(host)
        message=('Образ .369 и передача готовы. Назначьте DNS '+lan_ip+' только этой станции, затем перейдите к шагу 2.' if manual_dns else 'Образ .369 проверен, локальный сервер запущен, DNS этой станции настроен. Перейдите к шагу 2. Запись начнётся только по кнопке в шаге 3.')
        self.set(host,phase='prepared',message=message)
    def install(self,host,factory,confirmation,ack,factory_ack=False):
        status=self.public().get(host,{});require(status.get('can_install') or (status.get('can_unknown_install') and factory_ack is True),status.get('install_reason') or 'Подготовьте установку в шаге 1.')
        self.app.rooting.approve(host,factory,confirmation,ack,factory_ack)
        self.set(host,phase='installing',target=confirmation,message='Установка .369 разрешена. Ждём скачивания станцией и загрузки Root. Питание не отключать.')
        self.wait_and_finish(host)
    def finish_existing(self,host):
        p,d,platform,device_id=self.target(host);require(platform in CATALOG['models'],'Модель не поддержана для закрепления SSH.')
        require(not self.public().get(host,{}).get('done'),'Root и SSH уже работают.')
        adb=ADB(self.app.settings['adb'],host);adb.connect();require(adb.shell('id -u').strip()==b'0','Нужен уже доступный Root ADB (uid=0). Включите Root ADB в станции или используйте установку .369.')
        self.set(host,phase='installing',message='Root ADB уже доступен. Закрепляем SSH и отключаем OTA без повторной прошивки.')
        try:
            self.app.rooting.finish(host);self.app.refresh([host])
            self.set(host,phase='complete',message='SSH закреплён и OTA отключено на уже доступном Root ADB; прошивка не передавалась.')
        except Exception as error:
            self.set(host,phase='interrupted',message='Не удалось закрепить SSH на существующем Root: '+str(error)[:300]);raise
    def resume(self,host):
        require(self.public().get(host,{}).get('can_resume'),'Нет ранее разрешённой установки для продолжения.')
        self.set(host,phase='installing',message='Продолжаем ожидание загрузки .369 и закрепление SSH. Повторное разрешение прошивки не выдаётся.')
        self.wait_and_finish(host)
    def ready(self,host):
        p,d,platform,device_id=self.target(host);expected=CATALOG['models'][platform]['version']
        try:
            adb=ADB(self.app.settings['adb'],host);adb.connect()
            if adb.shell('cat '+Q+'/version_full').decode().strip()!=expected:return False
            cmd=adb.shell('cat /proc/cmdline').decode()
            require(re.search(r'(?:^|\s)androidboot\.deviceid='+re.escape(device_id)+r'(?:\s|$)',cmd),'ADB принадлежит другой станции.')
            return adb.shell('fw_printenv -n boot_to_recovery').strip()==b'0'
        except WizardError:return False
    def wait_and_finish(self,host):
        ca_message=ca_rejected_message(self.target(host)[2]);deadline=time.monotonic()+720;previous=''
        try:
            while time.monotonic()<deadline:
                s=self.app.rooting.public().get(host,{})
                if s.get('ca_rejected') and not s.get('streaming'):raise WizardError(ca_message)
                if s.get('adb_available') and not s.get('streaming') and self.ready(host):
                    self.set(host,message='Станция загрузила .369. Сохраняем оригиналы, закрепляем Root и SSH, отключаем OTA и проверяем перезагрузку.')
                    self.app.rooting.finish(host);self.app.refresh([host])
                    network='USB-сеть остаётся включённой для управления колонкой. После установки программ переведите её в домашнюю Wi-Fi-сеть и остановите телефонную сеть.' if self.plans.get(host,{}).get('network_method')=='phone-usb' else 'Верните ручную настройку DNS на роутере.' if self.plans.get(host,{}).get('manual_dns') else 'DNS возвращён.'
                    self.set(host,phase='complete',message='.369, Root и SSH проверены. OTA отключено. '+network+' Теперь можно обновить прошивку в шаге 4.');return
                require(s.get('listening') or s.get('streaming'),'Локальная передача недоступна. Установка не подтверждена; проверьте подключение и дополнительные настройки шага 3.')
                message='Станция скачивает .369. Не отключайте питание.' if s.get('streaming') else 'Ждём запроса прошивки, установки и загрузки Root. SSH будет настроен автоматически после появления ADB.'
                if message!=previous:self.set(host,message=message);previous=message
                time.sleep(2)
            raise WizardError('За 12 минут загрузка .369 не подтверждена. Проверьте питание и сеть, затем нажмите «Продолжить установку». Новая запись автоматически не разрешается.')
        except Exception:
            ca=self.app.rooting.public().get(host,{}).get('ca_rejected')
            self.set(host,phase='interrupted',message=ca_message if ca else 'Установка требует проверки. Сохранены оригиналы и состояние; используйте продолжение установки или дополнительные настройки.')
            raise
