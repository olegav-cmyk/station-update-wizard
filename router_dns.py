"""Select the router adapter explicitly; restoration follows the saved session type."""
from core import require
from core import save
from pathlib import Path
from openwrt_dns import OpenWrtDNS
from xiaomi_router import XiaomiDNS,ACTIVE
from zte_router import ZTEDNS

class RouterDNS:
    def __init__(self,app):self.app=app;self.openwrt=OpenWrtDNS(app);self.xiaomi=XiaomiDNS(app);self.zte=ZTEDNS(app)
    @property
    def sessions(self):return {**self.openwrt.sessions,**self.xiaomi.sessions,**self.zte.sessions}
    def public(self):return {**self.openwrt.public(),**self.xiaomi.public(),**self.zte.public()}
    def current(self):return {'xiaomi-stock':self.xiaomi,'zte-stock':getattr(self,'zte',None)}.get(self.app.settings['router'].get('type'),self.openwrt)
    def authorize(self,host,ack):
        if self.current() is not self.openwrt:
            require(ack is True,'Подтвердите временное отключение DHCP роутера: новые адреса другим устройствам в это время не выдаются.')
            self.current().consent.add(host)
    def plan_helper(self,host):
        if self.current() is not self.openwrt:self.current().plan_helper(host)
        else:
            root=self.app.rooting.sessions[host]
            if root.pop('target_dhcp',None) is not None:
                root.pop('dhcp_enabled',None);save(Path(root['directory'])/'session.json',root)
    def check(self,host):return self.current().check(host)
    def apply(self,host):return self.current().apply(host)
    def restore_if_active(self,host):
        for adapter in [self.xiaomi,self.zte]:
            if adapter.sessions.get(host,{}).get('status') in ACTIVE:return adapter.restore_if_active(host)
        return self.openwrt.restore_if_active(host)
