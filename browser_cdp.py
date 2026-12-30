"""Dependency-free Chrome/Edge window and a tiny DevTools Protocol client.

The wizard only needs a visible browser window for the Yandex sign-in and the
cookies of that persistent profile.  Driving the installed browser over CDP
keeps those flows local and avoids bundling a second Node.js runtime.
"""
import base64,hashlib,json,os,socket,struct,subprocess,time,urllib.error,urllib.parse,urllib.request
from pathlib import Path

class TargetClosedError(Exception):
    """The sign-in window or its DevTools connection was closed."""

class CDPError(Exception):
    """A DevTools command failed or did not answer in time."""

class BrowserError(Exception):
    """The installed Chrome/Edge could not be started."""

def find_browser():
    override=os.environ.get('WIZARD_BROWSER')
    candidates=[]
    if override:candidates.append(Path(override))
    pf=Path(os.environ.get('PROGRAMFILES','C:/Program Files'))
    pf86=Path(os.environ.get('PROGRAMFILES(X86)','C:/Program Files (x86)'))
    local=Path(os.environ.get('LOCALAPPDATA',''))
    candidates.extend([
        pf/'Google/Chrome/Application/chrome.exe',
        pf86/'Google/Chrome/Application/chrome.exe',
        local/'Google/Chrome/Application/chrome.exe',
        pf86/'Microsoft/Edge/Application/msedge.exe',
        pf/'Microsoft/Edge/Application/msedge.exe',
        local/'Microsoft/Edge/Application/msedge.exe',
    ])
    for path in candidates:
        if path.is_file():return path
    return None

def _free_port():
    s=socket.socket();s.bind(('127.0.0.1',0));port=s.getsockname()[1];s.close();return port

def cookie_header(cookies,url):
    parsed=urllib.parse.urlsplit(url);host=(parsed.hostname or '').lower();path=parsed.path or '/'
    pairs=[]
    for c in cookies:
        raw=str(c.get('domain') or '').strip().lower()
        if not raw:continue
        domain=raw.lstrip('.')
        if not domain:continue
        if host!=domain and not host.endswith('.'+domain):continue
        if c.get('secure') and parsed.scheme!='https':continue
        cp=str(c.get('path') or '/')
        if cp!='/' and path!=cp and not path.startswith(cp.rstrip('/')+'/'):continue
        name=str(c.get('name') or '');value=str(c.get('value') or '')
        if name:pairs.append(name+'='+value)
    return '; '.join(pairs)

def fetch_url(url,cookies,user_agent='Mozilla/5.0',timeout=35):
    headers={'User-Agent':user_agent,'Accept':'text/html,application/xhtml+xml,application/json,*/*','Accept-Language':'ru-RU,ru;q=0.9,en;q=0.8'}
    cookie=cookie_header(cookies,url)
    if cookie:headers['Cookie']=cookie
    request=urllib.request.Request(url,headers=headers)
    try:
        with urllib.request.urlopen(request,timeout=timeout) as response:
            return response.status,response.read()
    except urllib.error.HTTPError as error:
        return error.code,error.read() if error.fp else b''

