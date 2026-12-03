"""Yandex device login and short-lived acoustic setup codes; secrets stay private.

Protocol reference: gozaltech/alicectl e0b1438e (MIT). No owner tokens are bundled.
"""
import json,re,secrets,threading,time,urllib.error,urllib.parse,urllib.request
from pathlib import Path
from configuration import protect,unprotect
from core import WizardError,require,save

DEVICE='https://oauth.yandex.ru/device/code'
TOKEN='https://oauth.yandex.ru/token'
CODE='https://mobileproxy.passport.yandex.net/1/bundle/auth/oauth/code_for_am/'
EXCHANGE='https://oauth.mobile.yandex.net/1/token'
INFO='https://login.yandex.ru/info?format=json'
DEVICES='https://quasar.yandex.net/glagol/device_list'
# Public application identifiers from the referenced protocol implementation.
AM={'client_id':'c0ebe342af7d48fbbbfcf2d2eedb8f9e','client_secret':'ad0a908f0aa341a182a37ecd75bc319e'}
QUASAR={'client_id':'ee06d0aa5b0b4fbe8ae476bb33d13721','client_secret':'8308d2ea7299475a84be851fe32a57d3'}
MUSIC={'client_id':'23cabbbdc6cd418abb4b39c32c41195d','client_secret':'53bc75238f0c4d08a118e51fe9203300'}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def request(url,form=None,token=None):
    require(url in [DEVICE,TOKEN,CODE,EXCHANGE,INFO,DEVICES],'Неизвестный адрес авторизации Яндекса.')
    headers={'User-Agent':'com.yandex.iot/26.18.0 (Android 13)','Accept':'application/json'}
    if token:headers['Authorization']='OAuth '+token
    data=None if form is None else urllib.parse.urlencode(form).encode()
    if data is not None:headers['Content-Type']='application/x-www-form-urlencoded'
    try:
        try:response=urllib.request.build_opener(NoRedirect()).open(urllib.request.Request(url,data=data,headers=headers),timeout=15)
        except urllib.error.HTTPError as error:response=error
        with response:
            status=response.code;raw=response.read(131073)
        require(len(raw)<=131072,'Слишком большой ответ авторизации Яндекса.')
        require(not 300<=status<400,'Перенаправление авторизации отклонено; данные аккаунта не пересылались.')
        result=json.loads(raw)
        require(isinstance(result,dict),'Яндекс вернул неподдерживаемый ответ авторизации.')
        if status>=400:
            # Only these protocol errors are safe to return; never include raw responses.
            err=result.get('error')
            if err in ['authorization_pending','slow_down','access_denied','expired_token']:return {'error':err}
            raise WizardError('Яндекс отклонил запрос авторизации (HTTP '+str(status)+'). Повторите вход в аккаунт.')
        return result
    except WizardError:raise
    except Exception:raise WizardError('Не удалось связаться с сервисом авторизации Яндекса. Токены и ответы сервера не выводятся.') from None

def binding_matches(item,device_id,ssid,host,started):
    network=item.get('networkInfo') or {};stamp=network.get('ts')
    return item.get('id')==device_id and network.get('wifi_ssid')==ssid and host in (network.get('ip_addresses') or []) and isinstance(stamp,(int,float)) and stamp>=started

class LoginExpired(WizardError):pass

