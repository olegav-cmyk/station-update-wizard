"""Install the bundled Bridge, configure providers, and use their existing sign-in flows."""
import asyncio,copy,hashlib,importlib.util,json,os,re,select,socket,socketserver,tarfile,threading,time,urllib.parse,uuid,webbrowser
from pathlib import Path
from core import Device,Q,WizardError,require,save,sha,free_bytes
from model_adapters import application_identity,readonly_root
from bridge_staging import cleanup_stage,cleanup_installers

PACKAGE=Path(__file__).resolve().parent;EXPERT=PACKAGE/'vendor/expert'
spec=importlib.util.spec_from_file_location('bundled_expert',EXPERT/'wizard_core.py');expert=importlib.util.module_from_spec(spec);spec.loader.exec_module(expert)

def package_for(app,host):
    from bridge_build import selected_package,require_current_integration
    if app.coordinator.profiles.get(host,{}).get('experimental_adapter')=='mango':return PACKAGE/'vendor/armv7'
    selected=selected_package(app.private,app.coordinator.profiles.get(host,{}).get('device_id'))
    if selected:require_current_integration(selected)
    return selected or EXPERT

def configure_chat(config,model,reasoning):
    require(re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',model),'Некорректное имя модели.')
    require(reasoning in ['none','low','medium','high','xhigh'],'Неизвестная глубина рассуждения.')
    d=copy.deepcopy(config);d.update(mode='hybrid',llm_api='chatgpt',llm_base_url='https://api.openai.com/v1',llm_chatgpt_auth_file='/data/opt/quasar-bridge/chatgpt-auth.json',llm_model=model,llm_reasoning_effort=reasoning,listen_after_reply=True)
    d['local_progress']={**d.get('local_progress',{}),'enabled':True,'after_ms':2000,'interval_ms':4000}
    d['llm_strip_prefixes']=list(dict.fromkeys([*d.get('llm_strip_prefixes',[]),'спроси у чата']))
    routing=d.setdefault('routing',{});routing.setdefault('default_route','yandex')
    rule={'name':'ask_chat','route':'llm','match':{'regex':r'(?i)^\s*(?:алиса[,\s]+)?спроси\s+у\s+чата(?:[\s,:;.!?—]|$)'}}
    routing['rules']=[r for r in routing.get('rules',[]) if r.get('name')!='ask_chat']+[rule]
    return d

def configure_expert_mode(config,env,mode):
    require(mode in ['expert','act'],'Выберите режим Эксперт или Действуй.')
    d=copy.deepcopy(config);d['mode']='hybrid';d['listen_after_reply']=True
    d['local_progress']={**d.get('local_progress',{}),'enabled':True,'after_ms':2000,'interval_ms':4000}
    routing=d.setdefault('routing',{});routing.setdefault('default_route','yandex')
    rule={'name':'ask_agent','route':'llm','match':{'regex':r'(?i)^\s*(?:алиса[,\s]+)?спроси\s+у\s+агента(?:[\s,:;.!?—]|$)'}}
    routing['rules']=[rule]+[r for r in routing.get('rules',[]) if r.get('name')!='ask_agent']
    env='\n'.join(line for line in env.splitlines() if not re.match(r'^\s*(?:export\s+)?QUASAR_EXPERT_MODE\s*=',line)).rstrip()+'\nQUASAR_EXPERT_MODE='+mode+'\n'
    if not re.search(r'^\s*(?:export\s+)?QUASAR_EXPERT_SESSION=',env,re.M):env+='QUASAR_EXPERT_SESSION=/data/opt/alice-expert/session.json\n'
    return d,env

def retire_bridge_backups(app,host,d,folder,active_sha):
    paths=d.run("find /data/opt/quasar-bridge /data/opt/alice-expert/wizard-backups -maxdepth 5 -type f 2>/dev/null; true").decode().splitlines()
    candidates=sorted({p for p in paths if expert.retired_bridge_path(p)})
    results=[]
    for i,path in enumerate(candidates):
        app.event('application',{'host':host,'message':'Сохранение старой копии Bridge на ПК и освобождение места…'})
        try:result=expert.archive_previous_bridge(d.run,path,folder/'retired-bridge'/(str(i)+'.bin'),active_sha)
        except Exception as error:
            save(folder/'retired-bridge.json',results)
            raise WizardError('Bridge обновлён, но очистка старой копии не завершена. Файлы, не прошедшие проверку, оставлены на колонке. '+str(error)) from error
        results.append(result)
        if result.get('preserved_reason'):app.event('application',{'host':host,'message':result['preserved_reason']})
    save(folder/'retired-bridge.json',results)
    return results

def install_act_support(app,host,mode,package_override=None):
    require(mode in ['expert','act',None],'Неизвестный режим.')
    c=app.coordinator;require(host in c.profiles,'Сохраните подключение.')
    require(not any(j.get('host')==host and j.get('phase') in ['installing','waiting','recovering','interrupted','verify_failed','error'] for j in c.jobs.values()),'Сначала завершите обновление или восстановление.')
    package=Path(package_override) if package_override else package_for(app,host)
    if package_override:
        from bridge_build import require_current_integration
        require_current_integration(package)
    manifest=json.loads((package/'manifest.json').read_text(encoding='utf-8'));binary=package/manifest.get('binary','quasar-bridge-arm64')
    require(manifest.get('act_support_revision')==1 and sha(binary)==manifest['binary_sha256'],'В комплекте нет проверенной сборки Действуй.')
    folder=app.private/'application-backups'/('act-'+uuid.uuid4().hex);stage='/data/opt/quasar-bridge/act-upgrade-'+folder.name[4:];folder.mkdir(parents=True)
    with Device(c.profiles[host]) as d:
        expected_arch='armv7l' if manifest.get('architecture')=='linux-armv7' else 'aarch64'
        require(d.run('id -u').strip()==b'0' and d.run('uname -m').decode().strip()==expected_arch,'Нужны Root SSH и архитектура выбранного модельного пакета.')
        require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0','Выполняется OTA.')
        require(b'--updatesd' not in d.read(Q+'/launch.json'),'Перед обновлением Bridge отключите автоматическое OTA.')
        for p in (['/data/opt/alice-expert/auth.json','/data/opt/alice-expert/session.json'] if mode is not None else [])+['/data/opt/quasar-bridge/app/control.sh']:
            require(d.run('if test -f '+p+'; then echo yes; fi').strip()==b'yes','Сначала установите Эксперта и войдите в Яндекс.')
        task=d.run('if test -f /data/opt/alice-expert/act-task-state.json; then cat /data/opt/alice-expert/act-task-state.json; fi')
        require(not task or not any(v.get('status')=='running' for v in json.loads(task).values() if isinstance(v,dict)),'Дождитесь завершения задачи Действуй перед перезапуском Bridge.')
        before=d.read('/data/opt/quasar-bridge/config.json');env=d.read('/data/opt/quasar-bridge/runtime.env')
        cfg,newenv=configure_expert_mode(json.loads(before),env.decode(),mode) if mode is not None else (json.loads(before),env.decode())
        current=d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0];upgrade=current!=manifest['binary_sha256']
        if upgrade:require(free_bytes(d)>binary.stat().st_size+3*1048576,'Не хватает места для новой сборки Bridge. Сначала используйте очистку.')
        (folder/'config.before').write_bytes(before);(folder/'env.before').write_bytes(env);save(folder/'config.new',cfg);(folder/'env.new').write_text(newenv,encoding='utf-8',newline='\n')
        if mode is None:(folder/'config.new').write_bytes(before)
        save(folder/'manifest.json',{'host':host,'before_sha256':current,'new_sha256':manifest['binary_sha256'],'mode':mode,'remote_backup':stage})
        d.run('umask 077; mkdir -p '+stage)
        for name in ['config.before','env.before','config.new','env.new']:d.put(folder/name,stage+'/'+name)
        if upgrade:
            app.event('application',{'host':host,'message':'Передача сборки Bridge с режимом Действуй…'});d.put(binary,stage+'/bridge.new')
            require(d.run('sha256sum '+stage+'/bridge.new').decode().split()[0]==manifest['binary_sha256'],'Новая сборка повреждена.')
            d.run('ln /data/opt/quasar-bridge/app/bin/quasar-bridge '+stage+'/bridge.previous')
        require(d.read('/data/opt/quasar-bridge/config.json')==before and d.read('/data/opt/quasar-bridge/runtime.env')==env,'Настройки изменились во время подготовки. Повторите операцию.')
        require(d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==current,'Сборка Bridge изменилась во время подготовки.')
        replace='chmod 755 '+stage+'/bridge.new; mv '+stage+'/bridge.new /data/opt/quasar-bridge/app/bin/quasar-bridge' if upgrade else ':'
        restore='cp '+stage+'/bridge.previous /data/opt/quasar-bridge/app/bin/quasar-bridge' if upgrade else ':'
        script=f'''set -eu
changed=0
finish() {{
 rc=$?
 trap - EXIT
 if test "$rc" != 0 && test "$changed" = 1; then
  set +e
  sh /data/opt/quasar-bridge/app/control.sh stop
  {restore}
  cp {stage}/config.before /data/opt/quasar-bridge/config.json
  cp {stage}/env.before /data/opt/quasar-bridge/runtime.env
  sh /data/opt/quasar-bridge/app/control.sh start
 fi
 exit "$rc"
}}
trap finish EXIT
sh /data/opt/quasar-bridge/app/control.sh stop
changed=1
{replace}
cp {stage}/config.new /data/opt/quasar-bridge/config.json
cp {stage}/env.new /data/opt/quasar-bridge/runtime.env
chmod 600 /data/opt/quasar-bridge/config.json /data/opt/quasar-bridge/runtime.env
sh /data/opt/quasar-bridge/app/control.sh check
sh /data/opt/quasar-bridge/app/control.sh start
echo ACT_SUPPORT_READY
'''
        (folder/'apply.sh').write_text(script,encoding='utf-8',newline='\n');d.put(folder/'apply.sh',stage+'/apply.sh')
        app.event('application',{'host':host,'message':'Включение режима и проверка Bridge…'});require(b'ACT_SUPPORT_READY' in d.run('sh '+stage+'/apply.sh',timeout=90),'Не подтверждён запуск. Резервная копия сохранена.')
        health=json.loads(d.run('wget -q -T 6 -O - http://127.0.0.1:8443/healthz'));require(health.get('status')=='ok','Bridge не подтвердил готовность.')
        require(d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==manifest['binary_sha256'],'Не совпала версия Bridge.')
        save(folder/'result.json',{'complete':True,'mode':mode,'sha256':manifest['binary_sha256']})
        retired=retire_bridge_backups(app,host,d,folder,manifest['binary_sha256'])
        app.event('application',{'host':host,'message':'Bridge проверен. Удаление установочных файлов с колонки…'})
        cleanup_stage(d,stage,manifest['binary_sha256'],folder)
        cleanup_installers(app,host,d,manifest['binary_sha256'],folder)
        save(folder/'result.json',{'complete':True,'mode':mode,'sha256':manifest['binary_sha256'],'retired_copies':sum(x.get('removed',False) for x in retired)})

