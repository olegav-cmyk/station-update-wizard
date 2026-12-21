"""Station 1 (Yandex Station gen 1, tulip): write and verify AliceBridge root boot."""
import hashlib,re,shlex,time,uuid
from pathlib import Path
from core import WizardError,require,save,sha
from root_diagnostics import download_asset

ROOT_URL='http://78.24.223.83/station1/boot-root.img'
ROOT_SHA='5bb6c43f37ae658112120604dc84eeb358c742587a427e85c77c7d9d19559478'
STOCK_SHA='e1dbdbb6bcd5e3589fc4c0ca6220856c6d242c40376d406d47720e2fbd8ad8dd'
IMAGE_SIZE=16777216
PARTITION='/dev/block/mmcblk0p6'
BUSYBOX='/system/bin/busybox-smp'

def _out(a,command,timeout=20):
    return a.shell(command,timeout=timeout).decode(errors='replace').strip()

def _boot_hash(a,timeout=60):
    value=_out(a,BUSYBOX+' dd if='+PARTITION+' bs=4096 count=4096 2>/dev/null | '+BUSYBOX+' sha256sum',timeout).split()
    require(bool(value) and bool(re.fullmatch(r'[0-9a-f]{64}',value[0])),'Не удалось прочитать SHA-256 раздела boot.')
    return value[0]

def probe(manager,host,a=None):
    a=a or manager.adb(host)
    board=_out(a,'getprop ro.board.platform');device=_out(a,'getprop ro.product.device');name=_out(a,'getprop ro.product.name')
    require(board=='tulip' and (device in ['yandexstation','tulip-d1'] or name=='yandexstation'),'Root boot предназначен только для Станции 1 (yandexstation, tulip).')
    sdk=_out(a,'getprop ro.build.version.sdk');require(sdk=='23','Ожидается Станция 1 на Android 6 (SDK 23).')
    require(_out(a,BUSYBOX+' cat /sys/class/block/mmcblk0p6/size')=='32768','Размер системного раздела boot не совпал (нужен mmcblk0p6 = 16 МиБ).')
    uid=_out(a,'id -u');require(uid in ['0','2000'],'Неизвестный UID ADB.')
    debuggable=_out(a,'getprop ro.debuggable');fingerprint=_out(a,'getprop ro.build.fingerprint');build=_out(a,'getprop ro.build.display.id');boot_id=_out(a,'cat /proc/sys/kernel/random/boot_id')
    require(bool(re.fullmatch(r'[0-9a-fA-F-]{8,80}',boot_id)),'Не прочитан идентификатор загрузки Android.')
    boot_hash=_boot_hash(a);root_boot=boot_hash==ROOT_SHA;stock_boot=boot_hash==STOCK_SHA
    if uid=='0':su_root=True
    else:
        try:su_root=_out(a,'su 0 /system/bin/id -u')=='0'
        except WizardError:su_root=False
    fields={'adapter':'station1','board':board,'device':device,'sdk':sdk,'uid':uid,'debuggable':debuggable,'fingerprint':fingerprint,'build':build,'boot_id':boot_id,'boot_sha256':boot_hash,'root_boot':root_boot,'stock_boot':stock_boot,'image_compatible':root_boot or stock_boot,'su_root':su_root,'root_ready':root_boot and uid=='0','ssh_ready':False,'voice':True}
    fields['probe_id']=hashlib.sha256(repr(sorted(fields.items())).encode()).hexdigest()
    return fields

def image_file(folder):
    path=Path(folder)/'boot-root.img'
    if not path.is_file():
        download_asset(ROOT_URL,path,IMAGE_SIZE,'загрузка boot-root.img')
    require(path.stat().st_size==IMAGE_SIZE and sha(path)==ROOT_SHA,'SHA-256 или размер boot-root.img не совпали. Запись запрещена.')
    return path

