"""Supervise the station's own updater; never replace its server or OTA package."""
import base64,json,re,shlex,time,subprocess,paramiko
from pathlib import Path
import bridge_parking
from core import Device,ADB,Q,WizardError,require,save,sha,disable_launch,verify_package

FILES=('launch.json','device_ota_update.sh','ota_script.pub','apply_packed_ota')
LEGACY_FILES={'launch.json':'launch.native-new.json','device_ota_update.sh':'ota.native-new.sh','ota_script.pub':'ota.native-new.pub','apply_packed_ota':'apply_packed_ota.native-new'}

def validate_bundle(files,blocked):
    require(set(files)==set(FILES),'Неполный комплект оригиналов OTA.')
    native=json.loads(files['launch.json'])
    require(sum('--updatesd' in t.get('arg',[]) for n in native['nodes'] for t in n['tasks'])==1,'В оригинале должна быть одна задача updatesd.')
    require(json.loads(disable_launch(files['launch.json']))==json.loads(blocked),'Оригинал launch.json отличается не только задачей updatesd.')
    require(b'fw_setenv boot_to_recovery 1' in files['apply_packed_ota'] and b'yandex_io_ota.swu' in files['apply_packed_ota'],'Неизвестный штатный applier.')
    require(b'/bkupgrade/ota' in files['device_ota_update.sh'] and b'apply_packed_ota' in files['device_ota_update.sh'],'Неизвестный штатный сценарий OTA.')
    from Crypto.PublicKey import RSA
    key=RSA.import_key(files['ota_script.pub']);require(not key.has_private(),'Ожидался публичный ключ OTA.')

def capture_bundle(c,d,job):
    """Only accept originals bound to this full firmware and this device."""
    folder=c.jobdir(job);blocked=(folder/'launch.before.json').read_bytes();found=[]
    for prior in c.jobs.values():
        p=c.jobdir(prior)/'native-new'
        if prior.get('device_id')==job['device_id'] and prior.get('target')==job['before'] and all((p/n).is_file() for n in FILES):
            found.append({n:(p/n).read_bytes() for n in FILES})
    candidates=[('/data/opt/ota-native-current',''),('/data/opt/ota-native-after-update','')]
    paths=d.run("find /data/opt -maxdepth 5 -type f -name native-version_full 2>/dev/null; true").decode().splitlines()
    for path in paths:
        if re.fullmatch(r'/data/opt/[A-Za-z0-9_./-]+/native-version_full',path):candidates.append((str(Path(path).parent).replace('\\','/'),'native-'))
    for directory,prefix in candidates:
        try:
            if d.read(directory+'/'+prefix+'version_full').decode().strip()!=job['before']:continue
            found.append({n:d.read(directory+'/'+prefix+n) for n in FILES})
        except (WizardError,OSError):continue
    # Earlier controlled-update recovery saved a different set of filenames.
    # Read only a bundle on this verified device, bound to the exact firmware
    # by its co-located native config; all four controls are validated below.
    paths=d.run("find /data/opt -maxdepth 5 -type f -name quasar.native-new.private.cfg 2>/dev/null; true").decode().splitlines()
    for path in paths:
        if not re.fullmatch(r'/data/opt/[A-Za-z0-9_./-]+/quasar\.native-new\.private\.cfg',path):continue
        try:
            if json.loads(d.read(path)).get('common',{}).get('softwareVersion')!=job['before']:continue
            directory=path.rsplit('/',1)[0]
            found.append({name:d.read(directory+'/'+legacy) for name,legacy in LEGACY_FILES.items()})
        except (WizardError,OSError,ValueError):continue
    for files in found:
        try:validate_bundle(files,blocked)
        except (WizardError,ValueError,KeyError):continue
        dest=folder/'native-before';dest.mkdir(exist_ok=True)
        for n,b in files.items():(dest/n).write_bytes(b)
        save(dest/'manifest.json',{'device_id':job['device_id'],'firmware':job['before'],'sha256':{n:sha(dest/n) for n in FILES}})
        return True
    return False

