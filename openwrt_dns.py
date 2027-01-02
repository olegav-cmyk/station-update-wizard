"""Per-station DHCPv4 DNS on OpenWrt, with private backups and section-scoped undo."""
import copy,hashlib,ipaddress,json,os,re,shlex,time,uuid
from pathlib import Path
import paramiko
from core import WizardError,require,save,validate_host
from configuration import unprotect
from wifi_pairing import mac

Q=shlex.quote

def section(value):
    if value is None:return None
    require(isinstance(value,dict) and isinstance(value.get('.type'),str),'Неверный ответ UCI.')
    return {k:v for k,v in value.items() if not k.startswith('.') or k=='.type'}

def words(value):return value if isinstance(value,list) else str(value or '').split()

def station_mac_from_leases(host,expected,leases):
    """Resolve a cold station through its router, never through Root SSH or ADB."""
    validate_host(host);known=mac(expected) if expected else None
    require(not expected or known,'Некорректный сохранённый MAC колонки.')
    found=set()
    for line in leases:
        fields=line.split()
        if len(fields)>=3 and fields[2]==host:
            value=mac(fields[1]);require(value,'DHCP роутера вернул некорректный MAC выбранного IP.')
            require(not int(value[:2],16)&1 and value!='00:00:00:00:00:00','DHCP не подтвердил индивидуальный MAC станции.')
            found.add(value)
    require(len(found)<=1,'Для IP колонки найдены разные MAC в DHCP. Проверьте адрес; настройка DNS не выполнялась.')
    if known:
        require(not found or found=={known},'Этот IP сейчас выдан другому MAC. Сначала проверьте адрес выбранной колонки.')
        return known
    require(bool(found),'Роутер пока не сообщает MAC этого IP. Подключите колонку к Wi-Fi через приложение, уточните IP и повторите подготовку. Включать ADB заранее не требуется; также доступен ручной DNS.')
    return next(iter(found))


def plan(values,host,station_mac,pc,lan,interface='lan'):
    validate_host(host);validate_host(pc);station_mac=mac(station_mac)
    require(station_mac and not int(station_mac[:2],16)&1 and station_mac!='00:00:00:00:00:00','Нужен проверенный MAC выбранной колонки.')
    require(lan.get('up') is True,'LAN роутера не поднят.')
    networks=[ipaddress.ip_interface(x['address']+'/'+str(x['mask'])).network for x in lan.get('ipv4-address',[])]
    require(any(ipaddress.ip_address(host) in n and ipaddress.ip_address(pc) in n and ipaddress.ip_address(host) not in [n.network_address,n.broadcast_address] for n in networks),'Колонка и ПК должны находиться в одной LAN-подсети OpenWrt.')
    require(host!=pc and host not in [x['address'] for x in lan.get('ipv4-address',[])],'IP колонки совпадает с ПК или роутером.')
    require(len([v for v in values.values() if v.get('.type')=='dnsmasq'])==1,'Автонастройка поддерживает один экземпляр dnsmasq.')
    candidates=[]
    for name,v in values.items():
        if v.get('.type')!='host':continue
        macs=[mac(x) for x in words(v.get('mac'))]
        if station_mac in macs:
            require(len(macs)==1,'Эта DHCP-запись общая для нескольких MAC. Разделите её вручную.');candidates.append(name)
        elif v.get('ip')==host:raise WizardError('Этот IP уже закреплён за другим устройством.')
    require(len(candidates)<=1,'Для MAC колонки найдены несколько статических записей.')
    suffix=hashlib.sha256(station_mac.encode()).hexdigest()[:10];tag='sw_dns_'+suffix;name=candidates[0] if candidates else 'sw_host_'+suffix
    require(tag not in values and (bool(candidates) or name not in values),'Обнаружена прежняя настройка мастера. Сначала восстановите DNS.')
    before=section(values.get(name));after=copy.deepcopy(before) if before else {'.type':'host','mac':station_mac,'name':'station-wizard-'+suffix}
    require(after.get('ip',host)==host,'Для этой колонки уже закреплён другой IP. Проверьте подключение и адрес.')
    require(str(after.get('enable','1'))!='0','Статическая запись этой колонки выключена.')
    for oldtag in words(after.get('tag')):
        for option in words(values.get(oldtag,{}).get('dhcp_option')):
            require(not re.match(r'^(?:6|option:dns-server),',option),'У колонки уже есть DHCP-метка с DNS. Согласуйте эту настройку вручную.')
    after['ip']=host;after['tag']=[*words(after.get('tag')),tag]
    changes=[{'name':name,'before':before,'after':after},{'name':tag,'before':None,'after':{'.type':'tag','dhcp_option':['6,'+pc]}}]
    for lan_name,lan_value in values.items():
        if lan_value.get('.type')!='dhcp' or lan_value.get('interface')!=interface:continue
        lan_before=section(lan_value);ipv6=lan_before.get('ra') not in [None,'disabled'] or lan_before.get('dhcpv6') not in [None,'disabled']
        if ipv6 and (str(lan_before.get('dns_service','1'))!='0' or str(lan_before.get('ra_dns','1'))!='0'):
            changes.append({'name':lan_name,'before':lan_before,'after':{**lan_before,'dns_service':'0','ra_dns':'0'}})
        break
    return changes

