"""Portable settings; local secrets are encrypted, never returned by the state API."""
import base64,copy,ctypes,json,os,re,shutil,subprocess
from pathlib import Path
import paramiko
from core import save,require,validate_host,WizardError

def protect(value):
    if not value:return ''
    require(os.name=='nt','Сохранение пароля поддерживается через Windows DPAPI. На другой ОС используйте SSH-ключ.')
    class Blob(ctypes.Structure):_fields_=[('size',ctypes.c_uint32),('data',ctypes.POINTER(ctypes.c_ubyte))]
    raw=value.encode();buf=ctypes.create_string_buffer(raw);source=Blob(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));dest=Blob()
    require(ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source),'Station Wizard',None,None,None,1,ctypes.byref(dest)),'Не удалось защитить пароль Windows DPAPI.')
    try:return 'dpapi:'+base64.b64encode(ctypes.string_at(dest.data,dest.size)).decode()
    finally:ctypes.windll.kernel32.LocalFree(dest.data)

def unprotect(value):
    if not value:return ''
    require(value.startswith('dpapi:') and os.name=='nt','Пароль зашифрован для другой ОС/учётной записи; введите его заново.')
    class Blob(ctypes.Structure):_fields_=[('size',ctypes.c_uint32),('data',ctypes.POINTER(ctypes.c_ubyte))]
    raw=base64.b64decode(value[6:]);buf=ctypes.create_string_buffer(raw);source=Blob(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));dest=Blob()
    require(ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source),None,None,None,None,1,ctypes.byref(dest)),'Windows не смог расшифровать пароль; введите его заново.')
    try:return ctypes.string_at(dest.data,dest.size).decode()
    finally:ctypes.windll.kernel32.LocalFree(dest.data)

