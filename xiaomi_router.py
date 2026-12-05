"""Stock MiWiFi HTTP challenge login and reversible temporary target DHCP routing."""
import hashlib,ipaddress,json,os,re,secrets,subprocess,time,urllib.error,urllib.parse,urllib.request
from pathlib import Path
from core import require,save,validate_host,WizardError
from configuration import unprotect
from wifi_pairing import mac
from root_health import process_alive,HELPER_REVISION

ACTIVE=['applying','configured','restore_required']
def pc_address_stable(address):
    if os.name!='nt':return False
    address=validate_host(address)
    script="[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); $items=@(Get-CimInstance Win32_NetworkAdapterConfiguration -Filter 'IPEnabled=True' | Where-Object {$_.IPAddress -contains '"+address+"'}); if($items.Count -ne 1){exit 1}; $c=$items[0]; if(!$c.DHCPEnabled -or ($c.DHCPLeaseExpires -and $c.DHCPLeaseExpires -gt (Get-Date).AddMinutes(30))){'stable'}else{exit 1}"
    try:
        r=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',script],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return r.returncode==0 and r.stdout.strip()=='stable'
    except (OSError,subprocess.TimeoutExpired):return False
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class MiWiFi:
    def __init__(self,settings):
        self.settings=settings;self.base='http://'+validate_host(settings.get('address',''));self.token=''
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def request(self,path,data=None,raw=False):
        url=self.base+path
        request=urllib.request.Request(url,None if data is None else urllib.parse.urlencode(data).encode())
        try:
            for _ in range(4):
                try:
                    with self.opener.open(request,timeout=12) as r:body=r.read(1024*1024)
                    break
                except urllib.error.HTTPError as error:
                    if not raw or data is not None or error.code not in [301,302,303,307,308]:raise
                    target=urllib.parse.urljoin(request.full_url,error.headers.get('Location',''));parsed=urllib.parse.urlsplit(target)
                    require(parsed.scheme+'://'+parsed.netloc==self.base and parsed.path.startswith('/cgi-bin/luci/'),'Веб-вход Xiaomi перенаправил на другой адрес. Пароль не отправлен.')
                    request=urllib.request.Request(target)
            else:raise WizardError('Слишком много перенаправлений веб-интерфейса Xiaomi.')
            if raw:return body.decode('utf-8')
            result=json.loads(body);require(isinstance(result,dict) and result.get('code')==0,'Xiaomi не подтвердил запрос. Проверьте пароль администратора и совместимость прошивки.')
            return result
        except (OSError,ValueError):raise WizardError('Веб-интерфейс Xiaomi недоступен или вернул неподдержанный ответ. Проверьте адрес и подключение к LAN.') from None
    def login(self):
        page=self.request('/cgi-bin/luci/web',raw=True)
        key=re.search(r'''\bkey\s*:\s*['"]([^'"]+)['"]''',page);device=re.search(r'''\bdeviceId\s*[:=]\s*['"]([^'"]+)['"]''',page)
        require(key and device,'Не распознан вход штатной MiWiFi. Автоматическое изменение запрещено.')
        info=self.request('/cgi-bin/luci/api/xqsystem/init_info');hardware=str(info.get('hardware','')).upper()
        require(hardware.startswith('R4A') or (hardware=='RD05' and info.get('model')=='xiaomi.router.rd05'),'Этот адаптер предназначен только для семейства Router 4A; модель не подтверждена.')
        self.identity=hashlib.sha256((hardware+'|'+device[1]).encode()).hexdigest()
        password=unprotect(self.settings.get('web_password_protected',''));require(password,'Укажите пароль администратора веб-интерфейса Xiaomi в настройках роутера.')
        nonce='0_'+device[1]+'_'+str(int(time.time()))+'_'+str(secrets.randbelow(10000))
        digest=hashlib.sha256 if info.get('newEncryptMode')==1 else hashlib.sha1
        proof=digest((nonce+digest((password+key[1]).encode()).hexdigest()).encode()).hexdigest()
        response=self.request('/cgi-bin/luci/api/xqsystem/login',{'username':'admin','password':proof,'logtype':2,'nonce':nonce})
        self.token=response.get('token','');require(bool(re.fullmatch('[a-fA-F0-9]{16,64}',self.token)),'Xiaomi не подтвердил вход администратора.')
        return self
    def api(self,name,params=None):
        require(name in ['xqnetwork/lan_dhcp','xqnetwork/set_lan_dhcp','misystem/devicelist'],'Неизвестный запрос MiWiFi.')
        suffix='?'+urllib.parse.urlencode(params) if params else ''
        return self.request('/cgi-bin/luci/;stok='+self.token+'/api/'+name+suffix)
    def devices(self):return self.api('misystem/devicelist').get('list',[])
    def disable(self,before):self.api('xqnetwork/set_lan_dhcp',{'ignore':'1'})
    def restore(self,before):self.api('xqnetwork/set_lan_dhcp',{k:v for k,v in before.items() if k!='gateway'})
    def disabled(self,before):return {**before,'ignore':'1'}
    def dhcp(self):return dhcp_settings(self.api('xqnetwork/lan_dhcp').get('info',{}))

