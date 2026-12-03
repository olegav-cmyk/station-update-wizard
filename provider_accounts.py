"""Loopback account authorization; no PC relay is needed after installation.

Protocol references: deepseek-ai/deepseek-harness (MIT),
google-gemini/gemini-cli packages/core/src/code_assist (Apache-2.0).
"""
import base64,hashlib,http.server,json,platform,secrets,threading,time,urllib.parse,urllib.request,uuid,webbrowser
from core import require,WizardError

GOOGLE_CLIENT_ID='681255809395-oo8ft2oprdrnp9e3aqf6av3hmdib135j.apps.googleusercontent.com'
# Published installed-application identifier; not an owner credential.
GOOGLE_CLIENT_SECRET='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'
GOOGLE_TOKEN='https://oauth2.googleapis.com/token'
DEEPSEEK='https://platform.deepseek.com'
ASSIST='https://cloudcode-pa.googleapis.com/v1internal:'

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def request(url,data,headers=None,form=False):
    parsed=urllib.parse.urlsplit(url)
    require(parsed.scheme=='https' and parsed.port in [None,443] and not parsed.username and parsed.hostname in ['oauth2.googleapis.com','platform.deepseek.com','cloudcode-pa.googleapis.com'],'Неизвестный сервер входа.')
    raw=urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
    try:
        req=urllib.request.Request(url,raw,{'Content-Type':'application/x-www-form-urlencoded' if form else 'application/json',**(headers or {})})
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=30) as response:
            raw=response.read(1048577);require(len(raw)<=1048576,'Ответ входа слишком большой.');result=json.loads(raw)
        require(isinstance(result,dict),'Неверный ответ сервера входа.');return result
    except Exception as error:raise WizardError('Сервис не подтвердил вход. Проверьте интернет и повторите авторизацию.') from error

def ds_request(method,data):
    require(method in ['auth_init','auth_exchange','auth_cancel'],'Неизвестный этап входа.')
    result=request(DEEPSEEK+'/auth-api/v0/dsh/'+method,data,{'x-client-platform':'web','x-client-bundle-id':'','x-client-version':'0.6.0','x-client-locale':'en_US','x-client-timezone-offset':str(time.timezone)})
    payload=result.get('data',{});require(result.get('code')==0 and isinstance(payload,dict) and payload.get('biz_code')==0,'Аккаунт DeepSeek не подтвердил вход.')
    require(isinstance(payload.get('biz_data'),dict),'Неверный ответ аккаунта DeepSeek.');return payload['biz_data']

def validate_browser_url(url,origin,path):
    p=urllib.parse.urlsplit(url);require(p.scheme=='https' and p.netloc==urllib.parse.urlsplit(origin).netloc and p.path==path and not p.fragment and not p.username,'Сервис вернул неизвестный адрес входа.');return url

class Callback:
    def __init__(self,path):
        self.state=secrets.token_urlsafe(32);self.code=None;self.path=path;self.error=False;self.lock=threading.Lock();parent=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                url=urllib.parse.urlsplit(self.path);q=urllib.parse.parse_qs(url.query,keep_blank_values=True)
                valid=self.headers.get('Host')==parent.address and url.path==parent.path and len(q.get('state',[]))==1 and secrets.compare_digest(q['state'][0],parent.state)
                with parent.lock:
                    ok=valid and parent.code is None and not parent.error and len(q.get('code',[]))==1 and 0<len(q['code'][0])<=8192
                    if ok:parent.code=q['code'][0]
                    elif valid and 'error' in q:parent.error=True
                self.send_response(200 if ok else 400);self.send_header('Cache-Control','no-store');self.send_header('Content-Type','text/plain; charset=utf-8');self.end_headers();self.wfile.write(('Вход принят. Вернитесь в мастер.' if ok else 'Вход не подтверждён. Вернитесь в мастер.').encode())
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);self.server.daemon_threads=True
        self.address='127.0.0.1:'+str(self.server.server_port);self.redirect='http://'+self.address+path
    def __enter__(self):threading.Thread(target=self.server.serve_forever,daemon=True).start();return self
    def __exit__(self,*args):self.server.shutdown();self.server.server_close()
    def wait(self,session,expires):
        while time.monotonic()<expires:
            require(not session.get('cancel'),'Вход отменён.');require(not self.error,'Вход отменён на сайте сервиса.')
            if self.code:return self.code
            time.sleep(.2)
        raise WizardError('Время входа истекло. Повторите установку.')

