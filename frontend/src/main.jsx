import React, {useEffect, useMemo, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {FolderUp, FileUp, FileText, TriangleAlert, CircleX, LoaderCircle, Download, Trash2, Play, HardDrive, GraduationCap, ChevronDown, ChevronLeft, Folder, FolderOpen, Database, RefreshCw, RotateCcw, Square, ExternalLink, Layers, NotebookPen} from 'lucide-react';
import './style.css';

const API = '';
function localISODate(){const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`}

const isAccepted=(faculty,name)=>{const n=name.toLowerCase();return faculty==='adab'?(n.endsWith('.pdf')||n.endsWith('.html')||n.endsWith('.htm')):n.endsWith('.pdf')};
const readEntry=(entry,out)=>new Promise(async(resolve)=>{
  try{
    if(entry.isFile){const file=await new Promise((res,rej)=>entry.file(res,rej));out.push({file,path:entry.fullPath.replace(/^\//,'')})}
    else if(entry.isDirectory){const reader=entry.createReader();let batch;do{batch=await new Promise((res,rej)=>reader.readEntries(res,rej));for(const e of batch)await readEntry(e,out)}while(batch.length)}
  }catch(e){}
  resolve();
});
function buildTree(entries){
  const root={name:'',path:'',folders:new Map(),files:[]};
  for(const e of entries){
    const parts=e.path.split('/').filter(Boolean);const fileName=parts.pop();let node=root;
    for(const part of parts){const p=node.path?`${node.path}/${part}`:part;if(!node.folders.has(part))node.folders.set(part,{name:part,path:p,folders:new Map(),files:[]});node=node.folders.get(part)}
    node.files.push(e);
  }
  return root;
}
function countNode(node){let total=node.files.length,sel=node.files.filter(f=>f.selected).length;for(const c of node.folders.values()){const r=countNode(c);total+=r.total;sel+=r.sel}return {total,sel}}
function FolderNode({node,depth,open,toggleOpen,setFolderSelected,toggleFile,removeFolder,removeFile,disabled}){
  const {total,sel}=countNode(node);const isOpen=open.has(node.path);
  const cbRef=el=>{if(el)el.indeterminate=sel>0&&sel<total};
  const folders=[...node.folders.values()].sort((a,b)=>a.name.localeCompare(b.name,'ar'));
  const files=[...node.files].sort((a,b)=>a.file.name.localeCompare(b.file.name,'ar'));
  return <div className="tree-node">
    <div className="tree-row folder-row" style={{paddingInlineStart:12+depth*20}}>
      <button className="chevron" onClick={()=>toggleOpen(node.path)} title={isOpen?'طيّ':'توسيع'}>{isOpen?<ChevronDown size={16}/>:<ChevronLeft size={16}/>}</button>
      <input type="checkbox" className="tree-check" ref={cbRef} checked={total>0&&sel===total} disabled={disabled} onChange={e=>setFolderSelected(node.path,e.target.checked)}/>
      <span className="folder-icon" onClick={()=>toggleOpen(node.path)}>{isOpen?<FolderOpen size={18}/>:<Folder size={18}/>}</span>
      <div className="file-info" onClick={()=>toggleOpen(node.path)} style={{cursor:'pointer'}}><b>{node.name}</b></div>
      <span className="folder-count">{sel} / {total}</span>
      <button className="icon-button" disabled={disabled} onClick={()=>removeFolder(node.path)} title="إزالة المجلد"><CircleX size={17}/></button>
    </div>
    {isOpen&&<div>
      {folders.map(c=><FolderNode key={c.path} node={c} depth={depth+1} open={open} toggleOpen={toggleOpen} setFolderSelected={setFolderSelected} toggleFile={toggleFile} removeFolder={removeFolder} removeFile={removeFile} disabled={disabled}/>)}
      {files.map(f=><FileRow key={f.id} entry={f} depth={depth+1} toggleFile={toggleFile} removeFile={removeFile} disabled={disabled}/>)}
    </div>}
  </div>
}
function FileRow({entry,depth,toggleFile,removeFile,disabled}){
  return <div className={`tree-row file-row ${entry.selected?'':'unselected'}`} style={{paddingInlineStart:12+depth*20+(depth>0?24:0)}}>
    <input type="checkbox" className="tree-check" checked={entry.selected} disabled={disabled} onChange={()=>toggleFile(entry.id)}/>
    <FileText size={17}/>
    <div className="file-info"><b>{entry.file.name}</b><small>{formatSize(entry.file.size)}</small></div>
    <button className="icon-button" disabled={disabled} onClick={()=>removeFile(entry.id)} title="إزالة"><CircleX size={17}/></button>
  </div>
}

const STATUS_TEXT={queued:'في الانتظار',processing:'قيد المعالجة',ready:'جاهز للحفظ',done:'تمت',warn:'تمت بملاحظات',duplicate:'مكرر',issue:'مشكلة بيانات',failed:'فشل',cancelled:'أُوقف'};
const FILTERS=['ready','processing','queued','done','warn','duplicate','issue','failed','cancelled'];
const PAGE=100;
const PENDING=['queued','processing'];
const STORE_KEY='extractMarksJobId';
const store={get(){try{return localStorage.getItem(STORE_KEY)||''}catch(e){return ''}},set(v){try{v?localStorage.setItem(STORE_KEY,v):localStorage.removeItem(STORE_KEY)}catch(e){}}};
async function jfetch(url,opts){
  const r=await fetch(url,opts);let b=null;try{b=await r.json()}catch(e){}
  if(!r.ok){const err=new Error((b&&b.detail)||`خطأ ${r.status}`);err.status=r.status;throw err}
  return b;
}
function countsLine(f){return `محمَّل: ${f.loaded??0} · بلا رقم موثوق: ${f.unknown_count??0} · بلا علامة: ${f.unmarked_count??0} · متخطّى: ${f.skipped??0}`}

let _ask=null;
const ask=o=>new Promise(res=>{if(!_ask)return res(null);_ask({...o,res})});
const askConfirm=(message,o={})=>ask({kind:'confirm',message,...o}).then(v=>!!v);
const askPrompt=(message,value='')=>ask({kind:'prompt',message,value});
const askSelect=(message,options)=>ask({kind:'select',message,options});
function AskHost(){
  const [d,setD]=useState(null);const [v,setV]=useState('');
  useEffect(()=>{_ask=o=>{setV(o.value??'');if(o.kind==='select')setV(o.options[0][0]);setD(o)};return()=>{_ask=null}},[]);
  if(!d)return null;
  const need=d.typeText?String(d.typeText):null;
  const ok=need?v===need:(d.kind==='prompt'?v.trim()!=='':true);
  const close=r=>{const res=d.res;setD(null);res(r)};
  return <div className="modal-backdrop"><div className="modal" role="dialog">
    <p style={{whiteSpace:'pre-line'}}>{d.message}</p>
    {d.kind==='prompt'&&<input autoFocus value={v} onChange={e=>setV(e.target.value)} onKeyDown={e=>e.key==='Enter'&&ok&&close(v)}/>}
    {d.kind==='select'&&<select value={v} onChange={e=>setV(e.target.value)}>{d.options.map(([k,t])=><option key={k} value={k}>{t}</option>)}</select>}
    {need&&<><small>اكتب {need} للتأكيد</small><input autoFocus value={v} onChange={e=>setV(e.target.value)}/></>}
    <div className="actions"><button className="primary" style={{width:'auto',marginTop:0}} disabled={!ok} onClick={()=>close(d.kind==='confirm'?true:v)}>موافق</button> <button className="secondary" onClick={()=>close(null)}>إلغاء</button></div>
  </div></div>
}
function usePersist(key,init){
  const [v,setV]=useState(()=>{try{const x=localStorage.getItem('em.'+key);return x===null?init:JSON.parse(x)}catch(e){return init}});
  useEffect(()=>{try{localStorage.setItem('em.'+key,JSON.stringify(v))}catch(e){}},[v]);
  return [v,setV]
}
function Maintenance({onChange}){
  const [s,setS]=useState(null);const [msg,setMsg]=useState('');const [keep,setKeep]=useState(20);
  const load=()=>jfetch('/api/admin').then(setS).catch(e=>setMsg(e.message));
  useEffect(()=>{load()},[]);
  async function run(url,body){setMsg('');try{await jfetch(url,body===undefined?{method:'POST'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});setMsg('تم');await load();await onChange()}catch(e){setMsg(e.message)}}
  const mb=n=>(n/1048576).toFixed(1)+' MB';
  return <details open><summary>صيانة: النسخ الاحتياطي وسجل العمليات</summary>
    <button className="mini" onClick={()=>run('/api/admin/backup')}>نسخ احتياطي الآن</button> {msg}
    {s&&<><h4>النسخ ({s.count} · {mb(s.total_size)})</h4>
    <div className="toolbar-row">احتفظ بآخر <input type="number" min="1" style={{width:70}} value={keep} onChange={e=>setKeep(Number(e.target.value)||1)}/> نسخة <button className="mini danger" disabled={s.count<=keep} onClick={async()=>(await askConfirm(`حذف ${s.count-keep} نسخة هي الأقدم؟`))&&run('/api/admin/prune',{keep})}>حذف الأقدم</button></div>
    <div className="scroll" style={{maxHeight:200}}>{s.backups.map(b=><div key={b}><span dir="ltr">{b}</span> {mb(s.sizes[b])} <button className="mini danger" onClick={async()=>(await askConfirm(`استعادة ${b}؟ ستُستبدل القاعدتان (تُحفظ نسخة من الوضع الحالي أولاً).`))&&run(`/api/admin/restore/${b}`)}>استعادة</button></div>)}</div>
    <h4>السجل</h4><div className="scroll" style={{maxHeight:240}}>{s.audit.map(a=><div key={a.id}>{a.time} · {a.action} · {a.target} · {a.state} {a.undoable&&<button className="mini" onClick={async()=>(await askConfirm('التراجع عن هذه العملية؟'))&&run(`/api/admin/undo/${a.id}`)}>تراجع</button>}</div>)}</div></>}
  </details>
}
function MarkRow({m,save}){
  const [v,setV]=useState({theory:m.theory??'',practical:m.practical??'',total:m.total??'',reason:''});
  const box=(k,ph)=><input style={{width:k==='reason'?160:60}} placeholder={ph} value={v[k]} onChange={e=>setV({...v,[k]:e.target.value})}/>;
  return <tr><td>{m.subject} (س{m.study_year})</td><td>{m.academic_year} / {m.semester}</td><td>{box('theory')}</td><td>{box('practical')}</td><td>{box('total')}</td><td>{box('reason','سبب التعديل')} <button className="mini" disabled={!v.reason.trim()} onClick={()=>save(`/api/marks/${m.mark_id}`,Object.fromEntries(Object.entries(v).map(([k,x])=>[k,String(x)])))}>حفظ</button></td></tr>
}
function Students(){
  const [q,setQ]=useState('');const [list,setList]=useState([]);const [s,setS]=useState(null);const [msg,setMsg]=useState('');const [name,setName]=useState('');const [dup,setDup]=useState('');
  const attempt=async fn=>{setMsg('');try{await fn()}catch(e){setMsg(e.message)}};
  const open=async id=>{const r=await jfetch(`/api/students/${id}`);setS(r);setName(r.name);setDup('')};
  const save=(url,body,method)=>attempt(async()=>{await sendJson(url,body,method);await open(s.student_id);setMsg('تم الحفظ')});
  return <details open><summary>الطلاب والعلامات</summary>
    <input placeholder="الرقم الجامعي أو الاسم" value={q} onChange={e=>setQ(e.target.value)}/> <button className="mini" onClick={()=>attempt(async()=>{setS(null);const r=(await jfetch('/api/students?q='+encodeURIComponent(q))).students;setList(r);if(!r.length)setMsg('لا نتائج')})}>بحث</button> {msg}
    <div>{list.map(x=><button className="chip" key={x.student_id} onClick={()=>attempt(()=>open(x.student_id))}>{x.university_id} · {x.name} · {x.department}</button>)}</div>
    {s&&<div key={s.student_id}><h4>{s.university_id} · {s.department}</h4>
      <div>الاسم الأساسي: <input value={name} onChange={e=>setName(e.target.value)}/> <button className="mini" onClick={()=>save(`/api/students/${s.student_id}/name`,{value:name})}>حفظ الاسم</button></div>
      <div>صيغ الاسم: {s.names.map(n=><span key={n.name_id}>{n.name} ({n.cnt}) <button className="mini danger" onClick={async()=>(await askConfirm(`حذف صيغة «${n.name}»؟`))&&save(`/api/names/${n.name_id}`,{},'DELETE')}>×</button> </span>)}</div>
      <div>نقل علامات رقم مكرر إلى هذا الطالب وحذف الرقم المكرر: <input value={dup} onChange={e=>setDup(e.target.value)}/> <button className="mini danger" disabled={!dup} onClick={async()=>(await askConfirm(`نقل كل علامات الرقم ${dup} إلى ${s.university_id} ثم حذف الرقم ${dup}؟`))&&save(`/api/students/${s.student_id}/merge`,{value:dup})}>دمج</button></div>
      <div className="table-wrap"><table className="db-table"><thead><tr><th>المادة</th><th>العام / الدورة</th><th>نظري</th><th>عملي</th><th>النهائية</th><th>تعديل</th></tr></thead><tbody>{s.marks.map(m=><MarkRow key={`${m.mark_id}-${m.theory}-${m.practical}-${m.total}`} m={m} save={save}/>)}</tbody></table></div>
    </div>}
  </details>
}
function Subjects(){
  const [data,setData]=useState({subjects:[],departments:[]});const [f,setF]=useState({department_id:'',year:'',q:''});const [pairs,setPairs]=useState(null);const [msg,setMsg]=useState('');const [add,setAdd]=useState({faculty:'',department_code:'',study_year:'1',name:''});
  const load=()=>jfetch('/api/subjects?'+new URLSearchParams(Object.fromEntries(Object.entries(f).filter(([,v])=>v)))).then(setData).catch(e=>setMsg(e.message));
  useEffect(()=>{load()},[]);
  const act=async(fn,ok='تم')=>{setMsg('');try{await fn();setMsg(ok);await load()}catch(e){setMsg(e.message)}};
  const merge=async(src,dst)=>(await askConfirm(`دمج «${src.name}» (${src.files} ملف) في «${dst.name}»؟ يُحذف الأول ويبقى اسمه القديم بديلاً.`))&&act(async()=>{await sendJson(`/api/subjects/${src.subject_id}/merge`,{target_id:dst.subject_id});setPairs(null)});
  const sel=(k,label,opts)=><select value={f[k]} onChange={e=>setF({...f,[k]:e.target.value})}><option value="">{label}</option>{opts}</select>;
  return <details open><summary>المواد والأقسام</summary>
    <div className="toolbar-row">
      {sel('department_id','كل الأقسام',data.departments.map(d=><option key={d.department_id} value={d.department_id}>{d.faculty} · {d.name}</option>))}
      {sel('year','كل السنوات',[1,2,3,4,5].map(y=><option key={y} value={y}>سنة {y}</option>))}
      <input placeholder="بحث باسم المادة" value={f.q} onChange={e=>setF({...f,q:e.target.value})}/>
      <button className="mini" onClick={load}>تطبيق</button>
      <button className="mini" onClick={()=>act(async()=>setPairs((await jfetch('/api/subjects/duplicates')).pairs),'')}>كشف المواد المتشابهة</button>
      <a className="mini" href="/api/subjects/export">تصدير CSV</a>
      <label className="mini">استيراد CSV <input type="file" accept=".csv" hidden onChange={e=>{const fd=new FormData();fd.append('file',e.target.files[0]);act(async()=>{const r=await jfetch('/api/subjects/import',{method:'POST',body:fd});setMsg(`أُضيف ${r.added}، موجود ${r.existing}، أخطاء ${r.errors.length}`)},'')}}/></label>
      {msg}
    </div>
    {pairs&&<div><h4>مواد متشابهة ({pairs.length})</h4>{pairs.map(p=><div key={p.a.subject_id+'-'+p.b.subject_id}>{p.a.department} س{p.a.study_year}: «{p.a.name}» ({p.a.files}) ≈ «{p.b.name}» ({p.b.files}) — {p.ratio} <button className="mini" onClick={()=>merge(p.a,p.b)}>ادمج الأولى في الثانية</button> <button className="mini" onClick={()=>merge(p.b,p.a)}>الثانية في الأولى</button></div>)}</div>}
    <div className="toolbar-row">إضافة مادة: <input placeholder="الكلية (adab/elec/civil)" value={add.faculty} onChange={e=>setAdd({...add,faculty:e.target.value})}/><input placeholder="رمز القسم" value={add.department_code} onChange={e=>setAdd({...add,department_code:e.target.value})}/><input style={{width:50}} placeholder="السنة" value={add.study_year} onChange={e=>setAdd({...add,study_year:e.target.value})}/><input placeholder="اسم المادة" value={add.name} onChange={e=>setAdd({...add,name:e.target.value})}/>
      <button className="mini" disabled={!add.faculty||!add.department_code||!add.name} onClick={()=>act(async()=>{const r=await sendJson('/api/subjects',{...add,study_year:Number(add.study_year)});setMsg(r.created?'أُضيفت':'موجودة مسبقاً')},'')}>إضافة</button></div>
    <div className="table-wrap scroll" style={{maxHeight:360}}><table className="db-table"><thead><tr><th>#</th><th>المادة</th><th>القسم</th><th>السنة</th><th>الملفات</th><th></th></tr></thead><tbody>{data.subjects.map(s=><tr key={s.subject_id}><td>{s.subject_id}</td><td>{s.name}</td><td>{s.faculty} · {s.department}</td><td>{s.study_year}</td><td>{s.files}</td><td>
      <button className="mini" onClick={async()=>{const n=await askPrompt('الاسم الجديد',s.name);n&&n!==s.name&&act(()=>sendJson(`/api/subjects/${s.subject_id}/rename`,{name:n}))}}>إعادة تسمية</button>
      <button className="mini" onClick={async()=>{const options=data.subjects.filter(x=>x.department_id===s.department_id&&x.subject_id!==s.subject_id).map(x=>[String(x.subject_id),`${x.name} (س${x.study_year} · ${x.files} ملف)`]);if(!options.length)return setMsg('لا مادة أخرى في هذا القسم ضمن القائمة الحالية');const id=await askSelect(`دمج «${s.name}» في:`,options);const dst=data.subjects.find(x=>String(x.subject_id)===id);dst&&merge(s,dst)}}>دمج…</button>
      <button className="mini" onClick={async()=>{const n=await askPrompt('اسم القسم الجديد',s.department);n&&n!==s.department&&act(()=>sendJson(`/api/departments/${s.department_id}/rename`,{name:n}))}}>اسم القسم</button></td></tr>)}</tbody></table></div>
  </details>
}
function UnverRow({r,cat,act}){
  const [v,setV]=useState({university_id:r.university_id??r.id_approx??'',name:r.name??'',total:r.total??''});
  const box=(k,w,ph)=><input style={{width:w}} placeholder={ph} value={v[k]} onChange={e=>setV({...v,[k]:e.target.value})}/>;
  const body=Object.fromEntries(Object.entries({...v,theory:r.theory??'',practical:r.practical??''}).map(([k,x])=>[k,String(x)]));
  return <tr><td>{r.original_name}<br/><small>{r.subject} · سطر {r.row_in_file}</small></td><td>{r.reason||'بلا علامة'}<br/><small dir="ltr">{r.id_raw}</small></td>
    {r.review_status==='pending'?<><td>{box('university_id',90,'الرقم')}</td><td>{box('name',150,'الاسم')}</td><td>{box('total',70,'النهائية')}</td>
    <td><button className="mini" onClick={()=>act(()=>sendJson(`/api/unverified/${cat}/${r.id}/promote`,body),'رُقّي')}>ترقية</button> <button className="mini danger" onClick={async()=>{const n=await askPrompt('سبب الرفض');n!==null&&act(()=>sendJson(`/api/unverified/${cat}/${r.id}/reject`,{note:n}),'رُفض')}}>رفض</button></td></>
    :<td colSpan="4">{r.review_status==='resolved'?'رُقّي':'مرفوض'} {r.review_note}</td>}</tr>
}
function Unverified({focus}){
  const [fileId,setFileId]=useState(focus?.file_id||0);
  const [cat,setCat]=useState(focus?.cat||'unknown_ids');const [status,setStatus]=useState('pending');const [q,setQ]=useState('');const [page,setPage]=useState(1);const [d,setD]=useState(null);const [msg,setMsg]=useState('');
  const load=()=>jfetch(`/api/unverified/${cat}?`+new URLSearchParams({status,q,page,...(fileId?{file_id:fileId}:{})})).then(setD).catch(e=>setMsg(e.message));
  useEffect(()=>{if(focus&&focus.file_id&&focus.file_id!==fileId){setFileId(focus.file_id);setCat(focus.cat);setStatus('pending');setPage(1)}},[focus]);
  useEffect(()=>{load()},[cat,status,page,fileId]);
  const act=async(fn,ok)=>{setMsg('');try{await fn();setMsg(ok);await load()}catch(e){setMsg(e.message)}};
  return <details open><summary>غير الموثوقين {d&&`(معلّق: ${d.counts.pending_unknown_ids} بلا رقم موثوق، ${d.counts.pending_unmarked} بلا علامة)`}</summary>
    <div className="toolbar-row"><select value={cat} onChange={e=>{setCat(e.target.value);setPage(1)}}><option value="unknown_ids">بلا رقم موثوق</option><option value="unmarked">بلا علامة</option></select>
      <select value={status} onChange={e=>{setStatus(e.target.value);setPage(1)}}><option value="pending">معلّق</option><option value="resolved">رُقّي</option><option value="rejected">مرفوض</option><option value="all">الكل</option></select>
      <input placeholder="بحث بالاسم أو الملف أو الرقم" value={q} onChange={e=>setQ(e.target.value)} onKeyDown={e=>e.key==='Enter'&&(setPage(1),load())}/>
      <button className="mini" onClick={()=>{setPage(1);load()}}>بحث</button>{fileId>0&&<button className="chip active" onClick={()=>setFileId(0)}>ملف #{fileId} ✕</button>}
      <button className="mini" disabled={page<=1} onClick={()=>setPage(page-1)}>السابق</button> صفحة {page}
      <button className="mini" disabled={!d||page*d.size>=d.total} onClick={()=>setPage(page+1)}>التالي</button> {d&&`${d.total} صف`} {msg}</div>
    {d&&<div className="table-wrap scroll" style={{maxHeight:420}}><table className="db-table"><thead><tr><th>الملف</th><th>السبب</th><th>الرقم الجامعي الصحيح</th><th>الاسم</th><th>العلامة النهائية</th><th></th></tr></thead><tbody>{d.rows.map(r=><UnverRow key={`${cat}-${r.id}-${r.review_status}`} r={r} cat={cat} act={act}/>)}</tbody></table></div>}
  </details>
}
function Upkeep({flt}){
  const [d,setD]=useState(null);const [msg,setMsg]=useState('');
  const run=async(url,method='GET')=>{setMsg('');try{return await jfetch(url,{method})}catch(e){setMsg(e.message)}};
  const mb=n=>(n/1048576).toFixed(1)+' MB';
  return <details open><summary>الإحصاءات والتصدير والفحص</summary>
    <div className="toolbar-row">
      <a className="mini" href={'/api/db/export?'+new URLSearchParams(Object.fromEntries(Object.entries(flt).filter(([k,v])=>v&&k!=='sort')))}>تصدير العلامات (حسب الفلتر الحالي) CSV</a>
      <button className="mini" onClick={async()=>{const r=await run('/api/maintenance/stats');r&&setD({...d,stats:r})}}>إحصاءات</button>
      <button className="mini" onClick={async()=>{const r=await run('/api/maintenance/integrity');r&&setD({...d,integrity:r})}}>فحص السلامة</button>
      <button className="mini danger" onClick={async()=>{if(!(await askConfirm('ضغط القاعدتين (تؤخذ نسخة احتياطية أولاً)؟')))return;const r=await run('/api/maintenance/vacuum','POST');r&&setMsg(`${mb(r.before)} ← ${mb(r.after)}`)}}>ضغط القاعدة</button> {msg}
    </div>
    {d?.integrity&&<div><b>{d.integrity.ok?'لا مشاكل':'مشاكل:'}</b>{d.integrity.problems.map(x=><div key={x}>⚠ {x}</div>)}{d.integrity.info.map(x=><div key={x}>ℹ {x}</div>)}</div>}
    {d?.stats&&<div><div>{Object.entries(d.stats.stats?.totals||d.stats.totals).map(([k,v])=>`${k}: ${v}`).join(' · ')} — معلّق غير موثوق: {d.stats.unverified.pending_unknown_ids} / {d.stats.unverified.pending_unmarked} — {Object.entries(d.stats.sizes).map(([k,v])=>`${k} ${mb(v)}`).join(' · ')}</div>
      <div className="table-wrap scroll" style={{maxHeight:300}}><table className="db-table"><thead><tr><th>القسم</th><th>س</th><th>المادة</th><th>الملفات</th><th>علامات</th><th>صفوف ناقصة</th></tr></thead><tbody>{d.stats.per_subject.map((s,i)=><tr key={i}><td>{s.faculty} · {s.department}</td><td>{s.study_year}</td><td>{s.subject}</td><td>{s.files}</td><td>{s.rows_loaded}</td><td>{s.rows_skipped}</td></tr>)}</tbody></table></div></div>}
  </details>
}
const NO_NOTE='بلا ملاحظة';
const NO_REASON='بلا أسباب';
function JobFiles({jobId,files,onReprocess,excluded,toggleExclude,onOpenUnver}){
  const [filter,setFilter]=useState('all');const [query,setQuery]=useState('');const [limit,setLimit]=useState(PAGE);
  const [openRow,setOpenRow]=useState(null);const [details,setDetails]=useState({});
  const [groupBy,setGroupBy]=useState('none');const [collapsed,setCollapsed]=useState(()=>new Set());const [openErr,setOpenErr]=useState('');
  const counts=useMemo(()=>{const c={all:files.length};for(const k of FILTERS)c[k]=0;for(const f of files)if(c[f.status]!==undefined)c[f.status]++;return c},[files]);
  const shown=useMemo(()=>{const q=query.trim().toLowerCase();return files.filter(f=>(filter==='all'||f.status===filter)&&(!q||(f.relative_path||f.name).toLowerCase().includes(q)||(f.message||'').toLowerCase().includes(q)))},[files,filter,query]);
  useEffect(()=>setLimit(PAGE),[filter,query]);
  async function toggle(f){
    if(openRow===f.id){setOpenRow(null);return}
    setOpenRow(f.id);
    try{const d=await jfetch(`/api/jobs/${jobId}/items/${f.id}`);setDetails(p=>({...p,[f.id]:d}))}catch(e){setDetails(p=>({...p,[f.id]:{issues:[{reason:e.message,details:[]}]}}))}
  }
  const groups=useMemo(()=>{
    if(groupBy!=='note')return null;
    const m=new Map();
    for(const f of shown){const ns=(f.reasons&&f.reasons.length)?f.reasons:[NO_REASON];for(const n of ns){if(!m.has(n))m.set(n,[]);m.get(n).push(f)}}
    return [...m.entries()].sort((a,b)=>(a[0]===NO_REASON)-(b[0]===NO_REASON)||b[1].length-a[1].length);
  },[shown,groupBy]);
  const notesCount=useMemo(()=>files.filter(f=>f.reasons&&f.reasons.length).length,[files]);
  async function openIt(f,what){
    setOpenErr('');
    try{await jfetch(`/api/jobs/${jobId}/files/${f.id}/open`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({what})})}
    catch(e){setOpenErr(`${f.name}: ${e.message}`)}
  }
  const toggleGroup=(k)=>setCollapsed(c=>{const n=new Set(c);n.has(k)?n.delete(k):n.add(k);return n});
  const few=files.length<=8&&groupBy==='none';
  const renderItem=(f,keyPrefix='')=>{
        const rel=f.relative_path&&f.relative_path!==f.name?f.relative_path:'';
        const finished=!PENDING.includes(f.status);
        const isOpen=openRow===f.id;const d=details[f.id];
        return <div className={`job-item ${f.status}`} key={keyPrefix+f.id}>
          <div className="job-row" onClick={()=>finished&&toggle(f)} style={{cursor:finished?'pointer':'default'}}>
            <div className="job-file"><FileText size={17}/><div><b>{f.name}</b>{rel&&<small className="path">{rel}</small>}<small>{f.message||STATUS_TEXT[f.status]}</small>{(f.notes||[]).map((n,i)=><small className="note-line" key={i}><NotebookPen size={11}/> {n}</small>)}{finished&&f.status!=='cancelled'&&<small className="file-counts">{countsLine(f)}</small>}</div></div>
            <div className="row-end">
              {finished&&<span className="open-btns" onClick={e=>e.stopPropagation()}>
                <button className="mini" onClick={()=>openIt(f,'file')} title="فتح نسخة الملف المحفوظة"><ExternalLink size={14}/> الملف</button>
                <button className="mini" onClick={()=>openIt(f,'folder')} title="فتح مجلد النسخة المحفوظة"><FolderOpen size={14}/> المجلد</button>
                <button className="mini" onClick={()=>openIt(f,'both')} title="فتح الملف ومجلده معاً">كلاهما</button>
              </span>}
              {f.can_reprocess&&<button className="mini" onClick={e=>{e.stopPropagation();onReprocess(f)}} title="يحذف النسخة القديمة من القاعدة ويعالج الملف من جديد"><RotateCcw size={14}/> حذف القديم وإعادة المعالجة</button>}
              {f.unv_id&&(f.unknown_count>0||f.unmarked_count>0)&&<button className="mini" onClick={()=>onOpenUnver(f)}>صفوفه غير الموثوقة</button>}
              {f.status==='ready'&&<label className="mini"><input type="checkbox" checked={!excluded.has(f.id)} onChange={()=>toggleExclude(f.id)}/> حفظ</label>}
              <span className={`tag ${f.status}`}>{STATUS_TEXT[f.status]||f.status}</span>
              {finished&&(f.issues_count>0||f.message)&&(isOpen?<ChevronDown size={16}/>:<ChevronLeft size={16}/>)}
            </div>
          </div>
          {isOpen&&<div className="job-details">
            {!d&&<small>جارٍ التحميل…</small>}
            {d&&(d.issues||[]).length===0&&<small>لا توجد ملاحظات مسجّلة لهذا الملف.</small>}
            {d&&(d.issues||[]).map((x,i)=><div className="issue" key={i}><b>{x.reason}</b>{(x.details||[]).length>0&&<ul>{x.details.map((t,j)=><li key={j}>{typeof t==='string'?t:JSON.stringify(t)}</li>)}</ul>}</div>)}
          </div>}
        </div>};
  return <div className="job-section">
    {(!few||notesCount>0)&&<div className="job-toolbar">
      <div className="chips">{[['all','الكل'],...FILTERS.map(k=>[k,STATUS_TEXT[k]])].filter(([k])=>k==='all'||counts[k]>0).map(([k,l])=><button key={k} className={`chip ${k} ${filter===k?'active':''}`} onClick={()=>setFilter(k)}>{l} <span>{counts[k]}</span></button>)}</div>
      <div className="toolbar-row"><input className="job-search" type="search" placeholder="بحث باسم الملف أو المجلد…" value={query} onChange={e=>setQuery(e.target.value)}/>
        <button className={`chip ${groupBy==='note'?'active':''}`} onClick={()=>setGroupBy(g=>g==='note'?'none':'note')} title="تجميع الملفات حسب السبب"><Layers size={13}/> تجميع حسب السبب <span>{notesCount}</span></button></div>
    </div>}
    <div className="job-files scroll">
      {openErr&&<div className="error"><TriangleAlert size={16}/>{openErr}</div>}
      {!groups&&shown.slice(0,limit).map(f=>renderItem(f))}
      {groups&&groups.map(([note,list])=><div className="note-group" key={note}>
        <button className="group-head" onClick={()=>toggleGroup(note)}>{collapsed.has(note)?<ChevronLeft size={16}/>:<ChevronDown size={16}/>}<b>{note}</b><span className="chip-count">{list.length}</span></button>
        {!collapsed.has(note)&&list.slice(0,limit).map(f=>renderItem(f,note+'|'))}
        {!collapsed.has(note)&&list.length>limit&&<small>…و{list.length-limit} آخر (ضيّق البحث لعرضها)</small>}
      </div>)}
      {shown.length===0&&<div className="empty">لا توجد ملفات مطابقة</div>}
    </div>
    {!groups&&shown.length>limit&&<button className="secondary show-more" onClick={()=>setLimit(l=>l+PAGE)}>عرض المزيد ({shown.length-limit} متبقٍ)</button>}
  </div>
}

function NoteGroup({note,count,flt,head,renderRow,onDeleteAll,onClearNote}){
  // مجموعة ملاحظة قابلة للطي: تحمّل ملفاتها من الخادم عند الفتح (50 في كل مرة) فلا تتقيّد بصفحة الجدول الرئيسي
  const [open,setOpen]=useState(false);const [files,setFiles]=useState([]);const [page,setPage]=useState(1);const [total,setTotal]=useState(count);const [err,setErr]=useState('');
  useEffect(()=>{
    if(!open)return;let dead=false;
    const {note:_n,note_text:_t,...rest}=flt;
    jfetch('/api/db/search?'+new URLSearchParams({...rest,...(note===null?{note:'no'}:{note_text:note}),page})).then(r=>{if(dead)return;setTotal(r.total);setFiles(p=>page===1?r.files:[...p,...r.files])}).catch(e=>!dead&&setErr(e.message));
    return()=>{dead=true};
  },[open,page]);
  return <div className="note-group">
    <div className="group-head static"><button className="group-head" style={{flex:1,padding:0}} onClick={()=>setOpen(o=>!o)}>{open?<ChevronDown size={16}/>:<ChevronLeft size={16}/>}<b>{note??NO_NOTE}</b><span className="chip-count">{count}</span></button>
      {note!==null&&<button className="mini" onClick={()=>onClearNote(note,count)}>حذف الملاحظة فقط</button>}
      {note!==null&&<button className="mini danger" onClick={()=>onDeleteAll(note,count)}><Trash2 size={13}/> حذف كل ملفات هذه الملاحظة ({count})</button>}</div>
    {open&&<>{err&&<div className="error">{err}</div>}
      <div className="table-wrap"><table className="db-table">{head}<tbody>{files.map(renderRow)}</tbody></table></div>
      {files.length<total&&<button className="mini" onClick={()=>setPage(p=>p+1)}>تحميل المزيد ({files.length} من {total})</button>}</>}
  </div>
}

function NotesManager({onShow,onChanged}){
  // كل الملاحظات المحفوظة في القاعدة (بلا فلاتر ولا صفحات): عرض ملفاتها، أو حذفها من كل ملفاتها دفعة واحدة
  const [groups,setGroups]=useState(null);const [err,setErr]=useState('');const [msg,setMsg]=useState('');const [q,setQ]=useState('');const [sel,setSel]=useState(()=>new Set());
  const load=async()=>{setErr('');try{setGroups((await jfetch('/api/db/note-groups')).groups.filter(g=>g.note));setSel(new Set())}catch(e){setErr(e.message)}};
  useEffect(()=>{load()},[]);
  const shown=(groups||[]).filter(g=>!q||g.note.includes(q));
  const totalFiles=(groups||[]).reduce((a,g)=>a+g.count,0);
  const selFiles=(groups||[]).filter(g=>sel.has(g.note)).reduce((a,g)=>a+g.count,0);
  const post=(url,body)=>jfetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  async function clear(body,question,typed){
    if(!await askConfirm(question,typed?{typeText:typed}:{}))return;
    setErr('');setMsg('');
    try{const r=await post('/api/db/notes/clear',body);setMsg(`حُذفت الملاحظات من ${r.main} ملف في قاعدة العلامات و${r.unverified} في قاعدة غير الموثوقين (الملفات والعلامات لم تُمسّ، ويمكن التراجع من «إحصاءات وصيانة»).`);await load();onChanged&&onChanged()}
    catch(e){setErr(e.message)}
  }
  async function delFiles(g){
    if(!await askConfirm(`حذف الملفات نفسها (${g.count} ملف) التي ملاحظتها «${g.note}» مع علاماتها؟ تُؤخذ نسخة احتياطية.`,{typeText:String(g.count)}))return;
    setErr('');setMsg('');
    try{const r=await post('/api/db/bulk/delete-by-filter',{filters:{note_text:g.note}});setMsg(`حُذف ${r.deleted} ملف`);await load();onChanged&&onChanged()}catch(e){setErr(e.message)}
  }
  const toggle=n=>setSel(p=>{const s=new Set(p);s.has(n)?s.delete(n):s.add(n);return s});
  return <div>
    <div className="section-title"><div><h2>كل الملاحظات في القاعدة</h2><p>{groups?`${groups.length} ملاحظة مختلفة — على ${totalFiles} ملف`:'جارٍ التحميل…'}</p></div>
      <button className="secondary" onClick={load}><RefreshCw size={15}/> تحديث</button></div>
    {err&&<div className="error"><TriangleAlert size={17}/>{err}</div>}
    {msg&&<div className="notice">{msg}</div>}
    {groups&&groups.length===0&&<div className="empty">لا توجد ملاحظات محفوظة</div>}
    {groups&&groups.length>0&&<>
      <div className="toolbar-row">
        <input placeholder="بحث في نص الملاحظة" value={q} onChange={e=>setQ(e.target.value)}/>
        <button className="mini" onClick={()=>setSel(new Set(shown.map(g=>g.note)))}>تحديد الظاهر ({shown.length})</button>
        <button className="mini" disabled={!sel.size} onClick={()=>setSel(new Set())}>إلغاء التحديد</button>
        <button className="mini danger" disabled={!sel.size} onClick={()=>clear({notes:[...sel]},`حذف ${sel.size} ملاحظة محددة من كل ملفاتها (${selFiles} ملف)؟ تبقى الملفات وعلاماتها.`,selFiles>=10?String(selFiles):null)}>حذف المحدد من كل ملفاتها ({selFiles})</button>
        <button className="mini danger" onClick={()=>clear({all:true},`حذف كل الملاحظات (${groups.length} ملاحظة) من كل الملفات (${totalFiles} ملف)؟ تبقى الملفات وعلاماتها.`,String(totalFiles))}>حذف كل الملاحظات ({totalFiles} ملف)</button>
      </div>
      <div className="table-wrap"><table className="db-table"><thead><tr><th></th><th>الملاحظة</th><th>عدد الملفات</th><th></th></tr></thead>
        <tbody>{shown.map(g=><tr key={g.note}><td><input type="checkbox" checked={sel.has(g.note)} onChange={()=>toggle(g.note)}/></td>
          <td><small className="note-line"><NotebookPen size={11}/> {g.note}</small></td><td>{g.count}</td>
          <td className="db-actions"><button className="mini" onClick={()=>onShow(g.note)}>عرض ملفاتها</button>
            <button className="mini danger" onClick={()=>clear({note:g.note},`حذف الملاحظة «${g.note}» من كل ملفاتها (${g.count} ملف)؟ تبقى الملفات وعلاماتها.`,g.count>=10?String(g.count):null)}>حذف الملاحظة من كل ملفاتها ({g.count})</button>
            <button className="mini danger" onClick={()=>delFiles(g)}><Trash2 size={13}/> حذف ملفاتها</button></td></tr>)}</tbody></table></div></>}
  </div>
}

function DbTab({refreshKey,focus}){
  const [sub,setSub]=useState(focus?focus.sub:'files');
  useEffect(()=>{if(focus)setSub(focus.sub)},[focus]);
  const [rows,setRows]=useState(null);const [err,setErr]=useState('');const [msg,setMsg]=useState('');const [busyId,setBusyId]=useState(0);
  const [groupBy,setGroupBy]=useState('none');const [sel,setSel]=useState(()=>new Set());
  const [size,setSize]=useState(50);const [ng,setNg]=useState([]);const [tick,setTick]=useState(0);const [flt,setFlt]=useState({});const [page,setPage]=useState(1);const [meta,setMeta]=useState({total:0,facets:{}});const [chg,setChg]=useState({});
  const set=(k,v)=>{setFlt(p=>({...p,[k]:v}));setPage(1)};
  const load=async()=>{setErr('');try{const r=await jfetch('/api/db/search?'+new URLSearchParams({...flt,page,size}));setRows(r.files);setMeta(r);if(groupBy==='note')setNg((await jfetch('/api/db/note-groups?'+new URLSearchParams(flt))).groups);setTick(t=>t+1)}catch(e){setErr(e.message);setRows([])}};
  useEffect(()=>{const t=setTimeout(load,250);return()=>clearTimeout(t)},[refreshKey,flt,page,groupBy,size]);
  async function deleteGroup(note,count){
    if(!await askConfirm(`حذف كل الملفات التي ملاحظتها «${note}» (${count} ملف) مع علاماتها؟ تُؤخذ نسخة احتياطية قبل الحذف.\n(تُراعى الفلاتر الحالية)`,{typeText:String(count)}))return;
    setErr('');setMsg('');
    try{const {note:_n,note_text:_t,...rest}=flt;const r=await jfetch('/api/db/bulk/delete-by-filter',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({filters:{...rest,note_text:note}})});
      setMsg(`حُذف ${r.deleted} ملف`);setSel(new Set());await load()}catch(e){setErr(e.message)}
  }
  async function clearGroupNote(note,count){
    await clearNotes({note},`حذف الملاحظة «${note}» من ${count} ملف؟ تبقى الملفات وعلاماتها.`)
  }
  async function bulk(kind){
    const label=kind==='delete'?'حذف':'تعديل';
    const detail=Object.entries(chg).filter(([,v])=>v).map(([k,v])=>{const old=[...new Set(rows.filter(f=>sel.has(f.file_id)).map(f=>f[k]))].join('، ');return `${{subject:"المادة",semester:"الدورة",academic_year:"العام",results_date:"تاريخ النتائج"}[k]}: ${old} ← ${v}`}).join('\n');
    if(!await askConfirm(`${label} ${sel.size} ملف؟${kind==='edit'?'\n'+detail:' مع علاماتها'}`+(rows.some(f=>sel.has(f.file_id))?'\n\n'+rows.filter(f=>sel.has(f.file_id)).slice(0,8).map(f=>`• #${f.file_id} ${f.original_name}`).join('\n'):''),{typeText:kind==='delete'&&sel.size>=10?String(sel.size):null}))return;
    setErr('');setMsg('');
    try{const r=await jfetch(`/api/db/bulk/${kind}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({file_ids:[...sel],changes:chg})});
      setMsg(kind==='delete'?`حُذف ${r.deleted} ملف`:r.results.map(x=>`#${x.file_id}: ${x.message}`).join(' | '));setChg({});setSel(new Set());await load()}catch(e){setErr(e.message)}
  }
  const pick=(k,label,options)=><select value={flt[k]||''} onChange={e=>set(k,e.target.value)}><option value="">{label}</option>{options.map(([v,t])=><option key={v} value={v}>{t}</option>)}</select>;
  const field=(k,ph,type='text')=><input type={type} placeholder={ph} title={ph} value={chg[k]||''} onChange={e=>setChg(p=>({...p,[k]:e.target.value}))}/>;
  async function del(f){
    if(!(await askConfirm(`حذف الملف #${f.file_id} (${f.subject}) وعلاماته (${f.marks}) وصفوفه غير الموثوقة المرتبطة؟ لا يمكن التراجع.`)))return;
    setBusyId(f.file_id);
    try{await jfetch(`/api/db/files/${f.file_id}`,{method:'DELETE'});await load()}catch(e){setErr(e.message)}
    setBusyId(0);
  }
  async function clearNotes(body,question){
    if(!(await askConfirm(question)))return;
    setErr('');setMsg('');
    try{const r=await jfetch('/api/db/notes/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      setMsg(`حُذفت الملاحظة من ${r.main} ملف في قاعدة العلامات و${r.unverified} في قاعدة غير الموثوقين (العلامات نفسها لم تُمسّ).`);await load()}
    catch(e){setErr(e.message)}
  }
  const toggleSel=(id)=>setSel(p=>{const n=new Set(p);n.has(id)?n.delete(id):n.add(id);return n});
  const withNote=useMemo(()=>(rows||[]).filter(f=>f.semester_note),[rows]);
  const tr=(f)=><tr key={f.file_id}><td>{f.semester_note?<input type="checkbox" checked={sel.has(f.file_id)} onChange={()=>toggleSel(f.file_id)}/>:null}</td><td>{f.file_id}</td><td title={f.original_name}>{f.original_name}</td><td>{f.subject}<small>{f.faculty} — {f.department}</small></td><td>{f.study_year}</td><td>{f.academic_year}</td><td>{f.semester_name}</td><td>{f.semester_note?<small className="note-line"><NotebookPen size={11}/> {f.semester_note}</small>:''}</td><td>{f.marks}</td>
        <td className="db-actions"><a className="mini" href={`/api/db/files/${f.file_id}/export`}><Download size={14}/> تصدير CSV</a>{f.semester_note&&<button className="mini" onClick={()=>clearNotes({file_ids:[f.file_id]},`حذف ملاحظة الدورة من الملف #${f.file_id} فقط (تبقى علاماته)؟`)}>حذف الملاحظة</button>}<button className="mini danger" disabled={busyId===f.file_id} onClick={()=>del(f)}><Trash2 size={14}/> حذف</button></td></tr>;
  const head=<thead><tr><th></th><th>#</th><th>الملف</th><th>المادة</th><th>السنة</th><th>العام</th><th>الدورة</th><th>الملاحظة</th><th>العلامات</th><th></th></tr></thead>;
  return <section className="panel">
    <div className="chips">{[['files','الملفات'],['notes','الملاحظات'],['students','الطلاب'],['subjects','المواد والأقسام'],['unver','غير الموثوقين'],['maint','إحصاءات وصيانة']].map(([k,t])=><button key={k} className={`chip ${sub===k?'active':''}`} onClick={()=>setSub(k)}>{t}</button>)}</div>
    {sub==='files'&&<>
    <div className="section-title"><div><h2>الملفات المحمّلة في قاعدة العلامات</h2><p>{rows?`${meta.total} ملف مطابق — ${withNote.length} بملاحظة في هذه الصفحة`:'جارٍ التحميل…'}</p></div>
      <button className="secondary" onClick={load}><RefreshCw size={15}/> تحديث</button></div>
    {err&&<div className="error"><TriangleAlert size={17}/>{err}</div>}
    {msg&&<div className="notice">{msg}</div>}
    {flt.note_text&&<div className="notice">يعرض فقط ملفات الملاحظة: «{flt.note_text}» <button className="mini" onClick={()=>set('note_text','')}>إلغاء هذا الفلتر</button></div>}
    <div className="toolbar-row">
      <input placeholder="بحث باسم الملف أو المادة" value={flt.q||''} onChange={e=>set('q',e.target.value)}/>
      <input placeholder="المادة" value={flt.subject||''} onChange={e=>set('subject',e.target.value)}/>
      {['faculty','department','academic_year'].map((k,i)=><React.Fragment key={k}>{pick(k,['كل الكليات','كل الأقسام','كل الأعوام'][i],(meta.facets[k]||[]).map(x=>[x,x]))}</React.Fragment>)}
      {pick('semester','كل الدورات',[['1','أول'],['2','ثاني'],['3','تكميلي']])}
      {pick('note','الملاحظة: الكل',[['yes','لها ملاحظة'],['no','بلا ملاحظة']])}
      {pick('sort','الأحدث',[['old','الأقدم'],['name','اسم الملف'],['subject','المادة']])}
    </div>
    <div className="toolbar-row">
      <button className="mini" onClick={()=>setSel(new Set((rows||[]).map(f=>f.file_id)))}>تحديد الصفحة</button>
      <button className="mini" onClick={async()=>{try{const r=await jfetch('/api/db/ids?'+new URLSearchParams(flt));setSel(new Set(r.ids));setMsg(r.total>r.ids.length?`حُدد أول ${r.ids.length} من ${r.total}`:`حُدد ${r.ids.length} ملف`)}catch(e){setErr(e.message)}}}>تحديد كل المطابق للفلتر ({meta.total})</button>
      <button className="mini" disabled={!sel.size} onClick={()=>setSel(new Set())}>إلغاء التحديد</button>
      <select value={size} onChange={e=>{setSize(Number(e.target.value));setPage(1)}} title="عدد الملفات في الصفحة">{[50,100,200,500].map(n=><option key={n} value={n}>{n} في الصفحة</option>)}</select>
      <button className="mini" disabled={page<=1} onClick={()=>setPage(page-1)}>السابق</button><span>صفحة {page} من {Math.max(1,Math.ceil(meta.total/size))}</span>
      <button className="mini" disabled={page*size>=meta.total} onClick={()=>setPage(page+1)}>التالي</button>
      <button className="mini danger" disabled={!sel.size} onClick={()=>bulk('delete')}>حذف المحدد ({sel.size})</button>
    </div>
    {sel.size>0&&<div className="toolbar-row">{field('subject','المادة الجديدة')}{field('semester','الدورة 1/2/3')}{field('academic_year','العام 2025-2026')}{field('results_date','تاريخ النتائج','date')}<button className="mini" disabled={!Object.values(chg).some(Boolean)} onClick={()=>bulk('edit')}>تعديل المحدد</button></div>}
    {rows&&<div className="toolbar-row">
      <button className={`chip ${groupBy==='note'?'active':''}`} onClick={()=>setGroupBy(g=>g==='note'?'none':'note')}><Layers size={13}/> تجميع حسب الملاحظة</button>
      <button className="mini danger" disabled={sel.size===0} onClick={()=>clearNotes({file_ids:[...sel]},`حذف ملاحظة الدورة من ${sel.size} ملف محدد (تبقى العلامات)؟`)}>حذف ملاحظات المحدد ({sel.size})</button>
      <button className="mini" onClick={()=>setSel(new Set(withNote.map(f=>f.file_id)))}>تحديد كل ما له ملاحظة</button>
    </div>}
    {rows&&rows.length===0&&<div className="empty">لا توجد ملفات في القاعدة بعد</div>}
    {rows&&rows.length>0&&groupBy!=='note'&&<div className="table-wrap"><table className="db-table">{head}<tbody>{rows.map(tr)}</tbody></table></div>}
    {groupBy==='note'&&ng.map(g=><NoteGroup key={`${g.note}|${tick}`} note={g.note} count={g.count} flt={flt} head={head} renderRow={tr} onDeleteAll={deleteGroup} onClearNote={clearGroupNote}/>)}
    </>}
    {sub==='notes'&&<NotesManager onShow={n=>{setFlt({note_text:n});setPage(1);setGroupBy('none');setSub('files')}} onChanged={load}/>}
    {sub==='maint'&&<><Maintenance onChange={load}/><Upkeep flt={flt}/></>}
    {sub==='students'&&<Students/>}
    {sub==='subjects'&&<Subjects/>}
    {sub==='unver'&&<Unverified focus={focus}/>}
  </section>
}

let _uid=0;
function App(){
  const [tab,setTab]=useState('process');
  const [faculty,setFaculty]=usePersist('faculty','adab');
  const [arrivalDate,setArrivalDate]=useState(localISODate);
  const [academicYear,setAcademicYear]=useState('');
  const [semester,setSemester]=useState('1');
  const [semPref,setSemPref]=usePersist('semPref','auto');
  const [saveNote,setSaveNote]=usePersist('saveNote',true);const [preview,setPreview]=usePersist('preview',true);const [exclude,setExclude]=useState(()=>new Set());
  const toggleExclude=id=>setExclude(p=>{const n=new Set(p);n.has(id)?n.delete(id):n.add(id);return n});
  const [files,setFiles]=useState([]);
  const [notice,setNotice]=useState('');
  const [jobId,setJobId]=useState(store.get);
  const [job,setJob]=useState(null);
  const [pollKey,setPollKey]=useState(0);
  const [up,setUp]=useState(null);              // {phase:'uploading'|'stopped', done, total, failed:[{path,reason}]}
  const [error,setError]=useState('');
  const [report,setReport]=useState(null);
  const [dbKey,setDbKey]=useState(0);const [dbFocus,setDbFocus]=useState(null);
  const openUnver=f=>{setDbFocus({sub:'unver',file_id:f.unv_id,cat:f.unknown_count?'unknown_ids':'unmarked',n:Date.now()});setTab('db')};
  const fileRef=useRef(null); const folderRef=useRef(null);
  const stopRef=useRef(false); const abortRef=useRef(null);
  const [open,setOpen]=useState(()=>new Set());
  const accept=faculty==='adab'?'.pdf,.html,.htm':'.pdf';
  const uploading=!!up&&up.phase==='uploading';
  const running=!!jobId&&!(job&&['finished','cancelled'].includes(job.status));
  const locked=uploading||running;
  const done=!!job&&['finished','cancelled'].includes(job.status);

  // القيم الافتراضية من الخادم (مصدر واحد: marks_db) عند تغيّر تاريخ الوصول
  useEffect(()=>{if(!arrivalDate)return;let active=true;
    jfetch(`/api/defaults?date=${arrivalDate}`).then(d=>{if(active){setAcademicYear(d.academic_year);setSemester(String(d.semester))}}).catch(()=>{});
    return()=>{active=false}},[arrivalDate]);

  const addEntries=(list)=>{
    const accepted=list.filter(x=>isAccepted(faculty,x.file.name));
    const excluded=list.length-accepted.length;
    setNotice(excluded>0?`استُبعد ${excluded} ملف غير مدعوم لهذه الكلية (المدعوم: ${faculty==='adab'?'PDF وHTML وHTM':'PDF فقط'}).`:'');
    const items=accepted.map(x=>({id:++_uid,file:x.file,path:x.path,selected:true}));
    setFiles(prev=>{const seen=new Set(prev.map(x=>x.path));const fresh=items.filter(x=>{if(seen.has(x.path))return false;seen.add(x.path);return true});
      setOpen(o=>{const n=new Set(o);for(const x of fresh){const parts=x.path.split('/');if(parts.length>1)n.add(parts[0])}return n});
      return [...prev,...fresh]});
  };
  const addFiles=(list)=>addEntries(Array.from(list).map(f=>({file:f,path:f.webkitRelativePath||f.name})));
  async function onDrop(e){
    e.preventDefault();
    const items=Array.from(e.dataTransfer.items||[]);
    const entries=items.map(i=>i.webkitGetAsEntry&&i.webkitGetAsEntry()).filter(Boolean);
    if(!entries.length){addFiles(e.dataTransfer.files);return}
    const out=[];for(const en of entries)await readEntry(en,out);addEntries(out);
  }
  const tree=useMemo(()=>buildTree(files),[files]);
  const selectedCount=files.filter(f=>f.selected).length;
  const toggleOpen=(path)=>setOpen(o=>{const n=new Set(o);n.has(path)?n.delete(path):n.add(path);return n});
  const allFolderPaths=useMemo(()=>{const s=new Set();for(const f of files){const parts=f.path.split('/');parts.pop();let p='';for(const part of parts){p=p?`${p}/${part}`:part;s.add(p)}}return s},[files]);
  const inFolder=(f,path)=>f.path.startsWith(path+'/');
  const setFolderSelected=(path,v)=>setFiles(p=>p.map(f=>inFolder(f,path)?{...f,selected:v}:f));
  const toggleFile=(id)=>setFiles(p=>p.map(f=>f.id===id?{...f,selected:!f.selected}:f));
  const setAllSelected=(v)=>setFiles(p=>p.map(f=>({...f,selected:v})));
  const removeFile=(id)=>setFiles(p=>p.filter(f=>f.id!==id));
  const removeFolder=(path)=>setFiles(p=>p.filter(f=>!inFolder(f,path)));
  const clear=()=>{setFiles([]);setOpen(new Set());setError('');setNotice('')};

  // ── الرفع: دفعات ملفات بتوازٍ 3، وفشل ملف لا يوقف الباقي ──
  async function start(){
    const chosen=files.filter(f=>f.selected);if(!chosen.length)return;
    setError('');setJob(null);setReport(null);stopRef.current=false;
    setUp({phase:'uploading',done:0,total:chosen.length,failed:[]});
    let id;
    try{
      const fd=new FormData();fd.append('faculty',faculty);fd.append('arrival_date',arrivalDate);fd.append('default_academic_year',academicYear);fd.append('default_semester',semester);fd.append('semester_pref',semPref);fd.append('save_semester_note',saveNote?'true':'false');fd.append('preview',preview?'true':'false');
      id=(await jfetch('/api/jobs',{method:'POST',body:fd})).job_id;
    }catch(e){setError(e.message);setUp(null);return}
    store.set(id);setJobId(id);
    const ctrl=new AbortController();abortRef.current=ctrl;
    // دفعات: حتى 50 ملفاً أو 25 ميغابايت في الطلب الواحد (طلب لكل ملف كان يبطئ آلاف الملفات الصغيرة)
    const batches=[];let cur=[],curSize=0;
    for(const f of chosen){
      if(cur.length&&(cur.length>=50||curSize+f.file.size>25*1024*1024)){batches.push(cur);cur=[];curSize=0}
      cur.push(f);curSize+=f.file.size;
    }
    if(cur.length)batches.push(cur);
    let n=0;const failed=[];
    const worker=async()=>{
      while(batches.length&&!stopRef.current){
        const batch=batches.shift();
        try{
          const fd=new FormData();
          for(const f of batch){fd.append('paths',f.path);fd.append('uploads',f.file,f.file.name)}
          const r=await jfetch(`/api/jobs/${id}/files/batch`,{method:'POST',body:fd,signal:ctrl.signal});
          for(const x of r.results)if(!x.ok)failed.push({path:x.path,reason:x.reason||'رُفض الملف'});
        }catch(e){if(e.name!=='AbortError')for(const f of batch)failed.push({path:f.path,reason:e.message||'انقطع الاتصال أثناء الرفع'})}
        n+=batch.length;setUp(u=>u&&({...u,done:n,failed:[...failed]}));
      }
    };
    await Promise.all([worker(),worker(),worker()]);
    if(stopRef.current){setUp(u=>u&&({...u,phase:'stopped'}));return}
    if(failed.length===chosen.length){setError('فشل رفع كل الملفات؛ لم تبدأ المعالجة.');await discard(id);return}
    await begin(id,failed);
  }
  async function begin(id,failed){
    try{await jfetch(`/api/jobs/${id}/start`,{method:'POST'});setUp(failed&&failed.length?{phase:'done',done:0,total:0,failed}:null);setPollKey(k=>k+1)}
    catch(e){setError(e.message);setUp(null)}
  }
  const stopUpload=()=>{stopRef.current=true;if(abortRef.current)abortRef.current.abort()};
  async function discard(id){try{await jfetch(`/api/jobs/${id}/cancel`,{method:'POST'})}catch(e){}store.set('');setJobId('');setJob(null);setUp(null)}

  // ── المتابعة: تستمر بعد تحديث الصفحة (jobId محفوظ في localStorage) ──
  useEffect(()=>{
    if(!jobId)return;let active=true;let timer=null;
    const poll=async()=>{
      try{
        const d=await jfetch(`/api/jobs/${jobId}`);
        if(!active)return;setJob(d);
        if(!['finished','cancelled'].includes(d.status)&&d.status!=='created')timer=setTimeout(poll,d.files&&d.files.length>300?2000:900);
      }catch(e){
        if(!active)return;
        if(e.status===404){store.set('');setJobId('');setJob(null)}else setError('انقطع الاتصال بالخادم المحلي')
      }
    };
    poll();return()=>{active=false;if(timer)clearTimeout(timer)};
  },[jobId,pollKey]);
  useEffect(()=>{if(done)setDbKey(k=>k+1)},[done]);

  async function confirmJob(){try{await jfetch(`/api/jobs/${jobId}/confirm`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({exclude:[...exclude]})});setExclude(new Set());setPollKey(k=>k+1)}catch(e){setError(e.message)}}
  async function retryFailed(){try{await jfetch(`/api/jobs/${jobId}/retry-failed`,{method:'POST'});setPollKey(k=>k+1)}catch(e){setError(e.message)}}
  async function cancelJob(){try{await jfetch(`/api/jobs/${jobId}/cancel`,{method:'POST'});setPollKey(k=>k+1)}catch(e){setError('تعذر إرسال طلب الإيقاف: '+e.message)}}
  async function reprocess(f){
    if(!(await askConfirm(`سيُحذف الملف المكرر القديم (#${f.id}) من القاعدة ويُعالج هذا الملف من جديد. متابعة؟`)))return;
    try{await jfetch(`/api/jobs/${jobId}/files/${f.id}/reprocess`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({replace:true})});setReport(null);setPollKey(k=>k+1)}
    catch(e){setError(e.message)}
  }
  async function showReport(){
    if(report!==null){setReport(null);return}
    try{const r=await fetch(`/api/jobs/${jobId}/files/report.txt`);setReport(await r.text())}catch(e){setError('تعذر جلب التقرير')}
  }
  const download=(name)=>{window.location.href=`/api/jobs/${jobId}/files/${name}`};
  const newSession=()=>{store.set('');setJobId('');setJob(null);setFiles([]);setOpen(new Set());setUp(null);setReport(null);setError('')};
  const progress=job?Math.round((job.completed/Math.max(job.files.length,1))*100):0;
  const by=(job&&job.summary&&job.summary.by_status)||{};

  return <main className="shell"><AskHost/>
    <header><div className="brand"><div className="brand-icon"><GraduationCap size={24}/></div><div><h1>مستخرج العلامات</h1><p>معالجة محلية للملفات — دون اتصال بالإنترنت</p></div></div><span className="local"><span/> يعمل محلياً</span></header>
    <nav className="tabs">
      <button className={tab==='process'?'active':''} onClick={()=>setTab('process')}><FileUp size={16}/> المعالجة</button>
      <button className={tab==='db'?'active':''} onClick={()=>setTab('db')}><Database size={16}/> قاعدة البيانات</button>
    </nav>
    {tab==='db'&&<DbTab refreshKey={dbKey} focus={dbFocus}/>}
    {tab==='process'&&<>
    <section className="panel">
      <div className="section-title"><div><h2>إضافة الملفات</h2><p>اختر الكلية ثم أضف الملفات أو المجلدات.</p></div><HardDrive size={21}/></div>
      <label className="field-label" htmlFor="faculty">الكلية</label>
      <select id="faculty" value={faculty} onChange={e=>{setFaculty(e.target.value);setFiles([]);setOpen(new Set());setNotice('')}} disabled={locked}>
        <option value="adab">كلية الآداب</option><option value="elec">الهندسة الكهربائية</option><option value="civil">الهندسة المدنية</option><option value="elom">كلية العلوم</option>
      </select>
      <div className="metadata-grid">
        <div><label className="field-label" htmlFor="arrival-date">تاريخ الوصول</label><input id="arrival-date" type="date" value={arrivalDate} disabled={locked} onChange={e=>setArrivalDate(e.target.value)}/></div>
        <div><label className="field-label" htmlFor="academic-year">العام الدراسي الافتراضي</label><input id="academic-year" type="text" inputMode="numeric" placeholder="2025-2026" pattern="[0-9]{4}-[0-9]{4}" value={academicYear} disabled={locked} onChange={e=>setAcademicYear(e.target.value)}/></div>
        <div><label className="field-label" htmlFor="semester">الدورة الافتراضية</label><select id="semester" value={semester} disabled={locked} onChange={e=>setSemester(e.target.value)}><option value="1">الأولى</option><option value="2">الثانية</option><option value="3">التكميلية</option></select></div>
      </div>
      <div className="metadata-grid">
        <div><label className="field-label" htmlFor="sem-pref">تفضيل الدورة</label><select id="sem-pref" value={semPref} disabled={locked} onChange={e=>setSemPref(e.target.value)}><option value="auto">تلقائي (حسب الكلية: الكهربائية بالتاريخ، غيرها بالملف)</option><option value="arrival">حسب التاريخ (دورة وقت الوصول)</option><option value="file">حسب الملف (المكتوب فيه، وإلا التاريخ)</option></select></div>
        <div><label className="field-label" htmlFor="preview">معاينة قبل الحفظ</label><select id="preview" value={preview?'1':'0'} disabled={locked} onChange={e=>setPreview(e.target.value==='1')}><option value="1">اعرض ما سيُحفظ ثم أؤكد</option><option value="0">احفظ مباشرة</option></select></div>
        <div><label className="field-label" htmlFor="save-note">عند اختلاف الدورة المكتوبة عن المعتمدة</label><select id="save-note" value={saveNote?'1':'0'} disabled={locked} onChange={e=>setSaveNote(e.target.value==='1')}><option value="1">احفظ ملاحظة مع الملف</option><option value="0">لا تحفظ ملاحظة</option></select></div>
      </div>
      <p className="metadata-hint">تُستخدم الدورة الافتراضية عند غياب الدورة من الملف أو عند اختيار «حسب التاريخ». الملاحظة تُحفظ في القاعدة؛ وإن اخترت عدم الحفظ فتبقى ظاهرة في نتائج هذه المعالجة فقط.</p>
      <div className="dropzone" onDragOver={e=>e.preventDefault()} onDrop={onDrop}>
        <div className="upload-icon"><FolderUp size={30}/></div><h3>اسحب الملفات أو المجلدات إلى هنا</h3><p>يمكنك اختيار ملف واحد أو عدة ملفات أو مجلد كامل مع مجلداته الفرعية</p>
        <div className="actions"><button className="secondary" onClick={()=>fileRef.current.click()}><FileUp size={17}/> اختيار ملفات</button><button className="secondary" onClick={()=>folderRef.current.click()}><FolderUp size={17}/> اختيار مجلد</button></div>
        <input ref={fileRef} hidden type="file" multiple accept={accept} onChange={e=>{addFiles(e.target.files);e.target.value=''}}/>
        <input ref={folderRef} hidden type="file" multiple webkitdirectory="" directory="" onChange={e=>{addFiles(e.target.files);e.target.value=''}}/>
      </div>
      {notice&&<div className="notice"><TriangleAlert size={16}/>{notice}</div>}
      <div className="list-head"><strong>الملفات المحددة <span className="count">{selectedCount}</span>{files.length>selectedCount&&<span className="of-total"> من {files.length}</span>}</strong>
        {files.length>0&&<div className="list-tools">
          <button className="text-button blue" disabled={locked} onClick={()=>setAllSelected(true)}>تحديد الكل</button>
          <button className="text-button blue" disabled={locked} onClick={()=>setAllSelected(false)}>إلغاء التحديد</button>
          {allFolderPaths.size>0&&<><button className="text-button blue" onClick={()=>setOpen(new Set(allFolderPaths))}>توسيع الكل</button><button className="text-button blue" onClick={()=>setOpen(new Set())}>طيّ الكل</button></>}
          <button className="text-button" disabled={locked} onClick={clear}><Trash2 size={15}/> إزالة الكل</button></div>}
      </div>
      {files.length>0?<div className="file-list tree">
        {[...tree.folders.values()].sort((a,b)=>a.name.localeCompare(b.name,'ar')).map(n=><FolderNode key={n.path} node={n} depth={0} open={open} toggleOpen={toggleOpen} setFolderSelected={setFolderSelected} toggleFile={toggleFile} removeFolder={removeFolder} removeFile={removeFile} disabled={locked}/>)}
        {[...tree.files].sort((a,b)=>a.file.name.localeCompare(b.file.name,'ar')).map(f=><FileRow key={f.id} entry={f} depth={0} toggleFile={toggleFile} removeFile={removeFile} disabled={locked}/>)}
      </div>:<div className="empty">لم يتم اختيار أي ملفات بعد</div>}
      {error&&<div className="error"><TriangleAlert size={17}/>{error}</div>}
      {up&&up.phase!=='done'&&<div className="upload-box">
        <div className="progress-meta"><b>{up.phase==='uploading'?'جارٍ الرفع':'توقّف الرفع'} {up.done} / {up.total}</b><b>{Math.round(up.done/Math.max(up.total,1)*100)}%</b></div>
        <div className="progress"><span style={{width:`${Math.round(up.done/Math.max(up.total,1)*100)}%`}}/></div>
        {up.phase==='uploading'&&<button className="text-button stop-job" onClick={stopUpload}><Square size={14}/> إيقاف الرفع</button>}
        {up.phase==='stopped'&&<div className="actions">
          <button className="secondary" disabled={up.done-up.failed.length<=0} onClick={()=>begin(jobId,up.failed)}><Play size={16}/> بدء معالجة ما رُفع ({up.done-up.failed.length})</button>
          <button className="text-button" onClick={()=>discard(jobId)}><CircleX size={15}/> إلغاء</button></div>}
        {up.failed.length>0&&<details className="upload-failed" open><summary>تعذّر رفع {up.failed.length} ملف (لم يتوقف الباقي)</summary><ul>{up.failed.slice(0,50).map((f,i)=><li key={i}><b>{f.path}</b> — {f.reason}</li>)}{up.failed.length>50&&<li>… و{up.failed.length-50} آخر</li>}</ul></details>}
      </div>}
      <button className="primary" disabled={!selectedCount||locked} onClick={start}>{uploading?<LoaderCircle className="spin" size={18}/>:<Play size={18}/>} بدء المعالجة ({selectedCount} ملف)</button>
      <p className="hint">الأنواع المدعومة: {faculty==='adab'?'PDF وHTML وHTM':'PDF فقط'}.</p>
    </section>
    {up&&up.phase==='done'&&up.failed.length>0&&<section className="panel"><details className="upload-failed" open><summary>تعذّر رفع {up.failed.length} ملف قبل البدء (عولج الباقي)</summary><ul>{up.failed.slice(0,50).map((f,i)=><li key={i}><b>{f.path}</b> — {f.reason}</li>)}</ul></details></section>}
    {job&&!uploading&&<section className="panel results">
      <div className="section-title"><div><h2>حالة المعالجة</h2><p>{job.status==='created'?'رفع غير مكتمل لهذه المهمة':job.current?`الملف الحالي: ${job.current}`:done?(job.status==='cancelled'?'أُوقفت المهمة':'انتهت المهمة'):'في الانتظار — الطابور يعالج ملفاً واحداً في الوقت نفسه'}</p></div><span className={`state ${done?'finished':''}`}>{done?(job.status==='cancelled'?'أُوقفت':'مكتملة'):job.status==='created'?'غير مبدوءة':'قيد التنفيذ'}</span></div>
      {job.status==='created'&&<div className="actions"><button className="secondary" disabled={job.files.length===0} onClick={()=>begin(jobId,[])}><Play size={16}/> بدء معالجة ما رُفع ({job.files.length})</button><button className="text-button" onClick={()=>discard(jobId)}><CircleX size={15}/> إلغاء</button></div>}
      {job.status==='awaiting'&&<div className="notice"><b>المعاينة جاهزة: لم يُكتب شيء في القاعدة بعد.</b> راجع الملفات (يمكن استبعاد ملف بإلغاء «حفظ»).
        <div className="actions"><button onClick={confirmJob}>حفظ {job.files.filter(f=>f.status==='ready'&&!exclude.has(f.id)).length} ملف في القاعدة</button> <button className="secondary" onClick={cancelJob}>إلغاء بدون حفظ</button></div></div>}
      {!done&&job.status!=='created'&&<button className="text-button stop-job" onClick={cancelJob}><CircleX size={15}/> إيقاف المعالجة (يكتمل الملف الجاري ويُوقف الباقي)</button>}
      <div className="notice" style={{justifyContent:'space-between'}}><span>{['ready','done','warn','duplicate','issue','failed','cancelled'].map(k=>[k,job.files.filter(f=>f.status===k).length]).filter(([,n])=>n>0).map(([k,n])=>`${STATUS_TEXT[k]}: ${n}`).join(' · ')||'لا ملفات بعد'}</span>
        {['finished','awaiting'].includes(job.status)&&job.files.some(f=>f.status==='failed')&&<button className="secondary" onClick={retryFailed}>إعادة محاولة الفاشل ({job.files.filter(f=>f.status==='failed').length})</button>}</div>
      <div className="progress-meta"><b>{job.completed} / {job.files.length} ملف</b><b>{progress}%</b></div><div className="progress"><span style={{width:`${progress}%`}}/></div>
      <JobFiles jobId={jobId} files={job.files} onReprocess={reprocess} onOpenUnver={openUnver} excluded={exclude} toggleExclude={toggleExclude}/>
      {job.summary&&<><h3 className="subhead">ملخص النتائج</h3><div className="stats">
        <Stat label="علامات محمَّلة" value={job.summary.loaded}/><Stat label="متخطّاة" value={job.summary.skipped}/>
        <Stat label="بلا رقم موثوق" value={job.summary.unknown_ids}/><Stat label="بلا علامة" value={job.summary.unmarked}/>
        <Stat label="تمت" value={by.done||0}/><Stat label="تمت بملاحظات" value={by.warn||0}/>
        <Stat label="مكرر" value={by.duplicate||0}/><Stat label="مشكلة بيانات" value={by.issue||0}/>
        <Stat label="فشل" value={by.failed||0}/><Stat label="أُوقف" value={by.cancelled||0}/></div></>}
      {job.artifacts?.length>0&&<><h3 className="subhead">ملفات التقارير</h3><div className="downloads">
        {job.artifacts.map(n=><button className="download" key={n} onClick={()=>download(n)}><Download size={16}/>{n}</button>)}
        {job.artifacts.includes('report.txt')&&<button className="secondary" onClick={showReport}><FileText size={16}/> {report!==null?'إخفاء التقرير':'عرض التقرير'}</button>}</div>
        {report!==null&&<pre className="report">{report||'التقرير فارغ'}</pre>}</>}
      {done&&<button className="secondary new-job" onClick={newSession}>بدء جلسة جديدة</button>}
    </section>}
    </>}
    <footer>جميع الملفات وقواعد البيانات تبقى على هذا الحاسوب.</footer>
  </main>
}
function Stat({label,value}){return <div className="stat"><b>{value}</b><small>{label}</small></div>}
function formatSize(n){if(n<1024)return `${n} B`;if(n<1048576)return `${(n/1024).toFixed(1)} KB`;return `${(n/1048576).toFixed(1)} MB`}

createRoot(document.getElementById('root')).render(<App/>);