def varint(n):
    out=bytearray()
    while n>127:out.append((n&127)|128);n>>=7
    return bytes(out)+bytes([n])

def force_message():
    # quasar.proto.QuasarMessage: payload=252, type=253; ForceCheckUpdates=245.
    # ForceCheckUpdates.timeout_seconds=1. The station still queries Yandex itself.
    payload=b'\x08'+varint(300)
    return varint(252<<3|2)+varint(len(payload))+payload+varint(253<<3)+varint(245)

def force_check(d):
    encoded=base64.b64encode(force_message()).decode()
    command='cd '+Q+'; echo $$; exec ./quasar_client --host 127.0.0.1 --port 9889 --message '+shlex.quote(encoded)
    _,out,err=d.client.exec_command(command,timeout=10);pid=out.readline().strip();require(pid.isdigit(),'Не получен PID штатного IPC-клиента.')
    try:
        deadline=time.monotonic()+2
        while time.monotonic()<deadline and not out.channel.exit_status_ready():
            if out.channel.recv_ready():out.channel.recv(65536)
            time.sleep(.05)
        if not out.channel.exit_status_ready():
            cmd=d.read('/proc/'+pid+'/cmdline')
            if b'quasar_client' in cmd and encoded.encode() in cmd:d.run('kill '+pid)
    finally:out.channel.close()

def start(c,job_id,confirmation,park_bridge=False):
    require(isinstance(park_bridge,bool),'Неверная настройка переноса Bridge.')
    require(job_id in c.jobs,'Неизвестное задание.');j=c.jobs[job_id]
    require(j['phase'] in ['prepared','upload_failed','native_failed'],'Сначала подготовьте резервную копию.')
    require(confirmation==j['target'],'Для установки введите полную предлагаемую версию.')
    f=c.jobdir(j);require(sha(f/'backup.PRIVATE.tar')==j['backup_sha256'],'Повреждена резервная копия.')
    manifest=json.loads((f/'native-before/manifest.json').read_text(encoding='utf-8')) if (f/'native-before/manifest.json').exists() else {}
    if manifest.get('firmware')!=j['before'] or manifest.get('device_id')!=j['device_id']:
        message='Штатное OTA не запускалось: не найден проверенный комплект оригиналов OTA для полной версии '+j['before']+' этой колонки. Резервная копия сохранена; нужны исходные файлы именно этой версии.'
        j['last_error']=message;c.record(j,j['phase'],message);raise WizardError(message)
    require(not bridge_parking.pending(j),'Сначала верните временно перенесённый Bridge или продолжите это задание.')
    files={n:(f/'native-before'/n).read_bytes() for n in FILES};validate_bundle(files,(f/'launch.before.json').read_bytes())
    require(all(sha(f/'native-before'/n)==manifest['sha256'].get(n) for n in FILES),'Оригиналы OTA повреждены.')
    info=c.check_update(j['host']);require(info['firmware']==j['before'] and info['update'].get('version')==j['target'],'Версия или предложение изменились; подготовьте новое задание.')
    offer=c.offer(j['host']);package=c.root/'downloads'/j['platform']/(j['target']+'.swu')
    proof=verify_package(package,j['platform'],offer['offer']['crc32']);j['ota_bytes']=proof['bytes']
    adb=ADB(j['adb'],j['host']);adb.connect();c.assert_adb_identity(adb,j)
    remote='/data/opt/pc-native-ota-'+j['id']
    with Device(c.profiles[j['host']]) as d:
        require(d.identity()['device_id']==j['device_id'],'Изменилась идентичность устройства.')
        require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0','Устройство уже обновляется.')
        if j.get('bridge_present',True):
            require(d.read('/data/opt/quasar-bridge/config.json')==(f/'bridge.config.json').read_bytes(),'Настройки изменились; подготовьте новое задание.')
            require(d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==j['bridge_sha256'],'Рабочая версия Bridge изменилась; подготовьте новое задание.')
        require(d.read(Q+'/launch.json')==(f/'launch.before.json').read_bytes(),'Системный запуск изменился; подготовьте новое задание.')
        bridge_parking.park_if_needed(c,j,d,proof['bytes'],park_bridge)
        try:
            d.run('umask 077; mkdir -p '+remote)
            for n in FILES:d.put(f/'native-before'/n,remote+'/'+n)
            script=f'''set -eu
    test "$(fw_printenv -n boot_to_recovery)" = 0
    test "$(cat {Q}/version_full)" = {shlex.quote(j['before'])}
    sh -n {remote}/device_ota_update.sh
    sh -n {remote}/apply_packed_ota
    trap 'sync; mount -o remount,ro / || true' EXIT
    mount -o remount,rw /
    cp {remote}/launch.json {Q}/launch.json
    cp {remote}/device_ota_update.sh {Q}/device_ota_update.sh
    cp {remote}/ota_script.pub {Q}/ota_script.pub
    cp {remote}/apply_packed_ota /usr/bin/apply_packed_ota
    chmod 644 {Q}/launch.json {Q}/ota_script.pub
    chmod 755 {Q}/device_ota_update.sh /usr/bin/apply_packed_ota
    sync
    mount -o remount,ro / || true
    echo NATIVE_OTA_ENABLED
    '''
            (f/'enable-native.sh').write_text(script,encoding='utf-8',newline='\n');d.put(f/'enable-native.sh',remote+'/enable-native.sh')
            j.update(method='native-ota',remote_stage=remote);c.record(j,'installing','Включение штатного OTA; скачивание выполняет сама колонка.')
            require(b'NATIVE_OTA_ENABLED' in d.run('sh '+remote+'/enable-native.sh'),'Включение OTA не подтверждено. Продолжите текущее задание.')
            for n in FILES:
                target='/usr/bin/apply_packed_ota' if n=='apply_packed_ota' else Q+'/'+n
                require(d.read(target)==files[n],'Штатные файлы OTA не подтверждены.')
            d.client.exec_command('nohup sh -c '+shlex.quote('sleep 2; sync; reboot')+' > '+remote+'/reboot.log 2>&1 < /dev/null &')
        except Exception:
            if bridge_parking.pending(j):
                try:
                    bridge_parking.return_before_apply(c,j)
                    c.record(j,'native_failed','OTA не запущено. Bridge возвращён и проверен; можно повторить установку.')
                except Exception:c.record(j,'interrupted','Bridge сохранён на ПК; автоматический возврат пока небезопасен. Продолжите это задание.')
            raise
    monitor(c,job_id)

