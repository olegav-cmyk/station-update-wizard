"""Safe startup status plus an explicitly flushed, private traceback file."""
import json,os,time,traceback,socket,ssl,urllib.error,urllib.parse,urllib.request
from pathlib import Path
from core import save,require,WizardError
from windows_ics import port_conflicts

def record_operation_failure(directory,error,action,context=None):
    """Keep the exact validation caller and bounded address inputs private."""
    path=Path(directory)/'diagnostics'/'root-operation.PRIVATE.log'
    values={k:(v[:160] if isinstance(v,str) else v if isinstance(v,(bool,type(None))) else type(v).__name__) for k,v in (context or {}).items() if k in ['station_ip','lan_ip','manual_dns','router_address','router_type']}
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('a',encoding='utf-8',newline='\n') as out:
            out.write('\n'+time.strftime('%Y-%m-%dT%H:%M:%S%z')+' '+action+' '+json.dumps(values,ensure_ascii=True)+'\n')
            traceback.print_exception(type(error),error,error.__traceback__,file=out);out.flush();os.fsync(out.fileno())
    except OSError:return ''
    return str(path)

def network_failure(folder,error,stage,url):
    folder=Path(folder);reason=getattr(error,'reason',error);host=urllib.parse.urlsplit(url).hostname or 'сеть'
    code=getattr(reason,'winerror',None) or getattr(reason,'errno',None)
    if isinstance(error,urllib.error.HTTPError):category='HTTP '+str(error.code)
    elif isinstance(reason,ssl.SSLCertVerificationError):category='не пройдена проверка сертификата TLS'
    elif isinstance(reason,ssl.SSLError):category='ошибка TLS'
    elif isinstance(reason,socket.gaierror):category='не удалось определить адрес (DNS)'
    elif isinstance(reason,TimeoutError):category='тайм-аут соединения'
    elif isinstance(reason,ConnectionRefusedError):category='соединение отклонено'
    else:category='сетевая ошибка '+type(reason).__name__
    message='Не выполнен этап «'+stage+'» ('+host+'): '+category+'.'
    details={'stage':stage,'source_host':host,'error_type':type(error).__name__,'reason_type':type(reason).__name__,'error_code':code,'message':message}
    try:
        save(folder/'network.PRIVATE.json',details)
        with (folder/'network.PRIVATE.log').open('a',encoding='utf-8',newline='\n') as out:
            out.write('\n'+time.strftime('%Y-%m-%dT%H:%M:%S%z')+' '+message+'\n')
            traceback.print_exception(type(error),error,error.__traceback__,file=out);out.flush();os.fsync(out.fileno())
        message+=' Подробности: '+str(folder/'network.PRIVATE.log')
    except OSError:message+=' Не удалось записать приватный журнал; проверьте каталог мастера.'
    return WizardError(message)

def download_asset(url,path,limit,label):
    path=Path(path)
    try:
        with urllib.request.urlopen(url,timeout=40) as response:data=response.read(limit+1)
    except (urllib.error.URLError,OSError) as error:raise network_failure(path.parent,error,label,url) from error
    require(len(data)<=limit,'Скачанный компонент превышает разрешённый размер: '+label)
    path.write_bytes(data)

def merge_observed(previous,updates):
    result={**previous,**updates}
    if previous.get('error_type'):
        for key in ['error_type','error_code','error_code_kind','message','startup_stage','startup_port','startup_protocol','port_conflicts','ics_conflict']:
            if key in previous:result[key]=previous[key]
        result['listening']=False
    return result

def failure_details(error,context=None):
    context=context or {};winerror=getattr(error,'winerror',None);errno=getattr(error,'errno',None)
    code=winerror if isinstance(winerror,int) else errno if isinstance(errno,int) else None
    kind='WinError' if isinstance(winerror,int) else 'errno'
    stage=context.get('startup_stage') or 'запуск локального сервера'
    port=context.get('startup_port');protocol=context.get('startup_protocol')
    address=f' ({protocol} {port})' if protocol in ['TCP','UDP'] and isinstance(port,int) else ''
    hint='Причина записана в startup.PRIVATE.log.'
    if code in [10048,98]:hint='Адрес или порт уже занят. Проверьте другой экземпляр мастера и слушающие сетевые службы.'
    elif isinstance(error,PermissionError) and not port:hint='Windows не разрешила обновить файл состояния. Файл может быть временно открыт другой программой; проверьте приватный журнал и доступ к каталогу.'
    elif code in [10013,13] or winerror==5:hint='Windows отказала в доступе; возможны запрет или резервирование порта. Проверьте права запуска и использование порта другими службами.'
    elif code in [10049,99]:hint='Указанный адрес недоступен на этом ПК. Проверьте LAN-адрес и активный сетевой адаптер.'
    marker=f'{kind} {code}' if code is not None else type(error).__name__
    return {'listening':False,'error_type':type(error).__name__,'error_code':code,'error_code_kind':kind if code is not None else None,'startup_stage':stage,'startup_port':port if isinstance(port,int) else None,'startup_protocol':protocol if protocol in ['TCP','UDP'] else None,'message':f'Локальный сервер Root не запущен: {stage}{address}; {marker}. {hint}'}

def record_failure(session_path,error,context=None):
    root=Path(session_path).parent;state_path=root/'observed.json'
    try:previous=json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError,ValueError):previous={}
    details=failure_details(error,context or previous)
    if details['error_code'] in [10048,10013,98,13] and details['startup_port']:
        owners=port_conflicts();details['port_conflicts']=owners
        details['ics_conflict']=any(x.get('ics') is True and x.get('protocol')=='UDP' and x.get('port') in [53,67] for x in owners)
        if details['ics_conflict']:
            details['message']+=' DNS/DHCP-порт занимает SharedAccess (ICS). Можно временно остановить ICS отдельной кнопкой; раздача интернета с ПК прервётся.'
    # A cleanup error must not replace the original startup failure.
    result={**previous,**details} if not previous.get('error_type') else {**previous,'listening':False}
    try:
        with (root/'startup.PRIVATE.log').open('a',encoding='utf-8',newline='\n') as stream:
            stream.write('\n'+time.strftime('%Y-%m-%dT%H:%M:%S%z')+' '+details['message']+'\n')
            traceback.print_exception(type(error),error,error.__traceback__,file=stream)
            stream.flush();os.fsync(stream.fileno())
        result['diagnostic_written']=True
    except OSError:result['diagnostic_written']=False
    save(state_path,result);return result
