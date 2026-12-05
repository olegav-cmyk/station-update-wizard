"""Update only the bundled, verified versions; keep credentials and service state."""
import hashlib,json,re,shlex,time,uuid
from pathlib import Path
from core import ADB,Device,Q,WizardError,require,sha,save,free_bytes,unused_binary_check

PACKAGE=Path(__file__).resolve().parent
NAMES={'bridge':'Quasar Bridge','chatgpt':'ChatGPT','expert':'Алиса-Эксперт','ssh':'SSH (Dropbear)','amnezia':'AmneziaWG','deepseek':'DeepSeek','gemini':'Google Gemini'}

def support_package(application):
    require(application in ['ssh','amnezia'],'Неизвестный пакет приложения.')
    if application=='ssh':
        folder=PACKAGE/'vendor/root';m=json.loads((folder/'manifest.json').read_text(encoding='utf-8'));assets=m['assets_sha256']
        return folder,{'dropbear':('/data/opt/bin/dropbear',assets['dropbear']),'dropbearkey':('/data/opt/bin/dropbearkey',assets['dropbearkey'])},'/etc/init.d/S99zdropbear',assets['S99zdropbear.fixed']
    folder=PACKAGE/'vendor/amnezia';m=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    return folder,{'amneziawg-chatgpt-proxy':('/data/opt/amneziawg/amneziawg-chatgpt-proxy',m['binary_sha256'])},'/etc/init.d/S95amneziawg-chatgpt',m['init_sha256']

def update_support(app,host,application):
    folder,targets,init,init_sha=support_package(application)
    for name,(_,digest) in targets.items():require(sha(folder/name)==digest,'Повреждён проверенный пакет '+NAMES[application]+'.')
    require(host in app.coordinator.profiles,'Сохраните подключение к Станции.');profile=app.coordinator.profiles[host]
    backup=app.private/'application-backups'/('update-'+application+'-'+uuid.uuid4().hex)
    stage='/data/opt/wizard-app-update-'+backup.name.rsplit('-',1)[-1]
    expected={path:digest for path,digest in targets.values()};changed=[];keep={};running=False;disabled=False
    with Device(profile) as d:
        require(d.identity().get('platform') in ['yandexmini_2','yandexmidi'],'Обновление приложений проверено только для поддерживаемых Станций.')
        require(d.run('id -u').strip()==b'0' and d.run('uname -m').strip()==b'aarch64','Нужен Root SSH и ARM64.')
        require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0' and b'--updatesd' not in d.read(Q+'/launch.json'),'Сначала завершите прошивку и отключите OTA.')
        require(hashlib.sha256(d.read(init)).hexdigest()==init_sha,'Неизвестный автозапуск '+NAMES[application]+'. Автоматическая замена запрещена.')
        for name,(path,digest) in targets.items():
            current=d.run('sha256sum '+path).decode().split()[0]
            if current!=digest:changed.append(name)
        if not changed:
            app.event('application',{'host':host,'message':NAMES[application]+': установлен проверенный пакет из комплекта, замена не требуется.'});return {'already_current':True,'application':application}
        if application=='ssh':
            adb=ADB(app.settings['adb'],host);adb.connect();app.coordinator.assert_adb_identity(adb,{'device_id':profile['device_id']})
            keep_paths=['/root/.ssh/authorized_keys','/data/opt/etc/dropbear/hk_ed25519']
        else:
            require(isinstance(json.loads(d.read('/data/opt/amneziawg/proxy-config.json')),dict),'Не прочитана конфигурация AmneziaWG.')
            keep_paths=['/data/opt/amneziawg/proxy-config.json']
            disabled=d.run('if test -f /data/opt/amneziawg/disabled-by-owner; then echo yes; fi').strip()==b'yes'
            running=d.run('for p in /proc/[0-9]*/exe; do if test "$p" -ef /data/opt/amneziawg/amneziawg-chatgpt-proxy; then echo yes; break; fi; done').strip()==b'yes'
        require(free_bytes(d)>sum((folder/n).stat().st_size for n in changed)+2*1048576,'Не хватает места для обновления приложения.')
        backup.mkdir(parents=True)
        for path in keep_paths:keep[path]=hashlib.sha256(d.read(path)).hexdigest()
        (backup/'init.before').write_bytes(d.read(init))
        for i,name in enumerate(changed):
            data=d.read(targets[name][0]);(backup/(name+'.before')).write_bytes(data)
            require(sha(backup/(name+'.before'))==d.run('sha256sum '+targets[name][0]).decode().split()[0],'Копия прежней программы не совпала.')
        save(backup/'manifest.json',{'host':host,'application':application,'expected':expected,'preserved_sha256':keep,'running_before':running,'disabled_before':disabled,'stage':stage})
        d.run('umask 077; mkdir -p '+stage)
        replacements=[];restores=[];oldpaths=[]
        for i,name in enumerate(changed):
            path,digest=targets[name];old=stage+'/old-'+str(i);oldpaths.append(old)
            d.put(folder/name,stage+'/'+name+'.new');d.run('ln '+path+' '+old)
            replacements.append('chmod 755 '+stage+'/'+name+'.new; mv '+stage+'/'+name+'.new '+path)
            restores.append('if test -f '+old+'; then mv '+old+' '+path+'; fi')
        start='sh '+init+' start' if application=='ssh' or (running and not disabled) else ':'
        rollback='sh '+init+' stop || true\n'+'\n'.join(restores)+'\n'+start+'\n'
        (backup/'rollback.sh').write_text('#!/bin/sh\nset -eu\n'+rollback,encoding='utf-8',newline='\n');d.put(backup/'rollback.sh',stage+'/rollback.sh')
        script='''set -eu
changed=0
finish() {
 rc=$?; trap - EXIT
 if test "$rc" != 0 && test "$changed" = 1; then sh STAGE/rollback.sh || true; fi
 exit "$rc"
}
trap finish EXIT
sh INIT stop
changed=1
REPLACE
START
sync
echo APPLICATION_UPDATED
'''.replace('STAGE',stage).replace('INIT',init).replace('REPLACE','\n'.join(replacements)).replace('START',start)
        (backup/'apply.sh').write_text(script,encoding='utf-8',newline='\n');d.put(backup/'apply.sh',stage+'/apply.sh')
        app.event('application',{'host':host,'message':'Обновление '+NAMES[application]+' с сохранением настроек…'})
        try:require(b'APPLICATION_UPDATED' in d.run('sh '+stage+'/apply.sh',timeout=90),'Обновление не подтверждено.')
        except Exception as error:
            try:
                if application=='ssh':adb.shell('sh '+stage+'/rollback.sh',timeout=60)
                else:d.run('sh '+stage+'/rollback.sh',timeout=60)
            except Exception:raise WizardError('Потеряна связь при обновлении. Копия сохранена: '+str(backup)) from error
            raise WizardError('Обновление не подтверждено; выполнен возврат прежних файлов.') from error
    try:
        for attempt in range(12):
            try:
                with Device(profile) as d:
                    for path,digest in expected.items():require(d.run('sha256sum '+path).decode().split()[0]==digest,'Установленный файл не совпал с пакетом.')
                    for path,digest in keep.items():require(hashlib.sha256(d.read(path)).hexdigest()==digest,'Изменились настройки или ключи приложения.')
                    if application=='amnezia':
                        now=d.run('if test -f /data/opt/amneziawg/disabled-by-owner; then echo yes; fi').strip()==b'yes';require(now==disabled,'Изменилось выключенное состояние VPN.')
                        if running and not disabled:require(d.run('for p in /proc/[0-9]*/exe; do if test "$p" -ef /data/opt/amneziawg/amneziawg-chatgpt-proxy; then echo yes; break; fi; done').strip()==b'yes','VPN не подтвердил запуск.')
                    # PC copies were verified before the swap. Remove only unused old inodes.
                    for old in oldpaths:
                        try:d.run('test -f '+old+' && test ! -L '+old+' || exit 1\nfor p in /proc/[0-9]*/exe; do test ! '+old+' -ef "$p" || exit 1; done\nrm -f '+old)
                        except Exception:pass
                break
            except Exception:
                if attempt==11:raise
                time.sleep(2)
    except Exception as error:
        try:
            if application=='ssh':adb.shell('sh '+stage+'/rollback.sh',timeout=60)
            else:
                with Device(profile) as d:d.run('sh '+stage+'/rollback.sh',timeout=60)
        except Exception:raise WizardError('Проверка не пройдена. Нужен ручной возврат из '+str(backup)+'.') from error
        raise WizardError('Проверка обновления не пройдена; выполнен возврат прежних файлов.') from error
    result={'application':application,'complete':True};save(backup/'result.json',result);return result