def dhcp_settings(info):
    try:
        gateway=validate_host(info['lanIp'][0]['ip']);start=int(info['start']);end=start+int(info['limit'])-1
        lease=info.get('leasetime')
        if not isinstance(lease,str) or not re.fullmatch(r'\d+[mh]',lease):lease=str(info['leasetimeNum'])+str(info['leasetimeUnit'])
        require(bool(re.fullmatch(r'\d+[mh]',lease)),'Не распознан срок DHCP Xiaomi.')
        minutes=int(lease[:-1])*(60 if lease[-1]=='h' else 1)
        require(str(info['ignore']) in ['0','1'] and 1<=start<=end<=254 and 2<=minutes<=2880,'Не поддержан диапазон DHCP Xiaomi.')
        return {'gateway':gateway,'start':start,'end':end,'leasetime':str(minutes)+'m','ignore':str(info['ignore'])}
    except (KeyError,IndexError,TypeError,ValueError):raise WizardError('Не распознаны параметры DHCP штатного Xiaomi. Настройки не менялись.') from None

def station_mac(rows,host,expected=''):
    found=set()
    for d in rows:
        if str(d.get('online')) not in ['1','True']:continue
        if any(x.get('ip')==host for x in d.get('ip',[]) if isinstance(x,dict)):
            value=mac(d.get('mac',''));require(value and not int(value[:2],16)&1 and value!='00:00:00:00:00:00','Xiaomi вернул некорректный MAC.');found.add(value)
    require(len(found)==1,'Xiaomi не подтвердил единственный MAC этого IP. Сначала подключите колонку через приложение, сохраните адрес и повторите подготовку до сброса.')
    value=next(iter(found));require(not expected or mac(expected)==value,'IP колонки принадлежит другому MAC.');return value

