"""PC-side update coordinator. Firmware installation is an explicit operation."""
from __future__ import annotations
import base64,concurrent.futures,hashlib,ipaddress,json,os,re,shlex,socket,subprocess,tarfile,threading,time,urllib.parse,urllib.request,uuid,zlib
from pathlib import Path
import paramiko
from Crypto.PublicKey import RSA
from Crypto.Hash import SHA256
from Crypto.Signature import pss

from paths import PACKAGE
ADB_LOCK=threading.Lock()
Q='/system/vendor/quasar'
MODELS={'yandexmini_2':{'name':'Станция Мини 2','compatible':'yandex,mini','max_size':150*1024*1024},'yandexmidi':{'name':'Станция 2','compatible':'yandex,station-midi','max_size':200*1024*1024}}
EXPERIMENTAL_FULL_CYCLE_MAX=300*1024*1024
def experimental_full_cycle(platform):
    try:
        from model_adapters import MODELS as EXPERIMENTAL
    except Exception:return False
    return bool(EXPERIMENTAL.get(platform,{}).get('full_cycle'))
UPLOAD_CHUNK=2*1024*1024
SPACE_RESERVE=6*1024*1024
def archival_binary(path):
    return bool(re.fullmatch(r'/data/opt/quasar-bridge/(?:upgrade082/previous/quasar-bridge|act-upgrade-[0-9a-f]{32}/bridge.previous|listen-fix-backup-\d{8}/quasar-bridge|binary\.before-011|app\.previous/bin/quasar-bridge)|/data/opt/alice-expert/wizard-backups/[0-9-]+/bridge|/data/opt/codex-root-stage/dropbear(?:key)?|/data/opt/wizard-app-[0-9a-f]{32}/package/bin/quasar-bridge|/data/opt/wizard-root-[0-9a-f]{32}/dropbear(?:key)?',path))
def free_bytes(device):return int(device.run('df -k /data').decode().splitlines()[-1].split()[3])*1024

def canonical_paths(path):
    # These firmware builds expose /data through /bkupgrade/data.
    return (path,'/bkupgrade'+path) if path.startswith(('/data/opt/','/data/quasar/daemons_logs/')) else (path,)
def unused_binary_check(path):
    p=shlex.quote(path)
    return f'''test -f {p} && test ! -L {p} || exit 1
test ! {p} -ef /data/opt/quasar-bridge/app/bin/quasar-bridge || exit 1
test ! {p} -ef /data/opt/bin/dropbear || exit 1
test ! {p} -ef /data/opt/bin/dropbearkey || exit 1
for exe in /proc/[0-9]*/exe; do
 if test {p} -ef "$exe"; then exit 1; fi
done
'''
class WizardError(Exception):pass

class ADBError(WizardError):
    """A bounded, redacted diagnostic; command bodies and credentials are not public."""
    def __init__(self,step,code,reason,retryable,diagnostic):
        super().__init__('ADB: '+step+' — '+reason+(' (код '+str(code)+')' if code is not None else '')+'. Прошивка без проверки резервного доступа не запускается.')
        self.retryable=retryable;self.diagnostic=diagnostic
def require(condition,message):
    if not condition:raise WizardError(message)
