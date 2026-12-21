"""Remove one known integration, retaining the shared Bridge and a PC backup."""
import copy,json,re,shlex,tarfile,time,uuid
from pathlib import Path
from core import Device,Q,WizardError,require,save,sha,canonical_paths

BRIDGE='/data/opt/quasar-bridge'
CONTROL='sh '+BRIDGE+'/app/control.sh'
APPS={
 'chatgpt':{'name':'ChatGPT','paths':[BRIDGE+'/chatgpt-auth.json',BRIDGE+'/chatgpt-auth.json.lock',BRIDGE+'/chatgpt-chats'],'rule':'ask_chat','prefix':'спроси у чата'},
 'expert':{'name':'Алиса-Эксперт','paths':['/data/opt/alice-expert'],'rule':'ask_expert','prefix':'спроси у эксперта'},
 'amnezia':{'name':'AmneziaWG','paths':['/data/opt/amneziawg','/etc/init.d/S95amneziawg-chatgpt']},
 'deepseek':{'name':'DeepSeek','paths':[BRIDGE+'/deepseek-chats'],'rule':'ask_deepseek','prefix':'спроси у китайца','legacy_prefixes':['спроси у дипсика','спроси у дипсик'],'api_provider':'deepseek'},
 'gemini':{'name':'Google Gemini','paths':[],'rule':'ask_gemini','prefix':'спроси у гемини','api_provider':'gemini'},
}

def without_app(config,env,app):
    require(app in APPS,'Неизвестное приложение для удаления.')
    cfg=copy.deepcopy(config)
    if app in ['chatgpt','expert','deepseek','gemini']:
        route=cfg.setdefault('routing',{})
        removed_rules={APPS[app]['rule']}|({'ask_agent'} if app=='expert' else set())
        route['rules']=[r for r in route.get('rules',[]) if r.get('name') not in removed_rules]
        if app=='chatgpt' and route.get('default_route')=='llm':route['default_route']='yandex'
        prefixes=[APPS[app].get('prefix')]+APPS[app].get('legacy_prefixes',[])
        cfg['llm_strip_prefixes']=[s for s in cfg.get('llm_strip_prefixes',[]) if s not in prefixes]
    if app=='expert':
        env='\n'.join(line for line in env.splitlines() if not re.match(r'^\s*(?:export\s+)?QUASAR_EXPERT_(?:SESSION|MODE)\s*=',line))+'\n'
    return cfg,env

def without_api_provider(providers,application):
    require(application in ['deepseek','gemini'],'Неизвестный API-помощник.')
    require(isinstance(providers,dict),'Файл API-провайдеров повреждён.')
    result=copy.deepcopy(providers);result.pop(application,None);return result

def vpn_env(env,vpn_config):
    """Detach only proxy endpoints proven to belong to this VPN."""
    endpoints=set()
    def collect(value):
        if isinstance(value,dict):
            for v in value.values():collect(v)
        elif isinstance(value,list):
            for v in value:collect(v)
        elif isinstance(value,str):
            endpoints.update(re.findall(r'(?:127\.0\.0\.1|localhost):\d+',value))
    collect(vpn_config);lines=[]
    for line in env.splitlines():
        match=re.match(r'^\s*(?:export\s+)?(?:HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|http_proxy|https_proxy|all_proxy)\s*=\s*(.*)$',line)
        if match:
            local=re.search(r'(?:127\.0\.0\.1|localhost):\d+',match[1])
            if local:
                require(local[0] in endpoints,'Локальный proxy в runtime.env не удалось связать с AmneziaWG. Удаление остановлено; проверьте настройки proxy.')
                continue
        lines.append(line)
    return '\n'.join(lines)+'\n'

