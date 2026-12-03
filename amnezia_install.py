"""Install the tested userspace VPN using the owner's native configuration."""
import base64,hashlib,ipaddress,json,re,shlex,shutil,tarfile,time,uuid,zlib
from pathlib import Path
from core import Device,Q,WizardError,require,save,sha,free_bytes,canonical_paths

PACKAGE=Path(__file__).resolve().parent;VENDOR=PACKAGE/'vendor/amnezia';DIR='/data/opt/amneziawg';INIT='/etc/init.d/S95amneziawg-chatgpt';BRIDGE='/data/opt/quasar-bridge'
UAPI={'private_key','public_key','preshared_key','endpoint','listen_port','fwmark','replace_peers','replace_allowed_ips','allowed_ip','persistent_keepalive_interval','jc','jmin','jmax','s1','s2','s3','s4','h1','h2','h3','h4','i1','i2','i3','i4','i5','header_protection_key','rekey_after_time','rekey_timeout','reject_after_time','keepalive_timeout','max_handshake_attempts','content_padding_addition'}

def key_hex(value):
    try:raw=base64.b64decode(value,validate=True)
    except Exception:raise WizardError('Некорректный ключ в VPN-конфигурации.')
    require(len(raw)==32 and any(raw),'VPN-ключ должен содержать 32 байта.');return raw.hex()

def endpoint(value):
    m=re.fullmatch(r'(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):(\d{1,5})',value)
    require(m is not None and 1<=int(m[2])<=65535,'Не указан корректный Endpoint VPN-сервера.');return value

def validate_proxy(cfg):
    require(isinstance(cfg,dict) and set(cfg)<={'listen','addresses','dns','mtu','uapi'},'Неизвестный формат VPN JSON. Импортируйте native .conf или proxy-config.json.')
    require(cfg.get('listen','127.0.0.1:18080')=='127.0.0.1:18080','VPN-прокси должен слушать только 127.0.0.1:18080.')
    try:
        addresses=[str(ipaddress.ip_address(v)) for v in cfg['addresses']];dns=[str(ipaddress.ip_address(v)) for v in cfg['dns']]
    except Exception:raise WizardError('В VPN-конфигурации нужны IP-адреса интерфейса и DNS.')
    require(1<=len(addresses)<=4 and 1<=len(dns)<=4 and isinstance(cfg.get('mtu',1280),int) and 576<=cfg.get('mtu',1280)<=1500,'Проверьте адреса, DNS и MTU VPN.')
    text=cfg.get('uapi','');require(isinstance(text,str) and 0<len(text)<16000,'Нет параметров VPN-туннеля.')
    items=[]
    for line in text.splitlines():
        if not line:continue
        require('=' in line,'Повреждены параметры VPN.');k,v=line.split('=',1)
        require(k in UAPI and v and len(v)<=2048 and not any(ord(c)<32 for c in v),'Неизвестный или повреждённый параметр AmneziaWG.')
        if k in ['private_key','public_key','preshared_key']:require(re.fullmatch(r'[0-9a-fA-F]{64}',v) and int(v,16)>0,'Повреждён ключ VPN.')
        if k=='endpoint':endpoint(v)
        if k=='allowed_ip':
            try:ipaddress.ip_network(v,strict=False)
            except ValueError:raise WizardError('Некорректный AllowedIPs VPN.')
        items.append((k,v))
    for k in ['private_key','public_key','endpoint']:require(sum(x==k for x,v in items)==1,'В VPN-конфигурации нужен ровно один '+k+'.')
    require(any(k=='allowed_ip' for k,v in items),'Нет AllowedIPs VPN.')
    return {'listen':'127.0.0.1:18080','addresses':addresses,'dns':dns,'mtu':cfg.get('mtu',1280),'uapi':'\n'.join(k+'='+v for k,v in items)+'\n'}

