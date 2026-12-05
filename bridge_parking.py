"""Job-bound, reversible removal of the shared Bridge executable during OTA."""
import json,os,re,shlex,shutil,tarfile,time
from core import Device,Q,SPACE_RESERVE,WizardError,require,save,sha,free_bytes,canonical_paths

BINARY='/data/opt/quasar-bridge/app/bin/quasar-bridge'
MEMBER=BINARY.lstrip('/')
PENDING={'parking','parked','restoring','returned'}
def pending(job):return job.get('bridge_parking',{}).get('state') in PENDING
def persist(c,job):save(c.jobdir(job)/'job.json',job)

def local_binary(c,job):
    folder=c.jobdir(job);dest=folder/'bridge-parking.bin';digest=job.get('bridge_sha256','')
    require(bool(re.fullmatch('[0-9a-f]{64}',digest)),'Неизвестен исходный SHA-256 Bridge.')
    if dest.is_file() and sha(dest)==digest:return dest
    archive=folder/'backup.PRIVATE.tar';require(sha(archive)==job['backup_sha256'],'Резервная копия OTA повреждена. Bridge не удалялся.')
    with tarfile.open(archive,'r:') as tf:
        members=[m for m in tf.getmembers() if m.name==MEMBER]
        require(len(members)==1 and members[0].isfile() and 0<members[0].size<=64*1048576,'В проверенной копии нет единственного обычного бинарника Bridge.')
        require(shutil.disk_usage(folder).free>members[0].size+SPACE_RESERVE,'На ПК не хватает места для возвратной копии Bridge.')
        temp=dest.with_suffix('.partial')
        with tf.extractfile(members[0]) as src,temp.open('wb') as out:
            shutil.copyfileobj(src,out);out.flush();os.fsync(out.fileno())
        require(temp.stat().st_size==members[0].size and sha(temp)==digest,'Бинарник в резервной копии не совпал с рабочим Bridge. Перенос запрещён.')
        os.replace(temp,dest)
    return dest

def safe_state(c,job,transport,adb=False):
    run=transport.shell if adb else transport.run
    if adb:c.assert_adb_identity(transport,job)
    else:require(transport.identity()['device_id']==job['device_id'],'Изменилась колонка: возврат Bridge запрещён.')
    require(run('cat '+Q+'/version_full').decode().strip() in [job['before'],job['target']],'Неожиданная версия системы: возврат Bridge запрещён.')
    require(run('fw_printenv -n boot_to_recovery').strip()==b'0','OTA ещё применяется. Возврат Bridge отложен.')
    require(b'--updatesd' not in run('cat '+Q+'/launch.json'),'Сначала подтвердите остановку штатного OTA; Bridge пока остаётся на ПК.')
    if not adb:
        processes=run('ps w').decode(errors='replace')
        markers=['--updatesd','apply_packed_ota','device_ota_update.sh','/data/opt/pc-ota-'+job['id']+'/apply.sh','/data/opt/pc-native-ota-'+job['id']+'/enable-native.sh','/data/opt/pc-native-ota-'+job['id']+'/stop-native.sh']
        require(not any(marker in processes for marker in markers),'Процесс OTA ещё работает. Возврат Bridge отложен до его подтверждённой остановки.')
    return run

