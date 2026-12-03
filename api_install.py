"""Configure official DeepSeek/Gemini APIs without changing other providers."""
import copy,json,re,uuid
from core import Device,WizardError,require,save

NAMES={'deepseek':'DeepSeek','gemini':'Google Gemini'}
DEFAULT_MODELS={'deepseek':'deepseek-flash','gemini':'gemini-3.8-flash'}
PREFIXES={'deepseek':'дипсика|дипсик|deepseek','gemini':'гемини|джемини|gemini'}
BRIDGE='/data/opt/quasar-bridge';AUTH=BRIDGE+'/api-providers.json'

def validate_options(provider,key,model):
    require(provider in NAMES,'Неизвестный API-помощник.')
    require(isinstance(key,str) and re.fullmatch(r'[!-~]{16,4096}',key),'Введите действующий API-ключ сервиса без пробелов.')
    require(isinstance(model,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',model),'Проверьте идентификатор модели.')

def validate_credentials(provider,key,model,credentials=None):
    if credentials is None:
        validate_options(provider,key,model);return {'auth_mode':'api_key','api_key':key}
    validate_options(provider,'validation-only-key',model)
    require(isinstance(credentials,dict) and credentials.get('auth_mode')=='account','Неверный способ входа.')
    fields=['account_token'] if provider=='deepseek' else ['refresh_token','client_id','client_secret','project']
    for field in fields:require(isinstance(credentials.get(field),str) and 0<len(credentials[field])<=8192 and all(33<=ord(c)<=126 for c in credentials[field]),'Аккаунт не выдал необходимые данные автономного доступа.')
    return {'auth_mode':'account',**{field:credentials[field] for field in fields}}

def configure(cfg,env,providers,provider,key,model,credentials=None):
    credential=validate_credentials(provider,key,model,credentials);cfg=copy.deepcopy(cfg);providers=copy.deepcopy(providers)
    require(isinstance(providers,dict),'Файл API-провайдеров повреждён.')
    providers[provider]={**credential,'model':model,'max_tokens':1024}
    cfg['mode']='hybrid';cfg['listen_after_reply']=True
    cfg['local_progress']={**cfg.get('local_progress',{}),'enabled':True,'after_ms':2000,'interval_ms':4000}
    routing=cfg.setdefault('routing',{});require(routing.get('default_route','yandex')=='yandex','Сначала верните штатную Алису маршрутом по умолчанию.')
    routing.setdefault('default_route','yandex');rule={'name':'ask_'+provider,'route':'llm','match':{'regex':r'(?i)^\s*(?:алиса[,\s]+)?спроси\s+у\s+(?:'+PREFIXES[provider]+r')(?:[\s,:;.!?—]|$)'}}
    routing['rules']=[rule]+[r for r in routing.get('rules',[]) if r.get('name')!='ask_'+provider]
    env='\n'.join(x for x in env.splitlines() if not re.match(r'^\s*(?:export\s+)?QUASAR_API_PROVIDERS\s*=',x)).rstrip()+'\nQUASAR_API_PROVIDERS='+AUTH+'\n'
    return cfg,env,providers

def install(app,host,provider,key,model,credentials=None):
    validate_credentials(provider,key,model,credentials)
    from applications import ensure_bridge,install_act_support,expert,EXPERT
    manifest=json.loads((EXPERT/'manifest.json').read_text(encoding='utf-8'));require(manifest.get('api_providers_revision')==1,'В комплекте нет Bridge с поддержкой DeepSeek/Gemini.')
    ensure_bridge(app,host)
    with Device(app.coordinator.profiles[host]) as d:
        env=d.read(BRIDGE+'/runtime.env').decode();has_expert=d.run('if test -s /data/opt/alice-expert/auth.json && test -s /data/opt/alice-expert/session.json; then echo yes; fi').strip()==b'yes'
        modes=re.findall(r'^\s*(?:export\s+)?QUASAR_EXPERT_MODE=(expert|act)\s*$',env,re.M)
    install_act_support(app,host,(modes[-1] if modes else 'expert') if has_expert else None)
    folder=app.private/'application-backups'/('install-'+provider+'-'+uuid.uuid4().hex);folder.mkdir(parents=True);stage=BRIDGE+'/api-install-'+folder.name.rsplit('-',1)[-1]
    with Device(app.coordinator.profiles[host]) as d:
        before=d.read(BRIDGE+'/config.json');env=d.read(BRIDGE+'/runtime.env');present=d.run('if test -f '+AUTH+'; then echo yes; fi').strip()==b'yes';auth=d.read(AUTH) if present else b'{}'
        try:providers=json.loads(auth)
        except ValueError:raise WizardError('Прежний файл API-провайдеров повреждён. Он оставлен без изменений.')
        cfg,newenv,providers=configure(json.loads(before),env.decode(),providers,provider,key,model,credentials)
        (folder/'config.before').write_bytes(before);(folder/'env.before').write_bytes(env);(folder/'api.before.PRIVATE.json').write_bytes(auth)
        save(folder/'config.new',cfg);(folder/'env.new').write_text(newenv,encoding='utf-8',newline='\n');save(folder/'api.new.PRIVATE.json',providers)
        d.run('umask 077; mkdir '+stage)
        for name in ['config.before','env.before','api.before.PRIVATE.json','config.new','env.new','api.new.PRIVATE.json']:d.put(folder/name,stage+'/'+name)
        rollback=f'''set -eu
cp {stage}/config.before {BRIDGE}/config.json
cp {stage}/env.before {BRIDGE}/runtime.env
{('cp '+stage+'/api.before.PRIVATE.json '+AUTH) if present else ('rm -f '+AUTH)}
sh {BRIDGE}/app/control.sh restart
'''
        (folder/'rollback.sh').write_text(rollback,encoding='utf-8',newline='\n');d.put(folder/'rollback.sh',stage+'/rollback.sh')
        require(d.read(BRIDGE+'/config.json')==before and d.read(BRIDGE+'/runtime.env')==env,'Настройки изменились. Повторите установку.')
        try:
            d.run('set -e; cp '+stage+'/config.new '+BRIDGE+'/config.json; cp '+stage+'/env.new '+BRIDGE+'/runtime.env; cp '+stage+'/api.new.PRIVATE.json '+AUTH+'; chmod 600 '+AUTH+'; sh '+BRIDGE+'/app/control.sh check; sh '+BRIDGE+'/app/control.sh restart')
            app.event('application',{'host':host,'message':'Проверка API-доступа '+NAMES[provider]+' контрольным вопросом…'})
            answer=expert.Installer(EXPERT,app.private,{},lambda *a:None).query(d.client,'спроси у '+{'deepseek':'дипсика','gemini':'гемини'}[provider]+', сколько будет два плюс два? Ответь только числом.')
            require(re.sub(r'[^а-яё0-9]','',answer['answer'].lower()) in ['4','четыре'],'Сервис не подтвердил контрольный ответ. Проверьте ключ, баланс и доступность модели.')
        except Exception as error:
            try:d.run('sh '+stage+'/rollback.sh',timeout=60)
            except Exception:raise WizardError('Не подтверждён возврат настроек. Приватная копия сохранена: '+str(folder)) from error
            raise WizardError('Установка '+NAMES[provider]+' не завершена. Прежние помощники и настройки восстановлены; проверьте ключ, модель и доступ к API.') from error
        d.run('test ! -L '+stage+' && rm -rf '+stage+' && sync')
    ensure_voice(app,host,folder)
    save(folder/'result.json',{'installed':True,'provider':provider,'model':model,'api_verified':True,'voice_endpoint_verified':True})

def ensure_voice(app,host,folder):
    from applications import activate_voice
    with Device(app.coordinator.profiles[host]) as d:
        active=json.loads(d.read('/system/vendor/quasar/quasar.cfg')).get('aliced',{}).get('uniProxyUrl')=='ws://127.0.0.1:8443/uni.ws'
    if not active:
        app.event('application',{'host':host,'message':'API-доступ проверен. Подключение голосового вызова Bridge и проверка после перезагрузки…'})
        activate_voice(app,host,folder)

def update(app,host,provider):
    require(provider in NAMES,'Неизвестный API-помощник.')
    with Device(app.coordinator.profiles[host]) as d:
        try:cfg=json.loads(d.read(AUTH))[provider]
        except Exception:raise WizardError('Сначала установите '+NAMES.get(provider,provider)+' и задайте API-ключ.')
    install(app,host,provider,cfg.get('api_key',''),cfg.get('model',DEFAULT_MODELS[provider]),cfg if cfg.get('auth_mode')=='account' else None)