class Configuration:
    def __init__(self,private,path=None):
        self.root=Path(private);self.path=Path(path) if path else self.root/'config.json'
        self.data={'schema':1,'adb':shutil.which('adb') or str(self.root/'tools/platform-tools/adb.exe'),'default_ssh':{'port':2222,'username':'root','key':'','known_hosts':''},'router':{'address':'','port':22,'lan_interface':'lan','login':'root','password_protected':'','known_hosts':'','key':''},'chatgpt':{'model':'gpt-6-luna','reasoning':'high'},'api_providers':{},'profiles':{},'phone_hotspot':{'ssid':'Alice-Test','password_protected':''}}
        if self.path.exists():self.merge(json.loads(self.path.read_text(encoding='utf-8-sig')))
        else:
            for filename in ['settings.json','profiles.json']:
                p=self.root/filename
                if p.exists():
                    legacy=json.loads(p.read_text(encoding='utf-8'));self.merge({'profiles':legacy} if filename=='profiles.json' else legacy)
        self.autofill();self.write()
    def merge(self,data):
        draft=object.__new__(Configuration);draft.data=copy.deepcopy(self.data);draft._merge(data)
        self.data.clear();self.data.update(draft.data)
    def _merge(self,data):
        require(isinstance(data,dict),'Конфигурация должна быть JSON-объектом.')
        for key in ['adb','default_ssh','router','chatgpt','api_providers','profiles','bridge_build','phone_hotspot']:
            if key not in data:continue
            if key=='adb':self.data[key]=str(data[key]);continue
            require(isinstance(data[key],dict),'Неверная секция конфигурации: '+key)
            incoming=copy.deepcopy(data[key])
            if key=='router':
                if 'password' in incoming:incoming['password_protected']=protect(str(incoming.pop('password')))
                if 'web_password' in incoming:incoming['web_password_protected']=protect(str(incoming.pop('web_password')))
                require(incoming.get('type','openwrt') in ['openwrt','xiaomi-stock','zte-stock'],'Неизвестный тип роутера.')
            if key=='phone_hotspot':
                incoming.pop('password_saved',None)
                require(set(incoming)<=set(['ssid','password','password_protected']),'Неверные настройки сети телефона.')
                if 'ssid' in incoming:require(isinstance(incoming['ssid'],str) and 1<=len(incoming['ssid'].encode())<=32 and not any(ord(c)<32 for c in incoming['ssid']),'Неверное имя сети телефона.')
                if 'password' in incoming:
                    password=incoming.pop('password');require(isinstance(password,str) and 8<=len(password)<=63 and password.isascii() and all(32<=ord(c)<=126 for c in password),'Для сети телефона нужен пароль WPA2 длиной 8–63 символа.');incoming['password_protected']=protect(password)
            if key=='profiles':
                for host,p in incoming.items():
                    validate_host(host);require(isinstance(p,dict),'Неверный профиль.');incoming[host]={k:v for k,v in p.items() if k in ['name','host','port','username','key','known_hosts','alias','device_id','model_id','wifi_mac','experimental_adapter','experimental_consent']};incoming[host]['host']=host
            if key=='bridge_build':
                require(set(incoming)<=set(['go_path','module_cache']) and all(isinstance(v,str) for v in incoming.values()),'Неверные настройки сборки Bridge.')
            if key=='api_providers':
                require(set(incoming)<=set(['deepseek','gemini']),'Неизвестный API-помощник в сохранённых параметрах.')
                for name,options in incoming.items():
                    require(isinstance(options,dict) and set(options)<=set(['auth_mode','model','base_url','reasoning_effort','web_search']),'Неверные сохранённые параметры API-помощника.')
                    require(options.get('auth_mode','api_key') in ['api_key','account'],'Неверный способ входа API-помощника.')
                    if 'model' in options:require(isinstance(options['model'],str) and bool(re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',options['model'])),'Неверное имя модели API-помощника.')
                    if 'base_url' in options:require(isinstance(options['base_url'],str) and len(options['base_url'])<=500 and (not options['base_url'] or options['base_url'].startswith('https://') or options['base_url'].startswith(('http://127.0.0.1','http://localhost'))),'Неверный адрес посредника в сохранённых параметрах.')
                    if 'reasoning_effort' in options:require(options['reasoning_effort'] in ['','none','low','medium','high','xhigh'],'Неверный уровень рассуждений в сохранённых параметрах.')
                    if 'web_search' in options:require(isinstance(options['web_search'],bool),'Неверное значение поиска.')
                    if name=='gemini':require(not options.get('base_url') and not options.get('reasoning_effort') and not options.get('web_search'),'Эти параметры поддерживаются только для DeepSeek.')
            self.data.setdefault(key,{}).update(incoming)
        router=self.data['router']
        if router.get('address'):validate_host(router['address'],'роутера')
        require(1<=int(router.get('port',22))<=65535,'Неверный SSH-порт роутера.')
        require(bool(re.fullmatch(r'[A-Za-z0-9_]+',router.get('lan_interface','lan'))),'Неверное имя LAN-интерфейса OpenWrt.')
        if self.data['default_ssh'].get('port'):require(1<=int(self.data['default_ssh']['port'])<=65535,'Неверный SSH-порт.')
    def write(self):
        save(self.path,self.data)
        if os.name=='nt':
            who=subprocess.check_output(['whoami'],text=True).strip();r=subprocess.run(['icacls',str(self.path),'/inheritance:r','/grant:r',who+':F'],capture_output=True);require(r.returncode==0,'Не удалось защитить файл конфигурации Windows ACL.')
        else:self.path.chmod(0o600)
    def public(self):
        result=copy.deepcopy(self.data);r=result['router'];r['password_saved']=bool(r.pop('password_protected',''));r['web_password_saved']=bool(r.pop('web_password_protected',''));p=result.get('phone_hotspot',{});p['password_saved']=bool(p.pop('password_protected',''));return result
    def export(self):
        result=self.public();result['router'].pop('password_saved',None);result['router'].pop('web_password_saved',None);result.get('phone_hotspot',{}).pop('password_saved',None);return result
    def autofill(self):
        defaults=self.data['default_ssh'];ssh=Path.home()/'.ssh'
        for key,path in [('key',ssh/'id_ed25519'),('known_hosts',ssh/'known_hosts')]:
            if not defaults.get(key) and path.is_file():defaults[key]=str(path)
        for p in self.data['profiles'].values():
            for key in ['key','known_hosts']:
                if not defaults.get(key) and Path(p.get(key,'')).is_file():defaults[key]=p[key]
        router=self.data['router']
        if not router.get('known_hosts') and (ssh/'known_hosts').is_file():router['known_hosts']=str(ssh/'known_hosts')
        source=ssh/'config'
        if source.exists():
            cfg=paramiko.SSHConfig.from_path(str(source));self.ssh_config=cfg
            if router.get('address'):
                r=cfg.lookup(router['address'])
                if not router.get('key') and r.get('identityfile'):router['key']=os.path.expanduser(r['identityfile'][0])
                if not router.get('known_hosts') and r.get('userknownhostsfile'):
                    kh=r['userknownhostsfile'];router['known_hosts']=os.path.expanduser(kh[0] if isinstance(kh,list) else kh)
            for alias in cfg.get_hostnames():
                if '*' in alias or '?' in alias:continue
                p=cfg.lookup(alias);host=p.get('hostname',alias)
                try:validate_host(host)
                except WizardError:continue
                if str(p.get('port','22'))!='2222':continue
                known=p.get('userknownhostsfile') or defaults['known_hosts'];known=known[0] if isinstance(known,list) else known
                self.data['profiles'].setdefault(host,{'name':alias,'host':host,'port':int(p['port']),'username':p.get('user','root'),'alias':p.get('hostkeyalias',alias),'key':os.path.expanduser((p.get('identityfile') or [defaults['key']])[0]),'known_hosts':os.path.expanduser(known),'device_id':''})
    def suggest(self,host,name=''):
        d=self.data['default_ssh'];return {'host':validate_host(host),'name':name or host,'device_id':'','alias':'','port':int(d.get('port',2222)),'username':d.get('username','root'),'key':os.path.expandvars(os.path.expanduser(d.get('key',''))),'known_hosts':os.path.expandvars(os.path.expanduser(d.get('known_hosts','')))}
