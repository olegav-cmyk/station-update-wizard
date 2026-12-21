"""F680 V6 GCH web forms. Protocol references are listed in COMMUNITY_GUIDE.md."""
import hashlib,html,ipaddress,json,re,secrets,urllib.parse,urllib.request
from html.parser import HTMLParser
from core import WizardError,require,validate_host
from configuration import unprotect

DHCP_PAGE='/getpage.gch?pid=1002&nextpage=net_dhcp_dynamic_t.gch'
STATUS_PAGE='/getpage.gch?pid=1002&nextpage=status_dev_info_t.gch'
TARGET={'hardware':'V6.0.02','firmware':'V6.0.10P2N18','bootloader':'V6.0.10P10N1'}
BASIC=('ETHIfNum','USBIfNum','WLANIfNum','Enable','BasicIPAddr','SubMask','AddressingType')
DYNAMIC=('ViewName','LANDViewName','Configurable','ServerEnable','RelayEnable','PoolName','MinAddress','MaxAddress','ReservedAddresses','SubnetMask','DNSServer1','DNSServer2','DNSServer3','DomainName','IPRouters','LeaseTime','UseAllocatedWAN','AssociatedConnection','PassthroughLease','PassthroughCSP_MACAddress','AllowedCSP_MACAddresses','DHCPConditionalServing','DnsServerSource')
EDITABLE=('ServerEnable','BasicIPAddr','SubMask','MinAddress','MaxAddress','SubnetMask','LeaseTime','DNSServer1','DNSServer2','DNSServer3','IPRouters','DnsServerSource')

def transfer_values(page):
    values={}
    for match in re.finditer(r'''Transfer_meaning\(\s*['"]([A-Za-z0-9_]+)['"]\s*,\s*['"]((?:\\.|[^'"\\])*)['"]\s*\)''',page):
        key,value=match.groups();value=re.sub(r'\\x([0-9a-fA-F]{2})',lambda m:chr(int(m[1],16)),value)
        require('\\' not in value,'Не распознано экранирование формы ZTE GCH.')
        if value:
            require(key not in values or not values[key] or values[key]==value,'Неоднозначные поля формы ZTE GCH.')
            values[key]=value
        else:values.setdefault(key,'')
    return values

class StatusParser(HTMLParser):
    def __init__(self):super().__init__();self.values={};self.current=None;self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag=='td':
            self.current=dict(attrs).get('id');self.parts=[]
    def handle_data(self,data):
        if self.current:self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=='td' and self.current:
            value=''.join(self.parts).strip();require(self.current not in self.values,'Неоднозначная идентификация ZTE.');self.values[self.current]=value;self.current=None

def session_token(page):
    tokens=set(re.findall(r'''\bvar\s+session_token\s*=\s*['"]([0-9]+)['"]''',page))
    require(len(tokens)==1,'Не найден однозначный токен формы ZTE GCH. Повторите подготовку.')
    return next(iter(tokens))