def update_expert(app,host):
    require(host in app.coordinator.profiles,'Сохраните подключение.')
    package_for(app,host)
    with Device(app.coordinator.profiles[host]) as d:
        env=d.read('/data/opt/quasar-bridge/runtime.env').decode()
    modes=re.findall(r'^\s*(?:export\s+)?QUASAR_EXPERT_MODE=(expert|act)\s*$',env,re.M)
    mode=modes[-1] if modes else 'expert'
    install_act_support(app,host,mode)
    return mode

def ensure_bridge(app,host):
    profile=app.coordinator.profiles[host];package=package_for(app,host);manifest=json.loads((package/'manifest.json').read_text(encoding='utf-8'));archive=package/manifest.get('archive','bridge-arm64.tar.gz')
    require(sha(archive)==manifest['install_archive_sha256'],'Повреждён установочный архив Bridge.')
    with Device(profile) as d:
        info=application_identity(d);require(info.get('experimental') or info['firmware'] in expert.SUPPORTED_FW,'Эта прошивка ещё не проверена для установки программ.')
        if info['bridge']:return
        expected_arch='armv7l' if manifest.get('architecture')=='linux-armv7' else 'aarch64'
        require(d.run('uname -m').decode().strip()==expected_arch,'Архитектура установочного пакета не совпала с ядром.')
        free=int(d.run('df -k /data').decode().splitlines()[-1].split()[3])*1024;require(free>38*1024*1024,'Для первичной установки Bridge нужно не менее 38 МиБ свободного места.')
        with tarfile.open(archive) as tf:
            for item in tf:
                require(not item.name.startswith('/') and '..' not in Path(item.name).parts and not item.issym() and not item.islnk(),'Небезопасный путь в архиве Bridge.')
        folder=app.private/'application-backups'/uuid.uuid4().hex;folder.mkdir(parents=True);stage='/data/opt/wizard-app-'+folder.name
        for name,path in [('quasar.cfg',Q+'/quasar.cfg'),('launch.json',Q+'/launch.json')]: (folder/name).write_bytes(d.read(path))
        app.event('application',{'host':host,'message':'Установка Quasar Bridge 0.8.2'})
        d.run('umask 077; mkdir -p '+stage+'/package')
        if manifest.get('test_fixture'):
            fixture=package/manifest['test_fixture'];require(sha(fixture)==manifest['test_fixture_sha256'],'Повреждён пакет ARMv7-тестов.')
            require(free_bytes(d)>manifest['test_binary_bytes']+fixture.stat().st_size+6*1048576,'Для проверки ARMv7-пакета требуется больше свободного места; установка не запускалась.')
            app.event('application',{'host':host,'message':'Проверка ARMv7 и протоколов на станции; рабочий Bridge ещё не заменялся…'})
            try:
                d.put(fixture,stage+'/provider-tests.gz');d.run('gzip -dc '+stage+'/provider-tests.gz > '+stage+'/provider-tests; chmod 700 '+stage+'/provider-tests')
                require(d.run('sha256sum '+stage+'/provider-tests').decode().split()[0]==manifest['test_binary_sha256'],'ARMv7-тест повреждён.')
                result=d.run('GOMAXPROCS=1 GOMEMLIMIT=64MiB '+stage+"/provider-tests -test.v -test.run='Test(APIProvider|Expert|Act|Dual|ChatGPTPersistent)' -test.timeout=100s 2>&1; test_rc=$?; printf '\\nWIZARD_TEST_EXIT=%s\\n' \"$test_rc\"",timeout=115)
                (folder/'armv7-tests.PRIVATE.log').write_bytes(result)
                require(b'WIZARD_TEST_EXIT=0' in result and b'PASS' in result and all(n in result for n in [b'TestAPIProviderProtocols',b'TestActProtocolBothModesAndFallbackRefused',b'TestExpertAuthRenewalPersists',b'TestChatGPTPersistentNewSessionAndRestart']),'Обязательные ARMv7-тесты не прошли; Bridge не устанавливался.')
            finally:d.run('rm -f '+stage+'/provider-tests '+stage+'/provider-tests.gz')
        d.put(archive,stage+'/release.tar.gz')
        script=f'''set -eu
trap 'sync; mount -o remount,ro / || true' EXIT
gzip -dc {stage}/release.tar.gz | tar xf - -C {stage}/package
sh -n {stage}/package/install.sh
mount -o remount,rw /
sh {stage}/package/install.sh
sync
mount -o remount,ro / || true
echo BRIDGE_INSTALLED
'''
        (folder/'install.sh').write_text(script,encoding='utf-8',newline='\n');d.put(folder/'install.sh',stage+'/install.sh');require(b'BRIDGE_INSTALLED' in d.run('sh '+stage+'/install.sh',timeout=180),'Установка Bridge не подтверждена.')
        require(d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==manifest['binary_sha256'],'Бинарник Bridge не совпал с комплектом.')
        d.run('sync; (sleep 2; reboot) >/dev/null 2>&1 &')
    wait_boot(profile)
    with Device(profile) as d:
        app.event('application',{'host':host,'message':'Автозапуск Bridge проверен. Удаление архива и распакованного установщика…'})
        cleanup_stage(d,stage,manifest['binary_sha256'],folder)
        cleanup_installers(app,host,d,manifest['binary_sha256'],folder)

