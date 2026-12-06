import java.lang.reflect.*;
import java.util.*;
import java.io.*;
import java.net.*;
import java.util.concurrent.*;

/** Shell-only diagnostic. The default mode does not change network state. */
public final class PhoneBridge {
  static java.util.function.BiConsumer<String,Object> reporter=null;
  static java.util.function.Consumer<Object> requestReady=request->{};
  static volatile Runnable emergencyCleanup=()->{};
  interface TestAction {void run() throws Exception;}
  static void emit(String key, Object value) { if(reporter!=null)reporter.accept(key,value);else System.out.println(key+"="+String.valueOf(value)); }
  static Object call(Object obj,String name,Class<?>[] types,Object... args) throws Exception {
    Method m=obj.getClass().getMethod(name,types);m.setAccessible(true);return m.invoke(obj,args);
  }
  static void methods(Object obj,String pattern) {
    if(obj==null)return;
    TreeSet<String> names=new TreeSet<>();
    for(Method m:obj.getClass().getMethods())if(m.getName().matches(pattern))names.add(m.toString());
    for(String name:names)emit("method",name);
  }
  static Throwable cause(Throwable e) { while(e instanceof InvocationTargetException && e.getCause()!=null)e=e.getCause();return e; }
  static Object callback(Class<?> type,CountDownLatch done,String[] event) {
    return java.lang.reflect.Proxy.newProxyInstance(type.getClassLoader(),new Class<?>[]{type},(proxy,method,args)->{
      if(method.getName().equals("hashCode"))return System.identityHashCode(proxy);
      if(method.getName().equals("equals"))return proxy==args[0];
      if(method.getName().equals("toString"))return "StationWizardTestCallback";
      event[0]=method.getName()+(args==null||args.length==0?"":":"+args[0]);done.countDown();return null;
    });
  }
  static void ephemeralAp(Object context,Object tm,Object cm,String ssid,String password,TestAction action) throws Exception {
    if(Array.getLength(call(tm,"getTetheredIfaces",new Class<?>[0]))!=0)throw new IllegalStateException("Existing tethering is active");
    Object wifi=call(context,"getSystemService",new Class<?>[]{String.class},"wifi"),saved=call(wifi,"getSoftApConfiguration",new Class<?>[0]);
    Object activeBefore=call(cm,"getActiveNetwork",new Class<?>[0]);Object request=null;
    Class<?> requestClass=Class.forName("android.net.TetheringManager$TetheringRequest");
    Executor direct=Runnable::run;
    try {
      Class<?> config=Class.forName("android.net.wifi.SoftApConfiguration"),builder=Class.forName("android.net.wifi.SoftApConfiguration$Builder");Object b=builder.getConstructor().newInstance();
      call(b,"setSsid",new Class<?>[]{String.class},ssid);
      call(b,"setPassphrase",new Class<?>[]{String.class,int.class},password,config.getField("SECURITY_TYPE_WPA2_PSK").getInt(null));
      call(b,"setBand",new Class<?>[]{int.class},config.getField("BAND_2GHZ").getInt(null));call(b,"setAutoShutdownEnabled",new Class<?>[]{boolean.class},false);call(b,"setMaxNumberOfClients",new Class<?>[]{int.class},1);Object custom=call(b,"build",new Class<?>[0]);
      Object rb=Class.forName("android.net.TetheringManager$TetheringRequest$Builder").getConstructor(int.class).newInstance(0);
      call(rb,"setSoftApConfiguration",new Class<?>[]{config},custom);call(rb,"setExemptFromEntitlementCheck",new Class<?>[]{boolean.class},true);call(rb,"setShouldShowEntitlementUi",new Class<?>[]{boolean.class},false);request=call(rb,"build",new Class<?>[0]);
      requestReady.accept(request);
      Class<?> cb=Class.forName("android.net.TetheringManager$StartTetheringCallback");CountDownLatch done=new CountDownLatch(1);String[] event={"none"};
      call(tm,"startTethering",new Class<?>[]{requestClass,Executor.class,cb},request,direct,callback(cb,done,event));
      if(!done.await(9,TimeUnit.SECONDS))throw new IllegalStateException("Hotspot start timeout");emit("hotspot_start_callback",event[0]);
      if(!event[0].equals("onTetheringStarted"))throw new IllegalStateException("Hotspot was rejected: "+event[0]);
      emit("hotspot_tethered_count",Array.getLength(call(tm,"getTetheredIfaces",new Class<?>[0])));emit("hotspot_saved_configuration_unchanged",saved.equals(call(wifi,"getSoftApConfiguration",new Class<?>[0])));action.run();
    } finally {
      if(request!=null) {
        Class<?> cb=Class.forName("android.net.TetheringManager$StopTetheringCallback");CountDownLatch done=new CountDownLatch(1);String[] event={"none"};
        call(tm,"stopTethering",new Class<?>[]{requestClass,Executor.class,cb},request,direct,callback(cb,done,event));done.await(6,TimeUnit.SECONDS);emit("hotspot_stop_callback",event[0]);
        for(int i=0;i<40 && Array.getLength(call(tm,"getTetheredIfaces",new Class<?>[0]))!=0;i++)Thread.sleep(50);
      }
      emit("hotspot_stopped",Array.getLength(call(tm,"getTetheredIfaces",new Class<?>[0]))==0);
      Object after=call(wifi,"getSoftApConfiguration",new Class<?>[0]);
      if(!saved.equals(after))call(wifi,"setSoftApConfiguration",new Class<?>[]{Class.forName("android.net.wifi.SoftApConfiguration")},saved);
      emit("hotspot_original_configuration_restored",saved.equals(call(wifi,"getSoftApConfiguration",new Class<?>[0])));emit("hotspot_active_network_unchanged",Objects.equals(activeBefore,call(cm,"getActiveNetwork",new Class<?>[0])));
    }
  }
  static Object findNetwork(Object cm,String iface) throws Exception {
    Object all=call(cm,"getAllNetworks",new Class<?>[0]);Class<?> network=Class.forName("android.net.Network");
    for(int i=0;i<Array.getLength(all);i++) {
      Object n=Array.get(all,i),lp=call(cm,"getLinkProperties",new Class<?>[]{network},n);
      if(lp!=null && iface.equals(call(lp,"getInterfaceName",new Class<?>[0])))return n;
    }
    return null;
  }
  @SuppressWarnings("resource") // File streams borrow the PFD, closed by ephemeralTun.
  static void usbDns(Object network,Object pfd,int port,String token) throws Exception {
    FileDescriptor fd=(FileDescriptor)call(pfd,"getFileDescriptor",new Class<?>[0]);
    Socket relay=new Socket();relay.connect(new InetSocketAddress("127.0.0.1",port),3000);relay.setSoTimeout(5000);
    final DataInputStream fromPC=new DataInputStream(relay.getInputStream());final DataOutputStream toPC=new DataOutputStream(relay.getOutputStream());toPC.writeUTF(token);toPC.flush();
    final FileInputStream tunIn=new FileInputStream(fd);final FileOutputStream tunOut=new FileOutputStream(fd);
    Thread pump=new Thread(()->{
      try {
        byte[] packet=new byte[2048];
        for(;;){int n=tunIn.read(packet);if(n<28 || (packet[0]>>4)!=4 || packet[9]!=17)continue;int ihl=(packet[0]&15)*4;if(n<ihl+8 || packet[ihl+2]!=0 || (packet[ihl+3]&255)!=53)continue;
          toPC.writeShort(n);toPC.write(packet,0,n);toPC.flush();int size=fromPC.readUnsignedShort();if(size<28 || size>2048)throw new IOException("Invalid test packet length");byte[] answer=new byte[size];fromPC.readFully(answer);tunOut.write(answer);tunOut.flush();break;}
      } catch(Exception e){emit("usb_relay_error",cause(e).getClass().getName());}
    },"usb-dns-probe");pump.setDaemon(true);pump.start();
    try(DatagramSocket dns=new DatagramSocket()) {
      dns.setSoTimeout(6000);call(network,"bindSocket",new Class<?>[]{DatagramSocket.class},dns);
      ByteArrayOutputStream bytes=new ByteArrayOutputStream();DataOutputStream query=new DataOutputStream(bytes);query.writeShort(0x5357);query.writeShort(0x100);query.writeShort(1);query.writeShort(0);query.writeShort(0);query.writeShort(0);
      for(String label:new String[]{"wizard-probe","invalid"}){query.writeByte(label.length());query.writeBytes(label);}query.writeByte(0);query.writeShort(1);query.writeShort(1);
      byte[] request=bytes.toByteArray();dns.send(new DatagramPacket(request,request.length,InetAddress.getByName("10.254.254.2"),53));byte[] response=new byte[1024];DatagramPacket answer=new DatagramPacket(response,response.length);dns.receive(answer);
      int n=answer.getLength();boolean valid=n>16 && response[0]==0x53 && response[1]==0x57 && (response[n-4]&255)==192 && response[n-3]==0 && response[n-2]==2 && response[n-1]==123;
      emit("usb_dns_roundtrip",valid);if(!valid)throw new IOException("Invalid synthetic DNS response");
      pump.join(1000);
    } finally {relay.close();}
  }
  static final class UsbTransport implements AutoCloseable {
    volatile boolean alive=true;final Socket socket;final Thread up,down;
    @SuppressWarnings("resource") // PFD owns this descriptor.
    UsbTransport(Object pfd,int port,String token) throws Exception {
      FileDescriptor fd=(FileDescriptor)call(pfd,"getFileDescriptor",new Class<?>[0]);socket=new Socket();socket.connect(new InetSocketAddress("127.0.0.1",port),3000);socket.setSoTimeout(500);
      DataOutputStream output=new DataOutputStream(socket.getOutputStream());DataInputStream input=new DataInputStream(socket.getInputStream());output.writeUTF(token);output.flush();
      FileInputStream tunIn=new FileInputStream(fd);FileOutputStream tunOut=new FileOutputStream(fd);
      Class<?> pollClass=Class.forName("android.system.StructPollfd");Object poll=pollClass.getConstructor().newInstance();pollClass.getField("fd").set(poll,fd);pollClass.getField("events").setShort(poll,(short)1);Object polls=Array.newInstance(pollClass,1);Array.set(polls,0,poll);Method pollMethod=Class.forName("android.system.Os").getMethod("poll",polls.getClass(),int.class);
      up=new Thread(()->{try{byte[] packet=new byte[2048];while(alive){int ready=(Integer)pollMethod.invoke(null,polls,200);if(ready==0)continue;int n=tunIn.read(packet);if(n<20 || (packet[0]>>4)!=4)continue;output.writeShort(n);output.write(packet,0,n);output.flush();}}catch(Exception e){if(alive)emit("usb_up_stopped",cause(e).getClass().getSimpleName());}finally{alive=false;}},"usb-up");
      down=new Thread(()->{try{while(alive){int n;try{n=input.readUnsignedShort();}catch(SocketTimeoutException retry){continue;}if(n<20||n>2048)throw new IOException("Invalid test frame");byte[] packet=new byte[n];input.readFully(packet);tunOut.write(packet);tunOut.flush();}}catch(Exception e){if(alive)emit("usb_down_stopped",cause(e).getClass().getSimpleName());}finally{alive=false;}},"usb-down");
      up.setDaemon(true);down.setDaemon(true);up.start();down.start();
    }
    public void close() throws Exception {alive=false;socket.close();up.join(1000);down.join(1000);}
  }
  static void testUsbNetwork(Object network) throws Exception {
    try(DatagramSocket dns=new DatagramSocket()) {
      dns.setSoTimeout(5000);call(network,"bindSocket",new Class<?>[]{DatagramSocket.class},dns);
      ByteArrayOutputStream bytes=new ByteArrayOutputStream();DataOutputStream q=new DataOutputStream(bytes);q.writeShort(0x5357);q.writeShort(0x100);q.writeShort(1);q.writeShort(0);q.writeShort(0);q.writeShort(0);
      for(String label:new String[]{"test","test"}){q.writeByte(label.length());q.writeBytes(label);}q.writeByte(0);q.writeShort(1);q.writeShort(1);byte[] request=bytes.toByteArray();dns.send(new DatagramPacket(request,request.length,InetAddress.getByName("10.254.254.2"),53));DatagramPacket answer=new DatagramPacket(new byte[1024],1024);dns.receive(answer);byte[] b=answer.getData();int n=answer.getLength();boolean valid=n>16 && b[n-4]==(byte)192 && b[n-3]==0 && b[n-2]==2 && b[n-1]==123;emit("usb_dns_stack_ok",valid);if(!valid)throw new IOException("DNS stack probe failed");
    }
    javax.net.SocketFactory factory=(javax.net.SocketFactory)call(network,"getSocketFactory",new Class<?>[0]);
    try(Socket socket=factory.createSocket()) {
      socket.connect(new InetSocketAddress("192.0.2.123",18080),4000);socket.setSoTimeout(5000);socket.getOutputStream().write("GET / HTTP/1.1\r\nHost: test.test\r\nConnection: close\r\n\r\n".getBytes("UTF-8"));socket.getOutputStream().flush();ByteArrayOutputStream bytes=new ByteArrayOutputStream();byte[] b=new byte[1024];int n;while((n=socket.getInputStream().read(b))!=-1){bytes.write(b,0,n);if(bytes.size()>8192)throw new IOException("Oversized test response");}String text=bytes.toString("UTF-8");boolean valid=text.startsWith("HTTP/1.1 200") && text.contains("USB");emit("usb_http_stack_ok",valid);if(!valid)throw new IOException("HTTP stack probe failed");
    }
  }
  static void ephemeralTun(Object tests,Object cm,String[] args,Object context,Object tm) throws Exception {
    Object activeBefore=call(cm,"getActiveNetwork",new Class<?>[0]),pfd=null,network=null,keepAlive=null;String iface=null;
    try {
      Class<?> address=Class.forName("android.net.LinkAddress");Object addresses=Array.newInstance(address,1);
      Array.set(addresses,0,address.getConstructor(String.class).newInstance("10.254.254.1/30"));
      Object tun=call(tests,"createTunInterface",new Class<?>[]{addresses.getClass()},addresses);
      iface=(String)call(tun,"getInterfaceName",new Class<?>[0]);pfd=call(tun,"getFileDescriptor",new Class<?>[0]);emit("tun_created",true);emit("tun_interface",iface);
      Object rb=Class.forName("android.net.NetworkRequest$Builder").getConstructor().newInstance();
      call(rb,"addTransportType",new Class<?>[]{int.class},7);call(rb,"removeCapability",new Class<?>[]{int.class},15);call(rb,"removeCapability",new Class<?>[]{int.class},14);
      Object spec=Class.forName("android.net.TestNetworkSpecifier").getConstructor(String.class).newInstance(iface);call(rb,"setNetworkSpecifier",new Class<?>[]{Class.forName("android.net.NetworkSpecifier")},spec);
      Object request=call(rb,"build",new Class<?>[0]);Class<?> callbackClass=Class.forName("android.net.ConnectivityManager$NetworkCallback");keepAlive=callbackClass.getConstructor().newInstance();
      call(cm,"requestNetwork",new Class<?>[]{Class.forName("android.net.NetworkRequest"),callbackClass},request,keepAlive);emit("test_network_request_held",true);
      Class<?> lpClass=Class.forName("android.net.LinkProperties"),ibinder=Class.forName("android.os.IBinder");Object lp=lpClass.getConstructor().newInstance();
      call(lp,"setInterfaceName",new Class<?>[]{String.class},iface);call(lp,"addDnsServer",new Class<?>[]{java.net.InetAddress.class},java.net.InetAddress.getByName("10.254.254.2"));
      call(lp,"setMtu",new Class<?>[]{int.class},1500);
      Object guard=Class.forName("android.os.Binder").getConstructor().newInstance();
      call(tests,"setupTestNetwork",new Class<?>[]{lpClass,boolean.class,ibinder},lp,false,guard);
      for(int i=0;i<40;i++){network=findNetwork(cm,iface);if(network!=null)break;Thread.sleep(50);}
      emit("test_network_registered",network!=null);
      if(network==null)throw new IllegalStateException("Created network not visible to its owner");
      emit("active_network_unchanged_during_test",Objects.equals(activeBefore,call(cm,"getActiveNetwork",new Class<?>[0])));
      if(args.length==3 && "--usb-dns".equals(args[0]))usbDns(network,pfd,Integer.parseInt(args[1]),args[2]);
      if(args.length==3 && "--usb-net".equals(args[0]))try(UsbTransport transport=new UsbTransport(pfd,Integer.parseInt(args[1]),args[2])){testUsbNetwork(network);}
      if(args.length==6 && "--hotspot".equals(args[0])) {
        try(UsbTransport transport=new UsbTransport(pfd,Integer.parseInt(args[1]),args[2])) {
          emergencyCleanup=()->{try{call(tm,"setPreferTestNetworks",new Class<?>[]{boolean.class},false);}catch(Exception ignored){}};
          try {
            call(tm,"setPreferTestNetworks",new Class<?>[]{boolean.class},true);emit("test_upstream_preferred",true);
            ephemeralAp(context,tm,cm,args[3],args[4],()->{emit("hotspot_client_test_ready",true);long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(Integer.parseInt(args[5]));while(transport.alive && System.nanoTime()<deadline)Thread.sleep(100);});
          } finally {call(tm,"setPreferTestNetworks",new Class<?>[]{boolean.class},false);emergencyCleanup=()->{};emit("normal_upstream_preference_restored",true);}
        }
      }
    } finally {
      if(keepAlive!=null)call(cm,"unregisterNetworkCallback",new Class<?>[]{Class.forName("android.net.ConnectivityManager$NetworkCallback")},keepAlive);
      if(network!=null)call(tests,"teardownTestNetwork",new Class<?>[]{Class.forName("android.net.Network")},network);
      if(pfd!=null)call(pfd,"close",new Class<?>[0]);
      if(iface!=null){
        for(int i=0;i<40;i++){if(java.net.NetworkInterface.getByName(iface)==null && findNetwork(cm,iface)==null)break;Thread.sleep(50);}
        emit("test_interface_removed",java.net.NetworkInterface.getByName(iface)==null);emit("test_network_removed",findNetwork(cm,iface)==null);
      }
      emit("active_network_unchanged_after_test",Objects.equals(activeBefore,call(cm,"getActiveNetwork",new Class<?>[0])));
    }
  }
  public static void main(String[] args) throws Exception {
    if(args.length==2 && "--session".equals(args[0])){BridgeSession.run(args[1]);return;}
    if(args.length==2 && "--watchdog".equals(args[0])){BridgeSession.watchdog(args[1]);return;}
    if(args.length==2 && "--recover".equals(args[0])){BridgeSession.recover(args[1]);return;}
    final int watchdogMs=args.length==6?Math.min(200000,(Integer.parseInt(args[5])+25)*1000):20000;
    Thread watchdog=new Thread(()->{try{Thread.sleep(watchdogMs);emergencyCleanup.run();emit("probe_error","watchdog timeout");System.exit(124);}catch(InterruptedException ignored){}});watchdog.setDaemon(true);watchdog.start();
    try {
      Class<?> vm=Class.forName("dalvik.system.VMRuntime");Object runtime=vm.getDeclaredMethod("getRuntime").invoke(null);
      vm.getDeclaredMethod("setHiddenApiExemptions",String[].class).invoke(runtime,(Object)new String[]{"L"});
      Class<?> looper=Class.forName("android.os.Looper");
      if(looper.getMethod("getMainLooper").invoke(null)==null)looper.getMethod("prepareMainLooper").invoke(null);
      Object thread=Class.forName("android.app.ActivityThread").getMethod("systemMain").invoke(null);
      Object system=call(thread,"getSystemContext",new Class<?>[0]);
      Object context=call(system,"createPackageContext",new Class<?>[]{String.class,int.class},"com.android.shell",2);
      // systemMain's package context inherits opPackage=android. Use our real
      // shell package (UID 2000), never another application's identity.
      if(!"com.android.shell".equals(call(context,"getOpPackageName",new Class<?>[0]))) {
        Field op=context.getClass().getDeclaredField("mOpPackageName");op.setAccessible(true);op.set(context,"com.android.shell");
        int uid=(Integer)Class.forName("android.os.Process").getMethod("myUid").invoke(null);if(uid!=2000)throw new SecurityException("This helper requires its own shell UID");
        Object ab=Class.forName("android.content.AttributionSource$Builder").getConstructor(int.class).newInstance(uid);
        call(ab,"setPackageName",new Class<?>[]{String.class},"com.android.shell");Object as=call(ab,"build",new Class<?>[0]);
        Field af=context.getClass().getDeclaredField("mAttributionSource");af.setAccessible(true);af.set(context,as);
      }
      emit("context_package",call(context,"getPackageName",new Class<?>[0]));
      emit("context_op_package",call(context,"getOpPackageName",new Class<?>[0]));
      Object attribution=call(context,"getAttributionSource",new Class<?>[0]);emit("context_attribution_uid",call(attribution,"getUid",new Class<?>[0]));emit("context_attribution_package",call(attribution,"getPackageName",new Class<?>[0]));
      for(String p:new String[]{"MANAGE_TEST_NETWORKS","NETWORK_SETTINGS","TETHER_PRIVILEGED"})emit("permission_"+p,call(context,"checkSelfPermission",new Class<?>[]{String.class},"android.permission."+p));
      Object connectivity=call(context,"getSystemService",new Class<?>[]{String.class},"connectivity");
      Object tethering=call(context,"getSystemService",new Class<?>[]{String.class},"tethering");
      Object tests=call(context,"getSystemService",new Class<?>[]{String.class},"test_network");
      emit("connectivity",connectivity==null?"missing":connectivity.getClass().getName());
      emit("tethering",tethering==null?"missing":tethering.getClass().getName());
      emit("test_manager",tests==null?"missing":tests.getClass().getName());
      methods(connectivity,".*[Tt]est.*");methods(tethering,"setPreferTestNetworks|getTetheredIfaces|startTethering|stopTethering");methods(tests,"createTunInterface|setupTestNetwork|teardownTestNetwork");
      if(tethering!=null)emit("tethered_count",java.lang.reflect.Array.getLength(call(tethering,"getTetheredIfaces",new Class<?>[0])));
      emit("probe_result","READ_ONLY_OK");
      if(args.length==1 && "--ap".equals(args[0]))ephemeralAp(context,tethering,connectivity,"StationWizardUSB-Test","Lab-"+UUID.randomUUID(),()->Thread.sleep(1000));
      if(args.length==1 && "--caps".equals(args[0])) {
        for(Field field:Class.forName("android.net.TetheringManager").getFields())if(field.getName().startsWith("TETHER_ERROR_") && field.getType()==int.class && field.getInt(null)==14)emit("error_14",field.getName());
        Object wifi=call(context,"getSystemService",new Class<?>[]{String.class},"wifi");
        for(String name:new String[]{"isWifiEnabled","getWifiApState","isStaApConcurrencySupported","isPortableHotspotSupported"}) {
          try{emit(name,call(wifi,name,new Class<?>[0]));}catch(Throwable e){emit(name,cause(e).getClass().getSimpleName());}
        }
        Class<?> requestBuilder=Class.forName("android.net.TetheringManager$TetheringRequest$Builder");
        methods(requestBuilder.getConstructor(int.class).newInstance(0),"setSoftApConfiguration|setExemptFromEntitlementCheck|setShouldShowEntitlementUi|build");
        emit("start_callback_interface",Class.forName("android.net.TetheringManager$StartTetheringCallback").isInterface());
      }
      if((args.length==1 && "--tun".equals(args[0])) || (args.length==3 && ("--usb-dns".equals(args[0])||"--usb-net".equals(args[0]))) || (args.length==6 && "--hotspot".equals(args[0])))ephemeralTun(tests,connectivity,args,context,tethering);
    } catch(Throwable e) { Throwable c=cause(e);emit("probe_error",c.getClass().getName()+": "+c.getMessage());c.printStackTrace(System.err);System.exit(2); }
    System.exit(0);
  }
}