def restore_plan(values,changes):
    reverse=[]
    for change in changes:
        current=section(values.get(change['name']))
        require(current==change['after'],'Настройки выбранной колонки изменены вне мастера. Автовозврат остановлен, резервная копия сохранена.')
        reverse.append({'name':change['name'],'before':current,'after':change['before']})
    return reverse

def batch(changes,prefix):
    lines=[]
    for change in changes:
        name=change['name'];require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',name),'Небезопасное имя секции UCI.');key='dhcp.'+name
        before=change['before'] or {};after=change['after']
        if after is None:lines.append(prefix+' -q delete '+Q(key));continue
        lines.append(prefix+' set '+Q(key+'='+after['.type']))
        for option in set(before)|set(after):
            if option=='.type':continue
            require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',option),'Неизвестное поле UCI.');value=after.get(option);optionkey=key+'.'+option
            if option in before:lines.append(prefix+' -q delete '+Q(optionkey))
            if value is None:continue
            for item in value if isinstance(value,list) else [value]:
                require(isinstance(item,(str,int)) and not any(c in str(item) for c in ['\x00','\n','\r']),'Неверное значение UCI.')
                lines.append(prefix+(' add_list ' if isinstance(value,list) else ' set ')+Q(optionkey+'='+str(item)))
    return '\n'.join(lines)+'\n'+prefix+' commit dhcp\n'

class Router:
    def __init__(self,settings):self.settings=settings
    def __enter__(self):
        r=self.settings;host=validate_host(r.get('address',''));port=int(r.get('port',22));require(1<=port<=65535,'Неверный SSH-порт роутера.')
        self.client=paramiko.SSHClient();self.client.load_system_host_keys();self.client.set_missing_host_key_policy(paramiko.RejectPolicy())
        known=os.path.expandvars(os.path.expanduser(r.get('known_hosts','')))
        if known:require(Path(known).is_file(),'Файл known_hosts роутера не найден.');self.client.load_host_keys(known)
        key=os.path.expandvars(os.path.expanduser(r.get('key','')))
        try:self.client.connect(host,port=port,username=r.get('login','root'),password=unprotect(r.get('password_protected','')) or None,key_filename=key or None,allow_agent=True,look_for_keys=True,timeout=8,banner_timeout=8,auth_timeout=8)
        except Exception:self.client.close();raise WizardError('SSH роутера не подтверждён. Проверьте логин/пароль или ключ и доверенный known_hosts. Неизвестные SSH-ключи не принимаются автоматически.') from None
        try:
            require(self.run('id -u').strip()==b'0','На OpenWrt нужен административный SSH-доступ.')
            require(b'OpenWrt' in self.run('cat /etc/openwrt_release'),'Роутер не подтвердил OpenWrt.')
        except Exception:self.client.close();raise
        self.fingerprint=hashlib.sha256(self.client.get_transport().get_remote_server_key().asbytes()).hexdigest()
        return self
    def __exit__(self,*args):self.client.close()
    def run(self,command,timeout=35):
        _,out,err=self.client.exec_command(command,timeout=timeout);data=out.read();err.read();require(out.channel.recv_exit_status()==0,'Команда OpenWrt не выполнена. Настройки и копия сохранены для диагностики.');return data
    def write(self,path,data):
        inp,out,err=self.client.exec_command('cat > '+Q(path),timeout=20);inp.write(data);inp.flush();inp.channel.shutdown_write();out.read();err.read();require(out.channel.recv_exit_status()==0,'Не передан файл настройки роутера.')
    def config(self,name):
        require(name in ['dhcp','firewall'],'Неизвестная конфигурация.')
        result=json.loads(self.run('ubus call uci get '+Q(json.dumps({'config':name}))));require(isinstance(result.get('values'),dict),'Не доступен UCI через ubus.');return result['values']