def wait_boot(profile):
    time.sleep(8)
    for _ in range(35):
        try:
            with Device(profile) as d:
                require(readonly_root(d.read('/proc/mounts')),'После загрузки корень не RO.')
                require(b'Bridge healthy' in d.run('sh /data/opt/quasar-bridge/app/control.sh status'),'Bridge не готов.')
                return
        except Exception:time.sleep(3)
    raise WizardError('Не подтверждён автозапуск Bridge после перезагрузки. Резервная копия сохранена.')

def activate_voice(app,host,folder):
    profile=app.coordinator.profiles[host]
    with Device(profile) as d:
        (folder/'quasar.before-voice.cfg').write_bytes(d.read(Q+'/quasar.cfg'))
        # The controller keeps its own endpoint backup. A reboot verifies the final RO state.
        command='set -e; trap \'sync; mount -o remount,ro / || true\' EXIT; mount -o remount,rw /; sh /data/opt/quasar-bridge/app/control.sh apply; sync; mount -o remount,ro / || true; echo VOICE_APPLIED'
        require(b'VOICE_APPLIED' in d.run(command,timeout=60),'Голосовое подключение не подтверждено.')
        require(json.loads(d.read(Q+'/quasar.cfg'))['aliced']['uniProxyUrl']=='ws://127.0.0.1:8443/uni.ws','Голосовой endpoint не совпал.')
        d.run('sync; (sleep 2; reboot) >/dev/null 2>&1 &')
    wait_boot(profile)