def cancel(c,job_id):
    require(job_id in c.jobs,'Неизвестное задание OTA.')
    j=c.jobs[job_id]
    require(j.get('method')=='native-ota' and j.get('phase') in ['installing','waiting','interrupted','error'],'Это задание нельзя остановить до применения. Используйте продолжение восстановления.')
    require(re.fullmatch('[0-9a-f]{32}',j['id']) and j.get('remote_stage')=='/data/opt/pc-native-ota-'+j['id'],'Не подтверждён каталог штатного OTA.')
    f=c.jobdir(j);require(sha(f/'backup.PRIVATE.tar')==j['backup_sha256'],'Резервная копия повреждена; остановка не выполнялась.')
    for name in ['launch.before.json','ota.blocked.pub','device.blocked.sh','apply.blocked.sh']:
        require((f/name).is_file() and not (f/name).is_symlink(),'Нет проверенного файла для отключения OTA: '+name)
    with Device(c.profiles[j['host']]) as d:
        info=d.identity();require(info['device_id']==j['device_id'],'Изменилась колонка. Остановка запрещена.')
        if info['firmware']!=j['before'] or d.run('fw_printenv -n boot_to_recovery').strip()!=b'0':return False
        ps=d.run('ps w');launch=d.read(Q+'/launch.json');blocked=b'--updatesd' not in launch
        if any(x in ps for x in [b'apply_packed_ota',b'device_ota_update.sh']):return False
        if not blocked:require((f/'native-before/launch.json').is_file() and launch==(f/'native-before/launch.json').read_bytes(),'Системный запуск изменился после начала OTA. Автоматическая остановка запрещена.')
        already_stopped=blocked and b'--updatesd' not in ps
        if already_stopped:require(b'ubi0:rootfs / ubifs ro,' in d.read('/proc/mounts'),'Не подтверждён режим rootfs после остановки OTA.')
    j.pop('cancel_requested',None)
    if already_stopped:bridge_parking.return_before_apply(c,j)
    elif not stop_before_apply(c,j):return False
    c.record(j,'cancelled','Загрузка OTA остановлена пользователем. OTA выключено; можно начать новое обновление.'+(' Bridge возвращён.' if j.get('bridge_parking',{}).get('state')=='restored' else ''))
    return True