def native_config(text):
    sections={};section=None
    for raw in text.splitlines():
        line=raw.strip()
        if not line or line.startswith(('#',';')):continue
        if line.startswith('[') and line.endswith(']'):
            section=line[1:-1].lower();require(section in ['interface','peer'] and section not in sections,'Нужны один [Interface] и один [Peer].');sections[section]={};continue
        require(section is not None and '=' in line,'Повреждён native VPN-конфиг.');k,v=line.split('=',1);k=k.strip().lower();v=v.strip()
        require(k not in sections[section] and k not in ['preup','postup','predown','postdown','table','saveconfig'],'Повтор поля или системные команды в VPN-конфиге не поддерживаются.')
        sections[section][k]=v
    require(set(sections)=={'interface','peer'},'Нужны секции [Interface] и [Peer].')
    i,p=sections['interface'],sections['peer'];require('privatekey' in i and all(k in p for k in ['publickey','endpoint','allowedips']),'В конфиге нет обязательных ключей, Endpoint или AllowedIPs.')
    require(set(i)<={'privatekey','address','dns','mtu','listenport',*UAPI-{'public_key','private_key','preshared_key','endpoint','allowed_ip'}} and set(p)<={'publickey','presharedkey','endpoint','allowedips','persistentkeepalive'},'Неизвестные параметры native AmneziaWG; импорт остановлен без потери полей.')
    try:addresses=[str(ipaddress.ip_interface(v.strip()).ip) for v in i.get('address','').split(',')];dns=[str(ipaddress.ip_address(v.strip())) for v in i.get('dns','').split(',')];mtu=int(i.get('mtu','1280'))
    except ValueError:raise WizardError('Проверьте Address, DNS и MTU VPN.')
    rows=['private_key='+key_hex(i['privatekey'])]
    rows += [k+'='+v for k,v in i.items() if k in UAPI]
    if 'listenport' in i:rows.append('listen_port='+i['listenport'])
    rows += ['replace_peers=true','public_key='+key_hex(p['publickey'])]
    if p.get('presharedkey'):rows.append('preshared_key='+key_hex(p['presharedkey']))
    rows += ['endpoint='+endpoint(p['endpoint']),'persistent_keepalive_interval='+p.get('persistentkeepalive','25'),'replace_allowed_ips=true']
    rows += ['allowed_ip='+v.strip() for v in p['allowedips'].split(',')]
    return validate_proxy({'listen':'127.0.0.1:18080','addresses':addresses,'dns':dns,'mtu':mtu,'uapi':'\n'.join(rows)})

def parse_access(text):
    require(isinstance(text,str) and 0<len(text.encode())<=65536,'Импортируйте VPN-конфигурацию размером до 64 КиБ.');text=text.strip()
    if text.startswith('vpn://'):
        try:
            encoded=text[6:];raw=base64.urlsafe_b64decode(encoded+'='*((-len(encoded))%4));require(len(raw)>4 and int.from_bytes(raw[:4],'big')<=65536,'Слишком большой VPN-профиль.')
            dec=zlib.decompressobj();out=dec.decompress(raw[4:],65537);require(len(out)<=65536 and dec.eof and not dec.unused_data and not dec.unconsumed_tail,'Повреждён или слишком большой VPN-профиль.');text=out.decode()
        except WizardError:raise
        except Exception:raise WizardError('Ключ vpn:// не содержит поддерживаемого профиля. Получите native .conf в официальном кабинете Amnezia.')
    if text.startswith('{'):
        try:obj=json.loads(text)
        except ValueError:raise WizardError('Не удалось прочитать JSON VPN.')
        if isinstance(obj,dict) and 'uapi' in obj:return validate_proxy(obj)
        found=[]
        def walk(x,depth=0):
            require(depth<20,'Слишком сложный профиль VPN.')
            if isinstance(x,str) and '[Interface]' in x and '[Peer]' in x:found.append(x)
            elif isinstance(x,dict):
                for v in x.values():walk(v,depth+1)
            elif isinstance(x,list):
                for v in x:walk(v,depth+1)
        walk(obj);require(len(found)==1,'Этот ключ требует получения native .conf в кабинете Amnezia или содержит несколько подключений. Выберите отдельный профиль для Станции.');text=found[0]
    return native_config(text)

