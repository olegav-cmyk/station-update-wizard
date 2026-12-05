"""Temporary DHCPv4 for exactly one Ethernet MAC; never a general LAN DHCP server."""
import ipaddress,json,os,socket,struct,subprocess,threading,time
from pathlib import Path
from core import require,validate_host

COOKIE=b'\x63\x82\x53\x63'
def reply(packet,config):
    if len(packet)<240 or len(packet)>4096 or packet[:3]!=b'\x01\x01\x06' or packet[236:240]!=COOKIE or packet[24:28]!=b'\0'*4:return None
    hardware=bytes.fromhex(config['mac'].replace(':',''))
    if packet[28:34]!=hardware:return None
    opts={};pos=240;ended=False
    while pos<len(packet):
        tag=packet[pos];pos+=1
        if tag==255:ended=True;break
        if tag==0:continue
        if pos>=len(packet):return None
        size=packet[pos];pos+=1
        if pos+size>len(packet) or tag in opts:return None
        opts[tag]=packet[pos:pos+size];pos+=size
    if not ended:return None
    kind=opts.get(53);pc=socket.inet_aton(config['pc']);host=socket.inet_aton(config['host'])
    if kind not in [b'\x01',b'\x03',b'\x08']:return None
    if opts.get(54,pc)!=pc:return None
    if kind==b'\x03' and opts.get(50,packet[12:16])!=host:return None
    if kind==b'\x08' and packet[12:16]!=host:return None
    head=bytearray(packet[:236]);head[0]=2;head[3]=0;head[8:12]=b'\0\0\x80\0';head[16:20]=host if kind!=b'\x08' else b'\0'*4;head[20:24]=pc;head[44:236]=b'\0'*192
    values=[(53,b'\x02' if kind==b'\x01' else b'\x05'),(54,pc),(1,socket.inet_aton(config['mask'])),(3,socket.inet_aton(config['gateway'])),(6,pc)]
    if kind!=b'\x08':values += [(51,struct.pack('!I',120)),(58,struct.pack('!I',60)),(59,struct.pack('!I',105))]
    if 61 in opts:values.append((61,opts[61]))
    data=bytes(head)+COOKIE+b''.join(bytes([k,len(v)])+v for k,v in values)+b'\xff'
    return data.ljust(300,b'\0')

def start(path,publish):
    path=Path(path);initial=json.loads(path.read_text(encoding='utf-8'));config=initial.get('target_dhcp')
    if not config:return
    network=ipaddress.ip_network(config['pc']+'/'+config['mask'],strict=False)
    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
    try:
        if os.name=='nt':
            address=validate_host(config['pc'])
            script="$ErrorActionPreference='Stop'; $rows=@(Get-NetIPAddress -AddressFamily IPv4 -IPAddress '"+address+"'); if($rows.Count -ne 1){exit 1}; $rows[0].InterfaceIndex"
            r=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',script],capture_output=True,text=True,timeout=12,creationflags=subprocess.CREATE_NO_WINDOW)
            require(r.returncode==0 and r.stdout.strip().isdigit(),'Не определён сетевой интерфейс временного DHCP.')
            sock.setsockopt(socket.IPPROTO_IP,getattr(socket,'IP_UNICAST_IF',31),struct.pack('!I',int(r.stdout.strip())))
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        sock.bind(('0.0.0.0',67));sock.settimeout(.5)
    except Exception:sock.close();raise
    publish(dhcp_ready=True,dhcp_active=False)
    def loop():
        try:
            while not (path.parent/'stop.request').exists() and not (path.parent/'dhcp-stop.request').exists():
                try:
                    packet,addr=sock.recvfrom(4097)
                except socket.timeout:continue
                current=json.loads(path.read_text(encoding='utf-8'))
                if not current.get('dhcp_enabled') or current.get('target_dhcp')!=config or addr[1]!=68:continue
                data=reply(packet,config)
                if data:
                    sock.sendto(data,('255.255.255.255',68))
                    publish(dhcp_active=True,dhcp_last_reply=time.time(),dhcp_ack=bool(data[242]==5))
        finally:sock.close();publish(dhcp_ready=False,dhcp_active=False)
    threading.Thread(target=loop,daemon=True).start()
