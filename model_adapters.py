"""Experimental model routes. A catalog entry never grants a firmware write."""
import hashlib,json,re,time

REVISION='9212b669a56feb98a0f73022b151fe442db46089'
SOURCE='https://github.com/Marker284/yandex-station-extended/blob/'+REVISION+'/docs/'
MODELS={
 'yandexmicro':dict(name='Лайт 1',ids=['YNDX-00025'],dt=['yandex,station-micro'],route='dns',doc='devices/station-lite.md',note='На factory-4 может потребоваться сначала образ .46. Этот выпуск не прошивает Лайт автоматически; после Root ADB доступны SSH и программы.'),
 'yandexmini':dict(name='Мини 1',ids=['YNDX-0004'],dt=['yandex,station-mini'],route='dns-usb',doc='start/root-mini1-usb.md',note='DNS-маршрут может требовать отката на 1.305. Альтернатива — отдельный Station Mini Root по USB. Запись USB-образа выполняется его собственным мастером.'),
 'cucumber':dict(name='Миди',ids=[],dt=['yandex,cucumber','yandex,cucumber-dvt2'],route='dns',doc='devices/station-midi.md',note='Сначала пробуем включение ADB без смены версии. eMMC/ext4; образ Станции 2 для Миди запрещён.'),
 'plum':dict(name='Лайт 2',ids=[],dt=['yandex,station-lite2','yandex,plum'],route='ca',doc='start/retail-ca.md',note='Factory → проверка system/UBI → добавление AAA в собственный CA → обычная загрузка → SSH. Системный образ целиком не записывается.'),
 'bergamot':dict(name='Мини 3',ids=['YNDX-00027'],dt=['yandex,bergamot','yandex,bergamot-evt1'],route='ca',doc='start/retail-ca-mini3.md',note='Нужен сохранившийся factory в RAM. CA, маркеры и Wi-Fi проверяются до возврата в retail. Обновлённый retail вместо factory не принимается.'),
 'pickle':dict(name='Мини 3 Про',ids=['YNDX-00652'],dt=['yandex,pickle','yandex,pickle-evt'],route='dns',doc='start/pickle-factory12.md',note='В источнике описан factory-12 .8. Версия не ограничивает установку: нужны постоянный RO-корень, Root, маркеры и автозапуск; RAM/overlay не принимаются.',ssh_versions=['0.12.1.8.2901568369.20250228.factory-12']),
 'orion':dict(name='Станция 3',ids=[],dt=['yandex,orion','yandex,orion-pvt'],route='external-dns',doc='devices/station-3.md',note='У локального TLS-сервера известна несовместимость CA. Получите Root ADB по DNS-маршруту источника; затем мастер проверит ext4, маркеры и SSH.'),
 'mango':dict(dt_models=['Yandex Station Mango DVT'],bridge_arch='armv7l',name='Стрит',ids=[],dt=['yandex,station-mango','yandex,mango'],route='external-dns',doc='devices/station-street.md',note='32-битное ядро. Используется отдельная сборка Bridge ARMv7 и комплектный ARM32 SSH после ABI-проверки. Работа голосового тракта требует испытания.'),
 'saturn':dict(name='Умный хаб',ids=[],dt=['yandex,saturn'],route='dns',doc='devices/yandex-hub.md',note='Нет динамика и микрофонов. Возможна проверка доступа и SSH, голосовые помощники не предлагаются.',voice=False),
 'max':dict(name='Макс / Макс Zigbee',ids=['YNDX-0008','YNDX-00052'],dt=[],android=['yandexstation_2','yandexstation_2_zigbee'],route='android',doc='start/adb-max.md',note='Android: shell ADB не равен Root. Эксплойт зависит от точного ядра; автоматическая запись product/odm и Buildroot-команды запрещены.'),
 'station1':dict(name='Станция 1',ids=[],dt=[],android=['yandexstation','tulip','tulip-d1'],route='android',doc='start/root-android.md',note='Отдельный Android-маршрут AliceBridge. Этот выпуск собирает диагностику; Buildroot SSH/OTA и ARM64 Bridge не применяются.'),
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
 key='deviceid' if values['deviceid'] else 'serialno' if adapter=='cucumber' else 'deviceid'
 found=values[key]
 return found[0] if len(found)==1 and re.fullmatch(r'[A-Za-z0-9_-]{4,80}',found[0]) else ''

def marker_paths(text):
 pairs=[('/data/quasar/activate_adb_quasmodrom','/data/quasar/activate_network_adb'),('/data/quasar_activate_adb_quasmodrom','/data/quasar_activate_network_adb')]
 matches=[list(p) for p in pairs if all(x in text for x in p)]
 return matches[0] if len(matches)==1 else []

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
 mount=root_mount(raw.get('mounts',''));model=MODELS[selected];markers=marker_paths(raw.get('adb_options',''))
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
 fw=raw['firmware'];facts={'adapter':selected,'device_id':device_id,'firmware':fw,'architecture':raw.get('architecture'),'root':raw.get('uid')=='0','android':bool(raw.get('android')),'mount':mount,'markers':markers,'ssh_ready':not reasons,'reasons':reasons,'voice':model.get('voice',True),'ca_ready':model['route']=='ca' and raw.get('uid')=='0' and not raw.get('android') and mount.get('type') in ['ramfs','rootfs','tmpfs','ubifs','ext4'] and 'factory-' in fw,'boot_id':raw.get('boot_id',''),'checked_at':time.time()}
 facts['probe_id']=hashlib.sha256(json.dumps({k:v for k,v in facts.items() if k not in ['checked_at']},sort_keys=True).encode()).hexdigest()
 return facts

def collect(run):
 def read(path):return run('if test -r '+path+'; then cat '+path+'; fi').decode(errors='replace').strip()
 android=run('if test -x /system/bin/app_process && command -v getprop >/dev/null 2>&1; then getprop ro.product.device; fi').decode().strip()
 fw=read('/system/vendor/quasar/version_full')
 if not fw and android:fw=run('getprop ro.build.display.id').decode().strip()
 try:device_type=json.loads(read('/system/vendor/quasar/quasar.cfg')).get('deviceType','')
 except (ValueError,AttributeError):device_type=''
 return {'device_model':read('/proc/device-tree/model').strip('\x00'),'device_type':device_type if isinstance(device_type,str) else '', 'uid':run('id -u').decode().strip(),'compatible':read('/proc/device-tree/compatible'),'android':android,'firmware':fw,'cmdline':read('/proc/cmdline'),'architecture':run('uname -m').decode().strip(),'mounts':read('/proc/mounts'),'resolved_root':run('readlink -f /dev/root 2>/dev/null || true').decode().strip(),'rcs':'/etc/init.d/rcS' in read('/etc/inittab'),'adb_options':read('/system/vendor/quasar/adb_options.inc')+'\n'+read('/system/vendor/quasar/activate_adb.sh'),'boot_id':read('/proc/sys/kernel/random/boot_id'),'boot_to_recovery':run('if command -v fw_printenv >/dev/null 2>&1; then fw_printenv -n boot_to_recovery 2>/dev/null || true; fi').decode().strip()}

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