def removal_script(app,stage,paths,has_config,has_env,bridge,vpn_running,has_api=False):
    require(app in APPS and re.fullmatch(r'/data/opt/wizard-remove-[0-9a-f]{32}',stage),'Неверная область удаления.')
    require(set(paths)<=set(APPS[app]['paths']),'Путь не относится к выбранному приложению.')
    move=[];restore=[]
    for i,path in enumerate(paths):
        target=shlex.quote(path);stored=stage+'/removed-'+str(i)
        move.append('mv '+target+' '+stored)
        restore.append('if test -e '+stored+'; then mv '+stored+' '+target+'; fi')
    api_path=BRIDGE+'/api-providers.json'
    config_restore=('cp '+stage+'/config.before '+BRIDGE+'/config.json\n') if has_config else ''
    env_restore=('cp '+stage+'/env.before '+BRIDGE+'/runtime.env\n') if has_env else ''
    api_restore=('cp '+stage+'/api.before '+api_path+'\nchmod 600 '+api_path+'\n') if has_api else ''
    config_apply=('cp '+stage+'/config.new '+BRIDGE+'/config.json\nchmod 600 '+BRIDGE+'/config.json\n') if has_config else ''
    env_apply=('cp '+stage+'/env.new '+BRIDGE+'/runtime.env\nchmod 600 '+BRIDGE+'/runtime.env\n') if has_env else ''
    api_apply=('cp '+stage+'/api.new '+api_path+'\nchmod 600 '+api_path+'\n') if has_api else ''
    stop=CONTROL+' stop' if bridge else ':'
    start=CONTROL+' check\n'+CONTROL+' start' if bridge else ':'
    vpn_stop='''vpn_process() {
 case "$(readlink "$1" 2>/dev/null)" in
  /data/opt/amneziawg/amneziawg-chatgpt-proxy|/bkupgrade/data/opt/amneziawg/amneziawg-chatgpt-proxy) return 0;;
  *) return 1;;
 esac
}
for proc in /proc/[0-9]*/exe; do
 if vpn_process "$proc"; then
  pid=${proc#/proc/}; pid=${pid%/exe}; kill "$pid"
  count=0
  while vpn_process "/proc/$pid/exe"; do
   count=$((count+1)); test "$count" -lt 15; sleep 1
  done
 fi
done''' if app=='amnezia' else ':'
    vpn_restore='sh /etc/init.d/S95amneziawg-chatgpt start' if vpn_running else ':'
    system_write=any(path.startswith('/etc/') for path in paths)
    mount_rw='mount -o remount,rw /' if system_write else ':'
    mount_ro='mount -o remount,ro /' if system_write else ':'
    return f'''#!/bin/sh
set -eu
umask 077
test "$(id -u)" = 0
test "$(fw_printenv -n boot_to_recovery)" = 0
test ! -L {stage}
finish() {{
 code=$?
 trap - EXIT
 if test "$code" != 0; then
  set +e
  {mount_rw}
  {stop}
  {config_restore}{env_restore}{api_restore}{chr(10).join(restore)}
  {vpn_restore}
  {start}
  sync
  {mount_ro} || exit 1
 fi
 exit "$code"
}}
trap finish EXIT
{mount_rw}
{stop}
{vpn_stop}
{chr(10).join(move)}
{config_apply}{env_apply}{api_apply}{start}
sync
{mount_ro}
echo APPLICATION_REMOVED
'''