def update_application(app,host,application):
    require(application in NAMES,'Неизвестное приложение для обновления.')
    if application in ['deepseek','gemini']:
        from api_install import update
        return update(app,host,application)
    if application=='ssh' and not app.coordinator.devices.get(host,{}).get('ssh_connected',True):return app.rooting.finish(host)
    if application in ['ssh','amnezia']:return update_support(app,host,application)
    from applications import install_act_support,expert,package_for
    require(host in app.coordinator.profiles,'Сначала сохраните подключение.')
    package_for(app,host)
    with Device(app.coordinator.profiles[host]) as d:
        if application=='chatgpt':require(d.run('test -s /data/opt/quasar-bridge/chatgpt-auth.json && echo yes').strip()==b'yes','Сначала установите ChatGPT.')
        present=d.run('if test -s /data/opt/alice-expert/auth.json && test -s /data/opt/alice-expert/session.json; then echo yes; fi').strip()==b'yes'
        if application=='expert':require(present,'Сначала установите Алису-Эксперт.')
        env=d.read('/data/opt/quasar-bridge/runtime.env').decode();modes=re.findall(r'^\s*(?:export\s+)?QUASAR_EXPERT_MODE=(expert|act)\s*$',env,re.M);mode=(modes[-1] if modes else 'expert') if present else None
    install_act_support(app,host,mode)
    if application in ['chatgpt','expert']:
        with Device(app.coordinator.profiles[host]) as d:
            answer=expert.Installer(PACKAGE/'vendor/expert',app.private,{},lambda *a:None).query(d.client,'спроси у '+('чата' if application=='chatgpt' else 'эксперта')+', сколько будет два плюс два? Ответь только числом.')
            require(re.sub(r'[^а-яё0-9]','',answer['answer'].lower()) in ['4','четыре'],'Bridge обновлён; контрольный ответ помощника не подтверждён. Проверьте доступ к сервису.')
    return {'application':application,'complete':True}
