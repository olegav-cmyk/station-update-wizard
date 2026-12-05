"""Safe startup status plus an explicitly flushed, private traceback file."""
import json,os,time,traceback
from pathlib import Path
from core import save
from windows_ics import port_conflicts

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