def stop_before_apply(c,j):
    """Freeze the downloader, refuse to interrupt an already running OTA applier."""
    f=c.jobdir(j);remote=j['remote_stage'];target='/bkupgrade/update_'+j['target']+'.img'
    with Device(c.profiles[j['host']]) as d:
        require(d.identity()['firmware']==j['before'],'Новая система уже загружена; нужно восстановление.')
        if d.run('fw_printenv -n boot_to_recovery').strip()!=b'0':return False
        ps=d.run('ps w').decode();pids=[l.split()[0] for l in ps.splitlines() if l.strip().endswith('/system/vendor/quasar/maind --updatesd')]
        if len(pids)!=1 or not pids[0].isdigit():return False
        pid=pids[0];d.run('kill -STOP '+pid);stopped=False
        try:
            ps=d.run('ps w').decode()
            if any('device_ota_update.sh' in l or 'apply_packed_ota' in l for l in ps.splitlines()) or d.run('fw_printenv -n boot_to_recovery').strip()!=b'0':return False
            d.run('killall quasar_launcher2');d.run('kill -KILL '+pid);stopped=True
            d.run('rm -f '+shlex.quote(target)+'; sync')
        finally:
            if not stopped:
                try:d.run('kill -CONT '+pid)
                except Exception:pass
        mapping={'launch.before.json':Q+'/launch.json','ota.blocked.pub':Q+'/ota_script.pub','device.blocked.sh':Q+'/device_ota_update.sh','apply.blocked.sh':'/usr/bin/apply_packed_ota'}
        for name in mapping:d.put(f/name,remote+'/'+name)
        script='set -eu\ntrap \'sync; mount -o remount,ro / || true\' EXIT\nmount -o remount,rw /\n'
        for name,dest in mapping.items():script+='cp '+remote+'/'+name+' '+dest+'\n'
        script+='chmod 755 '+Q+'/device_ota_update.sh /usr/bin/apply_packed_ota\nsync\nmount -o remount,ro / || true\necho NATIVE_OTA_STOPPED\n'
        (f/'stop-native.sh').write_text(script,encoding='utf-8',newline='\n');d.put(f/'stop-native.sh',remote+'/stop-native.sh')
        require(b'NATIVE_OTA_STOPPED' in d.run('sh '+remote+'/stop-native.sh'),'Отключение OTA не подтверждено; требуется продолжение текущего задания.')
        d.client.exec_command('nohup sh -c '+shlex.quote('sleep 2; sync; reboot')+' > '+remote+'/stop-reboot.log 2>&1 < /dev/null &')
    # Confirm persistent block and RO after reboot before reporting a stopped operation.
    for _ in range(40):
        time.sleep(3);boot_confirmed=False
        try:
            with Device(c.profiles[j['host']]) as d:
                if d.identity()['firmware']==j['before'] and b'--updatesd' not in d.read(Q+'/launch.json') and b'ubi0:rootfs / ubifs ro,' in d.read('/proc/mounts'):
                    boot_confirmed=True
        except (WizardError,OSError,paramiko.SSHException):pass
        if boot_confirmed:
            had_parking=bridge_parking.pending(j)
            bridge_parking.return_before_apply(c,j)
            c.record(j,'native_failed','Штатное OTA остановлено до применения. Частичная загрузка удалена, OTA выключено.'+(' Bridge возвращён и проверен.' if had_parking else ''));return True
    raise WizardError('Отключение записано, но перезагрузка не подтверждена. Проверьте устройство; не начинайте новую прошивку.')