class CDPConnection:
    def __init__(self,ws_url,timeout=20):
        parsed=urllib.parse.urlsplit(ws_url)
        if parsed.scheme!='ws' or not parsed.hostname:raise CDPError('Некорректный адрес окна входа.')
        self.sock=socket.create_connection((parsed.hostname,parsed.port or 80),timeout=timeout)
        self.sock.settimeout(timeout);self.buffer=b'';self.next_id=0
        path=parsed.path or '/'
        if parsed.query:path+='?'+parsed.query
        key=base64.b64encode(os.urandom(16)).decode()
        request=(f'GET {path} HTTP/1.1\r\nHost: {parsed.hostname}:{parsed.port or 80}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode()
        self.sock.sendall(request)
        while b'\r\n\r\n' not in self.buffer:
            chunk=self.sock.recv(4096)
            if not chunk:raise TargetClosedError('Окно входа закрыто.')
            self.buffer+=chunk
        head,self.buffer=self.buffer.split(b'\r\n\r\n',1)
        if b' 101 ' not in head.split(b'\r\n',1)[0]:raise CDPError('Окно входа не приняло подключение.')
        expected=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
        if expected not in head:raise CDPError('Не удалось подтвердить подключение к окну входа.')

    def _read(self,count):
        while len(self.buffer)<count:
            chunk=self.sock.recv(max(4096,count-len(self.buffer)))
            if not chunk:raise TargetClosedError('Окно входа закрыто.')
            self.buffer+=chunk
        data,self.buffer=self.buffer[:count],self.buffer[count:]
        return data

    def _send_frame(self,payload,opcode=1):
        header=bytearray([0x80|opcode]);length=len(payload)
        if length<126:header.append(0x80|length)
        elif length<65536:header.append(0x80|126);header.extend(struct.pack('!H',length))
        else:header.append(0x80|127);header.extend(struct.pack('!Q',length))
        mask=os.urandom(4);header.extend(mask)
        masked=bytes(b^mask[i%4] for i,b in enumerate(payload))
        self.sock.sendall(bytes(header)+masked)

    def _recv_text(self):
        fragments=[]
        while True:
            first,second=self._read(2)
            finished=bool(first&0x80);opcode=first&0x0f;masked=bool(second&0x80);length=second&0x7f
            if length==126:length=struct.unpack('!H',self._read(2))[0]
            elif length==127:length=struct.unpack('!Q',self._read(8))[0]
            mask=self._read(4) if masked else None
            payload=self._read(length)
            if mask:payload=bytes(b^mask[i%4] for i,b in enumerate(payload))
            if opcode==8:raise TargetClosedError('Окно входа закрыто.')
            if opcode==9:self._send_frame(payload,10);continue
            if opcode==10:continue
            fragments.append(payload)
            if finished:return b''.join(fragments).decode('utf-8','replace')

    def call(self,method,params=None,timeout=30):
        self.next_id+=1;call_id=self.next_id
        message={'id':call_id,'method':method}
        if params is not None:message['params']=params
        try:
            self._send_frame(json.dumps(message).encode())
            deadline=time.monotonic()+timeout
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise CDPError('Окно входа не отвечает.')
                self.sock.settimeout(remaining)
                try:raw=self._recv_text()
                except socket.timeout as error:raise CDPError('Окно входа не отвечает.') from error
                data=json.loads(raw)
                if data.get('id')!=call_id:continue
                if 'error' in data:raise CDPError(str(data['error'].get('message') or data['error']))
                return data.get('result',{})
        except CDPError:raise
        except TargetClosedError:raise
        except (OSError,EOFError) as error:raise TargetClosedError('Окно входа закрыто.') from error

    def close(self):
        try:self.sock.close()
        except OSError:pass

class BrowserSession:
    def __init__(self,proc,port,cdp):
        self.proc=proc;self.port=port;self.cdp=cdp
    def alive(self):
        return self.proc is not None and self.proc.poll() is None
    def call(self,method,params=None,timeout=30):
        if not self.alive():raise TargetClosedError('Окно входа закрыто.')
        try:return self.cdp.call(method,params,timeout)
        except TargetClosedError:raise
        except CDPError:raise
        except (OSError,EOFError) as error:raise TargetClosedError('Окно входа закрыто.') from error
    def cookies(self):
        return self.call('Storage.getCookies',timeout=15).get('cookies',[])
    def user_agent(self):
        try:
            result=self.call('Runtime.evaluate',{'expression':'navigator.userAgent','returnByValue':True},timeout=10)
            value=(result.get('result') or {}).get('value')
            if isinstance(value,str) and value:return value
        except (CDPError,TargetClosedError):pass
        return 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
    def bring_to_front(self):
        self.call('Page.bringToFront',timeout=8)
    def close(self):
        proc=self.proc;self.proc=None
        try:
            if proc is not None and proc.poll() is None:
                try:self.cdp.call('Browser.close',timeout=5)
                except Exception:pass
                try:proc.wait(timeout=4)
                except Exception:
                    if os.name=='nt':
                        try:subprocess.run(['taskkill','/F','/T','/PID',str(proc.pid)],capture_output=True,timeout=5)
                        except Exception:pass
                    try:proc.terminate();proc.wait(timeout=3)
                    except Exception:
                        try:proc.kill()
                        except Exception:pass
        finally:
            try:self.cdp.close()
            except Exception:pass

def _page_target(port):
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list',timeout=1.5) as response:
        targets=json.loads(response.read().decode('utf-8','replace'))
    for target in targets:
        if target.get('type')=='page' and target.get('webSocketDebuggerUrl'):return target
    return None

def launch_browser(profile,url):
    profile=Path(profile);profile.mkdir(parents=True,exist_ok=True)
    executable=find_browser()
    if executable is None:raise BrowserError('Не найден Google Chrome или Microsoft Edge. Установите браузер, чтобы войти в Яндекс.')
    port=_free_port()
    args=[str(executable),f'--remote-debugging-port={port}',f'--user-data-dir={profile}','--no-first-run','--no-default-browser-check','--new-window',url]
    proc=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    deadline=time.monotonic()+25;target=None;last_error=None
    while time.monotonic()<deadline:
        if proc.poll() is not None:
            raise TargetClosedError('Окно входа закрыто. Повторите «Установить Алису-Эксперт», чтобы открыть его заново.')
        try:
            target=_page_target(port)
            if target:break
        except Exception as error:
            last_error=error
        time.sleep(.25)
    if not target:
        try:proc.terminate();proc.wait(timeout=3)
        except Exception:pass
        raise BrowserError('Окно входа не открылось. Проверьте Google Chrome или Microsoft Edge.') from last_error
    try:
        cdp=CDPConnection(target['webSocketDebuggerUrl'])
        session=BrowserSession(proc,port,cdp)
        session.call('Page.navigate',{'url':url},timeout=15)
        session.bring_to_front()
        return session
    except Exception:
        try:proc.terminate();proc.wait(timeout=3)
        except Exception:pass
        raise