def write_script(image_hash,expected_current=None,readback_marker='STATION1_BOOT_WRITTEN',image_path=None):
    require(isinstance(image_path,str) and image_path.startswith('/data/local/tmp/'),'Не указан путь boot-образа во временном каталоге.')
    image=shlex.quote(image_path)
    guard='[ "$(%s dd if=%s bs=4096 count=4096 2>/dev/null | %s sha256sum | %s awk \'{print $1}\')" = %s ]\n'%(BUSYBOX,PARTITION,BUSYBOX,BUSYBOX,expected_current) if expected_current else ''
    return f'''set -e
[ "$(id -u)" = 0 ]
[ "$(getprop ro.board.platform)" = tulip ]
[ "$(cat /sys/class/block/mmcblk0p6/size)" = 32768 ]
[ "$({BUSYBOX} sha256sum {image} | {BUSYBOX} awk '{{print $1}}')" = {image_hash} ]
{guard}{BUSYBOX} dd if={image} of={PARTITION} bs=4096 count=4096
sync
[ "$({BUSYBOX} dd if={PARTITION} bs=4096 count=4096 2>/dev/null | {BUSYBOX} sha256sum | {BUSYBOX} awk '{{print $1}}')" = {image_hash} ]
echo {readback_marker}
'''

def _run_root(a,uid,script,timeout=90):
    escaped=script.replace("'","'\\''")
    command=("su 0 /system/bin/sh -c '" if uid!='0' else "/system/bin/sh -c '")+escaped+"'"
    return a.shell(command,timeout=timeout)

def _push(a,local,remote):
    a.call('-s',a.serial,'push',str(local),remote,timeout=180)
    remote_sha=_out(a,BUSYBOX+' sha256sum '+remote).split()[0]
    require(remote_sha==sha(local),'ADB передал файл с неверным SHA-256.')

def _wait_reboot(manager,host,old_boot_id,backup_available):
    deadline=time.monotonic()+240;last=None
    while time.monotonic()<deadline:
        time.sleep(5)
        try:
            a=manager.adb(host);facts=probe(manager,host,a)
            if facts['boot_id']==old_boot_id:continue
            facts['restore_available']=backup_available
            return facts
        except Exception as error:last=error
    raise WizardError('Не подтверждена загрузка после записи boot: '+str(last))

def _cleanup(manager,host,paths):
    try:
        a=manager.adb(host)
        for path in paths:
            if isinstance(path,str) and re.fullmatch(r'/data/local/tmp/wizard-station1-[0-9a-f]{32}',path):a.shell('rm -rf '+path,timeout=30)
    except Exception:pass

def install(manager,host,confirmation,ack):
    p=manager.target(host,True);session=manager.sessions.get(host,{});old=session.get('facts',{})
    require(ack is True and confirmation==old.get('probe_id'),'Подтвердите запись root boot и резервную копию перед перезагрузкой Станции 1.')
    a=manager.adb(host);fresh=probe(manager,host,a);require(fresh['probe_id']==confirmation,'Состояние Станции 1 изменилось. Проверьте снова и подтвердите запись.')
    if fresh['root_ready']:
        fresh['restore_available']=bool(session.get('backup_path') and Path(session['backup_path']).is_file());manager.set(host,phase='complete',facts=fresh,message='Root boot Станции 1 уже активен: UID 0 по ADB подтверждён.');return fresh
    if fresh['root_boot']:raise WizardError('Root boot уже записан, но UID 0 по ADB не подтверждён. Перезагрузите Станцию 1 и повторите проверку; повторная запись не выполняется.')
    require(fresh['stock_boot'],'Текущий boot не совпадает с точным исходным образом e1db…; запись root boot запрещена.')
    require(fresh['su_root'],'На Станции 1 не подтверждён рабочий su 0; запись boot отменена.')
    folder=manager.app.private/'android-boot-backups'/('station1-'+uuid.uuid4().hex);folder.mkdir(parents=True)
    image=image_file(folder);save(folder/'manifest.json',{'facts':fresh,'image_sha256':ROOT_SHA,'image_bytes':IMAGE_SIZE,'source':ROOT_URL})
    remote='/data/local/tmp/wizard-station1-'+folder.name.rsplit('-',1)[-1]
    prefix='' if fresh['uid']=='0' else 'su 0 '
    command='set -e; BB='+BUSYBOX+'; $BB mkdir -p '+remote+'; '+prefix+'$BB dd if='+PARTITION+' bs=4096 count=4096 > '+remote+'/boot-before.img; $BB chmod 600 '+remote+'/boot-before.img; echo BACKUP_OK'
    require(b'BACKUP_OK' in a.shell(command,timeout=120),'Резервная копия boot не создана; запись отменена.')
    backup=folder/'boot-before.PRIVATE.img';a.call('-s',a.serial,'pull',remote+'/boot-before.img',str(backup),timeout=180)
    require(backup.stat().st_size==IMAGE_SIZE and sha(backup)==fresh['boot_sha256'],'Резервная копия boot не совпала с исходной; запись отменена.')
    _push(a,image,remote+'/boot-root.img')
    script=write_script(ROOT_SHA,fresh['boot_sha256'],image_path=remote+'/boot-root.img')
    require(b'STATION1_BOOT_WRITTEN' in _run_root(a,fresh['uid'],script),'Запись root boot не подтверждена. Резервная копия сохранена на ПК: '+str(folder))
    save(folder/'result.json',{'written':True,'backup_sha256':fresh['boot_sha256'],'image_sha256':ROOT_SHA,'old_boot_id':fresh['boot_id']})
    fresh['restore_available']=True
    manager.set(host,phase='rebooting',facts=fresh,backup_path=str(backup),backup_sha256=fresh['boot_sha256'],remote_path=remote,message='Root boot записан и проверен. Перезагрузка Станции 1; не отключайте питание.')
    a.shell('sync; reboot',timeout=15)
    facts=_wait_reboot(manager,host,fresh['boot_id'],True)
    require(facts['root_boot'] and facts['root_ready'] and facts['debuggable']=='1','После перезагрузки root boot не подтвердился. Повторная запись не выполняется.')
    _cleanup(manager,host,[remote])
    manager.set(host,phase='complete',facts=facts,message='Root boot Станции 1 подтверждён после перезагрузки: UID 0, ro.debuggable=1, SHA-256 boot совпал. Исходный boot сохранён на ПК.')
    manager.app.refresh([host]);return facts

