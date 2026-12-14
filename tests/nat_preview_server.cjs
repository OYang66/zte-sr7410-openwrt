const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const viewSource = fs.readFileSync(path.join(__dirname, '../files/www/luci-static/resources/view/network/sr7410-nat-iptv.js'), 'utf8');
const html = `<!doctype html><meta charset="utf-8"><title>SR7410 NAT 回归预览（模拟 RPC）</title>
<style>body{font:15px system-ui;background:#f3f5f8;color:#243044;margin:24px}h2{font-size:24px}.cbi-section{background:white;border:1px solid #d8dfeb;border-radius:10px}.btn{padding:8px 18px;border:1px solid #c9d4e5;border-radius:6px}.warning{color:#aa2735}button:disabled{opacity:.5}#fixture{margin:14px 0}#notifications p{padding:12px;border:1px solid #b8c8e2;border-radius:6px}#notifications .error{background:#fff1f1}</style>
<h1>SR7410 NAT 回归预览</h1><p>此页执行项目 NAT 页面代码，RPC 为本地测试数据。不会连接、重载或修改真实路由器。</p>
<label>模拟运行状态：<select id="fixture"><option value="standard">标准 NAT</option><option value="module">仅模块已加载</option><option value="pending">冷启动等待 WAN</option><option value="fallback">Fullcone 校验失败</option><option value="active">Fullcone 规则运行</option><option value="error">标准防火墙异常</option></select></label><div id="notifications"></div><main id="app"></main>
<script>
function E(tag,attrs,children){const el=document.createElement(tag);for(const [key,v]of Object.entries(attrs||{})){if(v==null)continue;if(key==='click')el.addEventListener('click',v);else el.setAttribute(key,v)}for(const child of [children].flat(Infinity)){if(child!=null)el.append(child)}return el}
const _=s=>s;
let state;
const fixtures={standard:{fullcone:false,nat_phase:'standard',fullcone_mod:true,flow_active:true,flow_hw_active:true},module:{fullcone:true,nat_phase:'pending',fullcone_mod:true,flow_active:true,nat_error:'模拟：模块已加载，但 Fullcone 规则尚未运行'},pending:{fullcone:true,nat_phase:'pending',nat_error:'模拟：WAN IPv4 尚未就绪，暂用标准 NAT'},fallback:{fullcone:true,nat_phase:'fallback',fullcone_mod:true,flow_active:true,nat_error:'模拟：Fullcone 规则校验失败：unsupported expression'},active:{fullcone:true,fullcone_active:true,nat_phase:'active',fullcone_mod:true,flow_active:true,flow_hw_active:true},error:{fullcone:true,nat_phase:'error',nat_error:'模拟：标准 WAN NAT 规则未运行'}};
const rpc={declare:({method})=>(enabled)=>new Promise(resolve=>setTimeout(()=>{if(method==='set_nat'){if(state.nat_phase==='fallback'||state.nat_phase==='error')return resolve({...state,ok:false});state={...fixtures[enabled?'active':'standard']};return resolve({...state,ok:true})}resolve({...state})},200))};
const ui={addNotification:(_,message,level)=>{message.className=level;document.querySelector('#notifications').append(message)}};
const view={extend:v=>v};
fetch('/view.js').then(r=>r.text()).then(code=>{const page=new Function('E','_','rpc','ui','view',code)(E,_,rpc,ui,view);function render(){state={...fixtures[document.querySelector('#fixture').value]};document.querySelector('#notifications').replaceChildren();document.querySelector('#app').replaceChildren(page.render(state))}document.querySelector('#fixture').addEventListener('change',render);render()});
</script>`;
http.createServer((req,res)=>{res.setHeader('Cache-Control','no-store');if(req.url==='/view.js'){res.setHeader('Content-Type','text/javascript; charset=utf-8');res.end(viewSource)}else{res.setHeader('Content-Type','text/html; charset=utf-8');res.end(html)}}).listen(8840,'127.0.0.1',()=>console.log('NAT regression preview ready at http://127.0.0.1:8840 (mock RPC only)'));
