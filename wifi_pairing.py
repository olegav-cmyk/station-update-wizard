"""Local acoustic provisioning; success requires a fresh observation of the target."""
import array,concurrent.futures,hashlib,importlib.util,ipaddress,json,math,os,re,socket,subprocess,time,uuid,wave
from pathlib import Path
from core import Device,WizardError,require,save,validate_host,discover_mdns

PACKAGE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('sound_protocol',PACKAGE/'vendor/wifi/sound_protocol.py');codec=importlib.util.module_from_spec(spec);spec.loader.exec_module(codec)

def mac(value):
    value=str(value or '').lower().replace('-',':')
    return value if re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}',value) else ''

def network(cidr):
    try:n=ipaddress.ip_network(cidr,strict=False)
    except ValueError:raise WizardError('Укажите домашнюю IPv4-подсеть /24 или меньше.')
    require(n.version==4 and n.num_addresses<=256,'Разрешена домашняя подсеть /24 или меньше.')
    for host in n.hosts():validate_host(str(host))
    return n

def make_wave(ssid,password,path,gain=.5,preroll=0,token=None):
    require(isinstance(ssid,str) and 0<len(ssid.encode())<=32,'Имя Wi-Fi должно занимать от 1 до 32 байт.')
    require(isinstance(password,str) and 8<=len(password.encode())<=63,'Для WPA/WPA2 укажите пароль длиной 8–63 байта.')
    require(isinstance(gain,(int,float)) and .1<=gain<=.8 and isinstance(preroll,int) and 0<=preroll<=4,'Неверная громкость или предстарт звукового кода.')
    require(isinstance(token,str) and 0<len(token.encode())<=255 and token!=codec.DEFAULT_TOKEN,'Нужен настоящий код активации Яндекса. Звук не сформирован.')
    frame=codec.build_frame(codec.WIFI_TYPE_WPA,ssid,password,token)
    # An ordinary low tone opens the output stream before the acoustic preamble.
    # It is below the protocol's lowest data tone (1024 Hz).
    lead_frames=2*codec.SR;fade_frames=int(.02*codec.SR)
    samples=array.array('h',(int(math.sin(2*math.pi*440*i/codec.SR)*32767*min(gain,.25)*min(1,i/fade_frames,(lead_frames-1-i)/fade_frames)) for i in range(lead_frames)))
    samples.extend([0]*int(.3*codec.SR))
    for frequency in codec.build_tones(frame,preroll=preroll):
        samples.extend(int(math.sin(2*math.pi*frequency*i/codec.SR)*32767*gain) for i in range(codec.SYMBOL_SAMPLES))
    samples.extend([0]*int(.3*codec.SR))
    if __import__('sys').byteorder!='little':samples.byteswap()
    with wave.open(str(path),'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(codec.SR);out.writeframes(samples.tobytes())

def neighbours():
    if os.name!='nt':return []
    r=subprocess.run(['powershell','-NoProfile','-Command','Get-NetNeighbor -AddressFamily IPv4 | Select-Object IPAddress,LinkLayerAddress | ConvertTo-Json -Compress'],capture_output=True,timeout=12,creationflags=subprocess.CREATE_NO_WINDOW)
    try:value=json.loads(r.stdout.decode('utf-8-sig'));return value if isinstance(value,list) else [value] if value else []
    except ValueError:return []

def ping(host):
    return subprocess.run(['ping','-n','1','-w','400',validate_host(host)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3,creationflags=subprocess.CREATE_NO_WINDOW).returncode==0

def observe(profile,ssid,cidr,seconds=2):
    """No success from an open port or an unrelated ARP entry alone."""
    n=network(cidr);expected=profile.get('device_id','');expected_mac=mac(profile.get('wifi_mac'))
    require(re.fullmatch(r'[A-Za-z0-9_-]{4,80}',expected or ''),'Сначала сохраните настоящий идентификатор Станции.')
    host=profile['host']
    if ipaddress.ip_address(host) in n:
        try:
            with Device(profile) as d:
                info=d.identity();require(info['device_id']==expected,'Обнаружена другая колонка.')
                status=dict(line.split('=',1) for line in d.run('wpa_cli -i wlan0 status').decode().splitlines() if '=' in line)
                if status.get('wpa_state')=='COMPLETED' and status.get('ssid')==ssid:
                    return {'host':host,'evidence':'SSH: device_id и wpa_state=COMPLETED','ssid_verified':True}
                if status.get('wpa_state')=='COMPLETED' and status.get('ssid')!=ssid:return None
        except Exception:pass
    for hint in discover_mdns(seconds=seconds):
        if hint.get('device_id')==expected and ipaddress.ip_address(hint['host']) in n:
            return {'host':hint['host'],'evidence':'Свежий mDNS с точным device_id','ssid_verified':False}
    if expected_mac and os.name=='nt':
        # Populate ARP without transmitting credentials or authenticating to candidates.
        def touch(ip):
            try:socket.create_connection((str(ip),80),timeout=.12).close()
            except OSError:pass
        with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:list(pool.map(touch,n.hosts()))
        for row in neighbours():
            h=row.get('IPAddress','')
            if mac(row.get('LinkLayerAddress'))==expected_mac and ipaddress.ip_address(h) in n and ping(h):
                return {'host':h,'evidence':'Точный MAC выбранной Станции и свежий ответ в домашней подсети','ssid_verified':False}
    return None

class WifiManager:
    def __init__(self,app):self.app=app;self.sessions={};self._account=None
    @property
    def account(self):
        if self._account is None:
            from setup_account import SetupAccount
            self._account=SetupAccount(self.app.private)
        return self._account
    def public(self):return {h:{k:v for k,v in s.items() if k not in ['cancel','repeat']} for h,s in self.sessions.items()}
    def repeat(self,host):
        session=self.sessions.get(host,{})
        require(session.get('status') in ['waiting','verifying_account'] and not session.get('cancel'),'Повтор доступен после окончания звука, пока мастер ждёт результат.')
        require(not session.get('repeat'),'Повтор уже запрошен; дождитесь передачи.')
        session['repeat']=True
    def check(self,host,ssid,cidr):
        profile=self.target(host);found=self.observe(profile,ssid,cidr)
        if found:self.finish(host,ssid,found,already=True)
        else:self.sessions[host]={'status':'not_found','message':'Выбранная Станция в сети пока не подтверждена. Открытый порт или чужое устройство не считаются успехом.'}
        return found
    def observe(self,profile,ssid,cidr):
        phone=getattr(self.app,'phone',None)
        if phone and phone.sessions.get(profile['host'],{}).get('phase') in ['starting','running']:return phone.observe(profile['host'],ssid,cidr)
        return observe(profile,ssid,cidr)
    def target(self,host):
        require(host in self.app.coordinator.profiles,'Сначала сохраните карточку выбранной Станции.')
        p=dict(self.app.coordinator.profiles[host]);require(p.get('model_id') in ['YNDX-00020','YNDX-00021','YNDX-00051'],'Звуковая настройка доступна для проверенных моделей Станций.')
        require(re.fullmatch(r'[A-Za-z0-9_-]{4,80}',p.get('device_id','')),'Укажите настоящий идентификатор выбранной Станции.')
        return p
    def finish(self,host,ssid,found,already=False,account_bound=False,account_pending=False):
        message=('Станция уже была в сети: ' if already else 'Появление Станции в сети подтверждено: ')+found['host']+'. '+found['evidence']+'.'
        if not found['ssid_verified']:message+=' Имя Wi-Fi без Root не прочитано; подтверждён доступ в указанной подсети.'
        if account_pending:message+=' Настоящий код Яндекса передан. Получен запрос заводской прошивки; облачная запись сети ещё не обновилась. Можно перейти к .369, подтверждение аккаунта пока ожидается.'
        else:message+=(' В аккаунте Яндекса подтверждены этот device_id и свежие сведения о выбранной сети.' if account_bound else ' Подтверждена только LAN: привязка к аккаунту и доступ в интернет этой проверкой не подтверждаются.')
        self.sessions[host]={'status':'network_ready' if account_pending else 'already_connected' if already else 'connected','message':message,'ssid':ssid,'account_bound':account_bound,'real_code_sent':bool(account_bound or account_pending),**found}
        self.app.event('wifi',{'host':host,'message':message})
    def fresh_factory_request(self,profile,started):
        rooting=getattr(self.app,'rooting',None)
        if rooting is None:return False
        public=rooting.public()
        if not isinstance(public,dict):return False
        state=public.get(profile['host'],{})
        return bool(state.get('listening') and state.get('factory_supported') and state.get('device_id')==profile['device_id'] and state.get('last_station_request',0)>=started)
    def connect(self,host,ssid,password,cidr,gain=.5,preroll=0,bind_account=True):
        profile=self.target(host);network(cidr)
        # Validate before any sound, even when the station is already online.
        require(isinstance(ssid,str) and 0<len(ssid.encode())<=32,'Укажите SSID длиной 1–32 байта.')
        require(isinstance(password,str) and 8<=len(password.encode())<=63,'Укажите пароль WPA/WPA2 длиной 8–63 байта.')
        require(bind_account is True,'Звуковая настройка без настоящего кода Яндекса отключена. Войдите в Яндекс.')
        self.account.master()
        require(os.name=='nt','Воспроизведение кода этой версией поддерживается на Windows.')
        folder=self.app.private/'wifi-pairing'/uuid.uuid4().hex;folder.mkdir(parents=True);path=folder/'credentials.PRIVATE.wav'
        session={'status':'sending','ssid':ssid,'message':'Передача звукового кода. Поднесите динамик ПК к Станции в режиме настройки.','cancel':False};self.sessions[host]=session
        import winsound
        try:
            def transmit():
                session.update(status='sending',message='Передача одной попытки по нажатию кнопки. Автоматических повторов нет.')
                make_wave(ssid,password,path,gain,preroll,self.account.issue_code())
                session.update(gain=gain,preroll=preroll,lead_in_seconds=2,pause_seconds=.3)
                started=time.time();session['message']='Сначала начальный тон 2 с, пауза 0,3 с, затем один код. Автоматических повторов нет.'
                self.app.event('wifi',{'host':host,'message':session['message']})
                require(not session.get('cancel'),'Передача отменена.')
                winsound.PlaySound(str(path),winsound.SND_FILENAME)
                path.unlink(missing_ok=True)
                session.update(status='waiting',attempts=session.get('attempts',0)+1,message='Звук передан. Дождитесь сообщения колонки. Если нужно, нажмите «Передать звук ещё раз»; сам мастер повтор не запустит.')
                self.app.event('wifi',{'host':host,'message':session['message']});return started
            started=transmit();deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                require(not session.get('cancel'),'Настройка Wi-Fi остановлена. Повторное подключение не запускается.')
                if session.pop('repeat',False):started=transmit();deadline=time.monotonic()+300
                found=self.observe(profile,ssid,cidr)
                if session.get('repeat'):continue
                if found:
                    session.update(status='verifying_account',message='Настоящий код Яндекса передан, LAN найдена. Проверяем сведения аккаунта…')
                    self.app.event('wifi',{'host':host,'message':session['message']});verify_until=time.monotonic()+300
                    while time.monotonic()<verify_until:
                        require(not session.get('cancel'),'Проверка привязки отменена; наличие LAN не означает успешную привязку.')
                        if session.get('repeat'):break
                        if self.account.verify(profile['device_id'],ssid,found['host'],started):self.finish(host,ssid,found,account_bound=True);return
                        if self.fresh_factory_request(profile,started):self.finish(host,ssid,found,account_pending=True);return
                        time.sleep(1)
                    if session.get('repeat'):continue
                    raise WizardError('Настоящий код передан, но свежая запись аккаунта ещё не подтверждена. Наличие IP отдельно не засчитано как привязка.')
                time.sleep(1)
            raise WizardError('За 5 минут появление выбранной Станции в сети не подтверждено. Нажмите передачу заново, когда колонка будет готова. Автоматических повторов нет.')
        except Exception as error:
            session.update(status='error',message=str(error) if isinstance(error,WizardError) else 'Не удалось передать звуковой код или проверить сеть.');raise
        finally:
            winsound.PlaySound(None,0)
            if path.exists():path.unlink()
