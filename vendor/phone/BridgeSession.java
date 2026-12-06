import java.io.*;
import java.lang.reflect.*;
import java.net.*;
import java.nio.channels.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** A bounded shell process; no installed app, account data or root privileges. */
final class BridgeSession {
  final JSONObject cfg;final Path folder;final Object context,cm,tm,tests;final Map<Integer,Socket> sockets=new ConcurrentHashMap<>();
  volatile boolean alive=true,stop=false,upstream=false,apStarted=false;volatile JSONArray clients=new JSONArray();String lockedMac;final JSONObject cleanup=new JSONObject();
  Socket link;DataInputStream input;DataOutputStream output;final Object writes=new Object();Object pfd,network,networkGuard,requestCallback,tetherCallback;long hotspotMissingSince=0;String iface;Thread upload,download,heartbeat;
  static Object invoke(Object o,String method,Class<?>[] types,Object...args)throws Exception{return PhoneBridge.call(o,method,types,args);}
  static JSONObject config(String name)throws Exception{
    if(!name.matches("/data/local/tmp/station-wizard-phone-[0-9a-f]{32}/config.json"))throw new SecurityException("Invalid session path");
    byte[] b=Files.readAllBytes(Paths.get(name));if(b.length>16384)throw new IOException("Oversized configuration");JSONObject c=new JSONObject(new String(b,StandardCharsets.UTF_8));
    if(c.getInt("schema")!=1||!c.getString("token").matches("[0-9a-f]{64}")||c.getInt("port")<1024||c.getInt("port")>65535||c.getInt("duration")<30||c.getInt("duration")>3600)throw new SecurityException("Invalid session configuration");
    return c;
  }
  static Object shellContext()throws Exception{
    Class<?> vm=Class.forName("dalvik.system.VMRuntime");Object v=vm.getMethod("getRuntime").invoke(null);vm.getMethod("setHiddenApiExemptions",String[].class).invoke(v,(Object)new String[]{"L"});
    Class<?> l=Class.forName("android.os.Looper");if(l.getMethod("getMainLooper").invoke(null)==null)l.getMethod("prepareMainLooper").invoke(null);
    Object thread=Class.forName("android.app.ActivityThread").getMethod("systemMain").invoke(null),system=invoke(thread,"getSystemContext",new Class<?>[0]);Object ctx=invoke(system,"createPackageContext",new Class<?>[]{String.class,int.class},"com.android.shell",2);
    int uid=(Integer)Class.forName("android.os.Process").getMethod("myUid").invoke(null);if(uid!=2000)throw new SecurityException("Shell UID required");
    Field op=ctx.getClass().getDeclaredField("mOpPackageName");op.setAccessible(true);op.set(ctx,"com.android.shell");Object ab=Class.forName("android.content.AttributionSource$Builder").getConstructor(int.class).newInstance(uid);invoke(ab,"setPackageName",new Class<?>[]{String.class},"com.android.shell");Field af=ctx.getClass().getDeclaredField("mAttributionSource");af.setAccessible(true);af.set(ctx,invoke(ab,"build",new Class<?>[0]));return ctx;
  }
  static Object service(Object ctx,String name)throws Exception{return invoke(ctx,"getSystemService",new Class<?>[]{String.class},name);}
  BridgeSession(String name)throws Exception{
    cfg=config(name);folder=Paths.get(name).getParent();context=shellContext();cm=service(context,"connectivity");tm=service(context,"tethering");tests=service(context,"test_network");lockedMac=cfg.optString("expected_mac","").toLowerCase(Locale.ROOT);
    for(String p:new String[]{"MANAGE_TEST_NETWORKS","NETWORK_SETTINGS","TETHER_PRIVILEGED"})if((Integer)invoke(context,"checkSelfPermission",new Class<?>[]{String.class},"android.permission."+p)!=0)throw new SecurityException("Missing "+p);
    if(tests==null||tm==null||Array.getLength(invoke(tm,"getTetheredIfaces",new Class<?>[0]))!=0)throw new IllegalStateException("Stop existing tethering first");
  }
  void send(JSONObject value)throws Exception{byte[] b=value.toString().getBytes(StandardCharsets.UTF_8);if(b.length>16000)throw new IOException("Oversized control frame");synchronized(writes){output.writeShort(b.length|0x8000);output.write(b);output.flush();}}
  void status(String name,Object value){try{if(value instanceof Boolean)synchronized(cleanup){cleanup.put(name,value);}send(new JSONObject().put("type","status").put("name",name).put("value",value));}catch(Exception e){PhoneBridge.cause(e).printStackTrace(System.err);alive=false;}}
  static String bootId()throws Exception{return new String(Files.readAllBytes(Paths.get("/proc/sys/kernel/random/boot_id")),StandardCharsets.US_ASCII).trim();}
  void writeHeartbeat()throws Exception{Path temp=folder.resolve("heartbeat.tmp");Files.write(temp,Long.toString(System.nanoTime()).getBytes(StandardCharsets.US_ASCII));Files.move(temp,folder.resolve("heartbeat"),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);}
  void monitorHotspot()throws Exception{
    if(!apStarted)return;boolean present=Array.getLength(invoke(tm,"getTetheredIfaces",new Class<?>[0]))>0;status("hotspot_present",present);if(present)hotspotMissingSince=0;else{if(hotspotMissingSince==0){hotspotMissingSince=System.nanoTime();System.err.println("phone_hotspot_temporarily_absent");}if(System.nanoTime()-hotspotMissingSince>TimeUnit.SECONDS.toNanos(10)){System.err.println("phone_stop_reason=hotspot_absent");stop=true;}}
  }
  void reportNetwork()throws Exception{
    Object names=invoke(tm,"getTetheredIfaces",new Class<?>[0]);for(int i=0;i<Array.getLength(names);i++){NetworkInterface ni=NetworkInterface.getByName((String)Array.get(names,i));if(ni==null)continue;for(InterfaceAddress a:ni.getInterfaceAddresses())if(a.getAddress() instanceof Inet4Address&&a.getAddress().isSiteLocalAddress())status("network_details",new JSONObject().put("address",a.getAddress().getHostAddress()).put("prefix",a.getNetworkPrefixLength()));}
  }
  static boolean privateIP(String ip){try{InetAddress a=InetAddress.getByName(ip);return a instanceof Inet4Address&&a.isSiteLocalAddress();}catch(Exception e){return false;}}
  String peer(){JSONArray current=clients;if(!upstream||current.length()!=1)return null;JSONObject c=current.optJSONObject(0);if(c==null)return null;String mac=c.optString("mac","").toLowerCase(Locale.ROOT),ip=c.optString("ip","");if(!mac.matches("[0-9a-f]{2}(:[0-9a-f]{2}){5}")||!privateIP(ip))return null;if(lockedMac.isEmpty())lockedMac=mac;return lockedMac.equals(mac)?ip:null;}
  void reportPeers(){try{send(new JSONObject().put("type","peer").put("clients",clients));}catch(Exception e){PhoneBridge.cause(e).printStackTrace(System.err);alive=false;}}
  void clientsChanged(Object value)throws Exception{
    JSONArray rows=new JSONArray();if(value instanceof Collection<?>)for(Object client:(Collection<?>)value){
      String mac=String.valueOf(invoke(client,"getMacAddress",new Class<?>[0]));String ip="";Object infos=invoke(client,"getAddresses",new Class<?>[0]);
      if(infos instanceof Collection<?>)for(Object info:(Collection<?>)infos){Object address=invoke(info,"getAddress",new Class<?>[0]);InetAddress a=(InetAddress)invoke(address,"getAddress",new Class<?>[0]);if(a instanceof Inet4Address&&a.isSiteLocalAddress())ip=a.getHostAddress();}
      if(!ip.isEmpty())rows.put(new JSONObject().put("mac",mac).put("ip",ip));if(rows.length()>1)break;
    }clients=rows;reportPeers();if(rows.length()!=1||peer()==null)for(Socket s:sockets.values())try{s.close();}catch(IOException ignored){}
  }
  void registerEvents()throws Exception{
    Class<?> type=Class.forName("android.net.TetheringManager$TetheringEventCallback");tetherCallback=java.lang.reflect.Proxy.newProxyInstance(type.getClassLoader(),new Class<?>[]{type},(proxy,m,args)->{
      if(m.getName().equals("hashCode"))return System.identityHashCode(proxy);if(m.getName().equals("equals"))return proxy==args[0];if(m.getName().equals("toString"))return "StationWizardUSB";
      try{if(m.getName().equals("onClientsChanged"))clientsChanged(args[0]);if(m.getName().equals("onUpstreamChanged")){upstream=network!=null&&network.equals(args[0]);send(new JSONObject().put("type","upstream").put("ok",upstream));reportPeers();}}catch(Exception e){PhoneBridge.cause(e).printStackTrace(System.err);alive=false;}return null;
    });invoke(tm,"registerTetheringEventCallback",new Class<?>[]{Executor.class,type},(Executor)Runnable::run,tetherCallback);
  }
  void control(JSONObject m)throws Exception{
    String type=m.optString("type","");int id=m.optInt("id",0);
    if(type.equals("stop")){stop=true;return;}
    if(type.equals("open")){
      int port=m.optInt("port",0);String ip=peer();if(id<=0||ip==null||(port!=5555&&port!=2222)||sockets.size()>=8){send(new JSONObject().put("type","opened").put("id",id).put("ok",false));return;}
      Thread t=new Thread(()->{Socket socket=new Socket();try{socket.connect(new InetSocketAddress(ip,port),4000);sockets.put(id,socket);send(new JSONObject().put("type","opened").put("id",id).put("ok",true));byte[] data=new byte[4096];int n;while(alive&&!stop&&(n=socket.getInputStream().read(data))!=-1)send(new JSONObject().put("type","data").put("id",id).put("data",Base64.getEncoder().encodeToString(Arrays.copyOf(data,n))));}catch(Exception ignored){}finally{sockets.remove(id);try{socket.close();send(new JSONObject().put("type","closed").put("id",id));}catch(Exception ignored){}}},"station-access");t.setDaemon(true);t.start();return;
    }
    Socket socket=sockets.get(id);if(type.equals("close")){if(socket!=null)socket.close();return;}
    if(type.equals("data")&&socket!=null){byte[] b=Base64.getDecoder().decode(m.optString("data",""));if(b.length>8192)throw new IOException("Oversized station frame");socket.getOutputStream().write(b);socket.getOutputStream().flush();}
  }
  @SuppressWarnings("resource") // TUN descriptor is owned by pfd, not these borrowed streams.
  void startTransport()throws Exception{
    FileDescriptor fd=(FileDescriptor)invoke(pfd,"getFileDescriptor",new Class<?>[0]);FileInputStream tunIn=new FileInputStream(fd);FileOutputStream tunOut=new FileOutputStream(fd);
    Class<?> pollClass=Class.forName("android.system.StructPollfd");Object poll=pollClass.getConstructor().newInstance();pollClass.getField("fd").set(poll,fd);pollClass.getField("events").setShort(poll,(short)1);Object polls=Array.newInstance(pollClass,1);Array.set(polls,0,poll);Method pm=Class.forName("android.system.Os").getMethod("poll",polls.getClass(),int.class);
    upload=new Thread(()->{try{byte[] b=new byte[2048];while(alive&&!stop){if((Integer)pm.invoke(null,polls,200)==0)continue;int n=tunIn.read(b);if(n<20||(b[0]>>4)!=4)continue;synchronized(writes){output.writeShort(n);output.write(b,0,n);output.flush();}}}catch(Exception error){System.err.println("phone_failure_stage=tun_upload");PhoneBridge.cause(error).printStackTrace(System.err);}finally{alive=false;}},"usb-packets-out");
    download=new Thread(()->{try{while(alive&&!stop){int n=input.readUnsignedShort();boolean ctrl=(n&0x8000)!=0;n&=0x7fff;if(n==0||n>16384)throw new IOException("Bad USB frame");byte[] b=new byte[n];input.readFully(b);if(ctrl)control(new JSONObject(new String(b,StandardCharsets.UTF_8)));else{if(n>2048||(b[0]>>4)!=4)throw new IOException("Bad network packet");tunOut.write(b);tunOut.flush();}}}catch(Exception error){System.err.println("phone_failure_stage=usb_download");PhoneBridge.cause(error).printStackTrace(System.err);}finally{alive=false;}},"usb-packets-in");
    upload.setDaemon(true);download.setDaemon(true);upload.start();download.start();
  }
  void recordRequest(Object request){try{
    Class<?> parcelClass=Class.forName("android.os.Parcel");Object parcel=parcelClass.getMethod("obtain").invoke(null);invoke(request,"writeToParcel",new Class<?>[]{parcelClass,int.class},parcel,0);byte[] bytes=(byte[])invoke(parcel,"marshall",new Class<?>[0]);invoke(parcel,"recycle",new Class<?>[0]);Files.write(folder.resolve("request.parcel"),bytes);folder.resolve("request.parcel").toFile().setReadOnly();
  }catch(Exception e){throw new IllegalStateException("Cannot record own tethering request",e);}}
  void armWatchdog()throws Exception{
    ProcessBuilder pb=new ProcessBuilder("/system/bin/toybox","setsid","/system/bin/app_process","/system/bin","PhoneBridge","--watchdog",folder.resolve("config.json").toString());pb.environment().put("CLASSPATH",folder.resolve("classes.dex").toString());pb.redirectInput(new File("/dev/null"));pb.redirectOutput(folder.resolve("watchdog.PRIVATE.log").toFile());pb.redirectErrorStream(true);Process process=pb.start();Thread.sleep(150);if(!process.isAlive())throw new IOException("Network cleanup watchdog could not start");
  }
  void execute()throws Exception{
    link=new Socket();link.connect(new InetSocketAddress("127.0.0.1",cfg.getInt("port")),5000);input=new DataInputStream(link.getInputStream());output=new DataOutputStream(link.getOutputStream());output.writeUTF(cfg.getString("token"));output.flush();
    PhoneBridge.reporter=this::status;writeHeartbeat();heartbeat=new Thread(()->{try{while(alive&&!stop){writeHeartbeat();monitorHotspot();send(new JSONObject().put("type","heartbeat"));reportPeers();Thread.sleep(2000);}}catch(Exception e){PhoneBridge.cause(e).printStackTrace(System.err);alive=false;}},"usb-lease");heartbeat.setDaemon(true);heartbeat.start();
    Object oldActive=invoke(cm,"getActiveNetwork",new Class<?>[0]);Files.write(folder.resolve("boot-id"),bootId().getBytes(StandardCharsets.US_ASCII));armWatchdog();
    try{
      Class<?> address=Class.forName("android.net.LinkAddress");Object addresses=Array.newInstance(address,1);Array.set(addresses,0,address.getConstructor(String.class).newInstance("10.254.254.1/30"));Object tun=invoke(tests,"createTunInterface",new Class<?>[]{addresses.getClass()},addresses);iface=(String)invoke(tun,"getInterfaceName",new Class<?>[0]);pfd=invoke(tun,"getFileDescriptor",new Class<?>[0]);Files.write(folder.resolve("interface"),iface.getBytes(StandardCharsets.US_ASCII));
      Object rb=Class.forName("android.net.NetworkRequest$Builder").getConstructor().newInstance();invoke(rb,"addTransportType",new Class<?>[]{int.class},7);invoke(rb,"removeCapability",new Class<?>[]{int.class},15);invoke(rb,"removeCapability",new Class<?>[]{int.class},14);invoke(rb,"setNetworkSpecifier",new Class<?>[]{Class.forName("android.net.NetworkSpecifier")},Class.forName("android.net.TestNetworkSpecifier").getConstructor(String.class).newInstance(iface));Object nr=invoke(rb,"build",new Class<?>[0]);Class<?> nc=Class.forName("android.net.ConnectivityManager$NetworkCallback");requestCallback=nc.getConstructor().newInstance();invoke(cm,"requestNetwork",new Class<?>[]{Class.forName("android.net.NetworkRequest"),nc},nr,requestCallback);
      Class<?> lpClass=Class.forName("android.net.LinkProperties");Object lp=lpClass.getConstructor().newInstance();invoke(lp,"setInterfaceName",new Class<?>[]{String.class},iface);invoke(lp,"addDnsServer",new Class<?>[]{InetAddress.class},InetAddress.getByName("10.254.254.2"));invoke(lp,"setMtu",new Class<?>[]{int.class},1500);invoke(tests,"setupTestNetwork",new Class<?>[]{lpClass,boolean.class,Class.forName("android.os.IBinder")},lp,true,(networkGuard=Class.forName("android.os.Binder").getConstructor().newInstance()));
      for(int i=0;i<100;i++){network=PhoneBridge.findNetwork(cm,iface);if(network!=null)break;Thread.sleep(50);}if(network==null)throw new IOException("Test network was not registered");
      Files.write(folder.resolve("network-handle"),String.valueOf(invoke(network,"getNetworkHandle",new Class<?>[0])).getBytes(StandardCharsets.US_ASCII));
      startTransport();PhoneBridge.testUsbNetwork(network);status("network_probe",true);registerEvents();Files.write(folder.resolve("preference.claim"),new byte[]{1});invoke(tm,"setPreferTestNetworks",new Class<?>[]{boolean.class},true);PhoneBridge.requestReady=this::recordRequest;
      PhoneBridge.ephemeralAp(context,tm,cm,cfg.getString("ssid"),cfg.getString("password"),()->{
        long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(12);while(alive&&!stop&&!upstream&&System.nanoTime()<deadline)Thread.sleep(100);if(!upstream)throw new IOException("Hotspot upstream is not the USB test network");reportNetwork();apStarted=true;status("hotspot_present",true);status("hotspot_ready",true);
        deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(cfg.getInt("duration"));while(alive&&!stop&&!Files.exists(folder.resolve("stop.request"))&&System.nanoTime()<deadline)Thread.sleep(100);
      });
    }finally{
      try{if(Files.exists(folder.resolve("preference.claim")))invoke(tm,"setPreferTestNetworks",new Class<?>[]{boolean.class},false);status("normal_upstream_preference_restored",true);}catch(Exception e){status("normal_upstream_preference_restored",false);}
      if(tetherCallback!=null)try{invoke(tm,"unregisterTetheringEventCallback",new Class<?>[]{Class.forName("android.net.TetheringManager$TetheringEventCallback")},tetherCallback);}catch(Exception ignored){}
      stop=true;alive=false;if(heartbeat!=null&&heartbeat!=Thread.currentThread())heartbeat.join(2500);for(Socket socket:sockets.values())try{socket.close();}catch(IOException ignored){}
      if(link!=null)try{link.shutdownInput();}catch(IOException ignored){}if(upload!=null)upload.join(1200);if(download!=null)download.join(1200);
      if(requestCallback!=null)try{invoke(cm,"unregisterNetworkCallback",new Class<?>[]{Class.forName("android.net.ConnectivityManager$NetworkCallback")},requestCallback);}catch(Exception ignored){}
      if(network!=null)try{invoke(tests,"teardownTestNetwork",new Class<?>[]{Class.forName("android.net.Network")},network);}catch(Exception ignored){}
      if(pfd!=null)invoke(pfd,"close",new Class<?>[0]);
      for(int i=0;i<30&&iface!=null&&NetworkInterface.getByName(iface)!=null;i++)Thread.sleep(50);
      cleanup.put("test_interface_removed",iface==null||NetworkInterface.getByName(iface)==null).put("active_network_unchanged",Objects.equals(oldActive,invoke(cm,"getActiveNetwork",new Class<?>[0])));
      if(!Files.exists(folder.resolve("request.parcel")))cleanup.put("hotspot_stopped",true).put("hotspot_original_configuration_restored",true);
      Files.write(folder.resolve("cleanup.json"),cleanup.toString().getBytes(StandardCharsets.UTF_8));if(cleanup.optBoolean("test_interface_removed")&&cleanup.optBoolean("hotspot_stopped")&&cleanup.optBoolean("normal_upstream_preference_restored"))Files.write(folder.resolve("done"),new byte[]{1});if(link!=null)link.close();
    }
  }
  static void run(String name){
    BridgeSession session=null;
    try(RandomAccessFile lockFile=new RandomAccessFile("/data/local/tmp/station-wizard-phone.lock","rw");FileLock lock=lockFile.getChannel().tryLock()){
      if(lock==null)throw new IllegalStateException("Another USB hotspot session exists");session=new BridgeSession(name);session.execute();
    }catch(Throwable e){Throwable error=PhoneBridge.cause(e);System.out.println("phone_error="+error.getClass().getSimpleName());error.printStackTrace(System.err);System.exit(2);}
    System.exit(0);
  }
  static void watchdog(String name)throws Exception{
    JSONObject c=config(name);Path folder=Paths.get(name).getParent();long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(c.getInt("duration")+40);
    while(System.nanoTime()<deadline){if(Files.exists(folder.resolve("done")))return;try{long beat=Long.parseLong(new String(Files.readAllBytes(folder.resolve("heartbeat")),StandardCharsets.US_ASCII));if(System.nanoTime()-beat>TimeUnit.SECONDS.toNanos(12))break;}catch(Exception e){break;}Thread.sleep(1500);}
    if(!Files.exists(folder.resolve("done"))){Files.write(folder.resolve("stop.request"),new byte[]{1});for(int i=0;i<24&&!Files.exists(folder.resolve("done"));i++)Thread.sleep(500);if(!Files.exists(folder.resolve("done")))recover(name);}
  }
  static void recover(String name)throws Exception{
    try(RandomAccessFile f=new RandomAccessFile("/data/local/tmp/station-wizard-phone.lock","rw");FileLock lock=f.getChannel().tryLock()){
      if(lock==null)throw new IOException("A live USB session still owns networking; use normal stop");recoverOwned(name);
    }
  }
  static void recoverOwned(String name)throws Exception{
    config(name);Path folder=Paths.get(name).getParent();
    if(Files.exists(folder.resolve("done"))&&Files.exists(folder.resolve("cleanup.json"))){System.out.println("phone_recovery=already_done");return;}
    if(!Files.exists(folder.resolve("boot-id")))throw new IOException("Missing boot identity; check hotspot manually");
    if(!bootId().equals(new String(Files.readAllBytes(folder.resolve("boot-id")),StandardCharsets.US_ASCII).trim())){Files.write(folder.resolve("cleanup.json"),new JSONObject().put("phone_rebooted",true).put("hotspot_stopped",true).put("test_interface_removed",true).put("normal_upstream_preference_restored",true).toString().getBytes(StandardCharsets.UTF_8));Files.write(folder.resolve("done"),new byte[]{1});return;}
    Object ctx=shellContext(),tm=service(ctx,"tethering"),cm=service(ctx,"connectivity");
    if(Files.exists(folder.resolve("request.parcel"))){byte[] bytes=Files.readAllBytes(folder.resolve("request.parcel"));if(bytes.length>65536)throw new IOException("Oversized recovery record");Class<?> parcelClass=Class.forName("android.os.Parcel"),requestClass=Class.forName("android.net.TetheringManager$TetheringRequest");Object parcel=parcelClass.getMethod("obtain").invoke(null);invoke(parcel,"unmarshall",new Class<?>[]{byte[].class,int.class,int.class},bytes,0,bytes.length);invoke(parcel,"setDataPosition",new Class<?>[]{int.class},0);Object creator=requestClass.getField("CREATOR").get(null);Object request=invoke(creator,"createFromParcel",new Class<?>[]{parcelClass},parcel);invoke(parcel,"recycle",new Class<?>[0]);Class<?> cb=Class.forName("android.net.TetheringManager$StopTetheringCallback");CountDownLatch done=new CountDownLatch(1);String[] event={"none"};invoke(tm,"stopTethering",new Class<?>[]{requestClass,Executor.class,cb},request,(Executor)Runnable::run,PhoneBridge.callback(cb,done,event));done.await(5,TimeUnit.SECONDS);}
    if(Files.exists(folder.resolve("preference.claim")))invoke(tm,"setPreferTestNetworks",new Class<?>[]{boolean.class},false);String iface=Files.exists(folder.resolve("interface"))?new String(Files.readAllBytes(folder.resolve("interface")),StandardCharsets.US_ASCII):"";
    if(iface.matches("testtun[0-9]+")){Object network=PhoneBridge.findNetwork(cm,iface);if(network!=null){String handle=String.valueOf(invoke(network,"getNetworkHandle",new Class<?>[0]));if(!Files.exists(folder.resolve("network-handle"))||!handle.equals(new String(Files.readAllBytes(folder.resolve("network-handle")),StandardCharsets.US_ASCII)))throw new IOException("Test interface identity changed; refusing teardown");invoke(service(ctx,"test_network"),"teardownTestNetwork",new Class<?>[]{Class.forName("android.net.Network")},network);}}
    for(int i=0;i<40&&!iface.isEmpty()&&NetworkInterface.getByName(iface)!=null;i++)Thread.sleep(50);
    boolean apGone=Array.getLength(invoke(tm,"getTetheredIfaces",new Class<?>[0]))==0,netGone=iface.isEmpty()||NetworkInterface.getByName(iface)==null;
    Files.write(folder.resolve("cleanup.json"),new JSONObject().put("watchdog_recovery",true).put("hotspot_stopped",apGone).put("test_interface_removed",netGone).put("normal_upstream_preference_restored",true).toString().getBytes(StandardCharsets.UTF_8));if(!apGone||!netGone)throw new IOException("Network cleanup not confirmed");Files.write(folder.resolve("done"),new byte[]{1});System.out.println("phone_recovery=done");
  }
}
