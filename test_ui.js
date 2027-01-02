// Card status regression checks without network calls or device operations.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
let uiChecks=0;for(const method of ['equal','match','doesNotMatch']){const original=assert[method];assert[method]=(...args)=>{uiChecks++;return original(...args)}}
class Node {
 constructor(tag){this.tagName=tag;this.children=[];this.attributes={};this.dataset={};this.hidden=false;this.open=false;this.textContent=''}
 append(...nodes){this.children.push(...nodes)}
 prepend(...nodes){this.children.unshift(...nodes)}
 replaceChildren(...nodes){this.children=nodes}
 setAttribute(key,value){this.attributes[key]=value}
 showModal(){this.open=true}
 close(){this.open=false}
 addEventListener(){}
 dispatchEvent(){}
 querySelector(tag){for(const n of this.children){if(n.tagName===tag)return n;const found=n.querySelector?.(tag);if(found)return found}return null}
 querySelectorAll(selector){const result=[];for(const n of this.children){if(selector==='input:checked'&&n.tagName==='input'&&n.checked)result.push(n);if(n.querySelectorAll)result.push(...n.querySelectorAll(selector))}return result}
 get text(){return this.textContent+this.children.map(n=>n.text??n).join(' ')}
}
const nodes=new Map();const document={createTextNode:text=>text,createElement:tag=>new Node(tag),getElementById:id=>{if(!nodes.has(id))nodes.set(id,new Node('div'));return nodes.get(id)}};
const context=vm.createContext({window:{WIZARD_VERSION:JSON.parse(fs.readFileSync(__dirname+'/manifest.json','utf8')).version},document,console,Date,Map,Number,JSON,Error,clearInterval:()=>{},fetch:async()=>{throw Error('offline')}});
const source=fs.readFileSync(__dirname+'/web/assets/app.js','utf8').split("document.querySelectorAll('[data-close]')")[0];
vm.runInContext(source,context);
const run=code=>vm.runInContext(code,context),box=document.getElementById('station-activity');
run("selectedHost='192.168.1.20';state={busy:true,operation_host:selectedHost,station_operations:{[selectedHost]:{status:'running',progress:{kind:'download',received:25,total:100},steps:[]}}};renderActivity()");
assert.match(box.text,/25%/);assert.equal(box.querySelector('progress').value,25);assert.equal(box.hidden,false);
run("state.busy=false;state.station_operations[selectedHost]={status:'error',error:'OTA originals missing',message:'Failed',steps:[{time:1,message:'Backup checked'}]};renderActivity()");
assert.match(box.text,/OTA originals missing/);assert.equal(box.querySelector('progress'),null);assert.equal(box.querySelector('p').attributes.role,'alert');
run("state.busy=true;state.operation='station-open';renderActivity()");assert.match(box.text,/OTA originals missing/);
box.querySelector('details').open=true;run("state.station_operations[selectedHost].updated=2;renderActivity()");assert.equal(box.querySelector('details').open,true);
run("selectedHost='192.168.1.21';renderActivity()");assert.equal(box.hidden,true);assert.doesNotMatch(box.text,/OTA originals missing/);
run("selectedHost='192.168.1.20';connectionError='Connection lost';renderActivity()");assert.match(box.text,/Connection lost/);
run("connectionError='';state.busy=false;state.station_operations[selectedHost]={status:'complete',warning:'Bridge установлен и проверен, но автоматическая очистка установочных остатков не завершена: нет места.',message:'Quasar Bridge: установка и проверки завершены. Bridge установлен и проверен, но автоматическая очистка установочных остатков не завершена: нет места.',progress:{},steps:[]};renderActivity()");assert.match(box.text,/Операция завершена с замечанием/);assert.match(box.text,/очистка установочных остатков не завершена/);assert.match(box.className,/activity-warning/);
run("connectionError='';state.busy=false;state.station_operations[selectedHost]={status:'complete',message:'Update complete',progress:{},steps:[]};renderActivity()");assert.match(box.text,/Update complete/);assert.match(box.className,/activity-success/);
run("openRemoval('chatgpt')");assert.equal(document.getElementById('remove-dialog').open,true);assert.match(document.getElementById('remove-description').text,/Общий Bridge/);assert.equal(run('removalTarget.application'),'chatgpt');
run("selectedHost='192.168.1.21'");assert.equal(run('removalTarget.host'),'192.168.1.20');document.getElementById('remove-dialog').close();run("selectedHost='192.168.1.20'");
run("openCleanup({host:selectedHost,name:'Fixture',free_bytes:1048576,cleanup:{id:'plan',files:[{path:'/data/opt/quasar-bridge/service.log.1',category:'Log',bytes:1048576}]}})");assert.equal(document.getElementById('cleanup-dialog').open,true);assert.match(document.getElementById('cleanup-total').textContent,/1\.0 МиБ/);
document.getElementById('cleanup-files').querySelector('input').checked=false;run('cleanupTotal()');assert.equal(document.getElementById('cleanup-submit').disabled,true);
run("selectedHost='192.168.1.21'");assert.equal(run('cleanupTarget.host'),'192.168.1.20');document.getElementById('cleanup-dialog').close();run("selectedHost='192.168.1.20'");