class Forwarder(socketserver.ThreadingTCPServer):allow_reuse_address=False;daemon_threads=True
class TunnelHandler(socketserver.BaseRequestHandler):
    def handle(self):
        channel=self.server.transport.open_channel('direct-tcpip',('127.0.0.1',1455),self.client_address,timeout=10)
        try:
            while True:
                ready,_,_=select.select([self.request,channel],[],[],1)
                for source in ready:
                    data=source.recv(65536)
                    if not data:return
                    (channel if source is self.request else self.request).sendall(data)
        finally:channel.close()

class ProviderManager:
    def __init__(self,app):self.app=app;self.sessions={};self.browser=None
    def public(self):return {h:{k:v for k,v in s.items() if k in ['status','message','url','account','provider']} for h,s in self.sessions.items()}
    def configure(self,host,model,reasoning):
        folder=self.app.private/'application-backups'/uuid.uuid4().hex;folder.mkdir(parents=True)
        with Device(self.app.coordinator.profiles[host]) as d:
            before=d.read('/data/opt/quasar-bridge/config.json');(folder/'config.before.json').write_bytes(before)
            save(folder/'config.new.json',configure_chat(json.loads(before),model,reasoning));d.put(folder/'config.new.json','/data/opt/quasar-bridge/config.json')
            try:d.run('sh /data/opt/quasar-bridge/app/control.sh check; sh /data/opt/quasar-bridge/app/control.sh restart')
            except Exception:
                d.put(folder/'config.before.json','/data/opt/quasar-bridge/config.json');d.run('sh /data/opt/quasar-bridge/app/control.sh restart');raise
    def chatgpt(self,host,model,reasoning):
        app=self.app;ensure_bridge(app,host);folder=app.private/'application-backups'/uuid.uuid4().hex;folder.mkdir(parents=True);s={'provider':'chatgpt','status':'preparing','message':'Подготовка ChatGPT'};self.sessions[host]=s
        with Device(app.coordinator.profiles[host]) as d:
            before=d.read('/data/opt/quasar-bridge/config.json');(folder/'config.before.json').write_bytes(before)
            cfg=configure_chat(json.loads(before),model,reasoning);save(folder/'config.new.json',cfg);stage='/data/opt/quasar-bridge/config.wizard-new';d.put(folder/'config.new.json',stage)
            d.run('cp -p /data/opt/quasar-bridge/config.json /data/opt/quasar-bridge/config.before-wizard.json; mv '+stage+' /data/opt/quasar-bridge/config.json; chmod 600 /data/opt/quasar-bridge/config.json')
            try:d.run('sh /data/opt/quasar-bridge/app/control.sh check')
            except Exception:
                d.put(folder/'config.before.json','/data/opt/quasar-bridge/config.json');raise
            # Binding fails early if another application owns the official callback port.
            try:tunnel=Forwarder(('127.0.0.1',1455),TunnelHandler)
            except OSError:raise WizardError('Порт входа 1455 занят. Закройте прежний туннель/вход ChatGPT и повторите.')
            tunnel.transport=d.client.get_transport();threading.Thread(target=tunnel.serve_forever,daemon=True).start()
            _,out,err=d.client.exec_command('echo $$; exec sh /data/opt/quasar-bridge/app/control.sh chatgpt-login',timeout=900)
            login_pid=out.readline().strip();require(login_pid.isdigit(),'Не получен PID программы входа.')
            channel=out.channel;buffer='';deadline=time.monotonic()+900
            try:
                while time.monotonic()<deadline:
                    if s.get('cancel'):raise WizardError('Вход ChatGPT отменён.')
                    if channel.recv_ready():buffer+=channel.recv(16384).decode(errors='replace')
                    if channel.recv_stderr_ready():channel.recv_stderr(16384)
                    require(len(buffer)<131072,'Неожиданный ответ программы входа.')
                    urls=re.findall(r'https://[^\s<>\"\x1b]+',buffer)
                    for url in urls:
                        p=urllib.parse.urlsplit(url)
                        if p.hostname=='auth.openai.com' and not p.username and not s.get('url'):
                            s.update(status='waiting_login',url=url,message='Завершите вход на официальной странице OpenAI');webbrowser.open(url)
                    if channel.exit_status_ready() and not channel.recv_ready():break
                    time.sleep(.15)
                require(channel.exit_status_ready(),'Истекло время входа ChatGPT. Можно повторить вход.')
                require(channel.recv_exit_status()==0,'Вход ChatGPT не завершён. Прежние авторизации не удалялись.')
            finally:
                if not channel.exit_status_ready():
                    try:
                        cmd=d.read('/proc/'+login_pid+'/cmdline')
                        if b'-chatgpt-auth' in cmd and b'login' in cmd:d.run('kill '+login_pid)
                    except Exception:pass
                channel.close();tunnel.shutdown();tunnel.server_close();s.pop('url',None)
            d.run('sh /data/opt/quasar-bridge/app/control.sh restart',timeout=60)
            activate_voice(app,host,folder)
            # One actual provider check; native voice is verified separately by the owner.
            installer=expert.Installer(EXPERT,app.private,{},lambda *a:None)
            with Device(app.coordinator.profiles[host]) as verified:answer=installer.query(verified.client,'спроси у чата, сколько будет два плюс два? Ответь только числом.')
            require(re.sub(r'[^а-я0-9]','',answer['answer'].lower()) in ['4','четыре'],'ChatGPT не подтвердил контрольный ответ.')
            s.update(status='complete',message='ChatGPT установлен, вход и контрольный ответ подтверждены')
    def expert_open(self,host):
        if not self.browser:self.browser=ExpertBrowser(self.app.private/'expert-browser')
        self.browser.submit(self.browser.open()).result(65);self.sessions[host]={'provider':'expert','status':'waiting_login','message':'Войдите в Яндекс в открывшемся окне. Подтверждение проверяется автоматически.'}
        deadline=time.monotonic()+900
        while time.monotonic()<deadline:
            if self.sessions[host].get('cancel'):raise WizardError('Вход Яндекса отменён.')
            try:self.expert_check(host);return
            except ExpertWindowClosed:raise
            except (expert.WizardError,WizardError):time.sleep(3)
        raise WizardError('Истекло время входа Яндекса; можно открыть вход заново.')
    def expert_check(self,host):
        require(self.browser is not None,'Сначала откройте вход Яндекса.');login,auth,session=self.browser.submit(self.browser.capture()).result(100)
        self.sessions[host]={'provider':'expert','status':'authorized','account':login,'message':'Аккаунт подтверждён. Можно установить Алису-Эксперта.'}
    def expert_install(self,host):
        require(self.browser is not None and self.sessions.get(host,{}).get('status')=='authorized','Сначала подтвердите аккаунт Яндекса.')
        login,auth,session=self.browser.submit(self.browser.capture()).result(100);require(login==self.sessions[host].get('account'),'Аккаунт изменился. Подтвердите вход заново.')
        ensure_bridge(self.app,host);p=self.app.coordinator.profiles[host];config={'ssh_key':p['key']}
        with Device(p) as checked:approved=application_identity(checked)
        with Device(p) as d:
            before=d.read('/data/opt/quasar-bridge/config.json');cfg,_=configure_expert_mode(json.loads(before),'','expert')
            folder=self.app.private/'application-backups'/uuid.uuid4().hex;folder.mkdir(parents=True);(folder/'config.before.json').write_bytes(before);save(folder/'config.expert.json',cfg);d.put(folder/'config.expert.json','/data/opt/quasar-bridge/config.json')
            d.run('if test ! -f /data/opt/quasar-bridge/runtime.env; then printf "GOMAXPROCS=1\\nGOMEMLIMIT=64MiB\\n" > /data/opt/quasar-bridge/runtime.env; chmod 600 /data/opt/quasar-bridge/runtime.env; fi')
        class IntegratedInstaller(expert.Installer):
            def connect(self,target):
                device=Device(p);device.__enter__();return device.client
            def verify(self,c):
                health=json.loads(self.command(c,'wget -q -T 6 -O - http://127.0.0.1:8443/healthz'));require(health.get('status')=='ok','Bridge не готов.')
                answer=self.query(c,'спроси у эксперта, сколько будет два умножить на одиннадцать? Ответь числом.')
                require(re.sub(r'[^а-я0-9]','',answer['answer'].lower()) in ['22','двадцатьдва'],'Эксперт не подтвердил контрольный ответ.')
                status=json.loads(self.command(c,'cat /data/opt/alice-expert/auth-status.json'));require(status.get('state')=='signed_in','Не подтверждён вход Эксперта.')
                present=self.command(c,'if test -f /data/opt/quasar-bridge/chatgpt-auth.json; then echo YES; fi').strip()==b'YES'
                return {'expert':answer,'chatgpt':self.query(c,'спроси у чата, сколько будет два плюс два? Ответь числом.') if present else {'not_installed':True},'auth_state':'signed_in','alice_default':health.get('routing_default_route')=='yandex'}
        install=IntegratedInstaller(package_for(self.app,host),self.app.private/'expert',config,lambda name,text:self.app.event('application',{'host':host,'message':text}))
        if approved.get('experimental'):
            install.extra_firmware={approved['firmware']};install.extra_architectures={'armv7l'} if p.get('experimental_adapter')=='mango' else set()
        try:
            result=install.apply({'host':host,'name':p.get('name',host),'port':p.get('port',2222),'known_hosts':p['known_hosts'],'host_alias':p.get('alias','')},auth,session,reboot=False)
            activate_voice(self.app,host,folder)
            with Device(p) as d:result['checks']=install.verify(d.client)
            result['reboot_verified']=True
        except Exception:
            try:
                with Device(p) as d:
                    if 'result' in locals():d.run('sh '+result['rollback_dir']+'/restore.sh')
                    d.put(folder/'config.before.json','/data/opt/quasar-bridge/config.json');d.run('sh /data/opt/quasar-bridge/app/control.sh restart')
            except Exception:pass
            raise
        save(self.app.private/'expert'/('result-'+host+'.json'),result)
        # Retire binaries only after the outer voice/reboot verification succeeded.
        with Device(p) as d:
            result['retired_copies']=retire_bridge_backups(self.app,host,d,folder,result['binary_sha256'])
            cleanup_installers(self.app,host,d,result['binary_sha256'],folder)
        save(self.app.private/'expert'/('result-'+host+'.json'),result);self.sessions[host].update(status='complete',message='Алиса-Эксперт установлена и проверена после перезагрузки')