def monitor(c,job_id):
    j=c.jobs[job_id];adb=ADB(j['adb'],j['host']);deadline=time.monotonic()+20*60;forced=False;last_force=0
    c.record(j,'waiting','Ожидание штатной загрузки OTA; ПК остаётся включённым до возврата модификаций.')
    while time.monotonic()<deadline:
        ready=False;abort=False;return_old=False
        try:
            adb.connect();c.assert_adb_identity(adb,j);actual=adb.shell('cat '+Q+'/version_full').decode().strip();flag=adb.shell('fw_printenv -n boot_to_recovery').strip()
            if actual==j['target'] and flag==b'0':ready=True
            elif actual==j['before'] and flag==b'0':
                with Device(c.profiles[j['host']]) as d:
                    return_old=bridge_parking.pending(j) and b'--updatesd' not in d.read(Q+'/launch.json')
                    if not return_old and not j.get('cancel_requested'):
                        log=d.read('/data/quasar/daemons_logs/updatesd.log').decode(errors='replace')
                        (c.jobdir(j)/'updatesd.PRIVATE.log').write_text(log,encoding='utf-8')
                        progress=re.findall(r'Update download progress - (\d+)%',log)
                        message='Штатный OTA: '+(progress[-1]+'% скачано' if progress else 'ожидание загрузки')
                        c.emit('native',{'host':j['host'],'message':message})
                        state=d.run('df -k /data').decode();free=int(state.splitlines()[-1].split()[3])*1024
                        abort=free<1024*1024
                        if not abort and (not forced or time.monotonic()-last_force>360):
                            force_check(d);forced=True;last_force=time.monotonic()
        except (OSError,WizardError,paramiko.SSHException,subprocess.TimeoutExpired):pass  # Boot and service restart are expected; no recovery errors are swallowed.
        if return_old:
            try:bridge_parking.return_before_apply(c,j)
            except Exception:
                c.record(j,'interrupted','Возврат Bridge не подтверждён. Копия на ПК сохранена; продолжите восстановление.');raise
            c.record(j,'native_failed','OTA не применено. Bridge возвращён и проверен.');return
        if ready:c.recover(j,adb);return
        if j.get('cancel_requested'):
            try:
                if cancel(c,job_id):return
                j.pop('cancel_requested',None);save(c.jobdir(j)/'job.json',j)
                c.emit('stage',{'host':j['host'],'message':'Остановка не разрешена: применение уже могло начаться. Наблюдение и восстановление продолжаются.'})
            except Exception:
                c.record(j,'interrupted','Остановка OTA не подтверждена. Продолжите восстановление этого задания.');raise
        if abort:
            try:stopped=stop_before_apply(c,j)
            except Exception:
                c.record(j,'interrupted','Не подтверждено отключение штатного OTA. Продолжите текущее задание; новую установку не запускайте.');raise
            if stopped:raise WizardError('Штатному OTA не хватило места. Загрузка удалена, автоматическое OTA снова выключено.')
        time.sleep(2)
    try:stopped=stop_before_apply(c,j)
    except Exception:
        c.record(j,'interrupted','Истекло ожидание, отключение OTA не подтверждено. Продолжите текущее задание.');raise
    if stopped:raise WizardError('Штатное обновление не завершилось за 20 минут. OTA снова выключено, прошивка не применялась.')
    c.record(j,'interrupted','Ожидание завершилось, применение OTA могло начаться. Продолжите это задание: повторная прошивка не запускается.')
    raise WizardError('Не подтверждена загрузка новой системы. Нужен контроль текущего задания; отключение OTA пока не подтверждено.')
