"""Select the router adapter explicitly; restoration follows the saved session type."""
from core import require
from core import save
from pathlib import Path
from openwrt_dns import OpenWrtDNS
from xiaomi_router import XiaomiDNS,ACTIVE

class RouterDNS:
    def __init__(self,app):self.app=app;self.openwrt=OpenWrtDNS(app);self.xiaomi=XiaomiDNS(app)
    @property
    def sessions(self):return {**self.openwrt.sessions,**self.xiaomi.sessions}
    def public(self):return {**self.openwrt.public(),**self.xiaomi.public()}
    def current(self):return self.xiaomi if self.app.settings['router'].get('type')=='xiaomi-stock' else self.openwrt
    def authorize(self,host,ack):
        if self.current() is self.xiaomi:
            require(ack is True,'Подтвердите временное отключение DHCP Xiaomi: новые адреса другим устройствам в это время не выдаются.')
            self.xiaomi.consent.add(host)
    def plan_helper(self,host):
        if self.current() is self.xiaomi:self.xiaomi.plan_helper(host)
        else:
            root=self.app.rooting.sessions[host]
            if root.pop('target_dhcp',None) is not None:
                root.pop('dhcp_enabled',None);save(Path(root['directory'])/'session.json',root)
    def check(self,host):return self.current().check(host)
    def apply(self,host):return self.current().apply(host)
    def restore_if_active(self,host):
        if self.xiaomi.sessions.get(host,{}).get('status') in ACTIVE:return self.xiaomi.restore_if_active(host)
        return self.openwrt.restore_if_active(host)