class XiaomiDNS:
    mode="xiaomi-stock"
    client_type=None
    state_filename="xiaomi-dhcp.json"
    def connect(self):return (self.client_type or MiWiFi)(self.app.settings["router"]).login()
    def __init__(self,app):
        self.app=app;self.path=app.private/self.state_filename;self.sessions=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {};self.consent=set()
    def persist(self):save(self.path,self.sessions)
    def public(self):
        result={}
        for host,s in self.sessions.items():
            r=self.app.rooting.public().get(host,{})
            result[host]={k:v for k,v in s.items() if k in ['status','message','station_ip','pc_ip','mac','applied_at']}
            result[host].update(mode=self.mode,request_observed=r.get('last_station_request',0)>s.get('applied_at',float('inf')),dhcp_ack=bool(r.get('dhcp_ack')))
        return result
    def inspect(self,host):
        app=self.app;root=app.rooting.sessions[host];settings=app.settings['router'];profile=app.coordinator.profiles.get(host,{})
        client=self.connect();before=client.dhcp();require(before['ignore']=='0','Перед подготовкой DHCP роутера должен быть включён.')
        hardware=station_mac(client.devices(),host,profile.get('wifi_mac',''))
        networks=[ipaddress.ip_network(n['cidr'],strict=False) for n in app.networks if n.get('address')==root['lan_ip']]
        require(len(networks)==1 and networks[0].prefixlen==24,'Режим временного DHCP пока поддерживает одну LAN IPv4 /24.')
        network=networks[0];require(all(ipaddress.ip_address(x) in network for x in [host,before['gateway']]),'Роутер, колонка и ПК должны быть в одной LAN /24.')
        require(host not in [root['lan_ip'],before['gateway'],str(network.network_address),str(network.broadcast_address)],'Неверный адрес колонки.')
        require(pc_address_stable(root['lan_ip']),'У ПК не подтверждён статический IP или остаток DHCP-аренды больше 30 минут. Назначьте ПК статический адрес в этой LAN, сохранив маску, шлюз и обычный DNS, затем повторите подготовку.')
        return client,{'status':'ready','mode':self.mode,'station_ip':host,'pc_ip':root['lan_ip'],'mac':hardware,'router_address':settings['address'],'identity':client.identity,'before':before,'message':'Роутер проверен. Временный DHCP будет обслуживать только выбранный MAC.'}
    def plan_helper(self,host):
        _,s=self.inspect(host);require(not any(x.get('status') in ACTIVE for x in self.sessions.values()),'Сначала верните DHCP предыдущей операции.')
        self.sessions[host]=s;self.persist();root=self.app.rooting.sessions[host]
        root['target_dhcp']={'pc':s['pc_ip'],'host':host,'mac':s['mac'],'gateway':s['before']['gateway'],'mask':'255.255.255.0'};root['dhcp_enabled']=False
        save(Path(root['directory'])/'session.json',root)
    def check(self,host):
        _,fresh=self.inspect(host);saved=self.sessions.get(host,{})
        require(all(fresh[k]==saved.get(k) for k in ['before','identity','mac','pc_ip']),'Параметры роутер изменились. Повторите подготовку.')
    def apply(self,host):
        require(host in self.consent,'Подтвердите временное отключение DHCP роутера в шаге 1.')
        self.consent.discard(host);self.check(host);s=self.sessions[host];root=self.app.rooting.sessions[host];live=self.app.rooting.public().get(host,{})
        require(live.get('listening') and live.get('dhcp_ready') and live.get('helper_current'),'Временный DHCP-сервер ПК не подтвердил готовность. Роутер не изменён.')
        client=self.connect();require(client.identity==s['identity'] and client.dhcp()==s['before'],'роутер изменился перед применением.')
        s.update(status='applying',message='Отключаем DHCP роутера на время настройки выбранной станции.');self.persist()
        try:
            client.disable(s["before"])
            require(client.dhcp()==client.disabled(s["before"]),'роутер не подтвердил отключение DHCP. Выполните возврат DHCP.')
            now=self.app.rooting.public().get(host,{})
            require(now.get('listening') and now.get('dhcp_ready'),'Локальный сервер завершился во время настройки роутер. Выполните возврат DHCP.')
            (Path(root['directory'])/'dhcp-stop.request').unlink(missing_ok=True);root['dhcp_enabled']=True;save(Path(root['directory'])/'session.json',root)
            s.update(status='configured',applied_at=time.time(),message='DHCP роутера временно выключен. ПК выдаёт адрес и DNS только выбранной колонке. Подключите её к Wi-Fi через приложение. После процедуры верните DHCP кнопкой остановки подготовки.')
        except Exception:s.update(status='restore_required',message='Нужен возврат DHCP роутера. Не закрывайте мастер.');raise
        finally:self.persist()
    def restore_if_active(self,host):
        s=self.sessions.get(host)
        if not s or s.get('status') not in ACTIVE:return
        live=self.app.rooting.public().get(host,{});require(not live.get('streaming'),'Идёт передача прошивки. Возврат DHCP запрещён.')
        s.update(status='restore_required',message='Возвращаем DHCP роутера. При ошибке повторите возврат; исходные параметры сохранены.');self.persist()
        require(self.app.settings['router']['address']==s['router_address'],'Верните исходный адрес роутера для восстановления DHCP.')
        root=self.app.rooting.sessions[host];folder=Path(root['directory']);root['dhcp_enabled']=False;save(folder/'session.json',root);(folder/'dhcp-stop.request').touch()
        for _ in range(30):
            state=json.loads((folder/'observed.json').read_text(encoding='utf-8')) if (folder/'observed.json').exists() else {}
            if not state.get('dhcp_ready') or process_alive(state.get('pid')) is False:break
            time.sleep(.2)
        else:raise WizardError('Временный DHCP ПК ещё не остановлен. Повторите возврат.')
        client=self.connect();require(client.identity==s['identity'],'Изменился роутер. Автовозврат запрещён.')
        current=client.dhcp();before=s['before'];require(current in [before,client.disabled(before)],'DHCP роутера изменён вне мастера. Автовозврат остановлен; исходные параметры сохранены.')
        if current!=before:client.restore(before)
        require(client.dhcp()==before,'Возврат DHCP роутера не подтверждён. Повторите восстановление.')
        s.update(status='restored',message='DHCP роутера восстановлен, временный DHCP ПК остановлен.');self.persist()