def authorize(app,host,provider):
    require(provider in ['deepseek','gemini'],'Этот аккаунт не поддерживается.')
    session={'provider':provider,'status':'waiting_login','message':'Выполните вход на официальном сайте. Пароль мастер не получает.','cancel':False}
    app.providers.sessions[host]=session
    verifier=secrets.token_urlsafe(32);challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode();authorize_id=None
    try:
        with Callback('/oauth/callback' if provider=='deepseek' else '/oauth2callback') as callback:
            expires=time.monotonic()+300
            if provider=='deepseek':
                init=ds_request('auth_init',{'code_challenge':challenge,'code_challenge_method':'S256','state':callback.state,'redirect_uri':callback.redirect,'locale':'en_US','login_source':'web'})
                url=validate_browser_url(init.get('authorize_url',''),DEEPSEEK,'/dsh/authorize');authorize_id=init.get('authorize_id');require(isinstance(authorize_id,str) and authorize_id,'Не получен номер запроса входа.')
                expires=min(expires,time.monotonic()+max(1,min(300,int(init.get('expires_in',300)))))
            else:
                url='https://accounts.google.com/o/oauth2/v2/auth?'+urllib.parse.urlencode({'client_id':GOOGLE_CLIENT_ID,'redirect_uri':callback.redirect,'response_type':'code','scope':'https://www.googleapis.com/auth/cloud-platform https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/userinfo.profile','access_type':'offline','prompt':'consent','state':callback.state,'code_challenge':challenge,'code_challenge_method':'S256'})
            session['url']=url;webbrowser.open(url);code=callback.wait(session,expires);session.pop('url',None);session.update(status='exchanging',message='Проверка полученного доступа…')
            if provider=='deepseek':
                result=ds_request('auth_exchange',{'code':code,'code_verifier':verifier,'redirect_uri':callback.redirect,'device_id':str(uuid.uuid4()),'device_model':'StationWizard-'+platform.system(),'os_version':platform.release()})
                validate_browser_url(result.get('authorized_url',''),DEEPSEEK,'/dsh/authorized');token=result.get('token','');require(isinstance(token,str) and 16<=len(token)<=8192 and token.isascii() and all(33<=ord(c)<=126 for c in token),'Неверный токен DeepSeek.')
                return {'auth_mode':'account','account_token':token}
            result=request(GOOGLE_TOKEN,{'client_id':GOOGLE_CLIENT_ID,'client_secret':GOOGLE_CLIENT_SECRET,'grant_type':'authorization_code','code':code,'code_verifier':verifier,'redirect_uri':callback.redirect},form=True)
            require(isinstance(result.get('refresh_token'),str) and result['refresh_token'],'Google не выдал автономный доступ. Повторите согласие на вход.')
            project=google_project(result.get('access_token',''),session)
            return {'auth_mode':'account','refresh_token':result['refresh_token'],'client_id':GOOGLE_CLIENT_ID,'client_secret':GOOGLE_CLIENT_SECRET,'project':project}
    except Exception:
        if provider=='deepseek' and authorize_id:
            try:ds_request('auth_cancel',{'authorize_id':authorize_id,'code_verifier':verifier})
            except Exception:pass
        raise
    finally:session.pop('url',None)

def google_project(access,session):
    require(isinstance(access,str) and access,'Google не выдал токен доступа.');headers={'Authorization':'Bearer '+access};metadata={'ideType':'IDE_UNSPECIFIED','platform':'PLATFORM_UNSPECIFIED','pluginType':'GEMINI'}
    result=request(ASSIST+'loadCodeAssist',{'metadata':metadata},headers)
    require(not result.get('validationLink'),'Google требует проверки аккаунта. Выполните её в Gemini CLI и повторите вход.')
    if result.get('currentTier') and isinstance(result.get('cloudaicompanionProject'),str):return result['cloudaicompanionProject']
    # Do not subscribe the owner to a paid tier or enable overage credits.
    free=next((t for t in result.get('allowedTiers',[]) if t.get('id')=='free-tier'),None)
    require(free is not None,'Для этого аккаунта Google не предложен бесплатный тариф Gemini CLI. Используйте API-ключ или подготовьте аккаунт в официальном Gemini CLI.')
    operation=request(ASSIST+'onboardUser',{'tierId':'free-tier','metadata':metadata},headers)
    for _ in range(24):
        require(not session.get('cancel'),'Вход отменён.')
        if operation.get('done'):
            project=operation.get('response',{}).get('cloudaicompanionProject',{})
            project=project.get('id') if isinstance(project,dict) else project
            require(isinstance(project,str) and project,'Google не подтвердил проект Gemini.');return project
        name=operation.get('name','');require(isinstance(name,str) and name.startswith('operations/') and all(c.isalnum() or c in '/_-' for c in name),'Неизвестная операция регистрации Gemini.')
        time.sleep(5)
        # Gemini CLI exposes getOperation as GET /v1internal/operations/{id}.
        req=urllib.request.Request('https://cloudcode-pa.googleapis.com/v1internal/'+name,headers=headers)
        try:
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=20) as response:operation=json.loads(response.read(1048576))
        except Exception:raise WizardError('Google не завершил подготовку аккаунта Gemini. Повторите вход.')
    raise WizardError('Google не завершил подготовку аккаунта за две минуты.')