def restore(manager,host,confirmation,ack):
    p=manager.target(host,True);session=manager.sessions.get(host,{});old=session.get('facts',{})
    require(ack is True and confirmation==old.get('probe_id'),'Подтвердите возврат исходного boot Станции 1.')
    backup_path=session.get('backup_path');backup_sha256=session.get('backup_sha256')
    require(backup_path and backup_sha256 and Path(backup_path).is_file(),'Сохранённая на ПК резервная копия boot не найдена; возврат невозможен.')
    folder=Path(backup_path).parent;require(folder.resolve().parent==(manager.app.private/'android-boot-backups').resolve(),'Неверный каталог резервной копии boot.')
    backup=Path(backup_path);require(backup.stat().st_size==IMAGE_SIZE and sha(backup)==backup_sha256,'Резервная копия boot на ПК повреждена.')
    a=manager.adb(host);fresh=probe(manager,host,a);require(fresh['probe_id']==confirmation,'Состояние Станции 1 изменилось. Проверьте снова.')
    require(fresh['root_boot'] and (fresh['root_ready'] or fresh['su_root']),'Возврат возможен только из подтверждённого root boot с рабочим su 0.')
    remote='/data/local/tmp/wizard-station1-restore-'+folder.name.rsplit('-',1)[-1];_push(a,backup,remote+'/boot-before.img')
    script=write_script(backup_sha256,ROOT_SHA,readback_marker='STATION1_BOOT_RESTORED',image_path=remote+'/boot-before.img')
    require(b'STATION1_BOOT_RESTORED' in _run_root(a,fresh['uid'],script),'Возврат boot не подтверждён. Резервная копия на ПК сохранена.')
    manager.set(host,phase='rebooting',facts=fresh,backup_path=str(backup),backup_sha256=backup_sha256,remote_path=session.get('remote_path',''),message='Исходный boot восстановлен. Перезагрузка Станции 1.')
    a.shell('sync; reboot',timeout=15)
    facts=_wait_reboot(manager,host,fresh['boot_id'],True)
    require(facts['boot_sha256']==backup_sha256 and not facts['root_boot'],'После перезагрузки исходный boot не подтвердился.')
    _cleanup(manager,host,[remote,manager.sessions.get(host,{}).get('remote_path','')])
    facts['restore_available']=False
    manager.set(host,phase='probed',facts=facts,message='Исходный boot Станции 1 восстановлен и подтверждён после перезагрузки.')
    manager.app.refresh([host]);return facts