// Render a fully installed station and verify the actual card controls.
const fields=['name','host','port','username','key','known_hosts','alias','device_id','model_id'];document.getElementById('profile-form').elements=Object.fromEntries(fields.map(k=>[k,{value:''}]));
run("state={busy:false,devices:[{host:selectedHost,name:'Fixture',root:true,ssh_connected:true,platform:'yandexmini_2',model_id:'YNDX-00021',device_id:'FIXTURE123',bridge:'0.8.2',act_supported:false,programs:[{id:'chatgpt',installed:true,authorized:true},{id:'expert',installed:true,authorized:true}],additional_programs:[{id:'amnezia',name:'AmneziaWG'}]}],jobs:[],progress:{}};renderStation()");
assert.match(document.getElementById('bridge-actions').text,/Версии и пересборка/);assert.match(document.getElementById('chatgpt-actions').text,/Подключение…/);assert.match(document.getElementById('expert-actions').text,/Подключение…/);assert.match(document.getElementById('amnezia-actions').text,/Настроить VPN…/);assert.match(document.getElementById('deepseek-actions').text,/Настроить…/);assert.match(document.getElementById('gemini-actions').text,/Настроить…/);assert.match(document.getElementById('ssh-actions').text,/Обновить/);assert.equal(document.getElementById('chatgpt-actions').querySelector('button').disabled,false);
assert.doesNotMatch(document.getElementById('expert-actions').text,/Установить поддержку/);assert.equal(document.getElementById('expert-mode-actions').querySelector('button'),null);
for(const id of ['bridge-actions','chatgpt-actions','expert-actions','amnezia-actions','deepseek-actions','gemini-actions'])assert.doesNotMatch(document.getElementById(id).text,/Удалить|Обновить/);
assert.equal(document.getElementById('root-details').hidden,false);assert.match(document.getElementById('root-actions').text,/Скачать и проверить образ/);
run("state.wifi_sessions={[selectedHost]:{status:'already_connected',message:'Actual identity verified'}};renderWifi(device())");assert.match(document.getElementById('wifi-status').text,/Actual identity verified/);assert.match(document.getElementById('wifi-status').className,/success/);
run("state.wifi_sessions[selectedHost]={status:'not_found',message:'Not verified'};renderWifi(device())");assert.doesNotMatch(document.getElementById('wifi-status').className,/success/);
// An absent application has Install, including the newly added assistants.
assert.match(document.getElementById('chatgpt-note').text,/обновите ChatGPT/);
run("state.devices[0].chatgpt_chat_supported=true;dialogHash='';renderStation()");assert.match(document.getElementById('chatgpt-note').text,/продолжается автоматически/);assert.match(document.getElementById('chatgpt-note').text,/забудь этот чат/);
run("state.devices[0].programs=[];state.devices[0].additional_programs=[];state.devices[0].bridge='';state.devices[0].ssh_installed=false;dialogHash='';renderStation()");
for(const id of ['chatgpt-actions','expert-actions','amnezia-actions','deepseek-actions','gemini-actions'])assert.match(document.getElementById(id).text,/Настроить/);
assert.match(document.getElementById('bridge-actions').text,/Версии и пересборка/);assert.match(document.getElementById('ssh-actions').text,/Установить/);assert.equal(document.getElementById('programs-install').disabled,true);assert.equal(document.getElementById('program-check-bridge').disabled,true);
run("state.devices[0].programs=[{id:'deepseek',installed:true,authorized:true},{id:'gemini',installed:true,authorized:true}];renderAPIProviders(device())");
for(const id of ['deepseek-actions','gemini-actions'])assert.match(document.getElementById(id).text,/Подключение…/);
assert.equal(document.getElementById('deepseek-badge').textContent,'Настроен');
run("openAPIInstall('deepseek')");assert.equal(document.getElementById('api-install-dialog').open,true);assert.equal(run('installTarget.application'),'deepseek');
run("selectedHost='192.168.1.21'");assert.equal(run('installTarget.host'),'192.168.1.20');run("selectedHost='192.168.1.20'");
run("document.getElementById('api-auth-mode').value='account';apiAuthFields()");assert.equal(document.getElementById('api-key-label').hidden,true);assert.equal(document.getElementById('api-key').required,false);
run("state.bridge_build={phase:'compiled',latest_tag:'v0.8.2',candidate_id:'fixture'};renderBuilder(device())");assert.match(document.getElementById('bridge-build-actions').text,/Проверить на станции и установить/);
assert.doesNotMatch(fs.readFileSync(__dirname+'/web/index.html','utf8'),/Claude/);
// Router recovery controls survive a stopped/missing stand and polling updates.
run("state.root_sessions={[selectedHost]:{phase:'running',listening:true,lan_ip:'192.168.1.10'}};state.router_dns={[selectedHost]:{status:'ready',message:'OpenWrt ready'}};rootHash='';renderRoot(device())");
assert.match(document.getElementById('root-actions').text,/Проверить OpenWrt/);
assert.match(document.getElementById('root-actions').text,/Закрепить IP и назначить DNS/);
run("state.router_dns[selectedHost]={status:'configured',message:'Configured',request_observed:false};renderRoot(device())");
assert.match(document.getElementById('root-actions').text,/Ожидается запрос/);
run("state.router_dns[selectedHost].request_observed=true;renderRoot(device())");
assert.match(document.getElementById('root-actions').text,/Запрос выбранной колонки к локальному серверу получен/);
run("state.root_sessions[selectedHost].phase='stopped';renderRoot(device())");
assert.match(document.getElementById('root-actions').text,/Вернуть прежний IP\/DNS/);
run("delete state.root_sessions[selectedHost];rootHash='';renderRoot(device())");
assert.match(document.getElementById('root-actions').text,/Вернуть прежний IP\/DNS/);
run("state.root_sessions={[selectedHost]:{phase:'running',listening:true,helper_current:true,factory_supported:true,factory:'factory-3',version:'target',adb_available:false,lan_ip:'192.168.1.10'}};state.router_dns={};rootHash='';renderRoot(device())");
assert.match(document.getElementById('root-actions').text,/Разрешить передачу .369/);
assert.match(document.getElementById('root-actions').text,/Закрепление SSH станет доступно/);
run("document.getElementById('root-confirm').value='typed';state.root_sessions[selectedHost].last_station_request=99;renderRoot(device())");assert.equal(document.getElementById('root-confirm').value,'typed');
// Account login and activation mode remain visible in the station card.
run("state.busy=false;state.wifi_account={status:'waiting_login',url:'https://ya.ru/device',user_code:'ABCD-1234',remaining_seconds:120,message:'Confirm login'};renderWifiAccount()");
assert.match(document.getElementById('wifi-account').text,/ABCD-1234/);
assert.match(document.getElementById('wifi-account').text,/Отменить вход/);
assert.equal(document.getElementById('wifi-account').querySelector('a').href,'https://ya.ru/device');
run("renderWifi(device())");assert.equal(document.getElementById('wifi-connect').disabled,true);
run("state.wifi_account={status:'authorized',saved:true,message:'Authorized'};renderWifi(device())");assert.equal(document.getElementById('wifi-connect').disabled,false);
assert.doesNotMatch(document.getElementById('wifi-account').text,/ABCD-1234/);
assert.match(document.getElementById('wifi-account').text,/Удалить сохранённый вход/);
assert.match(document.getElementById('wifi-account').text,/Удалить сохранённый вход/);
run("state.wifi_account={status:'waiting_login',user_code:'CURRENT-CODE',remaining_seconds:61,url:'https://ya.ru/device',message:'Confirm login'};renderWifiAccount()");
assert.match(document.getElementById('wifi-account').text,/1:01/);assert.match(document.getElementById('wifi-account').text,/Скопировать код/);assert.match(document.getElementById('wifi-account').text,/Получить новый код/);
const sameCopyButton=document.getElementById('wifi-account').querySelector('button');run("state.wifi_account.remaining_seconds=60;renderWifiAccount()");assert.equal(document.getElementById('wifi-account').querySelector('button'),sameCopyButton);assert.match(document.getElementById('wifi-account').text,/1:00/);
run("state.wifi_account={status:'expired',message:'Срок кода истёк'};renderWifiAccount()");
assert.doesNotMatch(document.getElementById('wifi-account').text,/CURRENT-CODE/);assert.equal(document.getElementById('wifi-account').querySelector('a'),null);assert.match(document.getElementById('wifi-account').text,/Получить новый код/);
run("state.busy=true;state.operation='wifi-connect';state.operation_host=selectedHost;state.wifi_sessions={[selectedHost]:{status:'waiting'}};renderWifi(device())");assert.equal(document.getElementById('wifi-repeat').hidden,false);
run("state.wifi_sessions[selectedHost].status='sending';renderWifi(device())");assert.equal(document.getElementById('wifi-repeat').hidden,true);
run("state.wifi_sessions[selectedHost].status='verifying_account';renderWifi(device())");assert.equal(document.getElementById('wifi-repeat').hidden,false);
run("state.operation_host='192.168.1.99';renderWifi(device())");assert.equal(document.getElementById('wifi-repeat').hidden,true);
// Guided initial installation: supported factory can install before Root or SSH exists.
run("state={busy:false,devices:[{host:selectedHost,name:'Fixture',model_id:'YNDX-00021',root:null,ssh_connected:false}],settings:{router:{}},root_sessions:{[selectedHost]:{factory:'factory-3',version:'0.369.fixture'}},initial_setup:{[selectedHost]:{supported:true,target:'0.369.fixture',can_install:false,can_prepare:true,install_reason:'Сначала подготовьте установку в шаге 1'}}};renderInitialSetup(device())");
assert.match(document.getElementById('initial-install-actions').text,/Установить .369, Root и SSH/);assert.equal(document.getElementById('initial-install-actions').querySelector('button').disabled,true);assert.match(document.getElementById('initial-install-reason').text,/шаге 1/);assert.equal(document.getElementById('setup-prepare-actions').querySelector('button').disabled,false);
run("state.initial_setup[selectedHost]={supported:true,target:'0.369.fixture',prepared:true,factory:'factory-3',can_install:true,can_prepare:true};renderInitialSetup(device())");
assert.equal(document.getElementById('initial-install-actions').querySelector('button').disabled,false);assert.match(document.getElementById('phone-setup-status').text,/Запрос|Получен запрос/);
run("openInitialInstall()");assert.equal(document.getElementById('initial-install-dialog').open,true);assert.match(document.getElementById('initial-install-description').text,/0.369.fixture/);
run("selectedHost='192.168.1.21'");assert.equal(run('initialInstallTarget.host'),'192.168.1.20');run("selectedHost='192.168.1.20'");
run("state.devices[0].root=true;state.devices[0].ssh_connected=true;state.initial_setup[selectedHost].can_install=false;state.initial_setup[selectedHost].done=true;state.initial_setup[selectedHost].install_reason='Root и SSH уже работают';renderInitialSetup(device())");
assert.match(document.getElementById('root-step-status').text,/работают/);assert.match(document.getElementById('initial-install-reason').text,/уже работают/);
// Workspace tabs keep Root/SSH, Bridge/apps and stock OTA separated.
run("activateTab('update')");
assert.equal(document.getElementById('step-update').hidden,false);assert.equal(document.getElementById('step-settings').hidden,true);assert.equal(document.getElementById('step-programs').hidden,true);
assert.equal(document.getElementById('tab-btn-update').attributes['aria-selected'],'true');assert.equal(document.getElementById('tab-btn-root').attributes['aria-selected'],'false');
assert.equal(document.getElementById('nav-update').hidden,false);assert.equal(document.getElementById('nav-settings').hidden,true);assert.equal(document.getElementById('nav-programs').hidden,true);
run("activateTab('bridge')");
assert.equal(document.getElementById('step-programs').hidden,false);assert.equal(document.getElementById('step-update').hidden,true);assert.equal(document.getElementById('step-root').hidden,true);assert.equal(document.getElementById('nav-programs').hidden,false);
run("activateTab('root')");
assert.equal(document.getElementById('step-settings').hidden,false);assert.equal(document.getElementById('step-root').hidden,false);assert.equal(document.getElementById('step-update').hidden,true);
const guidedPage=fs.readFileSync(__dirname+'/web/index.html','utf8');assert.match(guidedPage,/workspace-tabs/);assert.match(guidedPage,/Root и SSH/);assert.match(guidedPage,/Bridge и программы/);assert.match(guidedPage,/Обновление прошивки/);
run("selectedHost='192.168.1.20';dialogHash='';state={busy:false,devices:[{host:selectedHost,name:'Fixture',root:true,ssh_connected:true,platform:'yandexmini_2',bridge:'0.8.2',update:{hasUpdate:true,version:'0.400.1.1.20261231.1'},programs:[],jobs:[]}],settings:{},experimental:{models:[]},jobs:[]};renderStation()");
assert.match(document.getElementById('tab-root-state').textContent,/готовы/);assert.match(document.getElementById('tab-bridge-state').textContent,/Bridge 0\.8\.2/);assert.match(document.getElementById('tab-update-state').textContent,/Доступно 0\.400/);
const guidedHTML=fs.readFileSync(__dirname+'/web/index.html','utf8');let lastStep=-1;for(const id of ['step-settings','step-authorization','step-root','step-update','step-programs']){const next=guidedHTML.indexOf('id="'+id+'"');assert.equal(next>lastStep,true);lastStep=next}
assert.match(guidedHTML,/Звуковая настройка с компьютера · экспериментально/);
run("state.busy=false;state.station_operations={[selectedHost]:{action:'initial-install',status:'error',error:'Factory installation failed',message:'Failed'}};renderWorkflowActivity()");assert.equal(document.getElementById('step-root-activity').hidden,false);assert.match(document.getElementById('step-root-activity').text,/Factory installation failed/);assert.equal(document.getElementById('step-root-activity').attributes.role,'alert');
run("state.station_operations[selectedHost]={action:'update-application',application:'bridge',status:'error',error:'Bridge install failed'};renderWorkflowActivity()");assert.equal(document.getElementById('step-root-activity').hidden,true);assert.match(document.getElementById('step-programs-activity').text,/Bridge install failed/);
run("state.busy=false;state.station_operations[selectedHost]={action:'install-application',application:'bridge',status:'complete',warning:'Bridge установлен и проверен, но автоматическая очистка установочных остатков не завершена: нет места.',message:'Quasar Bridge: установка и проверки завершены. Bridge установлен и проверен, но автоматическая очистка установочных остатков не завершена: нет места.'};renderWorkflowActivity()");assert.match(document.getElementById('step-programs-activity').text,/Операция завершена с замечанием/);assert.match(document.getElementById('step-programs-activity').text,/очистка установочных остатков не завершена/);assert.match(document.getElementById('step-programs-activity').className,/warning/);assert.equal(document.getElementById('step-programs-activity').attributes.role,'status');
run("state.busy=false;renderInitialSetup(device())");assert.equal(document.getElementById('check-update-access').disabled,false);
run("state.busy=true;renderInitialSetup(device())");assert.equal(document.getElementById('check-update-access').disabled,true);
run("state.busy=false;state.station_operations={[selectedHost]:{action:'check-update-access',status:'error',error:'ADB preflight failed'}};renderWorkflowActivity()");assert.match(document.getElementById('step-update-activity').text,/ADB preflight failed/);
assert.doesNotMatch(fs.readFileSync(__dirname+'/web/index.html','utf8'),/wifi-bind-account/);
assert.match(fs.readFileSync(__dirname+'/web/assets/app.js','utf8'),/bind_account:true/);
(async()=>{context.originalRender=run('render');context.originalPollState=run('state');let successfulRender=0;context.acceptedRender=()=>{successfulRender++};run('render=acceptedRender');context.fetch=async()=>({ok:true,json:async()=>({version:context.window.WIZARD_VERSION,busy:false})});await run('poll()');assert.equal(run('serverMismatch'),false);assert.equal(successfulRender,1);assert.equal(run('state.version'),JSON.parse(fs.readFileSync(__dirname+'/manifest.json','utf8')).version);run('render=originalRender;state=originalPollState');context.fetch=async()=>{throw Error('offline')};run("document.getElementById('station-dialog').open=true");await run("action('update-station',{host:selectedHost})");assert.match(box.text,/offline/);context.fetch=async()=>({ok:true,json:async()=>({version:'0.5.0'})});await run('poll()');assert.match(document.getElementById('status').textContent,/run-wizard/);assert.equal(await run("action('install-application',{host:selectedHost,application:'deepseek'})"),false);
// Rollback cards are visible only with an explicit per-model risk confirmation.
run("selectedHost='192.168.1.30';state={busy:false,devices:[{host:selectedHost,name:'Fixture Lite',root:true,ssh_connected:false,platform:'yandexmicro',profile:{experimental_adapter:'yandexmicro',experimental_consent:true},programs:[]}],jobs:[],experimental:{models:[{key:'yandexmicro',name:'Лайт 1',route:'dns',source:'https://github.com/Marker284/yandex-station-extended'}],rollback:{yandexmicro:{version:'0.369.1.46.test',bytes:66814464,sha256:'74d4',title:'Откат Лайт 1 на .46',button:'Откатить Лайт 1 на .46 (риск кирпича)',ack:'Понимаю: откат на .46 может превратить колонку в кирпич; всё на мой страх и риск.',warning:'Откат Лайт 1 на .46 может превратить колонку в кирпич; проверенного восстановления нет.'}},sessions:{}}};dialogHash='';renderStation()");
assert.match(document.getElementById('experimental-root').text,/Откат Лайт 1 на/);assert.match(document.getElementById('experimental-root').text,/кирпич/);assert.match(document.getElementById('experimental-root').text,/страх и риск/);assert.equal(document.getElementById('experimental-root').querySelector('button').disabled,true);
run("experimentalRollbackAck=selectedHost+':yandexmicro';dialogHash='';renderStation()");
assert.equal(document.getElementById('experimental-root').querySelector('button').disabled,false);
run("selectedHost='192.168.1.30';state={busy:false,devices:[{host:selectedHost,name:'Fixture Midi',root:true,ssh_connected:false,platform:'cucumber',profile:{experimental_adapter:'cucumber',experimental_consent:true},programs:[]}],jobs:[],experimental:{models:[{key:'cucumber',name:'Миди',route:'dns',source:'https://github.com/Marker284/yandex-station-extended'}],rollback:{cucumber:{version:'0.369.1.46.4778262955.20261013.160',bytes:173266432,sha256:'5b78',title:'Откат Миди на .160',button:'Откатить Миди на .160 (риск для eMMC)',ack:'Понимаю: откат Миди на .160 перезаписывает eMMC и может повредить колонку; всё на мой страх и риск.',warning:'Откат Миди на .160 перезаписывает eMMC и может повредить колонку; проверенного восстановления нет.'}},sessions:{}}};dialogHash='';renderStation()");
assert.match(document.getElementById('experimental-root').text,/Откат Миди на/);assert.match(document.getElementById('experimental-root').text,/eMMC/);assert.match(document.getElementById('experimental-root').text,/страх и риск/);assert.equal(document.getElementById('experimental-root').querySelector('button').disabled,true);
run("experimentalRollbackAck=selectedHost+':cucumber';dialogHash='';renderStation()");
assert.equal(document.getElementById('experimental-root').querySelector('button').disabled,false);
// Experimental routes cannot expose a stable model's firmware controls.
run("selectedHost='192.168.1.30';state={busy:false,devices:[{host:selectedHost,name:'Fixture Midi',root:true,ssh_connected:true,platform:'cucumber',experimental_program_ready:true,programs_verified:true,profile:{experimental_adapter:'cucumber',experimental_consent:true},programs:[]}],jobs:[],experimental:{models:[{key:'cucumber',name:'Миди',route:'dns',source:'https://github.com/Marker284/yandex-station-extended',full_cycle:true,full_cycle_warning:'Полный цикл включён теоретически: после OTA возможна потеря Root/SSH.'}],sessions:{}}};renderStation()");
assert.equal(document.getElementById('experimental-root').hidden,false);
assert.equal(document.getElementById('root-details').hidden,true);
assert.equal(document.getElementById('root-nav-link').textContent,'3 · Root и SSH');
assert.doesNotMatch(document.getElementById('phone-next-step').textContent,/\.369/);
assert.match(document.getElementById('firmware-actions').text,/Полный цикл — теоретически/);assert.match(document.getElementById('firmware-actions').text,/подпись пакета на ПК не проверяется/);assert.equal(document.getElementById('update-step-status').textContent,'Полный цикл (теоретически)');
assert.doesNotMatch(document.getElementById('initial-install-actions').text,/Установить .369/);
assert.match(document.getElementById('experimental-root').text,/Проверить ADB и модель/);
assert.match(document.getElementById('experimental-root').text,/Начальный Root ADB — Миди/);
assert.match(document.getElementById('experimental-root').text,/Получить Root ADB/);
assert.match(document.getElementById('experimental-root').text,/центральную сенсорную кнопку/);
assert.match(document.getElementById('experimental-root').text,/мобильный интернет/);
assert.match(document.getElementById('experimental-root').text,/отчёт тестера без секретов/);
run("state.root_sessions={[selectedHost]:{phase:'running',listening:true,lan_ip:'192.168.1.10',manual_dns:true,adb_available:false}};state.experimental.sessions[selectedHost]={phase:'server_ready',message:'Сервер готов'};dialogHash='';renderStation()");
assert.match(document.getElementById('experimental-root').text,/сервер слушает DNS\/HTTP\/HTTPS/);
assert.match(document.getElementById('experimental-root').text,/DNS настраивается вручную/);
assert.match(document.getElementById('experimental-root').text,/ADB 5555 пока закрыт/);
assert.match(document.getElementById('experimental-root').text,/Ждём Root ADB/);
assert.doesNotMatch(document.getElementById('experimental-root').text,/Проверить ADB и модель/);
run("delete state.root_sessions[selectedHost];delete state.experimental.sessions[selectedHost];dialogHash='';renderStation()");
run("selectedHost='192.168.1.30';dialogHash='';state.devices[0].profile={experimental_adapter:'max',experimental_consent:true};state.experimental.models=[{key:'max',name:'Макс',route:'android-dns',source:'https://github.com/Marker284/yandex-station-extended'}];renderStation()");
assert.match(document.getElementById('setup-prepare-actions').text,/Подготовить ADB без прошивки/);assert.match(document.getElementById('experimental-root').text,/Проверить ADB и модель/);
run("selectedHost='192.168.1.30';dialogHash='';state.devices[0].profile={experimental_adapter:'plum',experimental_consent:true};state.experimental.models=[{key:'plum',name:'Лайт 2',route:'ca',source:'https://github.com/Marker284/yandex-station-extended'}];state.experimental.sessions={};state.root_sessions={};renderStation()");
assert.match(document.getElementById('experimental-root').text,/Начальный Root ADB — Лайт 2/);
assert.match(document.getElementById('experimental-root').text,/кнопку отключения микрофона/);
assert.match(document.getElementById('experimental-root').text,/Для сборок после 21/);
assert.match(document.getElementById('experimental-root').text,/Получить Root ADB/);
run("dialogHash='';state.devices[0].profile={experimental_adapter:'orion',experimental_consent:true};state.experimental.models=[{key:'orion',name:'Станция 3',route:'external-dns',source:'https://github.com/Marker284/yandex-station-extended'}];state.experimental.sessions[selectedHost]={phase:'probed',facts:{probe_id:'o',firmware:'0.379.1.20.4952217272.20261215.86.EXP',architecture:'aarch64',root:true,mount:{type:'ext4',readonly:true},ota_ready:true,ssh_ready:true,reasons:[]}};renderStation()");
assert.match(document.getElementById('experimental-root').text,/Отключить OTA без SSH/);
assert.match(document.getElementById('experimental-root').text,/DNS 179\.254\.167\.126/);assert.match(document.getElementById('experimental-root').text,/верните обычный DNS/);
run("state.experimental.sessions[selectedHost].facts.ota_blocked=true;dialogHash='';renderStation()");assert.match(document.getElementById('experimental-root').text,/Автообновление: выключено/);assert.match(document.getElementById('experimental-root').text,/Отключить OTA без SSH/);
assert.match(document.getElementById('ssh-actions').text,/штатная установка SSH не используется/);
run("dialogHash='';state.devices[0].profile={experimental_adapter:'station1',experimental_consent:true};state.experimental.models=[{key:'station1',name:'Станция 1',route:'android',source:'https://github.com/Marker284/yandex-station-extended'}];state.experimental.sessions[selectedHost]={phase:'probed',message:'Исходный boot совпадает',facts:{probe_id:'p',boot_sha256:'e1db',stock_boot:true,su_root:true,root_ready:false,restore_available:false}};renderStation()");
assert.match(document.getElementById('experimental-root').text,/Записать root boot Станции 1/);assert.doesNotMatch(document.getElementById('setup-prepare-actions').text,/Подготовить ADB без прошивки/);
run("state.experimental.sessions[selectedHost].facts.restore_available=true;dialogHash='';renderStation()");assert.match(document.getElementById('experimental-root').text,/Вернуть исходный boot Станции 1/);
assert.equal(document.getElementById('bridge-actions').querySelector('button').disabled,false);
assert.equal(document.getElementById('amnezia-actions').querySelector('button').disabled,true);
run("state.devices[0].experimental_program_ready=false;renderStation()");
assert.equal(document.getElementById('bridge-actions').querySelector('button').disabled,true);
run("state.devices[0].profile={};state.devices[0].platform='yandexmini_2';renderStation()");
assert.equal(document.getElementById('experimental-root').hidden,true);
assert.doesNotMatch(document.getElementById('ssh-actions').text,/штатная установка SSH не используется/);
assert.match(document.getElementById('root-step-title').text,/\.369/);


const actualHTML=fs.readFileSync(__dirname+'/web/index.html','utf8');
for(const id of ['pc-pairing','root-nav-link','phone-next-step','update-step-lead','profile-model','experimental-root'])assert.match(actualHTML,new RegExp('id="'+id+'"'));
// Discovery supplies labels and models without copying an owner's profiles.
run("state={experimental:{models:[{key:'plum',name:'Лайт 2',ids:['YNDX-00026']}]}};")
const saved=run("profileForStation({host:'192.168.1.40',name:'Network name',model_id:'YNDX-00020',profile:{name:'My station',key:'private-key-path',device_id:'SAVED-ID',model_id:''}})");
assert.equal(saved.name,'My station');assert.equal(saved.key,'private-key-path');assert.equal(saved.device_id,'SAVED-ID');assert.equal(saved.model_id,'YNDX-00020');
const discovered=run("profileForStation({host:'192.168.1.41',name:'Network station',device_id:'NEW-ID',model_id:'YNDX-00051',suggested_profile:{username:'root',port:2222}})");
assert.equal(discovered.name,'Network station');assert.equal(discovered.device_id,'NEW-ID');assert.equal(discovered.model_id,'YNDX-00051');assert.equal(discovered.username,'root');
assert.equal(run("profileForStation({host:'192.168.1.42'}).name"),'192.168.1.42');
assert.equal(run("profileForStation({host:'192.168.1.42',platform:'yandexmini_2'}).model_id"),undefined);
run("renderDetectedModel({platform:'yandexmini_2'},{})");assert.match(document.getElementById('detected-model').textContent,/вариант часов пока не сообщён/);
assert.equal(run("profileForStation({platform:'yandexmidi'}).model_id"),'YNDX-00051');
const experimental=run("profileForStation({model_id:'YNDX-00026',profile:{experimental_adapter:'cucumber',experimental_consent:true}})");
assert.equal(experimental.experimental_adapter,'plum');assert.equal(experimental.experimental_consent,false);assert.equal(experimental.model_id,'');
assert.match(actualHTML,/<details[^>]*id="manual-model-details"/);
assert.equal(actualHTML.indexOf('id="close-wizard"')<actualHTML.indexOf('id="station-dialog"'),true);
// Cold factory preparation is independent of station ADB and SSH availability.
run("state={busy:false,settings:{router:{}},initial_setup:{[selectedHost]:{supported:true,can_prepare:true,can_install:false,done:false,target:'0.369.fixture'}},root_sessions:{[selectedHost]:{adb_available:false}}};renderInitialSetup({host:selectedHost,root:null,ssh_connected:false,profile:{device_id:'FIXTURE',model_id:'YNDX-00020'}})");
assert.equal(document.getElementById('setup-prepare-actions').querySelector('button').disabled,false);
assert.match(document.getElementById('root-step-status').textContent,/Требуется/);
run("state.initial_setup[selectedHost].can_install=true;state.initial_setup[selectedHost].prepared=true;state.initial_setup[selectedHost].factory='factory';renderInitialSetup({host:selectedHost,root:null,ssh_connected:false})");
assert.equal(document.getElementById('initial-install-actions').querySelector('button').disabled,false);
assert.match(actualHTML,/SSH и ADB 5555 на колонке не требуются/);
// ICS is offered only for a confirmed owner, with explicit consent and pinned station.
run("state.busy=false;const icsBox=$('setup-prepare-actions');icsBox.replaceChildren();renderIcsActions(icsBox,{port_conflicts:[{protocol:'UDP',port:53,pid:77,process:'OtherDNS'}]})");
assert.equal(document.getElementById('setup-prepare-actions').querySelector('button'),null);
run("icsBox.replaceChildren();renderIcsActions(icsBox,{ics_conflict:true,port_conflicts:[{protocol:'UDP',port:53,pid:2708,process:'svchost',ics:true}]})");
assert.match(document.getElementById('setup-prepare-actions').text,/SharedAccess/);assert.match(document.getElementById('setup-prepare-actions').text,/2708/);
run("selectedHost='192.168.1.20';$('root-lan').value='192.168.1.10';$('root-manual-dns').checked=true;const savedIcsAction=action;const icsCalls=[];action=(a,b)=>icsCalls.push({a,b})");
document.getElementById('setup-prepare-actions').querySelector('button').onclick();
assert.equal(document.getElementById('ics-confirm-dialog').open,true);assert.equal(document.getElementById('ics-confirm-ack').checked,false);assert.equal(run('icsCalls.length'),0);
document.getElementById('ics-confirm-form').onsubmit({preventDefault(){}});assert.equal(run('icsCalls.length'),0);
run("selectedHost='192.168.1.99';$('ics-confirm-ack').checked=true");document.getElementById('ics-confirm-form').onsubmit({preventDefault(){}});
assert.equal(run('icsCalls.length'),1);assert.equal(run('icsCalls[0].b.host'),'192.168.1.20');assert.equal(run('icsCalls[0].b.stop_ics'),true);assert.equal(run('icsCalls[0].a'),'initial-prepare');
run("action=savedIcsAction;selectedHost='192.168.1.20';icsBox.replaceChildren();renderIcsActions(icsBox,{ics:{restore_required:true,message:'Restore pending'},listening:true})");
assert.equal(document.getElementById('setup-prepare-actions').querySelector('button').disabled,true);
run("icsBox.replaceChildren();renderIcsActions(icsBox,{ics:{restore_required:true,message:'Restore pending'},listening:false})");assert.equal(document.getElementById('setup-prepare-actions').querySelector('button').disabled,false);
assert.match(actualHTML,/раздача интернета временно отключится/);assert.match(actualHTML,/id="ics-confirm-ack" type="checkbox" required/);
// Stock Xiaomi has a separate, clearly named web password and explicit DHCP consent.
run("state.settings={router:{type:'xiaomi-stock',address:'192.168.31.1',web_password_saved:true}};settings()");
assert.equal(document.getElementById('router-type').value,'xiaomi-stock');assert.equal(document.getElementById('xiaomi-web-settings').hidden,false);assert.match(document.getElementById('web-password-status').textContent,/сохранён/);assert.equal(document.getElementById('router-web-password').value,'');
assert.match(actualHTML,/Пароль администратора веб-интерфейса Xiaomi/);assert.match(actualHTML,/другие устройства не смогут получить или продлить адрес/);assert.match(actualHTML,/id="xiaomi-dhcp-ack" type="checkbox"/);
assert.match(actualHTML,/Для роутера другой марки \(TP-Link, Keenetic и т\. п\.\) выберите «OpenWrt — SSH»/);
run("selectedHost='192.168.1.20';state={busy:false,devices:[],settings:{router:{type:'xiaomi-stock',address:'192.168.0.1',web_password_saved:true}},initial_setup:{},root_sessions:{},router_dns:{}};renderInitialSetup({})");
assert.match(document.getElementById('router-setup-summary').textContent,/\(выбран в настройках\): Xiaomi Router 4A · 192\.168\.0\.1/);
assert.match(document.getElementById('router-setup-summary').textContent,/OpenWrt — SSH/);
run("state.settings={router:{type:'openwrt',address:'192.168.0.1',password_saved:true}};renderInitialSetup({})");
assert.match(document.getElementById('router-setup-summary').textContent,/^Роутер: 192\.168\.0\.1/);
run("$('router-type').value='openwrt';routerModeFields()");assert.equal(document.getElementById('xiaomi-web-settings').hidden,true);
// ZTE has its own web login and password labels; no SSH credentials are implied.
run("state.settings={router:{type:'zte-stock',address:'192.168.1.1',web_login:'owner'}};settings()");
assert.equal(document.getElementById('router-type').value,'zte-stock');assert.equal(document.getElementById('router-web-login').value,'owner');assert.equal(document.getElementById('router-web-login-label').hidden,false);assert.match(document.getElementById('router-web-password-label').textContent,/ZTE/);assert.equal(document.getElementById('xiaomi-web-settings').hidden,false);
// OTA parking is visible, optional, and has a recovery action after interruption.
run("$('root-manual-dns').checked=true;$('xiaomi-dhcp-ack').checked=true;$('root-manual-dns').onchange()");assert.equal(document.getElementById('xiaomi-dhcp-consent').hidden,true);assert.equal(document.getElementById('xiaomi-dhcp-ack').checked,false);
run("$('root-manual-dns').checked=false;$('root-manual-dns').onchange()");assert.equal(document.getElementById('xiaomi-dhcp-consent').hidden,false);
run("selectedHost='172.16.1.11';state={busy:false,settings:{router:{type:'zte-stock'}},root_sessions:{[selectedHost]:{manual_dns:true}},devices:[{host:selectedHost,profile:{host:selectedHost,experimental_adapter:'bergamot',experimental_consent:true}}],experimental:{models:[{key:'bergamot',route:'ca'}],sessions:{}},networks:[{address:'172.16.1.5',physical:true}]};openStation(selectedHost,true)");
assert.equal(document.getElementById('root-manual-dns').checked,true);assert.equal(document.getElementById('root-lan').value,'172.16.1.5');assert.equal(document.getElementById('xiaomi-dhcp-consent').hidden,true);
run("state.router_dns={[selectedHost]:{mode:'zte-stock',router_info:{hardware:'V6.0.02',firmware:'V6.0.10P2N18',bootloader:'V6.0.10P10N1'}}};const ztePanel=el('div');renderRouterDNS(ztePanel,{})");assert.match(run('ztePanel.text'),/V6.0.10P2N18/);
run("openUpdate({name:'fixture',host:'192.168.1.20',firmware:'old',bridge:'0.8.2',update:{version:'new'}})");assert.equal(document.getElementById('park-bridge').checked,true);
run("openUpdate({name:'fixture',host:'192.168.1.20',firmware:'old',update:{version:'new'}})");assert.equal(document.getElementById('park-bridge').checked,false);
assert.match(actualHTML,/До возврата бинарника голосовые помощники могут быть недоступны/);
run("const parkingBox=$('station-jobs');parkingBox.replaceChildren();state.busy=false;renderParkingJobs(parkingBox,[{id:'fixture',phase:'prepared',bridge_parking:{state:'parked'}}])");assert.match(document.getElementById('station-jobs').text,/Вернуть Bridge/);assert.equal(document.getElementById('station-jobs').querySelector('button').disabled,false);
run("parkingBox.replaceChildren();state.busy=true;renderParkingJobs(parkingBox,[{id:'fixture',phase:'interrupted',bridge_parking:{state:'parked'}}])");assert.equal(document.getElementById('station-jobs').querySelector('button').disabled,true);
run("parkingBox.replaceChildren();state.busy=false;renderParkingJobs(parkingBox,[{id:'fixture',phase:'waiting',bridge_parking:{state:'parked'}}])");assert.equal(document.getElementById('station-jobs').querySelector('button'),null);
// Idle shutdown stops polling and displays a deliberate completion, not connection loss.
run("serverMismatch=false;state={close:{allowed:false,reason:'Firmware installation running'}};renderCloseControl()");
assert.equal(document.getElementById('close-wizard').disabled,true);assert.match(document.getElementById('close-wizard-reason').textContent,/Firmware/);
let closeCalls=0;context.fetch=async(url,options)=>{closeCalls++;assert.equal(JSON.parse(options.body).action,'shutdown-server');return {ok:true,json:async()=>({accepted:true})}};
await run('closeWizard()');assert.equal(closeCalls,0);
run("state.close={allowed:true,reason:''};renderCloseControl()");assert.equal(document.getElementById('close-wizard').disabled,false);
await run('closeWizard()');assert.equal(closeCalls,1);assert.equal(run('wizardStopped'),true);assert.equal(document.getElementById('close-wizard').disabled,true);
assert.match(document.getElementById('status').textContent,/Мастер остановлен/);assert.doesNotMatch(document.getElementById('status').textContent,/Нет связи/);
await run('poll()');await run("action('discover')");assert.equal(closeCalls,1);
const cancelBox=new Node('div');context.cancelBox=cancelBox;
run("state={busy:false,jobs:[]};renderFirmwareJobs(cancelBox,[{id:'old',host:'192.168.1.20',method:'native-ota',phase:'waiting'}])");assert.match(cancelBox.text,/Остановить загрузку OTA/);assert.equal(cancelBox.children[0].children[2].disabled,false);
run("cancelBox.replaceChildren();state={busy:true,operation:'update-station',operation_host:'192.168.1.20'};renderFirmwareJobs(cancelBox,[{id:'old',host:'192.168.1.20',method:'native-ota',phase:'waiting'}])");assert.equal(cancelBox.children[0].children[1].disabled,true);assert.equal(cancelBox.children[0].children[2].disabled,false);
run("cancelBox.replaceChildren();state.operation_host='192.168.1.21';renderFirmwareJobs(cancelBox,[{id:'old',host:'192.168.1.20',method:'native-ota',phase:'waiting'}])");assert.equal(cancelBox.children[0].children[2].disabled,true);
run("cancelBox.replaceChildren();state.busy=false;renderFirmwareJobs(cancelBox,[{id:'old',host:'192.168.1.20',method:'native-ota',phase:'recovering'}])");assert.doesNotMatch(cancelBox.text,/Остановить загрузку OTA/);
run("cancelBox.replaceChildren();renderFirmwareJobs(cancelBox,[{id:'old',host:'192.168.1.20',method:'native-ota',phase:'waiting',cancel_requested:true}])");assert.match(cancelBox.text,/Остановка запрошена/);assert.equal(cancelBox.children[0].children[2].disabled,true);
run("state.jobs=[{host:'192.168.1.20',phase:'waiting'}]");assert.equal(run("firmwareBlocked('192.168.1.20')"),true);run("state.jobs[0].phase='cancelled'");assert.equal(run("firmwareBlocked('192.168.1.20')"),false);
run("openUpdate({host:'192.168.1.20',firmware:'old',update:{version:'new'}});selectedHost='another'");assert.equal(run('firmwareUpdateRequest().host'),'192.168.1.20');assert.equal(run('firmwareUpdateRequest().confirmation'),'new');assert.doesNotMatch(fs.readFileSync(__dirname+'/web/index.html','utf8'),/id="confirm-version"/);
run("selectedHost='chat-station';state={busy:false};renderExpertChats({expert_chat_supported:true},true)");assert.equal(document.getElementById('expert-chat-mode').value,'station');assert.equal(document.getElementById('expert-chat-title-label').hidden,true);assert.equal(document.getElementById('expert-chat-actions').querySelector('button'),null);
run("renderExpertChats({expert_chat_supported:true,expert_chat_settings:{mode:'account'}},true)");assert.equal(document.getElementById('expert-chat-mode').value,'account');
run("renderExpertChats({expert_chat_supported:true,expert_chat_settings:{mode:'named',title:'Мой чат'}},true)");assert.equal(document.getElementById('expert-chat-title-label').hidden,false);assert.equal(document.getElementById('expert-chat-title').value,'Мой чат');
run("$('expert-chat-mode').dataset.dirty='true';$('expert-chat-mode').value='new';renderExpertChats({expert_chat_supported:true,expert_chat_settings:{mode:'station'}},true)");assert.equal(document.getElementById('expert-chat-mode').value,'new');
run("selectedHost='other-station';renderExpertChats({expert_chat_supported:true},true)");assert.equal(document.getElementById('expert-chat-mode').value,'station');
run("renderExpertChats({expert_chat_supported:false},true)");assert.equal(document.getElementById('expert-chat-actions').querySelector('button'),null);assert.match(document.getElementById('expert-chat-actions').text,/сначала обновите/);
run("selectedHost='192.168.1.20';state={busy:false,settings:{chatgpt:{model:'gpt-6-luna',reasoning:'high'}},devices:[{host:selectedHost,name:'Fixture',root:true,ssh_connected:true,platform:'yandexmini_2',model_id:'YNDX-00021',device_id:'FIXTURE123',bridge:'0.8.2',act_supported:false,chatgpt_model:'gpt-6-luna',chatgpt_reasoning:'high',expert_mode:'expert',expert_chat_supported:true,expert_chat_settings:{mode:'station'},programs:[{id:'chatgpt',installed:true,authorized:true},{id:'expert',installed:true,authorized:true},{id:'deepseek',installed:true,authorized:true,model:'deepseek-v4.1-flash-1214',reasoning_effort:'medium',base_url:'https://api.modeler.market/v1',web_search:true},{id:'gemini',installed:true,authorized:true,model:'gemini-3.8-flash'}]}],jobs:[],progress:{}};dialogHash='';renderStation()");
for(const id of ['chatgpt-actions','expert-actions','deepseek-actions','gemini-actions'])assert.match(document.getElementById(id).text,/Подключение…/);
assert.doesNotMatch(document.getElementById('deepseek-actions').text,/Удалить/);assert.doesNotMatch(document.getElementById('gemini-actions').text,/Удалить/);
run("openAPIInstall('chatgpt')");assert.equal(document.getElementById('api-install-dialog').open,true);assert.equal(document.getElementById('chatgpt-section').hidden,false);assert.equal(document.getElementById('expert-section').hidden,true);assert.equal(document.getElementById('api-section').hidden,true);assert.equal(document.getElementById('chatgpt-reconnect').hidden,false);assert.match(document.getElementById('api-install-submit').textContent,/Сохранить настройки/);assert.equal(document.getElementById('chat-model').value,'gpt-6-luna');
run("openAPIInstall('expert')");assert.equal(document.getElementById('expert-section').hidden,false);assert.equal(document.getElementById('chatgpt-section').hidden,true);assert.equal(document.getElementById('api-section').hidden,true);assert.equal(document.getElementById('expert-reconnect').hidden,false);assert.equal(document.getElementById('expert-chat-mode').value,'station');
run("openAPIInstall('gemini')");assert.equal(document.getElementById('api-section').hidden,false);assert.equal(document.getElementById('chatgpt-section').hidden,true);assert.equal(document.getElementById('expert-section').hidden,true);assert.equal(document.getElementById('api-reasoning-label').hidden,true);assert.equal(document.getElementById('api-web-search-label').hidden,true);assert.equal(document.getElementById('api-base-url-label').hidden,true);
run("openAPIInstall('deepseek')");assert.equal(document.getElementById('api-section').hidden,false);assert.equal(document.getElementById('api-reasoning-label').hidden,false);assert.equal(document.getElementById('api-web-search-label').hidden,false);assert.equal(document.getElementById('api-web-search').checked,true);
run("selectedHost='192.168.1.20';openRemoval('deepseek')");assert.equal(document.getElementById('remove-dialog').open,true);assert.equal(run('removalTarget.application'),'deepseek');
run("openRemoval('gemini')");assert.equal(run('removalTarget.application'),'gemini');
run("selectedHost='192.168.1.21';state.settings={api_providers:{deepseek:{auth_mode:'api_key',model:'deepseek-v4.1-flash-1214',base_url:'https://api.modeler.market/v1',reasoning_effort:'high',web_search:true},gemini:{auth_mode:'account',model:'gemini-3.8-flash'}}};state.devices=[{host:selectedHost,name:'New',root:true,ssh_connected:true,programs:[{id:'deepseek',installed:false,model:'',auth_mode:'api_key',base_url:'',reasoning_effort:'',web_search:false},{id:'gemini',installed:false,model:'',auth_mode:'api_key'}]}];openAPIInstall('deepseek')");
assert.equal(document.getElementById('api-model').value,'deepseek-v4.1-flash-1214');assert.equal(document.getElementById('api-base-url').value,'https://api.modeler.market/v1');assert.equal(document.getElementById('api-reasoning').value,'high');assert.equal(document.getElementById('api-web-search').checked,true);assert.equal(document.getElementById('api-auth-mode').value,'api_key');
run("openAPIInstall('gemini')");assert.equal(document.getElementById('api-model').value,'gemini-3.8-flash');assert.equal(document.getElementById('api-auth-mode').value,'account');
run("state.settings.api_providers.deepseek.reasoning_effort='';state.settings.api_providers.deepseek.web_search=false;state.settings.api_providers.deepseek.base_url='';openAPIInstall('deepseek')");assert.equal(document.getElementById('api-reasoning').value,'');assert.equal(document.getElementById('api-web-search').checked,false);assert.equal(document.getElementById('api-base-url').value,'');
run("selectedHost='fold-station';state={};renderRootFolds({root:true,ssh_connected:true})");
for(const id of ['root-preparation-fold','root-authorization-fold','root-install-fold'])assert.equal(document.getElementById(id).open,false);
run("$('root-install-fold').open=true;renderRootFolds({root:true,ssh_connected:true})");assert.equal(document.getElementById('root-install-fold').open,true);
run("renderRootFolds({root:true,ssh_connected:false})");assert.equal(document.getElementById('ssh-maintenance').open,true);assert.equal(document.getElementById('root-install-fold').open,false);
run("state.root_sessions={[selectedHost]:{streaming:true}};renderRootFolds({root:true,ssh_connected:true})");assert.equal(document.getElementById('root-install-fold').open,true);
run("state={};renderRootFolds({root:null,ssh_connected:false})");assert.equal(document.getElementById('root-preparation-fold').open,true);
run("renderRootFolds({root:false,ssh_connected:false})");assert.equal(document.getElementById('root-authorization-fold').open,true);
run("$('root-network-method').value='phone-usb';$('phone-device').value='usb123';selectedHost='192.168.1.20'");assert.equal(run('preparationRequest().phone_serial'),'usb123');assert.equal(run('preparationRequest().network_method'),'phone-usb');assert.equal(run('preparationRequest().manual_dns'),undefined);
run("$('root-network-method').value='router';$('root-lan').value='192.168.1.5';$('root-manual-dns').checked=true");assert.equal(run('preparationRequest().lan_ip'),'192.168.1.5');assert.equal(run('preparationRequest().phone_serial'),undefined);
run("$('root-network-method').value='phone-usb';state={busy:false,phone:{devices:[{serial:'usb123',model:'Vivo',state:'device'}],sessions:{[selectedHost]:{phase:'running',serial:'usb123',ready:true,ssid:'Alice-Test',password:'12345678',ap_cidr:'192.168.43.0/24'}}}};renderPhone({root:true,ssh_connected:true})");assert.equal(document.getElementById('phone-panel').hidden,false);assert.equal(document.getElementById('router-preparation-fields').hidden,true);assert.equal(document.getElementById('root-network-method').disabled,true);assert.equal(document.getElementById('phone-home-controls').hidden,false);assert.equal(document.getElementById('wifi-ssid').value,'Alice-Test');assert.equal(document.getElementById('wifi-cidr').value,'192.168.43.0/24');
run("$('wifi-ssid').value='edited';renderPhone({root:true,ssh_connected:true})");assert.equal(document.getElementById('wifi-ssid').value,'edited');
run("renderPhoneCredentials({phase:'running',ready:true,ssid:'Alice-Test',password:'12345678'})");assert.equal(document.getElementById('phone-connection').hidden,false);assert.equal(document.getElementById('phone-connect-ssid').textContent,'Alice-Test');assert.equal(document.getElementById('phone-connect-password').textContent,'12345678');assert.match(document.getElementById('phone-connect-status').textContent,/Сеть готова/);
run("renderPhoneCredentials({phase:'stopped',ssid:'Alice-Test',password:'12345678'})");assert.equal(document.getElementById('phone-connection').hidden,true);
run("installTarget={application:'deepseek'};$('api-auth-mode').value='account';apiAuthFields()");assert.match(document.getElementById('api-account-note').textContent,/баланс/);
run("installTarget={application:'gemini'};apiAuthFields()");assert.doesNotMatch(document.getElementById('api-account-note').textContent,/DeepSeek/);
run("selectedHost='192.168.1.20';state={busy:false,phone:{devices:[],sessions:{[selectedHost]:{phase:'running',ready:true,ssid:'Alice-Test',password:'12345678'}}},root_sessions:{[selectedHost]:{transport:'phone-usb',listening:false,streaming:false}}};renderPhone({root:false})");assert.match(document.getElementById('phone-session-actions').text,/Перезапустить сервер подготовки/);
run("state.root_sessions[selectedHost].streaming=true;renderPhone({root:false})");assert.doesNotMatch(document.getElementById('phone-session-actions').text,/Перезапустить сервер подготовки/);
run("selectedHost='192.168.1.20';state={busy:false,devices:[{host:selectedHost,name:'Fixture',firmware:'0.380',root:true,ssh_connected:true,platform:'yandexmini_2',model_id:'YNDX-00021',device_id:'FIXTURE123',update_error:'Ошибка проверки обновлений: HTTP 503',programs:[],additional_programs:[]}],jobs:[],progress:{}};dialogHash='';renderStation()");
assert.match(document.getElementById('station-facts').text,/HTTP 503/);
assert.match(document.getElementById('firmware-actions').text,/HTTP 503/);
assert.equal(document.getElementById('update-step-status').textContent,'Ошибка проверки');
run("selectedHost='192.168.1.30';state={busy:false,devices:[{host:selectedHost,name:'Fixture Midi',firmware:'0.369.1.46.4778262955.20261013.160',root:true,ssh_connected:true,platform:'cucumber',experimental_program_ready:true,programs_verified:true,profile:{experimental_adapter:'cucumber',experimental_consent:true},programs:[],update:{hasUpdate:true,version:'0.379.1.10.4923772766.20261207.127'}}],jobs:[],experimental:{models:[{key:'cucumber',name:'Миди',route:'dns',source:'https://github.com/Marker284/yandex-station-extended',full_cycle:true,full_cycle_warning:'Полный цикл включён теоретически.'}],sessions:{}}};dialogHash='';renderStation()");
assert.match(document.getElementById('firmware-actions').text,/Доступна 0.379/);assert.match(document.getElementById('firmware-actions').querySelector('button').textContent,/Обновить прошивку/);assert.equal(document.getElementById('firmware-actions').querySelector('button').disabled,false);
run("openUpdate(device())");assert.equal(document.getElementById('update-method').value,'pc');assert.match(document.getElementById('update-description').textContent,/подпись на ПК не проверяется/);
run("selectedHost='192.168.1.31';state={busy:false,devices:[{host:selectedHost,name:'Fixture Orion',root:true,ssh_connected:true,platform:'orion',experimental_program_ready:true,programs_verified:true,profile:{experimental_adapter:'orion',experimental_consent:true},programs:[],update:{hasUpdate:true,version:'0.380.1.18.4961625632.20261217.128'}}],jobs:[],experimental:{models:[{key:'orion',name:'Станция 3',route:'external-dns',source:'https://github.com/Marker284/yandex-station-extended',full_cycle:false,full_cycle_warning:'Полный цикл не включён.'}],sessions:{}}};dialogHash='';renderStation()");
assert.match(document.getElementById('firmware-actions').text,/ещё не реализовано/);assert.equal(document.getElementById('update-step-status').textContent,'Нужен модельный OTA-адаптер');
run("selectedHost='192.168.1.20';state={busy:false,settings:{router:{}},devices:[{host:selectedHost,name:'Fixture',root:null,ssh_connected:false}],root_sessions:{[selectedHost]:{factory:'0.17.1.19.factory-3',version:'0.369.fixture'}},initial_setup:{[selectedHost]:{supported:true,target:'0.369.fixture',can_install:false,can_unknown_install:true,factory_unknown:true,install_reason:'Заводская прошивка не проверялась'}}};renderInitialSetup(device())");
assert.equal(document.getElementById('initial-install-actions').querySelector('button').disabled,false);assert.match(document.getElementById('initial-install-actions').text,/Установить .369/);
run("openInitialInstall()");assert.equal(document.getElementById('initial-install-dialog').open,true);assert.equal(document.getElementById('initial-factory-ack-label').hidden,false);assert.match(document.getElementById('initial-install-description').text,/не проверялась/);
run("state.initial_setup[selectedHost]={supported:true,target:'0.369.fixture',can_install:false,can_unknown_install:false,ca_rejected:true,can_existing_finish:true,install_reason:'Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA)'};renderInitialSetup(device())");
assert.equal(document.getElementById('initial-install-actions').querySelector('button').disabled,true);assert.match(document.getElementById('initial-install-actions').text,/Закрепить SSH без прошивки/);assert.match(fs.readFileSync(__dirname+'/web/index.html','utf8'),/id="diagnostics-download" href="\/api\/diagnostics\.zip"/);
run("state.initial_setup[selectedHost]={supported:true,platform:'yandexmini_2',target:'0.369.fixture',can_install:false,can_unknown_install:false,ca_rejected:true,can_existing_finish:false,install_reason:'Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA)'};renderInitialSetup(device())");
assert.match(document.getElementById('initial-install-progress').text,/Обход проверки сертификата/);assert.match(document.getElementById('initial-install-progress').text,/\.299/);
run("state.initial_setup[selectedHost]={supported:true,platform:'yandexmidi',target:'0.369.fixture',can_install:false,can_unknown_install:false,ca_rejected:true,can_existing_finish:false,install_reason:'Прошивка не доверяет сертификату мастера (TLS UNKNOWN_CA)'};renderInitialSetup(device())");
assert.match(document.getElementById('initial-install-progress').text,/\.295/);
// Programs checklist: one column with checkboxes, bulk install/remove and per-row settings.
run("selectedHost='192.168.1.20';dialogHash='';state={busy:false,devices:[{host:selectedHost,name:'Fixture',root:true,ssh_connected:true,platform:'yandexmini_2',bridge:'0.8.2',programs_verified:true,programs:[{id:'chatgpt',installed:true,authorized:true},{id:'deepseek',installed:true,authorized:true},{id:'expert',installed:false},{id:'gemini',installed:false}],additional_programs:[]}],settings:{}};selectedPrograms=new Set();dialogHash='';renderStation()");
for(const id of ['bridge','chatgpt','expert','amnezia','deepseek','gemini'])assert.equal(document.getElementById('program-check-'+id).disabled,false);
assert.equal(document.getElementById('programs-install').disabled,true);assert.equal(document.getElementById('programs-remove').disabled,true);assert.equal(document.getElementById('programs-all').disabled,false);
assert.match(document.getElementById('bridge-badge').textContent,/0\.8\.2/);assert.equal(document.getElementById('chatgpt-badge').textContent,'Установлен · вход есть');assert.equal(document.getElementById('deepseek-badge').textContent,'Настроен');
run("selectedPrograms.add('chatgpt');renderPrograms(device())");assert.equal(document.getElementById('program-check-chatgpt').checked,true);assert.equal(document.getElementById('program-check-bridge').checked,false);assert.equal(document.getElementById('programs-install').disabled,false);assert.equal(document.getElementById('programs-remove').disabled,false);
run("selectedPrograms=new Set(['bridge']);renderPrograms(device())");assert.equal(document.getElementById('programs-install').disabled,false);assert.equal(document.getElementById('programs-remove').disabled,true);
run("selectedPrograms=new Set(['bridge','chatgpt','expert','amnezia','deepseek','gemini']);renderPrograms(device())");assert.equal(document.getElementById('programs-all').checked,true);
run("selectedPrograms=new Set(['deepseek']);openProgramsRemoval(['deepseek'])");assert.equal(document.getElementById('remove-dialog').open,true);assert.match(document.getElementById('remove-description').text,/DeepSeek/);assert.match(document.getElementById('remove-description').text,/Общий Bridge/);assert.equal(run("removalTarget.applications.join(',')"),'deepseek');document.getElementById('remove-dialog').close();
run("openProgramsRemoval(['bridge'])");assert.equal(document.getElementById('remove-dialog').open,false);
run("state.busy=true;renderPrograms(device())");assert.equal(document.getElementById('programs-install').disabled,true);assert.equal(document.getElementById('program-check-chatgpt').disabled,true);assert.equal(document.getElementById('chatgpt-actions').querySelector('button').disabled,true);

console.log(uiChecks+' UI assertions passed')})().catch(error=>{console.error(error);process.exitCode=1});
