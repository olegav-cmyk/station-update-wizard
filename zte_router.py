"""ZTE F680 stock web protocol recovered from the previously used local scripts."""
import base64,hashlib,html,http.cookiejar,json,re,urllib.parse,urllib.request,xml.etree.ElementTree as ET
from Crypto.PublicKey import RSA
from Crypto.Cipher import PKCS1_v1_5
from core import require,validate_host,WizardError
from configuration import unprotect
from xiaomi_router import XiaomiDNS,NoRedirect

DHCP='/?_type=menuData&_tag=Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua'
HOSTS='/?_type=menuData&_tag=Localnet_LanMgrIpv4_DHCPHostInfo_lua.lua'
FIELDS=['ServerEnable','IPAddr','SubnetMask','SubMask','MinAddress','MaxAddress','DNSServer1','DNSServer2','DnsServerSource','LeaseTime']
def instances(text):
    rows=[]
    try:root=ET.fromstring(text)
    except ET.ParseError:raise WizardError('ZTE вернул неподдержанный XML. Настройки не менялись.') from None
    for node in root.iter():
        if node.tag.split('}')[-1].lower()!='instance':continue
        row={};key=None
        for child in node:
            tag=child.tag.split('}')[-1]
            if tag=='ParaName':key=child.text or ''
            elif tag=='ParaValue' and key is not None:row[key]=child.text or '';key=None
        if row:rows.append(row)
    return rows

