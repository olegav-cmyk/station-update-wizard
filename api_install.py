"""Configure official DeepSeek/Gemini APIs without changing other providers."""
import copy,json,re,traceback,urllib.request,urllib.error,urllib.parse,uuid
from core import Device,WizardError,require,save

NAMES={'deepseek':'DeepSeek','gemini':'Google Gemini'}
DEFAULT_MODELS={'deepseek':'deepseek-flash','gemini':'gemini-3.8-flash'}
PREFIXES={'deepseek':'китайца|китаец|китайцу|дипсика|дипсик|deepseek','gemini':'гемини|джемини|gemini'}
REASONING={'none','low','medium','high','xhigh'}
BRIDGE='/data/opt/quasar-bridge';AUTH=BRIDGE+'/api-providers.json'

def validate_options(provider,key,model):
    require(provider in NAMES,'Неизвестный API-помощник.')
    require(isinstance(key,str) and re.fullmatch(r'[!-~]{16,4096}',key),'Введите действующий API-ключ сервиса без пробелов.')
    require(isinstance(model,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',model),'Проверьте идентификатор модели.')

def validate_reasoning(provider,value):
    require(value is None or isinstance(value,str),'Неверный уровень рассуждений DeepSeek.')
    value=(value or '').strip()
    if not value:return ''
    require(provider=='deepseek','Уровень рассуждений поддерживается только для DeepSeek.')
    require(value in REASONING,'Выберите уровень рассуждений DeepSeek.')
    return value

def validate_web_search(provider,value,account=False):
    require(isinstance(value,bool),'Неверное значение поиска в интернете.')
    if not value:return False
    require(provider=='deepseek','Поиск в интернете поддерживается только для DeepSeek.')
    require(not account,'Поиск в интернете доступен для DeepSeek через API-ключ, а не через аккаунт Harness.')
    return True

def validate_base_url(value,provider=''):
    require(value is None or isinstance(value,str),'Адрес сервера-посредника должен быть строкой.')
    value=(value or '').strip()
    if not value:return ''
    parsed=urllib.parse.urlsplit(value)
    require(bool(parsed.hostname) and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and (parsed.scheme=='https' or (parsed.scheme=='http' and parsed.hostname in ['127.0.0.1','localhost'])),'Адрес сервера-посредника должен быть HTTPS (http допустим только для 127.0.0.1).')
    if provider=='deepseek' and parsed.scheme=='https' and parsed.netloc.lower()=='api.deepseek.com' and parsed.path.rstrip('/') in ['','/v1']:
        return ''
    return value.rstrip('/')

def validate_credentials(provider,key,model,credentials=None,base_url=''):
    base=validate_base_url(base_url,provider)
    if credentials is None:
        validate_options(provider,key,model)
        require(not base or provider=='deepseek','Свой сервер-посредник поддерживается только для DeepSeek.')
        return {'auth_mode':'api_key','api_key':key,**({'base_url':base} if base else {})}
    require(not base,'Свой сервер-посредник не сочетается со входом через аккаунт.')
    validate_options(provider,'validation-only-key',model)
    require(isinstance(credentials,dict) and credentials.get('auth_mode')=='account','Неверный способ входа.')
    fields=['account_token'] if provider=='deepseek' else ['refresh_token','client_id','client_secret','project']
    for field in fields:require(isinstance(credentials.get(field),str) and 0<len(credentials[field])<=8192 and all(33<=ord(c)<=126 for c in credentials[field]),'Аккаунт не выдал необходимые данные автономного доступа.')
    return {'auth_mode':'account',**{field:credentials[field] for field in fields}}

def configure(cfg,env,providers,provider,key,model,credentials=None,base_url='',reasoning_effort='',web_search=False):
    credential=validate_credentials(provider,key,model,credentials,base_url);reasoning=validate_reasoning(provider,reasoning_effort);search=validate_web_search(provider,web_search,credentials is not None);cfg=copy.deepcopy(cfg);providers=copy.deepcopy(providers)
    require(isinstance(providers,dict),'Файл API-провайдеров повреждён.')
    providers[provider]={**credential,'model':model,'max_tokens':1024,**({'reasoning_effort':reasoning} if reasoning else {}),**({'web_search':True} if search else {})}
    cfg['mode']='hybrid';cfg['listen_after_reply']=True
    cfg['local_progress']={**cfg.get('local_progress',{}),'enabled':True,'after_ms':2000,'interval_ms':4000}
    routing=cfg.setdefault('routing',{});require(routing.get('default_route','yandex')=='yandex','Сначала верните штатную Алису маршрутом по умолчанию.')
    routing.setdefault('default_route','yandex');rule={'name':'ask_'+provider,'route':'llm','match':{'regex':r'(?i)^\s*(?:алиса[,\s]+)?спроси\s+у\s+(?:'+PREFIXES[provider]+r')(?:[\s,:;.!?—]|$)'}}
    routing['rules']=[rule]+[r for r in routing.get('rules',[]) if r.get('name')!='ask_'+provider]
    env='\n'.join(x for x in env.splitlines() if not re.match(r'^\s*(?:export\s+)?QUASAR_API_PROVIDERS\s*=',x)).rstrip()+'\nQUASAR_API_PROVIDERS='+AUTH+'\n'
    return cfg,env,providers

BALANCE_ERROR='DeepSeek подтвердил вход, но средств для запросов недостаточно (HTTP 402). Пополните баланс DeepSeek Harness/API или выберите другой способ доступа. Бесплатный веб-чат DeepSeek использует отдельное подключение.'

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def check_deepseek_balance(credential):
    # A read-only check, with no model request and no credential in a URL/log.
    # Unknown/blocked PC networking is not evidence of a failure on the station.
    headers={'User-Agent':'StationUpdateWizard/0.9.2'}
    if credential['auth_mode']=='account':headers['x-dsh-auth-token']=credential['account_token']
    else:headers['Authorization']='Bearer '+credential['api_key']
    req=urllib.request.Request('https://api.deepseek.com/user/balance',headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as response:
            raw=response.read(65537)
            if len(raw)>65536:return None
            result=json.loads(raw)
        if isinstance(result,dict) and result.get('is_available') is False:raise WizardError(BALANCE_ERROR)
        return result.get('is_available') if isinstance(result,dict) else None
    except urllib.error.HTTPError as error:
        if error.code==402:raise WizardError(BALANCE_ERROR) from None
        if error.code==401:raise WizardError('DeepSeek отклонил доступ (HTTP 401). Повторите вход в аккаунт или проверьте API-ключ.') from None
        return None
    except WizardError:raise
    except (OSError,ValueError):return None

def remember_options(provider,auth_mode,model,base_url='',reasoning_effort='',web_search=False):
    require(model is None or isinstance(model,str),'Проверьте идентификатор модели.')
    validate_options(provider,'validation-only-key',(model or DEFAULT_MODELS[provider]).strip());model=(model or DEFAULT_MODELS[provider]).strip()
    require(auth_mode in ['api_key','account'],'Выберите способ входа.')
    if auth_mode=='account':return {'auth_mode':'account','model':model,'base_url':'','reasoning_effort':'','web_search':False}
    if provider=='gemini':return {'auth_mode':'api_key','model':model,'base_url':'','reasoning_effort':'','web_search':False}
    return {'auth_mode':'api_key','model':model,'base_url':validate_base_url(base_url,provider),'reasoning_effort':validate_reasoning(provider,reasoning_effort),'web_search':validate_web_search(provider,web_search,False)}

def existing_key(app,host,provider):
    with Device(app.coordinator.profiles[host]) as d:
        try:cfg=json.loads(d.read(AUTH)).get(provider,{})
        except Exception:return ''
    return cfg.get('api_key','') if isinstance(cfg,dict) and cfg.get('auth_mode','api_key')=='api_key' else ''

def install(app,host,provider,key,model,credentials=None,base_url='',reasoning_effort='',web_search=False):
    if credentials is None and not key:
        key=existing_key(app,host,provider)
        require(bool(key),'Введите действующий API-ключ сервиса без пробелов.')
    credential=validate_credentials(provider,key,model,credentials,base_url);reasoning=validate_reasoning(provider,reasoning_effort);search=validate_web_search(provider,web_search,credentials is not None)
    if provider=='deepseek' and not credential.get('base_url'):check_deepseek_balance(credential)
    from applications import ensure_bridge,install_act_support,expert,EXPERT
    manifest=json.loads((EXPERT/'manifest.json').read_text(encoding='utf-8'))
    require(manifest.get('api_providers_revision')==1 and (not credential.get('base_url') or manifest.get('api_base_url_revision')==1) and (not search or manifest.get('deepseek_web_search_revision',0)>=2),'В комплекте нет Bridge с поддержкой выбранного API.')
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
        cfg,newenv,providers=configure(json.loads(before),env.decode(),providers,provider,key,model,credentials,base_url,reasoning,search)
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
            answer=expert.Installer(EXPERT,app.private,{},lambda *a:None).query(d.client,'спроси у '+{'deepseek':'китайца','gemini':'гемини'}[provider]+', сколько будет два плюс два? Ответь только числом.')
            require(re.sub(r'[^а-яё0-9]','',answer['answer'].lower()) in ['4','четыре'],'Сервис не подтвердил контрольный ответ. Проверьте ключ, баланс и доступность модели.')
        except Exception as error:
            (folder/'failure.PRIVATE.log').write_text(traceback.format_exc(),encoding='utf-8')
            try:d.run('sh '+stage+'/rollback.sh',timeout=60)
            except Exception:raise WizardError('Не подтверждён возврат настроек. Приватная копия сохранена: '+str(folder)) from error
            raise WizardError('Установка '+NAMES[provider]+' не завершена. Прежние помощники и настройки восстановлены. Подробности: '+str(folder/'failure.PRIVATE.log')) from error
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
    account=cfg.get('auth_mode')=='account'
    install(app,host,provider,cfg.get('api_key',''),cfg.get('model',DEFAULT_MODELS[provider]),cfg if account else None,'' if account else cfg.get('base_url',''),cfg.get('reasoning_effort',''),cfg.get('web_search',False))