class LegacyZTE:
    protocol='gch-v6'
    def __init__(self,settings,http,cookies):
        self.settings=settings;self.base='http://'+validate_host(settings.get('address',''),'роутера ZTE');self.http=http;self.cookies=cookies
    def send(self,path,data=None):
        require(path in ['/',STATUS_PAGE,DHCP_PAGE],'Неизвестный запрос ZTE GCH.')
        require(data is None or path in ['/',DHCP_PAGE],'Запись этой страницы ZTE запрещена.')
        headers={'User-Agent':'Mozilla/5.0','Referer':self.base+'/','Content-Type':'application/x-www-form-urlencoded'}
        try:
            with self.http.open(urllib.request.Request(self.base+path,data=data,headers=headers),timeout=12) as response:
                raw=response.read(1024*1024+1)
        except OSError:raise WizardError('Веб-интерфейс ZTE GCH недоступен. Проверьте LAN-адрес роутера.') from None
        require(len(raw)<=1024*1024,'Ответ ZTE слишком большой. Настройки не менялись.')
        return raw.decode('utf-8','replace')
    def login(self,page):
        lock=re.search(r'Math\.min\(60,\s*(\d+)\s*\+\s*60\s*-\s*(\d+)\)',page)
        require(not lock or min(60,int(lock[1])+60-int(lock[2]))<=0,'Вход ZTE временно заблокирован. Дождитесь окончания блокировки.')
        tokens={}
        for name in ['Frm_Logintoken','Frm_Loginchecktoken']:
            found=set(re.findall(r'''['"]'''+name+r'''['"]\s*,\s*['"]([0-9]+)['"]''',page))
            require(len(found)==1,'Не распознан вход ZTE GCH. Настройки не менялись.');tokens[name]=next(iter(found))
        password=unprotect(self.settings.get('web_password_protected',''));require(password,'Укажите пароль администратора веб-интерфейса ZTE.')
        random=str(10000000+secrets.randbelow(90000000))
        form={'action':'login','Username':self.settings.get('web_login') or 'admin','Password':hashlib.sha256((password+random).encode()).hexdigest(),'UserRandomNum':random,'port':'',**tokens}
        self.send('/',urllib.parse.urlencode(form).encode())
        require(any(c.name=='SID' and c.value for c in self.cookies),'ZTE GCH не подтвердил вход. Проверьте логин и веб-пароль.')
        parser=StatusParser();parser.feed(self.send(STATUS_PAGE));v=parser.values
        require(v.get('Frm_ModelName') in ['F680','ZXHN F680'],'Модель ZTE F680 не подтверждена после входа.')
        self.info={name:v.get(field,'') for name,field in [('hardware','Frm_HardwareVer'),('firmware','Frm_SoftwareVer'),('bootloader','Frm_BootVer')]}
        require(self.info==TARGET,'ZTE GCH: эта версия пока не поддержана для автоматической записи DHCP. Нужны V6.0.02 / V6.0.10P2N18 / V6.0.10P10N1; обнаружено '+ ' / '.join(self.info.values())+'.')
        serial=v.get('Frm_SerialNumber','');require(bool(serial),'ZTE GCH не подтвердил постоянный идентификатор роутера.')
        self.identity=hashlib.sha256(json.dumps([v['Frm_ModelName'],serial,self.info],sort_keys=True).encode()).hexdigest()
        return self
    def read_dhcp(self):
        page=self.send(DHCP_PAGE);values=transfer_values(page)
        require('Frm_Logintoken' not in page and all(k in values for k in (*BASIC,*DYNAMIC)),'Не распознана полная форма DHCP ZTE GCH. Настройки не менялись.')
        require(values['Configurable']=='1' and values['ServerEnable'] in ['0','1'],'DHCP ZTE GCH недоступен для настройки этой учётной записи.')
        native={k:values[k] for k in (*BASIC,*DYNAMIC)}
        gateway=validate_host(native['BasicIPAddr'],'LAN-шлюза роутера ZTE');low=validate_host(native['MinAddress'],'начала диапазона DHCP роутера ZTE');high=validate_host(native['MaxAddress'],'конца диапазона DHCP роутера ZTE')
        require(native['SubnetMask']==native['SubMask']=='255.255.255.0','ZTE GCH поддерживает LAN /24.')
        network=ipaddress.ip_network(gateway+'/24',strict=False)
        require(all(ipaddress.ip_address(x) in network and x not in [str(network.network_address),str(network.broadcast_address)] for x in [low,high]) and int(ipaddress.ip_address(low))<=int(ipaddress.ip_address(high)),'Неверный диапазон DHCP роутера ZTE.')
        snapshot={'gateway':gateway,'start':int(low.split('.')[-1]),'end':int(high.split('.')[-1]),'leasetime':native['LeaseTime'],'ignore':'0' if native['ServerEnable']=='1' else '1','native':native}
        return snapshot,page,values
    def dhcp(self):return self.read_dhcp()[0]
    def devices(self):
        _,_,values=self.read_dhcp();rows=[]
        for key,value in values.items():
            match=re.fullmatch(r'MACAddr(\d+)',key)
            if match and value:rows.append({'online':1,'mac':value,'ip':[{'ip':values.get('IPAddr'+match[1],'')}]})
        return rows
    def disabled(self,before):return {**before,'ignore':'1','native':{**before['native'],'ServerEnable':'0'}}
    def write(self,native):
        require(set(native)==set((*BASIC,*DYNAMIC)),'Неподдержанная форма DHCP ZTE GCH.')
        current,page,_=self.read_dhcp();before=current['native']
        require(all(native[k]==before[k] for k in native if k!='ServerEnable') and native['ServerEnable'] in ['0','1'],'DHCP ZTE изменён вне мастера. Автоматическая запись остановлена.')
        # Match the stock form: read-only properties use its NULL sentinel.
        form={k:native[k] if k in EDITABLE else 'NULL' for k in native}
        form.update(IF_ACTION='apply',IP_Protocol='IPv4',IP_URL_IP=validate_host(self.settings['address'],'роутера ZTE'),_SESSION_TOKEN=session_token(page))
        response=self.send(DHCP_PAGE,urllib.parse.urlencode(form).encode());answer=transfer_values(response)
        require(answer.get('IF_ERRORSTR') in ['','SUCC'] and answer.get('IF_ERRORPARAM') in ['','SUCC'],'ZTE GCH не подтвердил запись DHCP. Выполните возврат.')
        require(self.dhcp()['native']==native,'Проверка записи DHCP ZTE GCH не пройдена. Выполните возврат.')
    def disable(self,before):self.write(self.disabled(before)['native'])
    def restore(self,before):self.write(before['native'])