def transaction(router,changes,folder):
    require(not router.run('uci changes dhcp').strip(),'В OpenWrt есть несохранённые изменения DHCP. Сохраните или отмените их перед работой мастера.')
    before=router.run('cat /etc/config/dhcp');digest=hashlib.sha256(before).hexdigest();folder.mkdir(parents=True,exist_ok=True);(folder/'dhcp.before.PRIVATE').write_bytes(before)
    stage='/tmp/station-wizard-dns-'+uuid.uuid4().hex
    save(folder/'transaction.json',{'remote_stage':stage,'before_sha256':digest,'changes':changes})
    router.run('set -eu; test -f /etc/config/dhcp; test ! -L /etc/config/dhcp; umask 077; mkdir '+stage+' '+stage+'/config '+stage+'/state '+stage+'/verify '+stage+'/overrides; cp -p /etc/config/dhcp '+stage+'/before; cp -p /etc/config/dhcp '+stage+'/config/dhcp')
    # -P intentionally disables commit in UCI; -t changes savedir without that flag.
    prefix='uci -c '+stage+'/config -C '+stage+'/overrides -t '+stage+'/state'
    fresh='uci -c '+stage+'/config -C '+stage+'/overrides -t '+stage+'/verify'
    script='''set -eu
changed=0
newsha=''
finish() {
 rc=$?; trap - EXIT
 if test "$rc" != 0 && test "$changed" = 1; then
  if test "$(sha256sum /etc/config/dhcp | cut -d ' ' -f1)" = "$newsha"; then
   cp -p STAGE/before /etc/config/dhcp; /etc/init.d/dnsmasq restart || true; if [ -x /etc/init.d/odhcpd ]; then /etc/init.d/odhcpd restart || true; fi
  fi
 fi
 exit "$rc"
}
trap finish EXIT
'''.replace('STAGE',stage)+batch(changes,prefix)+verify_staged(changes,fresh)+f'''
test ! -s {stage}/state/dhcp
{prefix} export dhcp >/dev/null
test -z "$(uci changes dhcp)"
test "$(sha256sum /etc/config/dhcp | cut -d ' ' -f1)" = {digest}
newsha=$(sha256sum {stage}/config/dhcp | cut -d ' ' -f1)
cp -p {stage}/config/dhcp {stage}/new
cp -p {stage}/new /etc/config/dhcp.station-wizard-{stage.rsplit('-',1)[1]}
mv /etc/config/dhcp.station-wizard-{stage.rsplit('-',1)[1]} /etc/config/dhcp
changed=1
/etc/init.d/dnsmasq restart
sleep 1
pidof dnsmasq >/dev/null
if [ -x /etc/init.d/odhcpd ]; then /etc/init.d/odhcpd restart; sleep 1; fi
echo DNS_CONFIG_APPLIED
'''
    (folder/'apply.sh').write_text(script,encoding='utf-8',newline='\n');router.write(stage+'/apply.sh',script.encode())
    require(b'DNS_CONFIG_APPLIED' in router.run('sh '+stage+'/apply.sh',timeout=60),'OpenWrt не подтвердил применение настройки.')
    current=router.config('dhcp')
    require(all(section(current.get(c['name']))==c['after'] for c in changes),'OpenWrt не подтвердил заданные секции DHCP. Используйте возврат настройки.')
    require(re.fullmatch('/tmp/station-wizard-dns-[0-9a-f]{32}',stage),'Неверный временный каталог.')
    router.run('test ! -L '+stage+' && rm -rf '+stage)