def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def save(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        for attempt in range(10):
            try:os.replace(temp,path);return
            except PermissionError:
                if attempt==9:raise
                time.sleep(.015*(attempt+1))
    finally:
        try:temp.unlink(missing_ok=True)
        except OSError:pass
def version(value):
    require(isinstance(value,str) and re.fullmatch(r'\d+(?:\.\d+){3,4}\.\d{8}(?:\.\d+)?',value),'Неизвестный формат полной версии прошивки.')
    return tuple(map(int,value.split('.')))
def validate_host(host,field='колонки'):
    try:ip=ipaddress.ip_address(host)
    except ValueError:raise WizardError('Укажите IPv4-адрес '+field+'.') from None
    require(ip.version==4 and any(ip in ipaddress.ip_network(n) for n in ['10.0.0.0/8','172.16.0.0/12','192.168.0.0/16']),'Для '+field+' разрешён только IPv4-адрес домашней сети RFC1918.')
    return str(ip)
def official_url(url):
    p=urllib.parse.urlsplit(url)
    require(p.scheme=='https' and p.port in (None,443) and not p.username and not p.password and p.hostname and (p.hostname.endswith('.yandex.net') or p.hostname.endswith('.yandex.ru')),'Ссылка загрузки должна вести на HTTPS-сервер Яндекса.')
    return url
class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        official_url(newurl);return super().redirect_request(req,fp,code,msg,headers,newurl)
def open_official(url,timeout=35):return urllib.request.build_opener(OfficialRedirect()).open(official_url(url),timeout=timeout)
def mirror_url(url):
    try:return official_url(url)
    except WizardError:pass
    p=urllib.parse.urlsplit(url)
    require(p.scheme=='https' and p.port in (None,443) and not p.username and not p.password and p.hostname,'Ссылка зеркала должна быть HTTPS без учётных данных.')
    host=p.hostname;path=p.path
    allowed=(host=='github.com' and path.startswith('/Marker284/yse-firmware/releases/download/pool-2026/')) or host in ('release-assets.githubusercontent.com','objects.githubusercontent.com') or (host=='wlkd.space' and path.startswith('/dl/dump/')) or (host=='dmca.cuddles.rs' and path.startswith('/yandex/')) or (host=='huggingface.co' and path.startswith('/datasets/vypivshiy/iot-quasar-dataset/'))
    require(allowed,'Ссылка загрузки ведёт на неподтверждённое зеркало.')
    return url
class FirmwareRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        mirror_url(newurl);return super().redirect_request(req,fp,code,msg,headers,newurl)
def open_firmware(url,timeout=90):return urllib.request.build_opener(FirmwareRedirect()).open(mirror_url(url),timeout=timeout)
def disable_launch(raw):
    d=json.loads(raw);count=0
    for node in d['nodes']:
        count+=sum('--updatesd' in t.get('arg',[]) for t in node['tasks'])
        node['tasks']=[t for t in node['tasks'] if '--updatesd' not in t.get('arg',[])]
    require(count<=1,'Неизвестная структура updatesd; автоматическая правка прекращена.')
    return json.dumps(d,ensure_ascii=False,indent=2).encode()+b'\n'
def restore_endpoint(fresh,old):
    d=json.loads(fresh);o=json.loads(old)
    require('aliced' in d and 'aliced' in o,'Нет секции aliced в конфигурации.')
    for field in ['uniProxyUrl','uniProxyQuicUrl']:d['aliced'][field]=o['aliced'].get(field,'')
    require(d['aliced']['uniProxyUrl']=='ws://127.0.0.1:8443/uni.ws','Этот мастер поддерживает Bridge на самой колонке, порт 8443.')
    return json.dumps(d,ensure_ascii=False,indent=2).encode()+b'\n'

def verify_package(path,platform,crc_expected=None):
    """Validate CRC32/SWUpdate package; experimental full-cycle skips the PC signature check."""
    experimental=platform not in MODELS
    if experimental:
        require(experimental_full_cycle(platform),'Эта платформа пока не поддерживается для установки.')
        limit=EXPERIMENTAL_FULL_CYCLE_MAX
    else:limit=MODELS[platform]['max_size']
    path=Path(path);require(1024<path.stat().st_size<=limit,'Неверный размер OTA.')
    crc=0
    with path.open('rb') as f:
        while chunk:=f.read(1024*1024):crc=zlib.crc32(chunk,crc)
    if crc_expected is not None:require(crc&0xffffffff==int(crc_expected)&0xffffffff,'CRC32 скачанного OTA не совпал.')
    entries={};metadata={};total=path.stat().st_size
    with path.open('rb') as f:
        for _ in range(64):
            header=f.read(110);require(header[:6] in [b'070701',b'070702'],'Ожидался подписанный SWUpdate/CPIO. ZIP и другие форматы автоматически не устанавливаются.')
            try:v=[int(header[6+i*8:14+i*8],16) for i in range(13)]
            except ValueError:raise WizardError('Повреждён заголовок CPIO.')
            size,ns=v[6],v[11];require(0<ns<512 and size<=total,'Повреждены размеры CPIO.')
            raw=f.read(ns);require(raw[-1:]==b'\0','Некорректное имя CPIO.');name=raw[:-1].decode('ascii')
            require(name not in entries and '/' not in name and name not in ['.','..'],'Неожиданное имя или повтор компонента OTA.')
            f.seek((-110-ns)%4,1);digest=hashlib.sha256();checksum=0;remaining=size;collected=[]
            if name in ['sw-description','sw-description.sig']:require(size<65536,'Слишком большое описание OTA.')
            while remaining:
                b=f.read(min(1024*1024,remaining));require(b,'Оборванный файл OTA.');remaining-=len(b);digest.update(b);checksum=(checksum+sum(b))&0xffffffff
                if name in ['sw-description','sw-description.sig']:collected.append(b)
            if header[:6]==b'070702':require(checksum==v[12],'Ошибка CRC компонента CPIO.')
            entries[name]={'sha256':digest.hexdigest(),'size':size}
            if collected:metadata[name]=b''.join(collected)
            f.seek((-size)%4,1)
            if name=='TRAILER!!!':break
        else:raise WizardError('Слишком много компонентов OTA.')
    require('TRAILER!!!' in entries and set(metadata)=={'sw-description','sw-description.sig'},'Нет описания, подписи или окончания OTA.')
    if experimental:
        desc=metadata['sw-description'].decode('utf-8','replace')
        pairs=re.findall(r'filename\s*=\s*"([^"]+)"\s*;\s*sha256\s*=\s*"([0-9a-f]{64})"',desc)
        require(pairs and all(n in entries and entries[n]['sha256']==h for n,h in pairs),'Хеши компонентов не соответствуют описанию OTA.')
        require({n for n,_ in pairs}<=set(entries)-{'sw-description','sw-description.sig','TRAILER!!!'},'Описание OTA ссылается на неизвестный компонент.')
        return {'sha256':sha(path),'crc32':crc&0xffffffff,'bytes':total,'signature':'не проверена (экспериментальный полный цикл)','components':len(entries)-1}
    allowed={'sw-description','sw-description.sig','boot.img.encrypt','dt.img.encrypt','flash-nand-copies.sh','rootfs.ubifs','u-boot.bin.encrypt.usb.bl2','u-boot.bin.encrypt.usb.tpl','TRAILER!!!'}
    require(set(entries)==allowed,'Состав OTA изменился. Нужна отдельная проверка; запись заблокирована.')
    key=RSA.import_key((PACKAGE/'keys'/(platform+'.pem')).read_bytes())
    try:pss.new(key,salt_bytes=key.size_in_bytes()-SHA256.digest_size-2).verify(SHA256.new(metadata['sw-description']),metadata['sw-description.sig'])
    except (ValueError,TypeError):raise WizardError('Подпись OTA не подтверждена штатным ключом recovery этой модели.')
    desc=metadata['sw-description'].decode('utf-8')
    pairs=re.findall(r'filename\s*=\s*"([^"]+)"\s*;\s*sha256\s*=\s*"([0-9a-f]{64})"',desc)
    require(pairs and all(n in entries and entries[n]['sha256']==h for n,h in pairs),'Хеши компонентов не соответствуют подписанному описанию.')
    require({n for n,_ in pairs}==allowed-{'sw-description','sw-description.sig','TRAILER!!!'},'Не все компоненты связаны с подписанным описанием.')
    # Refuse a new partition map or extra installation hooks even if genuinely signed.
    require(re.findall(r'volume\s*=\s*"([^"]+)"',desc)==['rootfs'],'Новая схема томов OTA не поддерживается.')
    require(set(re.findall(r'device\s*=\s*"([^"]+)"',desc))=={'/dev/mtd2','/dev/dtb'},'Неизвестные разделы OTA.')
    require(set(re.findall(r'path\s*=\s*"([^"]+)"',desc))=={'/tmp/u-boot.bin.encrypt.usb.bl2','/tmp/u-boot.bin.encrypt.usb.tpl'},'Неизвестные пути OTA.')
    require(re.findall(r'type\s*=\s*"([^"]+)"',desc).count('shellscript')==2 and 'postinstall' not in desc and 'preinstall' not in desc,'Изменился сценарий установки OTA.')
    return {'sha256':sha(path),'crc32':crc&0xffffffff,'bytes':total,'signature':'RSA-PSS/SHA-256: проверена','components':len(entries)-1}

class Device:
    def __init__(self,profile,direct=False):self.p=profile;self.client=None;self.direct=direct
    def __enter__(self):
        p=self.p;validate_host(p['host']);self.client=paramiko.SSHClient()
        key=os.path.expandvars(os.path.expanduser(p['key']));known=os.path.expandvars(os.path.expanduser(p['known_hosts']))
        require(Path(key).is_file() and Path(known).is_file(),'Укажите существующие SSH-ключ и known_hosts.')
        self.client.load_host_keys(known);self.client.set_missing_host_key_policy(paramiko.RejectPolicy())
        from phone_transport import endpoint
        target=(None if self.direct else endpoint(p['host'],'ssh',p.get('device_id'))) or (p['host'],int(p.get('port',2222)))
        sock=socket.create_connection(target,timeout=7)
        alias=p.get('alias') or f"[{p['host']}]:{p.get('port',2222)}"
        try:self.client.connect(alias,port=22,username=p.get('username','root'),key_filename=key,sock=sock,timeout=8,banner_timeout=8,auth_timeout=8,allow_agent=True,look_for_keys=False)
        except Exception as error:
            sock.close();self.client.close()
            reason='ключ не совпал или не найден в known_hosts' if isinstance(error,paramiko.BadHostKeyException) or 'not found in known_hosts' in str(error) or 'host key' in str(error).lower() else 'ключ не принят станцией' if isinstance(error,paramiko.AuthenticationException) else 'нет соединения с устройством'
            raise WizardError('SSH не подключён ('+reason+'): проверьте ключ, доверенный HostKeyAlias и доступность устройства.') from error
        if p.get('device_id'):
            try:
                cmd=self.run('cat /proc/cmdline').decode()
                if p.get('experimental_adapter'):
                    from model_adapters import identity
                    matched=identity(cmd,p['experimental_adapter'])==p['device_id']
                else:matched=bool(re.search(r'(?:^|\s)androidboot\.deviceid='+re.escape(p['device_id'])+r'(?:\s|$)',cmd))
                require(matched,'IP принадлежит другой колонке. Проверьте подключение.')
            except Exception:self.client.close();raise
        return self
    def __exit__(self,*args):
        if self.client:self.client.close()
    def run(self,command,timeout=40):
        _,out,err=self.client.exec_command(command,timeout=timeout);data=out.read();error=err.read();code=out.channel.recv_exit_status()
        require(code==0,'Команда на колонке не завершилась успешно. Подробности сохраните локально; проверьте состояние устройства.')
        return data
    def read(self,path):
        return self.run('cat '+shlex.quote(path))
    def put(self,local,remote):
        stdin,out,err=self.client.exec_command('umask 077; cat > '+shlex.quote(remote),timeout=180)
        with Path(local).open('rb') as f:
            while chunk:=f.read(256*1024):stdin.write(chunk)
        stdin.flush();stdin.channel.shutdown_write();out.read();err.read()
        require(out.channel.recv_exit_status()==0,'Не удалось передать файл по SSH.')
        require(self.run('sha256sum '+shlex.quote(remote)).decode().split()[0]==sha(local),'Переданный файл повреждён.')
    def put_firmware(self,local,remote,progress=None):
        """UBIFS compresses writes: budget physical free space, never assume a ratio."""
        require(re.fullmatch(r'/data/opt/pc-ota-[0-9a-f]{32}/update\.swu',remote),'Неверный путь staging OTA.')
        expected=sha(local);part=remote+'.partial';received=0;total=Path(local).stat().st_size
        cached=self.run('if test -f '+shlex.quote(remote)+'; then sha256sum '+shlex.quote(remote)+'; fi').decode().split()
        if cached and cached[0]==expected:
            require(free_bytes(self)>=SPACE_RESERVE,'Недостаточен запас места даже при готовом OTA.');return
        self.run('umask 077; : > '+shlex.quote(part))
        try:
            with Path(local).open('rb') as f:
                while chunk:=f.read(UPLOAD_CHUNK):
                    require(free_bytes(self)>=len(chunk)+SPACE_RESERVE,'Место заканчивается при записи OTA. Перенесите неактивные резервные бинарники на ПК.')
                    stdin,out,err=self.client.exec_command('cat >> '+shlex.quote(part),timeout=90)
                    stdin.write(chunk);stdin.flush();stdin.channel.shutdown_write();out.read();err.read()
                    require(out.channel.recv_exit_status()==0,'Не удалось записать фрагмент OTA.')
                    # Wait for UBIFS accounting, then verify the reserve before the next write.
                    self.run('sync');require(free_bytes(self)>=SPACE_RESERVE,'Запас места уменьшился ниже безопасного уровня.')
                    received+=len(chunk)
                    if progress:progress(received,total,free_bytes(self))
            require(self.run('sha256sum '+shlex.quote(part)).decode().split()[0]==expected,'SHA-256 загруженного OTA не совпал.')
            self.run('mv '+shlex.quote(part)+' '+shlex.quote(remote))
        except Exception:
            try:self.run('rm -f '+shlex.quote(part)+'; sync')
            except Exception:raise WizardError('Загрузка остановлена; удаление временного OTA не подтверждено. Подключитесь к колонке и повторите загрузку этого задания.')
            raise
    def identity(self):
        require(self.run('id -u').strip()==b'0','Нужен root SSH.')
        p=self.p
        if p.get('experimental_adapter'):
            from model_adapters import MODELS as EXP,detect,identity as exp_identity
            key=p['experimental_adapter'];require(key in EXP,'Неизвестная экспериментальная модель.')
            compatible=self.read('/proc/device-tree/compatible').decode(errors='replace')
            detected=detect(compatible)
            require(not detected or detected==key,'Фактическая платформа не совпала с выбранной моделью.')
            cmd=self.read('/proc/cmdline').decode();device_id=exp_identity(cmd,key)
            require(device_id and (not p.get('device_id') or device_id==p['device_id']),'IP принадлежит другой колонке. Операция остановлена.')
            actual=self.read(Q+'/version_full').decode().strip();version(actual)
            return {'device_id':device_id,'platform':key,'model':EXP[key]['name'],'firmware':actual,'host':p['host'],'bridge':self.run('if test -f /data/opt/quasar-bridge/app/VERSION; then cat /data/opt/quasar-bridge/app/VERSION; fi').decode().strip()}
        cmd=self.run('cat /proc/cmdline').decode();m=re.search(r'(?:^|\s)androidboot\.deviceid=([^\s]+)',cmd);require(m and re.fullmatch(r'[A-Za-z0-9_-]{4,80}',m[1]),'Не удалось прочитать безопасный идентификатор устройства.')
        compatible=self.read('/proc/device-tree/compatible').decode(errors='replace')
        platform='yandexmini_2' if ('mini2' in compatible or 'mini-2' in compatible) else 'yandexmidi' if 'yandex,station-midi' in compatible and 'cucumber' not in compatible else None
        # Some Mini 2 device trees use yandex,station-mini2.
        require(platform in MODELS,'Модель не входит в проверенный список прошивки мастером.')
        actual=self.read(Q+'/version_full').decode().strip();version(actual)
        expected=self.p.get('device_id');require(not expected or expected==m[1],'IP принадлежит другой колонке. Операция остановлена.')
        return {'device_id':m[1],'platform':platform,'model':MODELS[platform]['name'],'firmware':actual,'host':self.p['host'],'bridge':self.run('if test -f /data/opt/quasar-bridge/app/VERSION; then cat /data/opt/quasar-bridge/app/VERSION; fi').decode().strip()}

class ADB:
    def __init__(self,exe,host):
        from phone_transport import endpoint
        self.exe=str(exe);host=validate_host(host);target=endpoint(host,'adb');self.serial=('127.0.0.1:'+str(target[1])) if target else host+':5555';self.diagnostics_path=None;self.diagnostics=[]
    def note(self,record):
        self.diagnostics.append({'time':time.time(),**record})
        if self.diagnostics_path:save(self.diagnostics_path,{'serial':self.serial,'events':self.diagnostics[-30:]})
    @staticmethod
    def diagnostic(args,code,stderr):
        command=args[-1] if len(args)>3 and args[2]=='shell' else ''
        step='подключение' if args[0]=='connect' else 'проверка Root' if command=='id -u' else 'проверка идентификатора' if command=='cat /proc/cmdline' else 'передача файла' if 'push' in args else 'команда устройства'
        text=stderr.decode(errors='replace') if isinstance(stderr,bytes) else str(stderr or '')
        lower=text.lower();retryable=True
        if 'unauthorized' in lower or 'authentication' in lower:reason='авторизация ADB не подтверждена';retryable=False
        elif 'offline' in lower:reason='устройство offline'
        elif 'not found' in lower or 'no devices' in lower:reason='подключённое устройство не найдено'
        elif 'closed' in lower or 'reset' in lower or 'protocol fault' in lower:reason='соединение прервано'
        elif 'refused' in lower or 'cannot connect' in lower or 'failed to connect' in lower:reason='не удалось подключиться к устройству'
        elif code is None:reason='время ожидания истекло'
        else:reason='команда завершилась с ошибкой; подробности сохранены в диагностике задания'
        # Only handshake and the fixed UID probe can have textual stderr stored.
        # Other shell commands may contain private data; retain only its digest.
        safe=step in ['подключение','проверка Root']
        redacted=re.sub(r'(?i)\b(Bearer|OAuth)\s+[^\s,"\'}]+',r'\1 <скрыто>',text)
        redacted=re.sub(r'(?i)((?:access_token|refresh_token|password|secret|authorization)["\']?\s*[:=]\s*["\']?)[^\s,"\';}]+',r'\1<скрыто>',redacted)[:1000] if safe else ''
        record={'step':step,'exit_code':code,'reason':reason,'stderr':redacted,'stderr_sha256':hashlib.sha256(text.encode()).hexdigest()}
        return ADBError(step,code,reason,retryable,record)
    def call(self,*args,timeout=35):
        try:
            with ADB_LOCK:r=subprocess.run([self.exe,'-P','15046',*args],capture_output=True,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        except subprocess.TimeoutExpired:
            error=self.diagnostic(args,None,'');self.note(error.diagnostic);raise error from None
        except OSError as cause:
            error=ADBError('запуск ADB',getattr(cause,'winerror',None) or getattr(cause,'errno',None),'проверьте установленный Platform-Tools и путь к adb.exe',False,{'step':'запуск ADB','error_type':type(cause).__name__})
            self.note(error.diagnostic);raise error from None
        if r.returncode:
            error=self.diagnostic(args,r.returncode,r.stderr);self.note(error.diagnostic);raise error
        return r.stdout
    def connect(self):
        # A healthy existing transport needs no reconnect. Retry only this read-only
        # preflight, never arbitrary shell commands, pushes, scripts or reboots.
        for attempt in range(3):
            try:
                if attempt:self.call('connect',self.serial,timeout=12)
                require(self.shell('id -u',timeout=12).strip()==b'0','Резервный root ADB недоступен: прошивка запрещена.')
                self.note({'step':'проверка Root','result':'uid=0','attempt':attempt+1});return
            except ADBError as error:
                if not error.retryable or attempt==2:raise
                time.sleep(.5*(attempt+1))
    def shell(self,command,timeout=35):
        # Old station adbd may report shell exit status unreliably: verify effects explicitly.
        return self.call('-s',self.serial,'shell',command,timeout=timeout).replace(b'\r',b'')
    def put(self,local,remote):
        self.call('-s',self.serial,'push',str(local),remote,timeout=120)
        require(self.shell('sha256sum '+shlex.quote(remote)).decode().split()[0]==sha(local),'ADB передал файл с неверным хешем.')

def mdns_record(host,service_name,properties):
    def decoded(value):return value.decode(errors='replace') if isinstance(value,bytes) else str(value)
    props={re.sub(r'[_-]','',decoded(k).lower()):decoded(v) for k,v in properties.items() if v is not None}
    model=props.get('modelid') or props.get('model','');match=re.fullmatch(r'YNDX[-_ ]?(\d{4,6})',model,re.I)
    identity=props.get('deviceid','');identity=identity if re.fullmatch(r'[A-Za-z0-9_-]{4,80}',identity) else ''
    return {'host':validate_host(host),'name':props.get('name') or props.get('friendlyname') or service_name.removesuffix('._yandexio._tcp.local.'),'device_id':identity,'platform':props.get('platform','').lower(),'firmware':props.get('version') or props.get('softwareversion') or props.get('firmwareversion') or '', 'model_id':'YNDX-'+match[1] if match else '', 'source':'mDNS'}


def discover_mdns(seconds=5):
    from zeroconf import Zeroconf,ServiceBrowser,ServiceListener
    found={};lock=threading.Lock()
    class Listener(ServiceListener):
        def add_service(self,z,t,n):
            info=z.get_service_info(t,n,timeout=1500)
            if not info:return
            for ip in info.parsed_addresses():
                try:validate_host(ip)
                except WizardError:continue
                with lock:found[ip]=mdns_record(ip,n,info.properties)
        def update_service(self,*args):self.add_service(*args)
        def remove_service(self,*args):pass
    z=Zeroconf();browser=ServiceBrowser(z,'_yandexio._tcp.local.',Listener())
    try:time.sleep(seconds)
    finally:browser.cancel();z.close()
    return list(found.values())
def scan_subnet(cidr):
    net=ipaddress.ip_network(cidr,strict=False);require(net.version==4 and net.num_addresses<=256,'Для адресного поиска укажите подсеть /24 или меньше.')
    for ip in net.hosts():validate_host(str(ip))
    def probe(ip):
        for port in (1961,2222,5555):
            try:
                with socket.create_connection((str(ip),port),timeout=.3):return {'host':str(ip),'name':'Кандидат: нужна идентификация','source':f'TCP {port}'}
            except OSError:pass
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:return [r for r in pool.map(probe,net.hosts()) if r]

class Coordinator:
    def __init__(self,private,emit=None,configuration=None):
        self.root=Path(private);self.root.mkdir(parents=True,exist_ok=True);self.emit=emit or (lambda *a:None)
        self.configuration=configuration;self.profiles=configuration.data['profiles'] if configuration else {};self.lock=threading.RLock();self.busy=False
        p=self.root/'profiles.json'
        if p.exists() and not configuration:self.profiles=json.loads(p.read_text(encoding='utf-8'))
        self.devices={};self.jobs={}
        for f in (self.root/'jobs').glob('*/job.json') if (self.root/'jobs').exists() else []:
            job=json.loads(f.read_text(encoding='utf-8'));self.jobs[job['id']]=job
    def profile(self,data):
        host=validate_host(data['host']);p={k:str(data.get(k,'')) for k in ['name','host','key','known_hosts','alias','device_id','model_id']};p['port']=int(data.get('port',2222));p['username']=str(data.get('username') or 'root')
        from model_adapters import MODELS as EXPERIMENTAL
        adapter=data.get('experimental_adapter','');require(not adapter or adapter in EXPERIMENTAL,'Неизвестная экспериментальная модель.')
        p.update(experimental_adapter=adapter,experimental_consent=data.get('experimental_consent') is True)
        require(1<=p['port']<=65535,'Неверный SSH-порт.');require(len(p['name'])<=100,'Слишком длинное имя.')
        if self.profiles.get(host,{}).get('wifi_mac'):p['wifi_mac']=self.profiles[host]['wifi_mac']
        self.profiles[host]=p;self.persist_profiles();return p
    def persist_profiles(self):
        if self.configuration:self.configuration.data['profiles']=self.profiles;self.configuration.write()
        else:save(self.root/'profiles.json',self.profiles)
    def adopt_profile(self,host,device_id='',mac=''):
        """Move a known station's connection settings to its new address after a subnet change."""
        matches=[h for h,p in list(self.profiles.items()) if h!=host and ((device_id and p.get('device_id')==device_id) or (mac and p.get('wifi_mac')==mac))]
        if not matches:return False
        target=dict(self.profiles.get(host,{}))
        if not target:target={'host':host,'name':host,'device_id':'','port':2222,'username':'root','key':'','known_hosts':'','alias':''}
        for old in matches:
            source=self.profiles[old]
            for key in ['device_id','model_id','wifi_mac','experimental_adapter','experimental_consent']:
                if not target.get(key) and source.get(key):target[key]=source[key]
            if source.get('name') and target.get('name') in ('',host):target['name']=source['name']
            if source.get('alias') and not target.get('alias'):
                for key in ['alias','key','known_hosts','port','username']:target[key]=source.get(key,target.get(key,''))
        for old in matches:
            self.profiles.pop(old,None);self.devices.pop(old,None)
        target['host']=host;self.profiles[host]=target
        for job in self.jobs.values():
            if job.get('host') in matches:
                job['host']=host
                path=self.root/'jobs'/job['id']/'job.json'
                if path.exists():save(path,job)
        self.persist_profiles();return True
    def inspect(self,host):
        require(host in self.profiles,'Сначала сохраните параметры подключения.')
        with Device(self.profiles[host]) as d:
            identity=d.identity();uid=d.run('id -u').strip()
        previous=self.devices.get(host,{})
        same=all(previous.get(k)==identity.get(k) for k in ['device_id','firmware','bridge'])
        info={**(previous if same else {}),**identity,'root':uid==b'0' if uid.isdigit() else None,'ssh_connected':True,'access':'ssh','identity_checked_at':time.time()}
        if not same:info.update(programs_verified=False,programs=[],additional_programs=[])
        if 'diagnostic_notes' in info:info['diagnostic_notes']=[n for n in info['diagnostic_notes'] if not n.startswith('Нет подтверждённого SSH-доступа.')]
        self.profiles[host].update(device_id=info['device_id']);self.persist_profiles()
        info['name']=self.profiles[host].get('name') or info['model'];self.attach_cache(info);self.devices[host]=info;return info
    def attach_cache(self,info):
        saved=self.root/'offers'/(info['device_id']+'.json')
        if not saved.exists():return
        offer=json.loads(saved.read_text(encoding='utf-8'))
        if offer['identity']['firmware']!=info['firmware']:return
        data=offer['offer'];info['update']={k:v for k,v in data.items() if k not in ['downloadUrl','fallbackUrl','fallbackIp']}
        info.pop('download',None)
        if data.get('hasUpdate'):
            path=self.root/'downloads'/info['platform']/(data['version']+'.swu');proof=path.with_suffix('.json')
            if path.exists() and proof.exists():
                record=json.loads(proof.read_text(encoding='utf-8'))
                if sha(path)==record.get('sha256'):info['download']=record
    def check_update(self,host):
        info=self.inspect(host)
        query=urllib.parse.urlencode({'device_id':info['device_id'],'platform':info['platform'],'version':info['firmware']})
        with open_official('https://quasar.yandex.net/check_updates?'+query) as r:data=json.load(r)
        require(isinstance(data,dict) and isinstance(data.get('hasUpdate'),bool),'Неизвестный ответ сервера обновлений.')
        if data['hasUpdate']:
            require(version(data['version'])>version(info['firmware']),'Сервер предложил не более новую версию. Установка заблокирована.')
            official_url(data['downloadUrl']);require('crc32' in data,'Нет контрольной суммы OTA.')
            # Bind the signed package offer to the actual model and full offered version.
            decoded=urllib.parse.unquote(urllib.parse.urlsplit(data['downloadUrl']).path)
            require('/'+info['platform']+'/' in decoded and data['version'] in decoded,'Ссылка не соответствует модели или версии.')
        save(self.root/'offers'/(info['device_id']+'.json'),{'identity':info,'offer':data,'checked':time.time()})
        self.attach_cache(info);return info
    def offer(self,host):
        info=self.devices.get(host) or self.inspect(host);path=self.root/'offers'/(info['device_id']+'.json')
        require(path.exists(),'Сначала проверьте наличие обновления.');offer=json.loads(path.read_text(encoding='utf-8'))
        require(offer['identity']['firmware']==info['firmware'] and offer['offer'].get('hasUpdate'),'Нет актуального предложения для этой версии.')
        return offer
    def check_adb(self,host,adb_path):
        """Read-only update preflight, independent of an OTA installation."""
        info=self.inspect(host);folder=self.root/'diagnostics'/('adb-'+uuid.uuid4().hex)
        require(info.get('root') is True,'Для обновления нужен SSH с правами Root. Прошивка не запускалась.')
        adb=ADB(adb_path,host);adb.diagnostics_path=folder/'adb-diagnostics.PRIVATE.json'
        adb.connect();self.assert_adb_identity(adb,info)
        require(adb.shell('cat '+Q+'/version_full').decode().strip()==info['firmware'],'ADB и SSH показывают разные версии. Обновление не запускалось.')
        require(adb.shell('fw_printenv -n boot_to_recovery').strip()==b'0','Станция ещё находится в recovery. Дождитесь загрузки.')
        return {'device_id':info['device_id'],'firmware':info['firmware'],'root_adb':True,'ssh':True}
    def download(self,host):
        offer=self.offer(host);info=offer['identity'];data=offer['offer'];dest=self.root/'downloads'/info['platform']/(data['version']+'.swu');dest.parent.mkdir(parents=True,exist_ok=True)
        part=dest.with_suffix('.part');received=0;limit=MODELS[info['platform']]['max_size'] if info['platform'] in MODELS else EXPERIMENTAL_FULL_CYCLE_MAX
        try:
            with open_official(data['downloadUrl']) as r,part.open('wb') as f:
                total=int(r.headers.get('Content-Length','0'));require(not total or total<=limit,'OTA слишком большой.')
                while chunk:=r.read(1024*512):
                    received+=len(chunk);require(received<=limit,'OTA превысил допустимый размер.');f.write(chunk);self.emit('download',{'host':host,'received':received,'total':total})
                require(not total or received==total,'OTA скачан не полностью.')
            proof=verify_package(part,info['platform'],data['crc32']);os.replace(part,dest);save(dest.with_suffix('.json'),proof)
            self.devices[host]['download']=proof;return proof
        finally:
            if part.exists():part.unlink()
    def record(self,job,phase,message):
        job['phase']=phase;job['message']=message;job['updated']=time.time();save(self.root/'jobs'/job['id']/'job.json',job)
        with (self.root/'jobs'/job['id']/'events.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps({'time':job['updated'],'phase':phase,'message':message},ensure_ascii=False)+'\n')
        self.jobs[job['id']]=job;self.emit('job',job)
    def jobdir(self,job):return self.root/'jobs'/job['id']
    def storage(self,host):
        info=self.inspect(host);candidates=[]
        with Device(self.profiles[host]) as d:
            require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0','Очистка запрещена во время recovery.')
            paths=d.run("find /data/opt/quasar-bridge /data/opt/alice-expert/wizard-backups -maxdepth 5 -type f 2>/dev/null; true").decode().splitlines()
            for path in paths:
                if not archival_binary(path):continue
                try:
                    raw=d.run(unused_binary_check(path)+'sha256sum '+shlex.quote(path)+'; wc -c < '+shlex.quote(path)).decode().splitlines()
                    candidates.append({'path':path,'sha256':raw[0].split()[0],'bytes':int(raw[1].strip())})
                except WizardError:continue
            result={'free_bytes':free_bytes(d),'reserve_bytes':SPACE_RESERVE,'candidates':candidates,'archive_bytes':sum(x['bytes'] for x in candidates)}
        self.devices[host]['storage']=result;return result
    def archive_space(self,host):
        require(not any(j.get('host')==host and j.get('phase') in ['installing','waiting','recovering','interrupted','verify_failed','error'] for j in self.jobs.values()),'Сначала завершите восстановление текущего задания; перенос файлов пока запрещён.')
        plan=self.storage(host);info=self.devices[host]
        folder=self.root/'space-archives'/info['device_id']/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);folder.mkdir(parents=True)
        manifest={'host':host,'device_id':info['device_id'],'firmware':info['firmware'],'before_free_bytes':plan['free_bytes'],'files':[]}
        save(folder/'manifest.json',manifest)
        with Device(self.profiles[host]) as d:
            require(d.identity()['device_id']==info['device_id'],'Идентичность устройства изменилась.')
            for i,item in enumerate(plan['candidates']):
                path=item['path'];require(archival_binary(path),'Путь не относится к архивным бинарникам.')
                d.run(unused_binary_check(path))
                local=folder/(str(i)+'-'+item['sha256']+'.bin');local.write_bytes(d.read(path))
                require(local.stat().st_size==item['bytes'] and sha(local)==item['sha256'],'Копия архивного бинарника не совпала; файл на колонке оставлен.')
                entry={**item,'local_file':local.name,'removed':False};manifest['files'].append(entry);save(folder/'manifest.json',manifest)
                # Recheck inode use and content immediately before removing only this known copy.
                command=unused_binary_check(path)+f'test "$(sha256sum {shlex.quote(path)} | cut -d " " -f1)" = {item["sha256"]} || exit 1\nrm -f '+shlex.quote(path)
                d.run(command);entry['removed']=True;save(folder/'manifest.json',manifest)
            d.run('sync');manifest['after_free_bytes']=free_bytes(d);save(folder/'manifest.json',manifest)
        result=self.storage(host);result['archive_directory']=str(folder);return result
    def assert_update_idle(self,host):
        require(not any(j.get('host')==host and j.get('bridge_parking',{}).get('state') in ['parking','parked','restoring','returned'] for j in self.jobs.values()),'Сначала верните временно перенесённый Bridge из существующего задания.')
        require(not any(j.get('host')==host and j.get('phase') in ['installing','waiting','recovering','interrupted','verify_failed','error'] for j in self.jobs.values()),'Сначала завершите текущее обновление или восстановление этой колонки.')
    def snapshot(self,host,adb_path):
        self.assert_update_idle(host)
        info=self.inspect(host);offer=self.offer(host);p=self.profiles[host];experimental=bool(p.get('experimental_adapter'));folder=self.root/'jobs'/uuid.uuid4().hex;folder.mkdir(parents=True)
        job={'id':folder.name,'host':host,'device_id':info['device_id'],'platform':info['platform'],'before':info['firmware'],'target':offer['offer']['version'],'adb':str(adb_path),'created':time.time(),'experimental':experimental}
        self.record(job,'preparing','Проверка root ADB и резервное копирование')
        try:
            adb=ADB(adb_path,host);adb.diagnostics_path=folder/'adb-diagnostics.PRIVATE.json';adb.connect();self.assert_adb_identity(adb,job)
            with Device(p) as d:
                require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0','Устройство уже находится в процессе recovery.')
                paths={'ssh.init':'/etc/init.d/S99zdropbear','bridge.init':'/etc/init.d/S96quasar-bridge','authorized_keys':'/root/.ssh/authorized_keys','quasar.before.cfg':Q+'/quasar.cfg','launch.before.json':Q+'/launch.json','ota.blocked.pub':Q+'/ota_script.pub','bridge.config.json':'/data/opt/quasar-bridge/config.json','bridge.env':'/data/opt/quasar-bridge/runtime.env'}
                job['bridge_present']=bool(info.get('bridge'));optional={'bridge.init','bridge.config.json','bridge.env'}
                for name,path in paths.items():
                    if name in optional and not job['bridge_present']:continue
                    if name=='bridge.env' and not d.run('if test -f '+shlex.quote(path)+'; then echo yes; fi').strip():continue
                    (folder/name).write_bytes(d.read(path))
                old_cfg=json.loads((folder/'quasar.before.cfg').read_bytes());job['voice_bridge_active']=old_cfg.get('aliced',{}).get('uniProxyUrl')=='ws://127.0.0.1:8443/uni.ws'
                job['verify_providers']=['yandex'] if job['voice_bridge_active'] else []
                provider_files=[]
                for provider,path in [('chatgpt','data/opt/quasar-bridge/chatgpt-auth.json'),('expert','data/opt/alice-expert/auth.json')]:
                    if d.run('if test -f /'+path+'; then echo yes; fi').strip():
                        provider_files.append(path)
                        if job['voice_bridge_active']:job['verify_providers'].append(provider)
                api_path='data/opt/quasar-bridge/api-providers.json'
                if d.run('if test -f /'+api_path+'; then echo yes; fi').strip():
                    raw=d.read('/'+api_path);api_auth=json.loads(raw);require(isinstance(api_auth,dict),'Повреждён файл авторизации дополнительных помощников.')
                    provider_files.append(api_path);job['api_auth_sha256']=hashlib.sha256(raw).hexdigest()
                    if job['voice_bridge_active']:
                        job['verify_providers'] += [name for name in ['deepseek','gemini'] if isinstance(api_auth.get(name),dict) and any(api_auth[name].get(k) for k in ['api_key','account_token','refresh_token'])]
                (folder/'apply.blocked.sh').write_bytes(d.read('/usr/bin/apply_packed_ota'))
                (folder/'device.blocked.sh').write_bytes(d.read(Q+'/device_ota_update.sh'))
                if d.run('if test -f /etc/init.d/S95amneziawg-chatgpt; then echo present; fi').strip():
                    (folder/'amnezia.init').write_bytes(d.read('/etc/init.d/S95amneziawg-chatgpt'))
                require((experimental or b'exit 1' in d.read('/usr/bin/apply_packed_ota')) and b'exit 1' in d.read(Q+'/device_ota_update.sh'),'Исходное состояние должно иметь отключённое OTA.')
                require(b'--updatesd' not in d.read(Q+'/launch.json'),'Штатное автоматическое OTA должно быть отключено.')
                if job['voice_bridge_active']:restore_endpoint((folder/'quasar.before.cfg').read_bytes(),(folder/'quasar.before.cfg').read_bytes())
                # Locate the original applier for this installation without enabling updatesd.
                candidates=d.run("find /data/opt -maxdepth 5 -type f -name '*apply_packed_ota*' 2>/dev/null").decode().splitlines()
                if experimental:candidates.append('/usr/bin/apply_packed_ota')
                originals=[]
                for c in candidates:
                    if not (c.startswith('/data/opt/') or (experimental and c=='/usr/bin/apply_packed_ota')) or not re.fullmatch(r'[a-zA-Z0-9_./-]+',c):continue
                    raw=d.read(c)
                    if b'fw_setenv boot_to_recovery 1' in raw and b'OTA_FILE_NAME="yandex_io_ota.swu"' in raw:originals.append(raw)
                require(originals and len({hashlib.sha256(x).hexdigest() for x in originals})==1,'Нет однозначно определённого исходного apply_packed_ota. Укажите/восстановите оригиналы своей прошивки.')
                (folder/'apply.native.sh').write_bytes(originals[0])
                # Stream private TAR directly to PC, never through a Windows text redirect.
                _,out,err=d.client.exec_command("tar -cf - --exclude '*.log' --exclude '*.log.*' --exclude '*.pid' --exclude '*.lock' --exclude 'data/opt/pc-ota-*/update.swu' --exclude 'data/opt/pc-ota-*/update.swu.partial' -C / data/opt root/.ssh etc/init.d system/vendor/quasar/quasar.cfg system/vendor/quasar/launch.json system/vendor/quasar/version_full system/vendor/quasar/device_ota_update.sh system/vendor/quasar/ota_script.pub usr/bin/apply_packed_ota",timeout=300)
                with (folder/'backup.PRIVATE.tar').open('wb') as f:
                    while b:=out.read(1024*1024):f.write(b)
                stderr=err.read();require(out.channel.recv_exit_status()==0,'Резервная копия TAR не завершена.')
                with tarfile.open(folder/'backup.PRIVATE.tar','r:') as tf:
                    names=set(tf.getnames());required={'root/.ssh/authorized_keys','data/opt/etc/dropbear/hk_ed25519',*provider_files}
                    if job['bridge_present']:required.add('data/opt/quasar-bridge/app/bin/quasar-bridge')
                    require(required<=names,'В копии отсутствуют приложения, авторизации или SSH host key.')
                    # Read every regular member, not merely the TAR index.
                    for member in tf:
                        if member.isfile():
                            f=tf.extractfile(member)
                            while f.read(1024*1024):pass
                job['backup_sha256']=sha(folder/'backup.PRIVATE.tar');job['bridge_sha256']=d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0] if job['bridge_present'] else None
                from native_ota import capture_bundle
                job['native_ready']=capture_bundle(self,d,job)
                self.record(job,'prepared','Резервная копия проверена. Можно установить выбранную прошивку.')
            return job
        except Exception:
            self.record(job,'prepare_failed','Подготовка не пройдена. Прошивка не запускалась.');raise
    @staticmethod
    def assert_adb_identity(adb,job):
        cmd=adb.shell('cat /proc/cmdline').decode();require(re.search(r'(?:^|\s)androidboot\.deviceid='+re.escape(job['device_id'])+r'(?:\s|$)',cmd),'ADB подключён к другому устройству.')
    def install(self,job_id,confirmation,park_bridge=False):
        require(isinstance(park_bridge,bool),'Неверная настройка переноса Bridge.')
        require(job_id in self.jobs,'Неизвестное задание.');job=self.jobs[job_id];require(job['phase'] in ['prepared','upload_failed','native_failed'],'Сначала подготовьте резервную копию.')
        require(confirmation==job['target'],'Для установки введите полную предлагаемую версию.')
        from bridge_parking import park_if_needed,pending,return_before_apply
        require(not pending(job),'Сначала верните временно перенесённый Bridge или продолжите это задание.')
        folder=self.jobdir(job);p=self.profiles[job['host']];require(sha(folder/'backup.PRIVATE.tar')==job['backup_sha256'],'Повреждена резервная копия.')
        path=self.root/'downloads'/job['platform']/(job['target']+'.swu');require(path.exists(),'Сначала скачайте прошивку.')
        offer=self.offer(job['host']);require(offer['offer']['version']==job['target'],'Предложение изменилось; подготовьте новое задание.')
        proof=verify_package(path,job['platform'],offer['offer']['crc32']);job['package_sha256']=proof['sha256']
        adb=ADB(job['adb'],job['host']);adb.connect();self.assert_adb_identity(adb,job)
        job['method']='pc-file';self.record(job,'uploading','Передача проверенного OTA на колонку')
        remote='/data/opt/pc-ota-'+job['id']
        try:
            with Device(p) as d:
                require(d.identity()['firmware']==job['before'],'Версия устройства изменилась после резервирования.')
                if job.get('bridge_present',True):require(d.read('/data/opt/quasar-bridge/config.json')==(folder/'bridge.config.json').read_bytes(),'Настройки изменились после резервирования; подготовьте новое задание.')
                d.run('umask 077; mkdir -p '+remote)
                park_if_needed(self,job,d,proof['bytes'],park_bridge)
                d.put_firmware(path,remote+'/update.swu',lambda received,total,free:self.emit('upload',{'host':job['host'],'received':received,'total':total,'free':free}))
                d.put(folder/'apply.native.sh',remote+'/apply.native.sh')
                script=f'''set -eu
test "$(fw_printenv -n boot_to_recovery)" = 0
test "$(cat {Q}/version_full)" = {shlex.quote(job['before'])}
sh -n {remote}/apply.native.sh
trap 'sync; mount -o remount,ro / || true' EXIT
mount -o remount,rw /
cp {remote}/apply.native.sh /usr/bin/apply_packed_ota
chmod 755 /usr/bin/apply_packed_ota
sync
mount -o remount,ro /
cd {Q}
export PATH={Q}:/usr/sbin:/usr/bin:/sbin:/bin
killall quasar_launcher2 || true
sleep 5
killall -9 maind || true
echo 3 > /proc/sys/vm/drop_caches
echo 1 > /proc/sys/vm/compact_memory
apply_packed_ota {remote}/update.swu /bkupgrade/ota
'''
                (folder/'apply.sh').write_text(script,encoding='utf-8',newline='\n');d.put(folder/'apply.sh',remote+'/apply.sh')
                job['remote_stage']=remote;self.record(job,'installing','Применяется штатный подписанный OTA. Не выключайте питание и ПК.')
                # Persist intent before starting. On PC restart, resume monitoring, never reapply.
                d.client.exec_command('nohup sh '+remote+'/apply.sh > '+remote+'/apply.log 2>&1 < /dev/null &')
            self.resume(job_id)
        except Exception:
            if job['phase']=='uploading':
                self.record(job,'upload_failed','Передача не завершена; установка не запускалась.')
                if pending(job):
                    try:return_before_apply(self,job,remove_upload=True)
                    except Exception:self.record(job,'interrupted','Передача не началась, но возврат Bridge требует проверки. Копия на ПК сохранена.')
            raise
    def install_native(self,job_id,confirmation,park_bridge=False):
        from native_ota import start
        return start(self,job_id,confirmation,park_bridge=park_bridge)
    def resume(self,job_id):
        job=self.jobs[job_id];require(job['phase'] in ['installing','waiting','recovering','verify_failed','interrupted','error'],'Это задание не ожидает восстановления.')
        if job['phase']=='verify_failed' and job.get('recovery_stage'):
            self.finish_verification(job);return
        if job.get('method')=='native-ota':
            from native_ota import monitor
            return monitor(self,job_id)
        self.record(job,'waiting','Ожидание загрузки новой системы; поиск root ADB')
        deadline=time.time()+20*60;adb=ADB(job['adb'],job['host'])
        while time.time()<deadline:
            ready=False
            try:
                adb.connect();self.assert_adb_identity(adb,job);actual=adb.shell('cat '+Q+'/version_full').decode().strip()
                if actual==job['target'] and adb.shell('fw_printenv -n boot_to_recovery').strip()==b'0':
                    ready=True
            except (WizardError,subprocess.TimeoutExpired,OSError):pass
            if ready:
                self.recover(job,adb);return
            time.sleep(5)
        self.record(job,'interrupted','Новая система не подтверждена за 20 минут. Проверьте питание/IP; можно продолжить восстановление.')
        raise WizardError('Ожидание завершилось. Повторная прошивка не запускается. Проверьте IP и root ADB.')
    def recover(self,job,adb):
        self.record(job,'recovering','Сохранение новой системы и восстановление модификаций')
        folder=self.jobdir(job);fresh=folder/'native-new';fresh.mkdir(exist_ok=True)
        sources={'launch.json':Q+'/launch.json','quasar.cfg':Q+'/quasar.cfg','device_ota_update.sh':Q+'/device_ota_update.sh','ota_script.pub':Q+'/ota_script.pub','apply_packed_ota':'/usr/bin/apply_packed_ota','version_full':Q+'/version_full'}
        # Never overwrite originals on a resumed recovery after modifications were already written.
        for name,source in sources.items():
            if not (fresh/name).exists():
                data=adb.shell('cat '+source);require(data,'Не прочитан файл новой системы.');(fresh/name).write_bytes(data)
        require(json.loads((fresh/'quasar.cfg').read_bytes())['common']['softwareVersion']==job['target'],'Новый системный конфиг не соответствует целевой прошивке.')
        bridge_present=job.get('bridge_present',True)
        uploads={'launch.disabled.json':disable_launch((fresh/'launch.json').read_bytes()),'quasar.bridge.cfg':restore_endpoint((fresh/'quasar.cfg').read_bytes(),(folder/'quasar.before.cfg').read_bytes()) if job.get('voice_bridge_active',True) else (fresh/'quasar.cfg').read_bytes(),'ota.stub.sh':b'#!/bin/sh\nexit 1\n'}
        stage=job.get('remote_stage','/data/opt/pc-ota-'+job['id'])+'/recovery'
        adb.shell('umask 077; mkdir -p '+stage+'; chmod 700 '+stage)
        for name,data in uploads.items():(folder/name).write_bytes(data)
        names=['ssh.init','authorized_keys','ota.blocked.pub',*uploads]
        if bridge_present:names.append('bridge.init')
        if (folder/'amnezia.init').exists():names.append('amnezia.init')
        for name in names:adb.put(folder/name,stage+'/'+name)
        for name in sources:adb.put(fresh/name,stage+'/native-'+name)
        script=f'''set -eu
test "$(fw_printenv -n boot_to_recovery)" = 0
sh -n {stage}/ssh.init
{('sh -n '+stage+'/bridge.init') if bridge_present else ''}
trap 'sync; mount -o remount,ro / || true' EXIT
mount -o remount,rw /
mkdir -p /root/.ssh
chmod 700 /root/.ssh
cat {stage}/authorized_keys >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
cp {stage}/ssh.init /etc/init.d/S99zdropbear
chmod 755 /etc/init.d/S99zdropbear
{('cp '+stage+'/bridge.init /etc/init.d/S96quasar-bridge; chmod 755 /etc/init.d/S96quasar-bridge') if bridge_present else ''}
{('cp '+stage+'/amnezia.init /etc/init.d/S95amneziawg-chatgpt; chmod 755 /etc/init.d/S95amneziawg-chatgpt') if (folder/'amnezia.init').exists() else ''}
cp {stage}/quasar.bridge.cfg {Q}/quasar.cfg
cp {stage}/launch.disabled.json {Q}/launch.json
cp {stage}/ota.blocked.pub {Q}/ota_script.pub
cp {stage}/ota.stub.sh {Q}/device_ota_update.sh
cp {stage}/ota.stub.sh /usr/bin/apply_packed_ota
chmod 644 {Q}/quasar.cfg {Q}/launch.json {Q}/ota_script.pub
chmod 755 {Q}/device_ota_update.sh /usr/bin/apply_packed_ota
sync
mount -o remount,ro / || true
sh /etc/init.d/S99zdropbear start
echo RECOVERY_WRITTEN
'''
        (folder/'recover.sh').write_text(script,encoding='utf-8',newline='\n');adb.put(folder/'recover.sh',stage+'/recover.sh')
        require(b'RECOVERY_WRITTEN' in adb.shell('sh '+stage+'/recover.sh',timeout=60),'Восстановление не подтверждено. Продолжите это же задание.')
        from bridge_parking import restore as restore_bridge
        restore_bridge(self,job,adb,adb=True,start=False)
        job['recovery_stage']=stage;job['phase']='recovering';save(folder/'job.json',job)
        adb.shell('sync; reboot',timeout=15)
        self.record(job,'recovering','Контрольная перезагрузка после восстановления')
        time.sleep(15)
        self.finish_verification(job)
    def finish_verification(self,job):
        """Confirm the restored system and Bridge; a failed assistant answer is a warning, not lost recovery."""
        folder=self.jobdir(job);bridge_present=job.get('bridge_present',True);boot_ready=False
        for _ in range(30):
            try:
                with Device(self.profiles[job['host']]) as d:
                    info=d.identity();require(info['firmware']==job['target'],'После восстановления загружена другая версия.')
                    state=d.run(('sh /data/opt/quasar-bridge/app/control.sh status; ' if bridge_present else '')+'mount | head -n1').decode()
                    require((not bridge_present or 'Bridge healthy' in state) and '(ro,' in state,'Bridge или режим rootfs не подтверждены.')
                    require(b'--updatesd' not in d.read(Q+'/launch.json'),'updatesd остался включённым.')
                    if not bridge_present:
                        processes=d.run('ps w').decode();require('quasar_launcher2' in processes and '/maind' in processes,'Штатные службы Алисы не запущены.')
                    if bridge_present:
                        require(d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==job['bridge_sha256'],'Изменился рабочий бинарник Bridge.')
                        require(d.read('/data/opt/quasar-bridge/config.json')==(folder/'bridge.config.json').read_bytes(),'Изменились настройки Bridge.')
                        if job.get('api_auth_sha256'):require(hashlib.sha256(d.read('/data/opt/quasar-bridge/api-providers.json')).hexdigest()==job['api_auth_sha256'],'Изменилась авторизация дополнительных помощников. Проверьте резервную копию.')
                    self.devices[job['host']]=info
                    boot_ready=True;break
            except (OSError,paramiko.SSHException,WizardError):time.sleep(3)
        if not boot_ready:
            self.record(job,'verify_failed','Восстановление записано, но контрольные проверки не прошли. Продолжите это задание; не прошивайте повторно.')
            raise WizardError('Не все проверки завершены успешно. Сохранены резервные копии и состояние задания.')
        checks=[];failures=[]
        if bridge_present:
            try:
                with Device(self.profiles[job['host']]) as d:
                    checks,failures=self.verify_providers(d,job.get('verify_providers') if 'verify_providers' in job else None)
            except Exception:
                self.record(job,'verify_failed','SSH и Bridge работают; не удалось выполнить контрольные запросы к помощникам. Повторная установка не нужна.')
                raise WizardError('Не удалось выполнить контрольные запросы к помощникам. Проверьте авторизацию и сеть; прошивка повторно не запускается.')
        job['checks']=checks;job['checks_failed']=failures
        if job.get('bridge_parking',{}).get('state')=='returned':job['bridge_parking']['state']='restored'
        if failures:
            self.record(job,'complete','Прошивка установлена, SSH, Bridge и программы восстановлены. Не подтверждены контрольные ответы: '+', '.join(f['provider'] for f in failures)+'. Проверьте вход, подписку и голос отдельно.')
        else:
            self.record(job,'complete','Прошивка установлена, SSH и установленные модификации восстановлены. OTA выключено. Голос проверьте отдельно.')
        return job
    def verify_providers(self,d,providers=None):
        transport=d.client.get_transport();results=[];failures=[];crlf=bytes([13,10])
        for provider,text,want in [('chatgpt','спроси у чата, сколько будет два плюс два? Ответь числом.','4'),('expert','спроси у эксперта, сколько будет два умножить на одиннадцать? Ответь числом.','22'),('yandex','сколько будет три плюс четыре','7'),('deepseek','спроси у дипсика, сколько будет два плюс два? Ответь числом.','4'),('gemini','спроси у гемини, сколько будет два плюс два? Ответь числом.','4')]:
            if provider in ['deepseek','gemini'] and providers is None:continue
            if providers is not None and provider not in providers:continue
            try:
                channel=transport.open_channel('direct-tcpip',('127.0.0.1',2704),('127.0.0.1',0),timeout=10)
                payload=json.dumps({'text':text},ensure_ascii=False).encode()
                request=b'POST /diagnostics/api/query HTTP/1.1'+crlf+b'Host: 127.0.0.1:2704'+crlf+b'Content-Type: application/json'+crlf+b'Connection: close'+crlf+b'Content-Length: '+str(len(payload)).encode()+crlf+crlf+payload
                try:
                    channel.settimeout(100);channel.sendall(request);raw=b''
                    while chunk:=channel.recv(65536):raw+=chunk;require(len(raw)<1024*1024,'Слишком большой ответ диагностики.')
                finally:channel.close()
                import http.client,io
                # Parse HTTP framing, including chunked encoding, using the standard parser.
                class ResponseSocket:
                    def makefile(self,*args,**kwargs):return io.BytesIO(raw)
                response=http.client.HTTPResponse(ResponseSocket());response.begin();require(response.status==200,'Диагностика Bridge вернула ошибку.')
                r=json.loads(response.read());answer=str(r.get('answer',''));normalized=re.sub(r'[^а-яa-z0-9]','',answer.lower().replace('ё','е'))
                accepted={'4':{'4','четыре'},'22':{'22','двадцатьдва'},'7':{'7','семь'}}[want]
                require(r.get('route')==('yandex' if provider=='yandex' else 'llm') and normalized in accepted,'Не подтверждён контрольный ответ '+provider)
                results.append({'provider':provider,'answer':answer,'route':r['route']})
            except Exception as error:
                failures.append({'provider':provider,'error':str(error)[:240]})
        return results,failures
    def verify_services(self,d,providers=None):
        results,failures=self.verify_providers(d,providers)
        if failures:raise WizardError('Не подтверждён контрольный ответ '+failures[0]['provider'])
        return results
