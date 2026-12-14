const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../files/www/luci-static/resources/view/services/sr7410-usb-share.js'), 'utf8');
const html = `<!doctype html><meta charset="utf-8"><title>USB 管理回归预览（模拟 RPC）</title>
<style>body{font:15px system-ui;margin:24px;background:#f5f7fa;color:#243044}.cbi-section{background:white;border:1px solid #d8dfeb;border-radius:10px;margin-top:16px}.btn{padding:7px 14px;border:1px solid #c9d4e5;border-radius:6px;margin:4px}button:disabled{opacity:.45;cursor:not-allowed}.table{width:100%;text-align:left}td,th{padding:10px}#usb-job-state{margin:12px 0}#notifications p{padding:10px;border-radius:6px;background:#eaf4ff}#notifications .error{background:#fff0f0}</style>
<h1>USB 管理回归预览</h1><p>执行项目页面代码，全部 RPC 使用本地模拟数据；不访问真实路由器或磁盘。</p>
<label>模拟结果 <select id="fixture"><option value="success">操作成功</option><option value="failure">挂载失败</option><option value="timeout">后台超时仍在运行</option><option value="offline">状态读取失败</option></select></label><div id="notifications"></div><main id="app"></main>
<script>
function E(tag,attrs,children){const el=document.createElement(tag);for(const [key,value]of Object.entries(attrs||{})){if(value==null)continue;if(key==='click')el.addEventListener('click',value);else el.setAttribute(key,value)}for(const child of [children].flat(Infinity)){if(child!=null)el.append(child)}return el}
const _=s=>s;let state, task=0;
function reset(){state={ok:true,devices:[{device:'/dev/sda',fstype:'unknown',size_sectors:'2097152',has_partitions:true,mount_count:0},{device:'/dev/sda1',fstype:'unknown',size_sectors:'2095104',mount_count:0,mountpoint:''}],job:{},busy:false,lan_ip:'192.0.2.1'}}
const rpc={declare:({method})=>(action,device)=>new Promise(resolve=>setTimeout(()=>{
const mode=document.querySelector('#fixture').value;
if(method==='usb_status')return resolve(mode==='offline'?{ok:false,error:'模拟：状态读取失败'}:{...state,devices:state.devices.map(d=>({...d})),job:{...state.job}});
if(method==='usb_action'){
const id='task-'+(++task);state.busy=true;state.job={task_id:id,phase:'pending',running:true,ok:false};
setTimeout(()=>{if(mode==='timeout'){state.job.phase='timed_out';state.job.error='模拟：操作超时，底层任务仍在运行；不能重复操作或拔盘。';return}state.busy=false;state.job.running=false;state.job.phase=mode==='failure'?'failed':'done';state.job.ok=mode!=='failure';state.job.error=mode==='failure'?'模拟：文件系统挂载失败':'';if(mode!=='failure'){const d=state.devices.find(d=>d.device===device);if(action==='probe'){d.fstype='ext4'}else{d.mountpoint=action==='mount'?'/mnt/sda1':'';d.mount_count=action==='mount'?1:0;d.fstype='ext4'}}},1500);
return resolve({ok:true,pending:true,task_id:id});}
resolve(mode==='failure'?{ok:false,error:'模拟：共享服务启动失败'}:{ok:true});},150))};
const ui={addNotification:(_,message,level)=>{message.className=level;document.querySelector('#notifications').append(message)}};
const view={extend:v=>v};
fetch('/view.js').then(r=>r.text()).then(code=>{const page=new Function('E','_','rpc','ui','view',code)(E,_,rpc,ui,view);function render(){reset();document.querySelector('#notifications').replaceChildren();page.load().then(data=>document.querySelector('#app').replaceChildren(page.render(data)))}document.querySelector('#fixture').addEventListener('change',render);render()});
</script>`;
http.createServer((req,res)=>{res.setHeader('Cache-Control','no-store');res.setHeader('Content-Type',req.url==='/view.js'?'text/javascript; charset=utf-8':'text/html; charset=utf-8');res.end(req.url==='/view.js'?source:html)}).listen(8841,'127.0.0.1',()=>console.log('USB preview ready on 8841 (mock RPC only)'));