def verify_staged(changes,prefix):
    """Read persisted config using a separate empty savedir, never staged deltas."""
    commands=[]
    for change in changes:
        key='dhcp.'+change['name'];after=change['after']
        if after is None:
            commands.append('if '+prefix+' -q get '+Q(key)+' >/dev/null; then exit 1; fi');continue
        commands.append('test "$('+prefix+' get '+Q(key)+')" = '+Q(after['.type']))
        for option,value in after.items():
            if option=='.type':continue
            expected=' '.join(map(str,value)) if isinstance(value,list) else str(value)
            commands.append('test "$('+prefix+' get '+Q(key+'.'+option)+')" = '+Q(expected))
        for option in set(change['before'] or {})-set(after):
            if option!='.type':commands.append('if '+prefix+' -q get '+Q(key+'.'+option)+' >/dev/null; then exit 1; fi')
    return '\n'.join(commands)+'\n'

class OpenWrtDNS:
    def __init__(self,app):
        self.app=app;self.root=app.private/'openwrt-dns';self.root.mkdir(exist_ok=True);self.path=self.root/'sessions.json'
        self.sessions=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
    def public(self):
        result={}
        for h,s in self.sessions.items():
            item={k:v for k,v in s.items() if k in ['status','message','station_ip','pc_ip','mac','applied_at','warnings']}
            observed=self.app.rooting.public().get(h,{})
            item['request_observed']=s.get('status')=='configured' and observed.get('last_station_request',0)>s.get('applied_at',float('inf'))
            result[h]=item
        return result
    def persist(self):save(self.path,self.sessions)
    def inspect(self,host):
        app=self.app;root=app.rooting.sessions.get(host);require(root,'Сначала подготовьте Root-стенд выбранной колонки.')
        profile=app.coordinator.profiles.get(host,{});expected_mac=profile.get('wifi_mac') or app.coordinator.devices.get(host,{}).get('wifi_mac') or (self.sessions.get(host,{}).get('mac') if self.sessions.get(host,{}).get('status') in ['ready','applying','configured','restore_required'] else None)
        interface=app.settings['router'].get('lan_interface','lan');require(re.fullmatch('[A-Za-z0-9_]+',interface),'Неверный LAN-интерфейс.')
        with Router(app.settings['router']) as router:
            values=router.config('dhcp');lan=json.loads(router.run('ubus call network.interface.'+interface+' status'))
            leases=router.run('cat /tmp/dhcp.leases').decode(errors='replace').splitlines()
            station_mac=station_mac_from_leases(host,expected_mac,leases)
            lan_dhcp=[s for s in values.values() if s.get('.type')=='dhcp' and s.get('interface')==interface];require(len(lan_dhcp)==1 and str(lan_dhcp[0].get('ignore','0'))!='1','На этом LAN не подтверждён DHCP-сервер OpenWrt.')
            changes=plan(values,host,station_mac,root['lan_ip'],lan,interface)
            warnings=[]
            firewall=router.config('firewall')
            for f in firewall.values():
                if f.get('.type')=='redirect' and str(f.get('enabled','1'))!='0' and '53' in str(f.get('src_dport','')).split() and (not f.get('src_mac') or station_mac in [mac(x) for x in words(f['src_mac'])]):
                    require(f.get('dest_ip')==root['lan_ip'],'На роутере есть перехват DNS, несовместимый с адресом стенда. Автоматическое изменение firewall не выполняется.')
            fingerprint=router.fingerprint
        return {'changes':changes,'station_ip':host,'pc_ip':root['lan_ip'],'mac':station_mac,'warnings':warnings,'ipv6_dns_disabled':len(changes)>2,'router_fingerprint':fingerprint,'router_address':app.settings['router']['address'],'router_port':int(app.settings['router'].get('port',22))}
    def check(self,host):
        require(self.sessions.get(host,{}).get('status') not in ['applying','configured','restore_required'],'Настройка уже применена или требует возврата. Сначала верните прежний DNS.')
        info=self.inspect(host);self.sessions[host]={**info,'status':'ready','message':'OpenWrt доступен. Можно закрепить IP и назначить IPv4 DNS только выбранной колонке.'};self.persist()
    def verify_router(self,router,s):
        r=self.app.settings['router']
        require(router.fingerprint==s['router_fingerprint'] and r['address']==s['router_address'] and int(r.get('port',22))==s['router_port'],'Роутер изменился. Укажите прежний роутер для возврата настройки.')
    def apply(self,host):
        state=self.app.rooting.public().get(host,{})
        require(state.get('listening') and not state.get('streaming') and not state.get('approved_factory'),'Настройка DNS разрешена только при работающем наблюдающем стенде до разрешения прошивки.')
        require(not any(s.get('status') in ['applying','configured','restore_required'] for s in self.sessions.values()),'Сначала верните прежний DNS ранее настроенной колонки.')
        info=self.inspect(host);folder=self.root/uuid.uuid4().hex;s={**info,'directory':str(folder),'status':'applying','message':'Настройка OpenWrt…'};self.sessions[host]=s;self.persist()
        try:
            with Router(self.app.settings['router']) as router:
                self.verify_router(router,s)
                current=router.config('dhcp');require(all(section(current.get(c['name']))==c['before'] for c in s['changes']),'Настройки роутера изменились. Повторите проверку.');transaction(router,s['changes'],folder)
                generated=router.run('cat /var/etc/dnsmasq.conf.*')
                tag=s['changes'][1]['name'].encode()
                require(any(b'dhcp-host=' in line and s['mac'].encode() in line.lower() and b'set:'+tag in line and s['station_ip'].encode() in line for line in generated.splitlines()),'dnsmasq не подтвердил привязку MAC/IP к DHCP-метке. Выполните возврат DNS.')
                require(b'dhcp-option=tag:'+tag+b',6,'+s['pc_ip'].encode() in generated,'dnsmasq не подтвердил DNS выбранной колонки. Выполните возврат DNS.')
            s.update(status='configured',applied_at=time.time(),message='IP закреплён, DNS по DHCPv4 назначен только этой колонке.'+(' IPv6 DNS на LAN временно отключён.' if s.get('ipv6_dns_disabled') else '')+' Параметры вступят в силу при новом DHCP-подключении. Дождитесь запроса к Root-стенду.')
        except Exception:s.update(status='restore_required',message='Результат настройки не подтверждён. Выполните возврат DNS перед остановкой стенда.');raise
        finally:self.persist()
    def restore_if_active(self,host):
        s=self.sessions.get(host)
        if not s or s.get('status') not in ['applying','configured','restore_required']:return
        require(not self.app.rooting.public().get(host,{}).get('streaming'),'Нельзя менять DNS во время передачи прошивки.')
        with Router(self.app.settings['router']) as router:
            self.verify_router(router,s)
            current=router.config('dhcp')
            if all(section(current.get(c['name']))==c['before'] for c in s['changes']):pass
            else:transaction(router,restore_plan(current,s['changes']),Path(s['directory'])/'restore')
        s.update(status='restored',message='Прежние параметры IP/DNS'+(' и IPv6 DNS' if s.get('ipv6_dns_disabled') else '')+' этой колонки восстановлены.');self.persist()
