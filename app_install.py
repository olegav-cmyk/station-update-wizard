"""One entry point for complete application installation and authorization."""
from core import require
from app_updates import NAMES

def install_application(app,host,application,options):
    require(application in NAMES,'Неизвестное приложение для установки.')
    require(host in app.coordinator.profiles,'Сначала сохраните подключение к Станции.')
    if application in ['deepseek','gemini']:
        from api_install import install,DEFAULT_MODELS
        mode=options.get('auth_mode','api_key');require(mode in ['api_key','account'],'Выберите способ входа.')
        credentials=None
        if mode=='account':
            from provider_accounts import authorize
            credentials=authorize(app,host,application)
        result=install(app,host,application,options.get('api_key',''),options.get('model') or DEFAULT_MODELS[application],credentials,options.get('base_url','') if mode=='api_key' else '',options.get('reasoning_effort','') if application=='deepseek' else '',options.get('web_search',False) if application=='deepseek' else False)
        if mode=='account':app.providers.sessions[host].update(status='complete',message='Автономный доступ установлен и проверен на колонке.')
        return result
    if application=='ssh':return app.rooting.finish(host)
    if application=='amnezia':
        from amnezia_install import install
        return install(app,host,options.get('configuration',''))
    if application=='chatgpt':
        settings=app.settings['chatgpt'];return app.providers.chatgpt(host,options.get('model') or settings['model'],options.get('reasoning') or settings['reasoning'])
    if application=='expert':
        session=app.providers.sessions.get(host,{})
        if session.get('provider')!='expert' or session.get('status')!='authorized':app.providers.expert_open(host)
        return app.providers.expert_install(host)
    from applications import ensure_bridge,activate_voice
    import uuid
    folder=app.private/'application-backups'/('install-bridge-'+uuid.uuid4().hex);folder.mkdir(parents=True)
    ensure_bridge(app,host);activate_voice(app,host,folder)
