"""Experimental model routes. A catalog entry never grants a firmware write."""
import hashlib,json,re,time

REVISION='4ada1524e4d730b30e05b3c63179e17f914a6e26'
SOURCE='https://github.com/Marker284/yandex-station-extended/blob/'+REVISION+'/docs/'
MODELS={
 'yandexmicro':dict(name='Лайт 1',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически: DNS-метод или откат .46, SSH, OTA с передачей файла с ПК без проверки подписи на ПК, Bridge и помощники. После OTA возможна потеря Root/SSH; восстановление не проверено.',ids=['YNDX-00025'],dt=['yandex,station-micro'],route='dns',doc='devices/station-lite.md',note='DNS-метод подтверждён. На сборках после 21.10.2026 нужен откат на .46: мастер умеет раздать закреплённый .46 через локальный сервер только после отдельного подтверждения риска кирпича.'),
 'yandexmini':dict(name='Мини 1',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически: DNS-метод или откат 1.305, SSH, OTA с передачей файла с ПК без проверки подписи на ПК, Bridge и помощники. После OTA возможна потеря Root/SSH; восстановление не проверено.',ids=['YNDX-0004'],dt=['yandex,station-mini'],route='dns-usb',doc='start/root-mini1-usb.md',note='DNS-метод подтверждён. Для сборок, где DNS-метод не поднимает Root ADB, мастер умеет раздать закреплённую 1.305.4.16 через локальный сервер только после отдельного подтверждения риска. Отдельный USB/TPL-маршрут Station Mini Root мастер не встраивает.'),
 'cucumber':dict(name='Миди',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически: DNS-метод или откат .160, SSH, OTA с передачей файла с ПК без проверки подписи на ПК, Bridge и помощники. Откат/OTA перезаписывают eMMC; после OTA возможна потеря Root/SSH; восстановление не проверено.',ids=[],dt=['yandex,cucumber','yandex,cucumber-dvt2'],route='dns',doc='devices/station-midi.md',note='DNS-метод подтверждён. Для новых сборок мастер умеет раздать закреплённую root-сборку .160 через локальный сервер только после отдельного подтверждения риска для eMMC; образ Станции 2 для Миди запрещён. На .369 неизвестный OTA-applier блокируется до проверки.'),
 'plum':dict(name='Лайт 2',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически: factory → CA → retail SSH → OTA с передачей файла с ПК без проверки подписи на ПК → Bridge и помощники. CA после OTA может потеряться; восстановление не проверено.',ids=[],dt=['yandex,station-lite2','yandex,plum'],route='ca',doc='start/retail-ca.md',note='Factory → проверка system/UBI → добавление AAA в собственный CA → обычная загрузка → SSH. Системный образ целиком не записывается.'),
 'bergamot':dict(name='Мини 3',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически: factory → CA → retail SSH → OTA с передачей файла с ПК без проверки подписи на ПК → Bridge и помощники. Нужен factory в RAM; CA после OTA может потеряться; восстановление не проверено.',ids=['YNDX-00027'],dt=['yandex,bergamot','yandex,bergamot-evt1'],route='ca',doc='start/retail-ca-mini3.md',note='Нужен сохранившийся factory в RAM. CA, маркеры и Wi-Fi проверяются до возврата в retail. Обновлённый retail вместо factory не принимается.'),
 'pickle':dict(name='Мини 3 Про',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически только на сборках с постоянным root (.8/.22): DNS-root → SSH → OTA с передачей файла с ПК без проверки подписи на ПК → Bridge и помощники. На .50 постоянного root нет; восстановление не проверено.',ids=['YNDX-00652'],dt=['yandex,pickle','yandex,pickle-evt'],route='dns',doc='devices/station-mini3-pro.md',note='Factory-12: подтверждён ручной порядок SSH по ключу (.8) и DNS-root (.22). На .50 постоянного root нет; мастер не принимает RAM/overlay-корень.'),
 'orion':dict(name='Станция 3',full_cycle=False,full_cycle_warning='Полный цикл не включён: внешний DNS и особый 64-битный SSH, автоматический OTA с возвратом модификаций для Orion не реализован.',ids=[],dt=['yandex,orion','yandex,orion-pvt'],route='external-dns',doc='devices/station-3.md',note='DNS-метод работает только с готовым сервером разблокировки; свой TLS-сервер колонка не принимает. После внешнего Root ADB мастер проверит систему, отключит OTA и закрепит 64-битный musl-SSH из Alpine-комплекта через loader и bind-mount /etc/passwd. Доступно отдельное отключение OTA без SSH.'),
 'mango':dict(dt_models=['Yandex Station Mango DVT'],bridge_arch='armv7l',name='Стрит',full_cycle=True,full_cycle_warning='Полный цикл включён теоретически: DNS-root → ARM32 SSH → OTA с передачей файла с ПК без проверки подписи на ПК → ARMv7 Bridge и помощники. Голосовой тракт на железе не проверен; восстановление не проверено.',ids=[],dt=['yandex,station-mango','yandex,mango'],route='dns',doc='devices/station-street.md',note='DNS-метод подтверждён. 32-битное ядро: используется комплектный ARM32 Dropbear и отдельная сборка Bridge ARMv7 после ABI-проверки. Голос требует испытания.'),
 'saturn':dict(name='Умный хаб',full_cycle=False,full_cycle_warning='Полный цикл не включён: нет динамика и микрофонов, голосовые помощники и Bridge не предлагаются.',ids=[],dt=['yandex,saturn'],route='dns',doc='devices/yandex-hub.md',note='Нет динамика и микрофонов. Возможна проверка доступа и SSH, голосовые помощники не предлагаются.',voice=False),
 'max':dict(name='Макс / Макс Zigbee',full_cycle=False,full_cycle_warning='Полный цикл не включён: доступен только сетевой ADB shell без Root и SSH.',ids=['YNDX-0008','YNDX-00052'],dt=[],android=['yandexstation_2','yandexstation_2_zigbee'],route='android-dns',doc='start/adb-max.md',note='Android TV: локальный сервер включает только сетевой ADB (uid 2000). Root требует отдельный kernel-эксплойт для точной сборки; постоянного root, SSH и Bridge в мастере нет.'),
 'station1':dict(name='Станция 1',full_cycle=False,full_cycle_warning='Полный цикл не включён: мастер не устанавливает SSH и Bridge для Станции 1.',ids=['YNDX-0001'],dt=[],android=['yandexstation','tulip','tulip-d1'],route='android',doc='start/root-android.md',note='Android 6, Allwinner R18. После получения сетевого ADB (shell с рабочим su 0) внешним маршрутом мастер записывает проверенный AliceBridge boot-root.img в mmcblk0p6 с резервной копией и возвратом; Buildroot-команды и Bridge не применяются.'),
}

def catalog():
 return [{**v,'key':k,'source':SOURCE+v['doc'],'experimental':True,'hardware_tested':False} for k,v in MODELS.items()]

def detect(compatible,android='',device_model=''):
 tokens=set(compatible.replace('\x00','\n').strip().splitlines())
 for key,m in MODELS.items():
  if tokens.intersection(m.get('dt',[])) or android and android in m.get('android',[]) or device_model and device_model in m.get('dt_models',[]):return key
 return ''

def root_mount(raw):
 roots=[x.split() for x in raw.splitlines() if len(x.split())>=4 and x.split()[1]=='/']
 return {'source':roots[0][0],'type':roots[0][2],'readonly':'ro' in roots[0][3].split(',')} if len(roots)==1 else {}

def identity(cmdline,adapter=None):
 # Cucumber retail uses serialno instead of deviceid. Explicit deviceid remains
 # authoritative; never use a serial number to bypass a mismatching deviceid.
 values={key:re.findall(r'(?:^|\s)androidboot\.'+key+r'=([^\s]*)',cmdline) for key in ['deviceid','serialno']}
 key='deviceid' if values['deviceid'] else 'serialno' if adapter in ['cucumber','orion'] else 'deviceid'
 found=values[key]
 return found[0] if len(found)==1 and re.fullmatch(r'[A-Za-z0-9_-]{4,80}',found[0]) else ''

def marker_paths(text):
 pairs=[('/data/quasar/activate_adb_quasmodrom','/data/quasar/activate_network_adb'),('/data/quasar_activate_adb_quasmodrom','/data/quasar_activate_network_adb')]
 matches=[list(p) for p in pairs if all(x in text for x in p)]
 return matches[0] if len(matches)==1 else []

def ota_disabled(raw):
 return raw==b'#!/bin/sh\nexit 1\n' or (raw.startswith(b'#!/bin/sh\n') and b'disabled by yandex-noupdate.sh' in raw and raw.rstrip().endswith(b'exit 0'))

def summarize(raw,selected,expected_id):
 from core import require
 require(selected in MODELS,'Выберите экспериментальную модель.')
 actual=detect(raw.get('compatible',''),raw.get('android',''),raw.get('device_model',''))
 # Mini 1 has a documented generic 'Amlogic' model string. Require three
 # independent firmware/hardware signals; never override another detected model.
 if not actual and selected=='yandexmini' and raw.get('device_type')=='yandexmini' and raw.get('firmware','').startswith('1.') and 'amlogic,axg' in raw.get('compatible','').replace(' ','').split('\x00'):actual='yandexmini'
 require(actual==selected,'Фактическая платформа не совпала с выбранной моделью. Запись запрещена.')
 device_id=identity(raw.get('cmdline',''),selected);require(device_id and device_id==expected_id,'Идентификатор ADB/SSH не совпал с сохранённой станцией.')
 require(re.fullmatch(r'[A-Za-z0-9_.-]{1,160}',raw.get('firmware','')),'Версия устройства не прочитана.')
 mount=root_mount(raw.get('mounts',''));model=MODELS[selected];markers=marker_paths(raw.get('marker_files','')) or marker_paths(raw.get('adb_options',''))
 launch=raw.get('launch') or b'';launch=launch if isinstance(launch,bytes) else launch.encode();ota_script=raw.get('ota_script') or b'';ota_script=ota_script if isinstance(ota_script,bytes) else ota_script.encode()
 ota_blocked=bool((launch and b'--updatesd' not in launch) or ota_disabled(ota_script))
 source=mount.get('source','');durable=mount.get('readonly') is True and ((mount.get('type')=='ubifs' and re.fullmatch(r'(?:ubi[0-9]+:[A-Za-z0-9_-]+|/dev/ubi[0-9]+_[0-9]+)',source)) or (mount.get('type')=='ext4' and re.fullmatch(r'/dev/(?:root|system|mmcblk[0-9]+p[0-9]+)',source))) and not re.search(r'/dev/(?:ram|loop)[0-9]',raw.get('resolved_root',''))
 reasons=[]
 if raw.get('uid')!='0':reasons.append('Нужен фактический UID 0; сетевой порт не доказывает Root.')
 if raw.get('architecture') not in ['aarch64','armv7l']:reasons.append('Неизвестная архитектура для комплектного SSH.')
 if raw.get('android'):reasons.append('Android требует отдельного установщика; команды Buildroot не применяются.')
 if not durable:reasons.append('Для SSH нужен постоянный корень ubifs/ext4, исходно только для чтения; RAM/overlay не принимается.')
 if not raw.get('rcs'):reasons.append('Не подтверждён автозапуск через /etc/init.d/rcS.')
 if not markers:reasons.append('Не определены точные маркеры по штатному adb_options.inc/activate_adb.sh.')
 if model['route']=='ca' and 'factory-' in raw['firmware']:reasons.append('В factory сначала выполните CA-маршрут и загрузите retail; SSH устанавливается в обычную систему.')
 if raw.get('boot_to_recovery') not in ['0','']:reasons.append('Подтверждён режим recovery: закрепление SSH в нём не выполняется.')
 require(re.fullmatch(r'[0-9a-fA-F-]{8,80}',raw.get('boot_id','')),'Не прочитан идентификатор загрузки; запись не разрешается.')
 fw=raw['firmware'];ota_ready=raw.get('uid')=='0' and not raw.get('android') and durable and raw.get('boot_to_recovery') in ['0',''];facts={'adapter':selected,'device_id':device_id,'firmware':fw,'architecture':raw.get('architecture'),'root':raw.get('uid')=='0','android':bool(raw.get('android')),'mount':mount,'markers':markers,'ssh_ready':not reasons,'ota_ready':ota_ready,'ota_blocked':ota_blocked,'reasons':reasons,'voice':model.get('voice',True),'ca_ready':model['route']=='ca' and raw.get('uid')=='0' and not raw.get('android') and mount.get('type') in ['ramfs','rootfs','tmpfs','ubifs','ext4'] and 'factory-' in fw,'boot_id':raw.get('boot_id',''),'checked_at':time.time()}
 facts['probe_id']=hashlib.sha256(json.dumps({k:v for k,v in facts.items() if k not in ['checked_at']},sort_keys=True).encode()).hexdigest()
 return facts

def collect(run):
 def read(path):return run('if test -r '+path+'; then cat '+path+'; fi').decode(errors='replace').strip()
 android=run('if test -x /system/bin/app_process && command -v getprop >/dev/null 2>&1; then getprop ro.product.device; fi').decode().strip()
 fw=read('/system/vendor/quasar/version_full')
 if not fw and android:fw=run('getprop ro.build.display.id').decode().strip()
 try:device_type=json.loads(read('/system/vendor/quasar/quasar.cfg')).get('deviceType','')
 except (ValueError,AttributeError):device_type=''
 return {'device_model':read('/proc/device-tree/model').strip('\x00'),'device_type':device_type if isinstance(device_type,str) else '', 'uid':run('id -u').decode().strip(),'compatible':read('/proc/device-tree/compatible'),'android':android,'firmware':fw,'cmdline':read('/proc/cmdline'),'architecture':run('uname -m').decode().strip(),'mounts':read('/proc/mounts'),'resolved_root':run('readlink -f /dev/root 2>/dev/null || true').decode().strip(),'rcs':'/etc/init.d/rcS' in read('/etc/inittab'),'adb_options':read('/system/vendor/quasar/adb_options.inc')+'\n'+read('/system/vendor/quasar/activate_adb.sh'),'marker_files':run('for p in /data/quasar/activate_adb_quasmodrom /data/quasar/activate_network_adb /data/quasar_activate_adb_quasmodrom /data/quasar_activate_network_adb; do test -e "$p" && echo "$p"; done').decode(errors='replace').strip(),'launch':run('if test -r /system/vendor/quasar/launch.json; then cat /system/vendor/quasar/launch.json; fi'),'ota_script':run('if test -r /system/vendor/quasar/device_ota_update.sh; then cat /system/vendor/quasar/device_ota_update.sh; fi'),'boot_id':read('/proc/sys/kernel/random/boot_id'),'boot_to_recovery':run('if command -v fw_printenv >/dev/null 2>&1; then fw_printenv -n boot_to_recovery 2>/dev/null || true; fi').decode().strip()}

def application_identity(device):
 from core import MODELS as STABLE,require
 if not device.p.get('experimental_adapter'):return device.identity()
 profile=device.p;raw=collect(device.run);facts=summarize(raw,profile['experimental_adapter'],profile.get('device_id'))
 require(profile.get('experimental_consent') is True,'Сначала подтвердите экспериментальную модель в карточке.')
 require(facts['ssh_ready'],'Установка программ запрещена: '+' '.join(facts['reasons']))
 require(facts['voice'],'У этой модели нет голосового тракта.')
 require(facts['architecture']==MODELS[facts['adapter']].get('bridge_arch','aarch64'),'Архитектура не совпала с модельной сборкой Bridge.')
 require(b'--updatesd' not in device.read('/system/vendor/quasar/launch.json'),'Сначала отключите OTA и закрепите SSH.')
 return {'device_id':facts['device_id'],'firmware':facts['firmware'],'platform':facts['adapter'],'host':profile['host'],'experimental':True,'bridge':device.run('if test -f /data/opt/quasar-bridge/app/VERSION; then cat /data/opt/quasar-bridge/app/VERSION; fi').decode().strip()}

def readonly_root(mounts):
 m=root_mount(mounts.decode() if isinstance(mounts,bytes) else mounts)
 return m.get('type') in ['ubifs','ext4'] and m.get('readonly') is True