class ZTE:
    protocol='lua-xml'
    def __init__(self,settings):
        self.settings=settings;self.base='http://'+validate_host(settings.get('address',''),'роутера ZTE');self.token=''
        self.cookies=http.cookiejar.CookieJar()
        self.http=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(self.cookies),NoRedirect())
    def send(self,path,data=None,extra=None):
        require(path in ['/',DHCP,HOSTS,'/?_type=loginData&_tag=login_entry','/?_type=loginData&_tag=login_token','/?_type=menuView&_tag=lanMgrIpv4'],'Неизвестный запрос ZTE.')
        headers={'User-Agent':'Mozilla/5.0','Referer':self.base+'/','X-Requested-With':'XMLHttpRequest',**(extra or {})}
        try:
            with self.http.open(urllib.request.Request(self.base+path,data=data,headers=headers),timeout=12) as r:text=r.read(1024*1024).decode('utf-8','replace')
        except OSError:raise WizardError('Веб-интерфейс ZTE недоступен. Проверьте LAN-адрес роутера.') from None
        tokens=re.findall(r'''_sessionTmpToken\s*=\s*["']([^"']*)["']''',text)
        if tokens and tokens[-1]:self.token=re.sub(r'\\x([0-9a-fA-F]{2})',lambda m:chr(int(m[1],16)),tokens[-1])
        return text
    def login(self):
        page=self.send('/');require(bool(re.search('F680',html.unescape(page),re.I)),'ZTE F680 не подтверждён на странице входа. Другая модель требует отдельного алгоритма.')
        if re.search('Frm_Logintoken|Frm_Loginchecktoken',page):
            from zte_legacy import LegacyZTE
            return LegacyZTE(self.settings,self.http,self.cookies).login(page)
        try:
            entry=json.loads(self.send('/?_type=loginData&_tag=login_entry'))
            require(int(entry.get('lockingTime') or 0)==0,'Вход ZTE временно заблокирован. Дождитесь окончания блокировки.')
            nonce=''.join(ET.fromstring(self.send('/?_type=loginData&_tag=login_token')).itertext())
            password=unprotect(self.settings.get('web_password_protected',''));require(password,'Укажите пароль администратора веб-интерфейса ZTE.')
            username=self.settings.get('web_login') or 'admin'
            params={'action':'login','Username':username,'Password':hashlib.sha256((password+nonce).encode()).hexdigest(),'_sessionTOKEN':entry.get('sess_token','')}
            result=json.loads(self.send('/?_type=loginData&_tag=login_entry',urllib.parse.urlencode(params).encode()))
            require(result.get('login_need_refresh') is True or result.get('login_need_refresh')==1,'ZTE не подтвердил вход. Проверьте логин и веб-пароль.')
            self.token=result['sess_token'];page=self.send('/')
            match=re.search(r'var\s+pubKey\s*=\s*("(?:[^"\\]|\\.)*")',page);require(match,'Не найден ключ подписи штатных форм ZTE.')
            self.key=RSA.import_key(json.loads(match[1]).encode());self.identity=hashlib.sha256(self.key.public_key().export_key(format='DER')).hexdigest()
        except (ValueError,KeyError,ET.ParseError):raise WizardError('Не распознан протокол входа ZTE F680. Настройки не менялись.') from None
        return self
    def rows(self,path):return instances(self.send(path))
    def dhcp(self):
        self.send('/?_type=menuView&_tag=lanMgrIpv4');rows=self.rows(DHCP)
        selected=[r for r in rows if all(k in r for k in FIELDS)]
        require(len(selected)==1,'Не подтверждена единственная DHCPBasicCfg ZTE.')
        native={k:selected[0][k] for k in [*FIELDS,'_InstID'] if k in selected[0]};native.setdefault('_InstID','IGD')
        require(native['ServerEnable'] in ['0','1'],'Не распознан переключатель DHCP ZTE.')
        require(native['SubnetMask']=='255.255.255.0' or native['SubMask']=='255.255.255.0','ZTE-режим поддерживает LAN /24.')
        gateway=validate_host(native['IPAddr'],'шлюза DHCP роутера ZTE');low=validate_host(native['MinAddress'],'начала диапазона DHCP роутера ZTE');high=validate_host(native['MaxAddress'],'конца диапазона DHCP роутера ZTE')
        require(gateway.rsplit('.',1)[0]==low.rsplit('.',1)[0]==high.rsplit('.',1)[0],'Диапазон DHCP ZTE выходит за LAN.')
        return {'gateway':gateway,'start':int(low.split('.')[-1]),'end':int(high.split('.')[-1]),'leasetime':native['LeaseTime'],'ignore':'0' if native['ServerEnable']=='1' else '1','native':native}
    def devices(self):
        self.send('/?_type=menuView&_tag=lanMgrIpv4')
        return [{'online':1,'mac':r.get('MACAddr',''),'ip':[{'ip':r.get('IPAddr','')}]} for r in self.rows(HOSTS)]
    def disabled(self,before):return {**before,'ignore':'1','native':{**before['native'],'ServerEnable':'0'}}
    def write(self,native):
        require(set(native)==set(FIELDS+['_InstID']),'Неподдержанная форма DHCP ZTE.')
        data={**native,'IF_ACTION':'Apply','IF_URL_HOST':validate_host(self.settings['address'],'роутера ZTE'),'_sessionTOKEN':self.token}
        body=urllib.parse.urlencode(data,quote_via=urllib.parse.quote,safe="~!*'()").encode()
        signature=base64.b64encode(PKCS1_v1_5.new(self.key).encrypt(hashlib.sha256(body).hexdigest().encode())).decode()
        answer=self.send(DHCP,body,{'Check':signature,'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'})
        try:root=ET.fromstring(answer)
        except ET.ParseError:raise WizardError('Результат записи DHCP ZTE не подтверждён. Выполните возврат.') from None
        require(all((n.text or '') in ['','SUCC'] for n in root.iter() if n.tag.split('}')[-1] in ['IF_ERRORSTR','IF_ERRORPARAM']),'ZTE отклонил запись DHCP. Выполните возврат.')
    def disable(self,before):self.write(self.disabled(before)['native'])
    def restore(self,before):self.write(before['native'])

class ZTEDNS(XiaomiDNS):
    mode='zte-stock';client_type=ZTE;state_filename='zte-dhcp.json'
    def inspect(self,host):
        client,state=super().inspect(host)
        state.update(protocol=getattr(client,'protocol','lua-xml'),router_info={k:v for k,v in getattr(client,'info',{}).items() if k in ['hardware','firmware','bootloader']})
        return client,state
    def public(self):
        result=super().public()
        for host,item in result.items():
            item['message']=item.get('message','').replace('Xiaomi','ZTE')
            item.update({k:self.sessions[host][k] for k in ['protocol','router_info'] if k in self.sessions[host]})
        return result