def restore(c,job,transport,adb=False,start=True):
    if not pending(job):return
    run=safe_state(c,job,transport,adb);binary=local_binary(c,job);digest=job['bridge_sha256']
    require(bool(re.fullmatch('[0-9a-f]{32}',job['id'])),'Неверный идентификатор задания возврата Bridge.')
    if adb and job.get('method')=='pc-file':
        require(run('cat '+Q+'/version_full').decode().strip()==job['target'],'Для очистки применённого пакета нужна новая прошивка.')
        digest_ota=job.get('package_sha256','');require(bool(re.fullmatch('[0-9a-f]{64}',digest_ota)),'Не сохранён хеш применённого пакета OTA.')
        package='/data/opt/pc-ota-'+job['id']+'/update.swu'
        canonical_ota=' || '.join('test "$resolved" = '+shlex.quote(x) for x in canonical_paths(package))
        cleanup='set -eu; if test -e '+package+'; then test ! -L '+package+'; resolved=$(readlink -f '+package+'); { '+canonical_ota+'; }; test "$(sha256sum '+package+' | cut -d " " -f1)" = '+digest_ota+'; rm -f '+package+'; sync; fi; test ! -e '+package+'; echo CONSUMED_OTA_REMOVED'
        require(b'CONSUMED_OTA_REMOVED' in run(cleanup),'Применённый пакет не удалён; возврат Bridge отложен.')
    parent=BINARY.rsplit('/',1)[0];temp=parent+'/.wizard-return-'+job['id']
    canonical=' || '.join('test "$resolved" = '+shlex.quote(x) for x in canonical_paths(parent))
    require(b'BRIDGE_RETURN_PATH_OK' in run('set -eu; test -d '+parent+'; resolved=$(readlink -f '+parent+'); { '+canonical+'; }; test ! -L '+BINARY+'; test ! -L '+temp+'; echo BRIDGE_RETURN_PATH_OK'),'Не подтверждён безопасный путь возврата Bridge.')
    existing=run('if test -e '+BINARY+'; then sha256sum '+BINARY+'; fi').decode().split()
    require(not existing or existing[0]==digest,'На колонке другой бинарник Bridge. Его автоматическая замена запрещена.')
    job['bridge_parking']['state']='restoring';persist(c,job)
    if not existing:
        transport.put(binary,temp)
        run('set -eu; test "$(sha256sum '+temp+' | cut -d " " -f1)" = '+digest+'; test ! -e '+BINARY+'; chmod 755 '+temp+'; mv '+temp+' '+BINARY+'; sync')
    require(run('sha256sum '+BINARY).decode().split()[0]==digest,'Возврат Bridge не подтверждён по SHA-256.')
    # ADB shell normalizes CR bytes in output; hash on the device to preserve exact bytes.
    require(run('sha256sum /data/opt/quasar-bridge/config.json').decode().split()[0]==sha(c.jobdir(job)/'bridge.config.json'),'Настройки Bridge изменились. Копия на ПК сохранена.')
    if (c.jobdir(job)/'bridge.env').exists():require(run('sha256sum /data/opt/quasar-bridge/runtime.env').decode().split()[0]==sha(c.jobdir(job)/'bridge.env'),'Окружение Bridge изменилось.')
    if start:
        run('sh /data/opt/quasar-bridge/app/control.sh check; sh /data/opt/quasar-bridge/app/control.sh start')
        for _ in range(20):
            try:
                if json.loads(run('wget -q -T 6 -O - http://127.0.0.1:8443/healthz')).get('status')=='ok':break
            except (WizardError,OSError,ValueError):pass
            time.sleep(1)
        else:raise WizardError('Бинарник возвращён, но Bridge не подтвердил готовность. Копия на ПК сохранена.')
        job['bridge_parking']['state']='restored'
    else:job['bridge_parking']['state']='returned'
    persist(c,job)

def park_if_needed(c,job,d,image_bytes,consent):
    require(isinstance(consent,bool),'Неверная настройка временного переноса Bridge.')
    require(not pending(job),'Bridge уже временно перенесён. Сначала выполните возврат или продолжение этого задания.')
    if not consent or not job.get('bridge_present') or free_bytes(d)>=image_bytes+SPACE_RESERVE:return False
    safe_state(c,job,d);require(d.identity()['firmware']==job['before'],'Для переноса нужна исходная прошивка задания.')
    require(d.run('sha256sum '+BINARY).decode().split()[0]==job['bridge_sha256'],'Рабочая сборка Bridge изменилась.')
    binary=local_binary(c,job);job['bridge_parking']={'state':'parking','bytes':binary.stat().st_size,'sha256':job['bridge_sha256']};persist(c,job)
    c.emit('stage',{'host':job['host'],'message':'Не хватает места: проверенная копия Bridge сохранена на ПК. Временно останавливаем помощников.'})
    try:
        d.run('sh /data/opt/quasar-bridge/app/control.sh stop')
        canonical=' || '.join('test "$resolved" = '+shlex.quote(x) for x in canonical_paths(BINARY))
        script=f'''set -eu
test "$(fw_printenv -n boot_to_recovery)" = 0
test "$(cat {Q}/version_full)" = {shlex.quote(job['before'])}
test -f {BINARY} && test ! -L {BINARY}
resolved=$(readlink -f {BINARY}); {{ {canonical}; }}
test "$(sha256sum {BINARY} | cut -d ' ' -f1)" = {job['bridge_sha256']}
for exe in /proc/[0-9]*/exe /proc/[0-9]*/fd/[0-9]*; do
 if test {BINARY} -ef "$exe"; then exit 1; fi
done
rm -f {BINARY}
sync
test ! -e {BINARY}
echo BRIDGE_PARKED
'''
        require(b'BRIDGE_PARKED' in d.run(script),'Удаление возвратной копии Bridge с колонки не подтверждено.')
        job['bridge_parking']['state']='parked';persist(c,job)
        require(free_bytes(d)>=image_bytes+SPACE_RESERVE,'Даже после переноса Bridge места недостаточно. Прошивка не запускалась.')
        return True
    except Exception:
        try:restore(c,job,d)
        except Exception:raise WizardError('Перенос не завершён, возврат Bridge не подтверждён. Используйте возврат в этом задании; копия на ПК сохранена.') from None
        raise

def return_before_apply(c,job,remove_upload=False):
    if not pending(job):return
    with Device(c.profiles[job['host']]) as d:
        safe_state(c,job,d)
        require(d.identity()['firmware']==job['before'],'Новая система уже загружена. Используйте продолжение восстановления.')
        if remove_upload:
            require(bool(re.fullmatch('[0-9a-f]{32}',job['id'])),'Неверный номер задания.')
            stage='/data/opt/pc-ota-'+job['id'];d.run('rm -f '+stage+'/update.swu '+stage+'/update.swu.partial; sync')
        restore(c,job,d)