def proxy_env(env):
    lines=[];bypass=[]
    for line in env.splitlines():
        m=re.match(r'^\s*(?:export\s+)?(HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|http_proxy|https_proxy|all_proxy|NO_PROXY|no_proxy)\s*=\s*(.*)$',line)
        if m:
            v=m[2].strip().strip('\'"')
            if m[1].lower()=='no_proxy':bypass+=v.split(',');continue
            require(v in ['', 'http://127.0.0.1:18080','127.0.0.1:18080'],'У Bridge уже настроен другой прокси. Сначала проверьте его настройки.');continue
        lines.append(line)
    bypass=list(dict.fromkeys([x.strip() for x in bypass if x.strip()]+['localhost','127.0.0.1','::1','.yandex.ru','.yandex.net','.yandex.com','.yandexcloud.net','.yastatic.net']))
    return '\n'.join(lines).rstrip()+'\nHTTP_PROXY=http://127.0.0.1:18080\nHTTPS_PROXY=http://127.0.0.1:18080\nNO_PROXY='+shlex.quote(','.join(bypass))+'\n'

def install(app,host,text):
    config=parse_access(text) # Invalid credentials never reach a device or dependency installer.
    require(host in app.coordinator.profiles,'Сохраните подключение к Станции.')
    manifest=json.loads((VENDOR/'manifest.json').read_text(encoding='utf-8'));binary=VENDOR/'amneziawg-chatgpt-proxy';init=VENDOR/'S95amneziawg-chatgpt'
    require(sha(binary)==manifest['binary_sha256'] and sha(init)==manifest['init_sha256'],'Проверенный пакет AmneziaWG повреждён.')
    from applications import ensure_bridge
    ensure_bridge(app,host)
    folder=app.private/'application-backups'/('install-amnezia-'+uuid.uuid4().hex);folder.mkdir(parents=True);stage='/data/opt/wizard-vpn-install-'+folder.name.rsplit('-',1)[-1]
    profile=app.coordinator.profiles[host]
    with Device(profile) as d:
        info=d.identity();require(info['platform'] in ['yandexmini_2','yandexmidi'] and d.run('uname -m').strip()==b'aarch64','Пакет проверен только на поддерживаемых ARM64 Станциях.')
        require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0' and b'--updatesd' not in d.read(Q+'/launch.json'),'Завершите прошивку и отключите OTA.')
        require(d.run('if test -f '+DIR+'/amneziawg-chatgpt-proxy; then echo yes; fi').strip()!=b'yes','AmneziaWG уже установлена. Используйте «Обновить».')
        require(free_bytes(d)>binary.stat().st_size+3*1048576,'Недостаточно места для установки AmneziaWG.')
        require(d.run('command -v timeout || true').strip(),'Для ограниченной по времени проверки VPN нужна системная команда timeout.')
        envpath=BRIDGE+'/runtime.env';present=lambda p:d.run('if test -e '+shlex.quote(p)+'; then echo yes; fi').strip()==b'yes'
        paths=[p for p in [DIR,INIT,envpath] if present(p)]
        for p in paths:require(d.run('readlink -f '+shlex.quote(p)).decode().strip() in canonical_paths(p),'Неожиданная ссылка в файлах VPN/Bridge.')
        env=d.read(envpath) if envpath in paths else b'';newenv=proxy_env(env.decode())
        (folder/'env.before').write_bytes(env);(folder/'env.new').write_text(newenv,encoding='utf-8',newline='\n');save(folder/'config.PRIVATE.json',config)
        archive=folder/'backup.PRIVATE.tar'
        if paths:
            _,out,err=d.client.exec_command('tar -cf - -C / '+' '.join(shlex.quote(p.lstrip('/')) for p in paths),timeout=180)
            with archive.open('wb') as f:
                while block:=out.read(1024*1024):f.write(block)
            err.read();require(out.channel.recv_exit_status()==0,'Резервное копирование не завершено.')
            with tarfile.open(archive) as tf:
                names=set(tf.getnames());require(all(p.lstrip('/') in names for p in paths),'Неполная резервная копия VPN/Bridge.')
                for member in tf:
                    if member.isfile():
                        stream=tf.extractfile(member)
                        while stream.read(1024*1024):pass
        save(folder/'manifest.json',{'host':host,'paths_before':paths,'backup_sha256':sha(archive) if paths else None,'stage':stage})
        d.run('umask 077; mkdir -p '+stage+'/new')
        d.put(binary,stage+'/new/amneziawg-chatgpt-proxy');d.put(folder/'config.PRIVATE.json',stage+'/new/proxy-config.json');d.put(init,stage+'/init.new')
        for name in ['env.before','env.new']:d.put(folder/name,stage+'/'+name)
        had_dir=DIR in paths;had_init=INIT in paths;had_env=envpath in paths
        if had_init:d.run('cp -p '+INIT+' '+stage+'/init.before')
        rollback=f'''set -eu
trap 'sync; mount -o remount,ro / || true' EXIT
mount -o remount,rw /
if test -f {DIR}/installed-by-wizard && test "$(cat {DIR}/installed-by-wizard)" = {folder.name}; then
 sh {INIT} stop || true
 mv {DIR} {stage}/failed
fi
{('if test -d '+stage+'/previous; then mv '+stage+'/previous '+DIR+'; fi') if had_dir else ':'}
{('cp -p '+stage+'/init.before '+INIT) if had_init else ('rm -f '+INIT)}
{('cp -p '+stage+'/env.before '+envpath) if had_env else ('rm -f '+envpath)}
sh {BRIDGE}/app/control.sh restart
'''
        (folder/'rollback.sh').write_text(rollback,encoding='utf-8',newline='\n');d.put(folder/'rollback.sh',stage+'/rollback.sh')
        script=f'''set -eu
changed=0
finish() {{ rc=$?; trap - EXIT; if test "$rc" != 0 && test "$changed" = 1; then sh {stage}/rollback.sh || true; fi; sync; mount -o remount,ro / || true; exit "$rc"; }}
trap finish EXIT
test ! -f {DIR}/amneziawg-chatgpt-proxy
chmod 755 {stage}/new/amneziawg-chatgpt-proxy
SSL_CERT_FILE={Q}/ca-certificates.crt GOMAXPROCS=1 GOMEMLIMIT=32MiB timeout 75 {stage}/new/amneziawg-chatgpt-proxy -config {stage}/new/proxy-config.json -probe-url https://api.openai.com/v1/models > {stage}/probe.PRIVATE.log 2>&1
mount -o remount,rw /
changed=1
{('mv '+DIR+' '+stage+'/previous') if had_dir else ':'}
mv {stage}/new {DIR}
echo {folder.name} > {DIR}/installed-by-wizard
cp {stage}/init.new {INIT}
chmod 755 {INIT}
chmod 600 {DIR}/proxy-config.json
sh {INIT} start
cp {stage}/env.new {envpath}; chmod 600 {envpath}
sh {BRIDGE}/app/control.sh check
sh {BRIDGE}/app/control.sh restart
echo VPN_INSTALLED
'''
        require(d.read(envpath)==env if had_env else not present(envpath),'Настройки Bridge изменились; повторите установку.')
        (folder/'apply.sh').write_text(script,encoding='utf-8',newline='\n');d.put(folder/'apply.sh',stage+'/apply.sh')
        app.event('application',{'host':host,'message':'Проверка VPN-доступа через туннель, установка и запуск AmneziaWG…'})
        try:
            require(b'VPN_INSTALLED' in d.run('sh '+stage+'/apply.sh',timeout=120),'VPN-сервер не подтвердил доступ. Установка не завершена.')
            require(d.run('sha256sum '+DIR+'/amneziawg-chatgpt-proxy').decode().split()[0]==manifest['binary_sha256'],'Не совпал установленный пакет VPN.')
            require(json.loads(d.run('wget -q -T 6 -O - http://127.0.0.1:8443/healthz')).get('status')=='ok','Bridge не подтвердил запуск.')
            require(b'ubi0:rootfs / ubifs ro,' in d.read('/proc/mounts'),'Не подтверждён режим RO.')
        except Exception as error:
            # The shell trap covers apply failures. Restore once only if installation committed.
            if d.run('if test -f '+DIR+'/installed-by-wizard; then cat '+DIR+'/installed-by-wizard; fi').strip()==folder.name.encode():
                d.run('sh '+stage+'/rollback.sh',timeout=60)
            raise WizardError('AmneziaWG не установлена: проверка VPN-доступа или запуска не пройдена. Прежние настройки сохранены.') from error
        save(folder/'result.json',{'installed':True,'tunnel_https_probe':True,'binary_sha256':manifest['binary_sha256']})
        require(re.fullmatch(r'/data/opt/wizard-vpn-install-[0-9a-f]{32}',stage),'Некорректный временный каталог.')
        d.run('test ! -L '+stage+' && rm -rf '+stage+' && sync')
    return {'installed':True,'tunnel_https_probe':True}