class ExpertWindowClosed(WizardError):pass

class ExpertBrowser:
    def __init__(self,private):self.private=Path(private);self.private.mkdir(parents=True,exist_ok=True);self.loop=asyncio.new_event_loop();self.context=None;self.page=None;self.runtime=None;threading.Thread(target=self.loop.run_forever,daemon=True).start()
    def submit(self,coro):return asyncio.run_coroutine_threadsafe(coro,self.loop)
    def context_closed(self,context):
        if self.context is context:self.context=None;self.page=None
    async def open(self):
        if self.context:
            try:
                if self.page is None or self.page.is_closed():
                    self.page=await self.context.new_page()
                    await self.page.goto('https://alice.yandex.ru/?model=alice-agents-expert',wait_until='domcontentloaded',timeout=45000)
                await self.page.bring_to_front();return
            except Exception as error:
                if type(error).__name__!='TargetClosedError':raise
        # A closed window leaves the persistent profile intact, but its old runtime must stop.
        await self.close()
        from playwright.async_api import async_playwright
        self.runtime=await async_playwright().start();channel='chrome'
        if os.name=='nt' and not (Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Google/Chrome/Application/chrome.exe').exists():channel='msedge'
        self.context=await self.runtime.chromium.launch_persistent_context(str(self.private/'profile'),channel=channel,headless=False,no_viewport=True)
        context=self.context;context.on('close',lambda *_:self.context_closed(context))
        self.page=context.pages[0] if context.pages else await context.new_page()
        try:await self.page.goto('https://alice.yandex.ru/?model=alice-agents-expert',wait_until='domcontentloaded',timeout=45000)
        except Exception as error:
            if type(error).__name__!='TargetClosedError':raise
            await self.close();raise ExpertWindowClosed('Окно входа Яндекса закрыто. Повторите «Установить Алису-Эксперт», чтобы открыть его заново.') from error
    async def capture(self):
        if self.context is None:raise ExpertWindowClosed('Окно входа Яндекса закрыто. Повторите «Установить Алису-Эксперт», чтобы открыть его заново.')
        try:return await self.capture_current()
        except Exception as error:
            if type(error).__name__!='TargetClosedError':raise
            await self.close();raise ExpertWindowClosed('Окно входа Яндекса закрыто. Повторите «Установить Алису-Эксперт», чтобы открыть его заново.') from error
    async def capture_current(self):
        require(self.context is not None,'Сначала откройте вход Яндекса.')
        response=await self.context.request.get('https://alice.yandex.ru/?model=alice-agents-expert',timeout=30000);require(response.status==200,'Яндекс временно недоступен.')
        html=await response.text();cookies=await self.context.cookies('https://alice.yandex.ru');login,auth=expert.make_auth(html,cookies);key=None
        for src in re.findall(r'<script[^>]+src=["\']([^"\']+)',html):
            src=urllib.parse.urljoin('https://alice.yandex.ru/',src)
            if urllib.parse.urlsplit(src).hostname!='yastatic.net' or 'main-chunk' not in src:continue
            r=await self.context.request.get(src,timeout=30000);text=await r.text();m=re.search(r'apiKey\s*:\s*["\']([0-9a-f-]{36})["\']',text)
            if m:key=m[1];break
        require(key is not None,'Структура входа Яндекса изменилась; требуется проверка совместимости.')
        return login,auth,expert.make_session(json.loads((EXPERT/'session.template.json').read_text(encoding='utf-8')),html,key)
    async def close(self):
        context,runtime=self.context,self.runtime;self.context=None;self.page=None;self.runtime=None
        try:
            if context:
                try:await context.close()
                except Exception as error:
                    if type(error).__name__!='TargetClosedError':raise
        finally:
            if runtime:await runtime.stop()