class SetupAccount:
    def __init__(self,private):
        self.path=Path(private)/'setup-account.PRIVATE.json';self.cancel=threading.Event();self.renew=threading.Event();self.oauth='';self.oauth_until=0
        self.saved=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
        self.state={'status':'authorized' if self.saved.get('token_protected') else 'idle','message':'Аккаунт для звуковой настройки сохранён.' if self.saved else 'Для полной настройки войдите в Яндекс. Режим «Только Wi-Fi» работает без входа.'}
    def public(self):
        state=dict(self.state);valid=bool(self.saved.get('token_protected')) and (not self.saved.get('expires_at') or self.saved['expires_at']>time.time())
        if state.get('status')=='waiting_login':
            state['remaining_seconds']=max(0,int(state['expires_at']-time.time()))
            if not state['remaining_seconds']:
                state={'status':'expired','message':'Срок кода истёк. Нажмите «Получить новый код»; старый код больше не используйте.'}
        elif state.get('status')=='authorized' and not valid:state={'status':'expired','message':'Срок сохранённого входа истёк. Войдите в Яндекс заново.'}
        return {**state,'login':self.saved.get('login',''),'saved':valid}
    def request_new_code(self):
        self.renew.set();self.state={'status':'starting','message':'Получаем новый код. Предыдущий код больше не используйте.'}
    def master(self):
        require(self.saved.get('token_protected'),'Сначала войдите в Яндекс для настройки колонки.')
        require(not self.saved.get('expires_at') or self.saved['expires_at']>time.time(),'Срок входа в Яндекс истёк. Войдите заново.')
        return unprotect(self.saved['token_protected'])
    def login(self):
        self.cancel.clear();self.renew.clear()
        try:
            while not self._login_once():self.renew.clear()
        except LoginExpired:
            self.state={'status':'expired','message':'Срок кода истёк. Нажмите «Получить новый код»; старый код больше не используйте.'}
        except Exception as error:
            self.state={'status':'error','message':str(error) if isinstance(error,WizardError) else 'Вход в Яндекс не завершён.'};raise
    def _login_once(self):
        self.state={'status':'starting','message':'Получение кода входа Яндекса…'}
        data=request(DEVICE,{'client_id':AM['client_id'],'device_id':secrets.token_hex(10),'device_name':'Station Update Wizard'})
        code=data.get('device_code');user=data.get('user_code');url=data.get('verification_url');parsed=urllib.parse.urlsplit(url or '')
        require(isinstance(code,str) and code and isinstance(user,str) and re.fullmatch('[A-Za-z0-9-]{4,32}',user),'Яндекс не выдал код входа.')
        require(parsed.scheme=='https' and parsed.hostname in ['ya.ru','oauth.yandex.ru'] and parsed.port in [None,443] and not parsed.username and not parsed.password,'Яндекс вернул неизвестную страницу входа.')
        lifetime=min(900,max(1,int(data.get('expires_in',300))));interval=min(30,max(1,int(data.get('interval',5))));deadline=time.monotonic()+lifetime
        self.state={'status':'waiting_login','message':'Скопируйте код ниже, откройте страницу Яндекса и подтвердите вход в аккаунт владельца. Вернитесь в мастер: подтверждение появится автоматически.','url':url,'user_code':user,'expires_at':time.time()+lifetime}
        while time.monotonic()<deadline:
            require(not self.cancel.wait(interval),'Вход в Яндекс отменён.')
            if self.renew.is_set():return False
            if time.monotonic()>=deadline:raise LoginExpired()
            try:answer=request(TOKEN,{**AM,'grant_type':'device_code','code':code})
            except WizardError:
                if time.monotonic()>=deadline:raise LoginExpired() from None
                raise
            if self.renew.is_set():return False
            token=answer.get('access_token')
            if isinstance(token,str) and token:
                lifetime=answer.get('expires_in');self.saved={'token_protected':protect(token),'expires_at':time.time()+float(lifetime) if lifetime else 0,'login':''};self.oauth='';save(self.path,self.saved)
                try:self.saved['login']=str(request(INFO,token=self.quasar_token()).get('login',''))[:128];save(self.path,self.saved)
                except WizardError:pass
                self.state={'status':'authorized','message':'Вход в Яндекс подтверждён. При звуковой настройке мастер сам получит код активации — вручную его вводить не нужно.'};return True
            if answer.get('error')=='authorization_pending':continue
            if answer.get('error')=='slow_down':interval=min(30,interval+5);continue
            if answer.get('error')=='expired_token':raise LoginExpired()
            raise WizardError('Яндекс не подтвердил вход. Нажмите «Получить новый код» и повторите подтверждение на странице Яндекса.')
        raise LoginExpired()
    def issue_code(self):
        code=request(CODE,QUASAR,self.master()).get('code')
        require(isinstance(code,str) and bool(re.fullmatch(r'[A-Za-z0-9._-]{1,255}',code)),'Яндекс не выдал звуковой код активации. Звук не воспроизводился.')
        return code
    def quasar_token(self):
        if self.oauth and self.oauth_until>time.time()+30:return self.oauth
        response=request(EXCHANGE,{**MUSIC,'grant_type':'x-token','access_token':self.master()});token=response.get('access_token')
        require(isinstance(token,str) and token,'Не получен доступ к проверке устройств аккаунта Яндекса.')
        self.oauth=token;self.oauth_until=time.time()+min(3600,float(response.get('expires_in') or 3600));return token
    def verify(self,device_id,ssid,host,started):
        data=request(DEVICES,token=self.quasar_token());require(data.get('status')=='ok','Не удалось проверить привязку колонки к Яндексу.')
        return any(isinstance(item,dict) and binding_matches(item,device_id,ssid,host,started) for item in data.get('devices',[]))
    def logout(self):
        self.cancel.set();self.path.unlink(missing_ok=True);self.saved={};self.oauth='';self.oauth_until=0;self.state={'status':'idle','message':'Сохранённый вход удалён с ПК. Привязка самой колонки не изменялась.'}