def remove(app,host,application,confirmation):
    require(application in APPS,'Неизвестное приложение для удаления.')
    label=APPS[application]['name'];require(confirmation==application,'Подтвердите удаление выбранного приложения.')
    c=app.coordinator;require(host in c.profiles,'Сначала сохраните подключение.')
    require(not any(j.get('host')==host and j.get('phase') in ['installing','waiting','recovering','interrupted','verify_failed','error'] for j in c.jobs.values()),'Сначала завершите обновление или восстановление станции.')
    folder=app.private/'application-backups'/('remove-'+uuid.uuid4().hex);stage='/data/opt/wizard-remove-'+folder.name[7:]
    with Device(c.profiles[host]) as d:
        info=d.identity();require(d.run('id -u').strip()==b'0','Для удаления нужен Root по SSH.')
        require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0','На станции уже выполняется обновление.')
        present=lambda path:d.run('if test -e '+shlex.quote(path)+'; then echo yes; fi').strip()==b'yes'
        targets=[p for p in APPS[application]['paths'] if present(p)]
        has_config=present(BRIDGE+'/config.json');has_env=present(BRIDGE+'/runtime.env');bridge=present(BRIDGE+'/app/control.sh')
        require(application=='amnezia' or (has_config and bridge),'Для удаления интеграции нужен установленный Bridge.')
        api_provider=APPS[application].get('api_provider');api_path=BRIDGE+'/api-providers.json'
        api_raw=d.read(api_path) if api_provider and present(api_path) else None;modify_api=False;new_api_raw=None
        if api_raw:
            try:providers=json.loads(api_raw)
            except ValueError:raise WizardError('Файл API-провайдеров повреждён. Удаление остановлено.')
            require(isinstance(providers,dict),'Файл API-провайдеров повреждён. Удаление остановлено.')
            if api_provider in providers:
                modify_api=True;new_api_raw=(json.dumps(without_api_provider(providers,api_provider),ensure_ascii=False,indent=2)+'\n').encode()
        # Never follow a replaced directory or an unexpected credentials symlink.
        protected=targets+([BRIDGE+'/config.json'] if has_config else [])+([BRIDGE+'/runtime.env'] if has_env else [])+([api_path] if modify_api else [])
        for path in protected:
            require(d.run('readlink -f '+shlex.quote(path)).decode().strip() in canonical_paths(path),'Неожиданный путь или ссылка. Удаление остановлено.')
            d.run('test ! -L '+shlex.quote(path))
        raw=d.read(BRIDGE+'/config.json') if has_config else None;envraw=d.read(BRIDGE+'/runtime.env') if has_env else None
        cfg,env=without_app(json.loads(raw) if raw else {},envraw.decode() if envraw else '',application)
        if api_provider:require(modify_api or targets or any(r.get('name')==APPS[application]['rule'] for r in cfg.get('routing',{}).get('rules',[])),'Выбранный помощник не установлен. Проверьте карточку станции.')
        if application=='amnezia':
            vpn_cfg=json.loads(d.read('/data/opt/amneziawg/proxy-config.json')) if present('/data/opt/amneziawg/proxy-config.json') else {}
            env=vpn_env(env,vpn_cfg)
        folder.mkdir(parents=True);app.event('application',{'host':host,'message':'Сохранение резервной копии '+label+' на ПК…'})
        paths=protected
        require(paths,'Файлы приложения уже отсутствуют.')
        archive=folder/'backup.PRIVATE.tar'
        _,out,err=d.client.exec_command('tar -cf - -C / '+' '.join(shlex.quote(p.lstrip('/')) for p in paths),timeout=300)
        with archive.open('wb') as f:
            while chunk:=out.read(1024*1024):f.write(chunk)
        err.read();require(out.channel.recv_exit_status()==0,'Резервная копия не завершена. Удаление не начиналось.')
        with tarfile.open(archive,'r:') as tf:
            members=tf.getmembers();names={m.name.rstrip('/') for m in members}
            require(all(p.lstrip('/') in names for p in paths),'Резервная копия неполна. Удаление не начиналось.')
            for member in members:
                require(not member.name.startswith('/') and '..' not in Path(member.name).parts,'Небезопасный путь в резервной копии.')
                if member.isfile():
                    stream=tf.extractfile(member)
                    while stream.read(1024*1024):pass
        save(folder/'manifest.json',{'application':application,'device_id':info['device_id'],'firmware':info['firmware'],'paths':paths,'remote_stage':stage,'sha256':sha(archive),'created':time.time()})
        # Snapshot guards: do not overwrite credentials/config changed during the backup.
        if raw is not None:require(d.read(BRIDGE+'/config.json')==raw,'Конфигурация изменилась во время копирования; повторите удаление.')
        if envraw is not None:require(d.read(BRIDGE+'/runtime.env')==envraw,'Среда Bridge изменилась; повторите удаление.')
        if modify_api:require(d.read(api_path)==api_raw,'Файл API-провайдеров изменился во время копирования; повторите удаление.')
        vpn_running=application=='amnezia' and b'yes' in d.run('for p in /proc/[0-9]*/exe; do case "$(readlink "$p" 2>/dev/null)" in /data/opt/amneziawg/amneziawg-chatgpt-proxy|/bkupgrade/data/opt/amneziawg/amneziawg-chatgpt-proxy) echo yes;; esac; done')
        if vpn_running:require(present('/etc/init.d/S95amneziawg-chatgpt'),'Не найден сценарий восстановления работающей AmneziaWG.')
        d.run('umask 077; mkdir '+stage)
        for name,local,data in [('config.before','config.before',raw),('env.before','env.before',envraw),('api.before','api.before.PRIVATE.json',api_raw if modify_api else None),('config.new','config.new',(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n').encode() if raw is not None else None),('env.new','env.new',env.encode() if envraw is not None else None),('api.new','api.new.PRIVATE.json',new_api_raw)]:
            if data is not None:
                path=folder/local;path.write_bytes(data);d.put(path,stage+'/'+name)
        script=removal_script(application,stage,targets,has_config,has_env,bridge,vpn_running,modify_api)
        (folder/'remove.sh').write_text(script,encoding='utf-8',newline='\n');d.put(folder/'remove.sh',stage+'/remove.sh')
        app.event('application',{'host':host,'message':'Удаление '+label+' и проверка запуска Bridge…'})
        require(b'APPLICATION_REMOVED' in d.run('sh '+stage+'/remove.sh',timeout=180),'Удаление не подтверждено. Резервная копия сохранена.')
        require(b'ubi0:rootfs / ubifs ro,' in d.read('/proc/mounts'),'Не подтверждён режим RO после удаления. Резервная копия сохранена.')
        if bridge:require(b'Bridge healthy' in d.run(CONTROL+' status'),'Не подтверждён запуск Bridge после удаления.')
        if modify_api:
            try:remaining=json.loads(d.read(api_path))
            except Exception:raise WizardError('Не удалось проверить файл API-провайдеров после удаления. Резервная копия сохранена.') from None
            require(isinstance(remaining,dict) and api_provider not in remaining,'Подключение помощника осталось в файле API. Резервная копия сохранена.')
        # Only the transaction's own directory is removed; archive is already verified on PC.
        require(re.fullmatch(r'/data/opt/wizard-remove-[0-9a-f]{32}',stage),'Неверная область очистки.')
        d.run('set -e; test ! -L '+stage+'; rm -rf '+stage+'; sync')
        for path in targets:require(not present(path),'Остались файлы приложения. Проверьте резервную копию.')
        if application in ['chatgpt','expert']:app.providers.sessions.pop(host,None)
        save(folder/'result.json',{'removed':True,'application':application,'backup_sha256':sha(archive),'finished':time.time()})
    return label
