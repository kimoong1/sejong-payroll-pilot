"use strict";
const $=s=>document.querySelector(s), app=$('#app');
const won=n=>n==null?'미고지':Number(n).toLocaleString('ko-KR');
const gap=n=>(n>0?'+':'')+won(n);
const esc=s=>String(s??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const paths={calendar:'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2M8 3v4m8-4v4M3 11h18M8 16h2m4 0h2',sheet:'M5 3h10l4 4v14H5z M14 3v5h5 M8 12h8 M8 16h8 M11 12v4',
 clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l4 2',
 school:'M2 21h20M3 21V9h4m10 0h4v12M7 21V6l5-3 5 3v15M10 21v-6h4v6M10 10h4',
 arrow:'M4 12h15m-6-6 6 6-6 6',up:'M12 16V3m-5 5 5-5 5 5 M4 15v5h16v-5',
 down:'M12 3v13m-5-5 5 5 5-5 M4 16v4h16v-4',shield:'M12 2 4 5v6q0 7 8 11 8-4 8-11V5z M8 11l3 3 5-6',
 check:'M4 12l5 5L20 6',lock:'M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3',user:'M5 21a7 7 0 0 1 14 0 M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
 refresh:'M4 10a8 8 0 1 1 1 7 M4 4v6h6',calc:'M5 2h14v20H5z M8 6h8 M9 11h1m4 0h1m-6 4h1m4 0h1m-6 4h1m4 0h1'};
const ico=k=>'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[k]+'"/></svg>';
const btn=(action,label,cl='',icon='',disabled=false)=>'<button type="button" data-do="'+action+'" class="'+cl+'" '+(disabled?'disabled':'')+'>'+(icon?ico(icon):'')+label+'</button>';
let state,contract='A01',page='work',tab='wages',selected=null,waiting=false,timer;
let lastRequest=0,sessionEpoch=0,recoveryLocked=false;
const downloadUrls=new Set();
let evidenceRequest=null;
// Only presentation choices, scoped to this signed-in session and result.
const lastPanels=new Map(), lastWeeks=new Map();
const panelKey=()=>contract+'/'+current()?.id;
function cancelEvidence(){
 evidenceRequest?.abort();evidenceRequest=null;
}
function discardSession(){
 // 로그인 화면 바깥에 남는 확인창과 알림, 내려받기 링크도 함께 비운다.
 cancelEvidence();cancelOffice?.();
 lastPanels.clear();lastWeeks.clear();
 sessionEpoch++;state=null;selected=null;page='work';tab='wages';contract='A01';lastRequest=0;
 const dialog=$('#confirm');
 dialog.returnValue='cancel';
 if(dialog.open)dialog.close('cancel');
 $('#q').textContent='';$('#details').textContent='';
 $('#decision-reason').replaceChildren();$('#decision-reason').disabled=true;$('#decision-field').hidden=true;
 reportFailure=null;clearTimeout(timer);$('#message').hidden=true;$('#message').textContent='';
 for(const url of downloadUrls)URL.revokeObjectURL(url);
 downloadUrls.clear();
}
function clearSession(message=''){
 if(recoveryLocked)return;
 discardSession();
 login();$('#loginerr').textContent=message;
}
function blockRecovery(message){
 recoveryLocked=true;
 discardSession();
 // 서버가 제공한 짧은 안내문만 표시한다. 파일 위치와 내부 검증값은 표시하지 않는다.
 const detail=message.slice('[복구 기준]'.length).trim();
 const reason=/^[가-힣 ·.,]{1,180}$/.test(detail)?detail:'현재 원장과 복구 기준을 대조할 수 없습니다.';
 app.innerHTML=`<main class="gate"><section class="recovery-block" role="alert" aria-labelledby="recovery-title" tabindex="-1">
   ${logo}
   <div class="recovery-warning">${ico('lock')} 복구 기준 대조 보류</div>
   <h1 id="recovery-title">원장 확인이 필요합니다</h1>
   <p class="recovery-reason">${esc(reason)}</p>
   <p>원본과 백업을 그대로 보관하세요. 담당자와 함께 두 계약의 최신 승인판과 마지막 감사 기록을 확인한 뒤 프로그램을 다시 실행하세요.</p>
 </section></main>`;
 $('.recovery-block').focus();
}
function autoLock(){
 if(state && Date.now()-lastRequest>=900000){
  clearSession('15분이 지나 화면을 잠갔습니다. 다시 로그인하세요.');
 }
}
setInterval(autoLock,5000);
document.addEventListener('visibilitychange',autoLock);
const job=()=>state.profiles[contract], historyFor=()=>state.history.filter(r=>r.contract===contract);
const basisReady=j=>j.basis?.ok===true;
// 접수 순서와 작업 중인 원장은 다를 수 있다. 철회·반려 뒤에는 서버가 지정한 승인판을 연다.
const current=()=>historyFor().find(r=>r.id===selected)||historyFor().find(r=>r.latest);
const isEditor=()=>state.role==='editor';
const decisionName=op=>op==='withdraw'?'철회':'반려';
function resolveOp(r,j){
 if(!r?.canResolve||!r.latest||r.revision||r.decision||j.closed)return null;
 return isEditor()?'withdraw':state.role==='approver'?'reject':null;
}
// 검산표를 다시 받을 수 있는 기술 오류에만 적용한다. 결과 구분값은 화면 메모리에만 둔다.
let reportFailure=null;
function dismissReportFailure(){
 if(!reportFailure)return;
 reportFailure=null;
 const el=$('#message.report-error');
 if(!el)return;
 clearTimeout(timer);
 el.hidden=true;el.textContent='';el.className='';
}
function notice(text,bad=false){
 reportFailure=null;
 const el=$('#message');el.textContent=text;el.className=bad?'bad':'';el.hidden=false;clearTimeout(timer);timer=setTimeout(()=>{el.hidden=true;reportFailure=null},bad?8500:3800);
}
// 재접수 경고가 표시되는 동안만 키보드 초점과 경고의 실제 위치를 비교한다.
function checkConflictFocus(){
 const note=$('#message.upload-conflict:not([hidden])');
 if(!note)return;
 requestAnimationFrame(()=>{
   const el=document.activeElement;
   if(note.hidden||!note.classList.contains('upload-conflict')||!el.closest('#reselect'))return;
   const pick=el.closest('.pick'),limit=note.getBoundingClientRect().top-5;
   let box=(pick||el).getBoundingClientRect();
   if(pick&&box.height>limit-5)box=pick.querySelector('em').getBoundingClientRect();
   if(box.bottom>limit)window.scrollBy(0,Math.ceil(box.bottom-limit));
   else if(box.top<5)window.scrollBy(0,Math.floor(box.top-5));
 });
}
window.addEventListener('resize',checkConflictFocus);
let cancelOffice=null;
window.addEventListener('pagehide',()=>cancelOffice?.());
function officePassword(label,creating=false){
 const box=$('#office'),form=box.querySelector('form'),pass=$('#office-pass'),again=$('#office-again');
 const error=$('#office-error'),cancel=$('#office-cancel');
 const reset=()=>{
   pass.value=again.value=error.textContent='';
   pass.removeAttribute('aria-invalid');again.removeAttribute('aria-invalid');
 };
 reset();
 $('#office-title').textContent=creating?'엑셀 파일 암호 설정':label+' 암호 입력';
 $('#office-label').textContent=creating?'새 암호':'파일 암호';
 $('#office-help').textContent=creating
   ?'공백 없이 영문 대문자·소문자, 숫자, 특수문자를 모두 넣어 12~15자로 정하세요. 파일을 다시 열 때 이 암호가 필요합니다.'
   :'엑셀에서 파일을 열 때 쓰는 암호를 입력하세요. 암호는 이번 요청에만 사용합니다.';
 $('#office-accept').textContent=creating?'암호 설정 후 받기':'계속';
 $('#office-repeat').hidden=again.disabled=!creating;again.required=creating;
 return new Promise((resolve,reject)=>{
   const finish=value=>{
     reset();
     form.onsubmit=cancel.onclick=box.oncancel=cancelOffice=null;
     if(box.open)box.close();
     if(value===null)reject(Object.assign(Error('암호 입력을 취소했습니다.'),{officeCancelled:true}));
     else resolve(value);
   };
   const invalid=(field,message)=>{
     field.setAttribute('aria-invalid','true');error.textContent=message;
     field.focus();field.select();
   };
   cancelOffice=()=>finish(null);
   cancel.onclick=cancelOffice;
   box.oncancel=e=>{e.preventDefault();finish(null)};
   form.onsubmit=e=>{
     e.preventDefault();
     const p=pass.value;
     pass.removeAttribute('aria-invalid');again.removeAttribute('aria-invalid');
     if(creating){
       if(!/^[!-~]{12,15}$/.test(p)||!/[A-Z]/.test(p)||!/[a-z]/.test(p)||!/[0-9]/.test(p)||!/[^\da-zA-Z]/.test(p))
         return invalid(pass,'영문 대문자·소문자, 숫자, 특수문자를 조합해 공백 없이 12~15자로 입력하세요.');
       if(p!==again.value)return invalid(again,'암호가 다릅니다. 새 암호를 한 번 더 입력하세요.');
     }else if(!p||Array.from(p).length>255||/[\u0000-\u001f\u007f-\u009f]/.test(p))
       return invalid(pass,'제어 문자 없이 파일 암호를 1~255자로 입력하세요.');
     finish(p);
   };
   box.showModal();pass.focus();
 });
}
// 미리보기와 접수를 각각 처리한다. 기존 요청 객체나 화면 상태에는 암호를 붙이지 않는다.
async function officeBody(op,body,file,currentSession){
 if(file&&op!=='hwpx-form'&&op!=='evidence'){
   const xlsxPassword=await officePassword('',true);
   currentSession();
   return JSON.stringify({...body,xlsxPassword});
 }
 const encrypted=value=>typeof value==='string'&&value.startsWith('0M8R4KGxGu');
 if(op==='correct'&&!encrypted(body.workbook))
   throw Object.assign(Error('암호가 설정된 정정본을 선택하세요. 엑셀에서 수정한 뒤 암호를 유지해 저장하세요.'),{op,status:422});
 let fields=[];
 if(op==='correct')fields=[['workbook','정정본',body.workbook]];
 if(op==='upload'||op==='hwpx-preview'||op==='hwpx-submit'){
   fields=[['attendance','근태표',body.attendance]];
   if(op==='upload')fields.push(['allowance','수당명세서',body.allowance]);
 }
 if(op==='bulk-preview'||op==='bulk-submit')
   fields=body.files.map((data,i)=>[String(i),(i+1)+'번 파일',data]);
 const xlsxPasswords={};
 for(const [key,label,value] of fields){
   if(!encrypted(value))continue;
   xlsxPasswords[key]=await officePassword(label);
   currentSession();
 }
 return JSON.stringify(Object.keys(xlsxPasswords).length?{...body,xlsxPasswords}:body);
}
async function api(op,body,file=false,signal){
 if(recoveryLocked)throw Object.assign(Error('복구 기준을 확인하세요.'),{expired:true});
 const epoch=sessionEpoch;
 const currentSession=()=>{if(sessionEpoch!==epoch||signal?.aborted)throw Object.assign(Error('접속이 종료되었습니다.'),{expired:true})};
 const options={cache:'no-store',credentials:'same-origin',signal};
 if(body){
   const encoded=await officeBody(op,body,file,currentSession);
   currentSession();
   Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':state?.csrf||''},body:encoded});
 }
 let r;
 try{r=await fetch('/api/'+op,options)}finally{delete options.body}
 currentSession();
 if(!r.ok){
   const x=await r.json().catch(()=>({}));currentSession();
   if(r.status===503&&typeof x.error==='string'&&x.error.startsWith('[복구 기준]')){
     blockRecovery(x.error);
     throw Object.assign(Error('복구 기준을 확인하세요.'),{expired:true,op,status:r.status});
   }
   if(r.status===401 && op!=='login')clearSession('접속이 종료되었습니다. 다시 로그인하세요.');
   throw Object.assign(Error(x.error||'서버 연결을 확인하세요.'),{op,status:r.status});
 }
 const data=await (file?r.blob():r.json());
 currentSession();
 if(op==='status'){
   const identity=data.identity;
   // 같은 브라우저의 다른 탭에서 계정이 전환돼도 이전 화면에 새 권한을 붙이지 않는다.
   if(!identity||identity.role!==data.role||!identity.userId||!identity.org||
      (state&&(data.csrf!==state.csrf||identity.userId!==state.identity.userId||identity.org!==state.identity.org||data.role!==state.role))){
     const msg='접속 정보가 바뀌었습니다. 담당 역할을 확인하고 다시 로그인하세요.';
     clearSession(msg);throw Object.assign(Error(msg),{expired:true});
   }
 }
 lastRequest=Date.now();
 return data;
}
const logo='<img src="/sejong.png" alt="세종특별자치시교육청" width="103" height="60">';
function login(){
 document.body.classList.remove('paper-view');
 app.innerHTML=`<main class="gate"><section class="entry"><div class="intro">${logo}
 <h1>교육공무직 <br>급여 검산</h1><p>근태와 수당명세를 맞춰 보고<br>보험 고지액과의 차이를 확인합니다.</p>
 <svg class="ill" viewBox="0 0 350 172" aria-hidden="true">
 <path d="M0 154H350" stroke="#abc5dc" fill="none"/>
 <path d="M41 154V76h54V37l60-24 61 24v39h52v78" fill="#d4e6f5" stroke="#80abcf" stroke-width="2"/>
 <path d="M94 154V43h122v111M154 11V0h29v11h-29" fill="#f9fcff" stroke="#6097bd" stroke-width="2.5"/>
 <path d="M108 54h95M108 80h95M108 106h95M108 132h95M50 92h33m-33 19h33m-33 19h33" stroke="#a7c9e1" stroke-width="8" stroke-dasharray="11 9"/>
 <path d="M138 154v-30h32v30" fill="#6d9abb"/>
 <rect x="201" y="38" width="95" height="116" rx="7" fill="#0b5995"/>
 <rect x="211" y="47" width="75" height="96" rx="3" fill="white"/>
 <path d="M224 69h48M224 87h48M224 105h26" stroke="#96bcd9" stroke-width="5"/>
 <circle cx="284" cy="124" r="30" fill="#00786d"/><path d="M270 124l10 10 19-21" stroke="white" fill="none" stroke-width="5" stroke-linecap="round"/>
 <path d="M5 154c0-23 16-34 28-24 5-23 32-13 32 5 16-2 19 8 19 19" fill="#75c1b3"/></svg>
 <div class="small">세종특별자치시교육청 · 업무 시범판</div></div>
 <form id="login"><h2>담당자 로그인</h2><p>실행 창에서 담당 역할에 맞는 코드를 확인하세요.</p>
 <fieldset><legend>담당 역할</legend><div class="switch"><label><input type="radio" name="role" value="editor" checked>입력 담당자</label><label><input type="radio" name="role" value="approver">승인 담당자</label></div></fieldset>
 <label for="pin">접속 코드</label><input type="password" inputmode="numeric" autocomplete="off" maxlength="8" pattern="[0-9]{8}" placeholder="숫자 8자리" required id="pin">
 <button class="solid">로그인 ${ico('arrow')}</button><p class="sub">${ico('lock')} 15분 동안 활동이 없으면 자동으로 잠깁니다</p>
 <div id="loginerr" role="alert"></div></form></section></main>`;
 $('#login').onsubmit=e=>{e.preventDefault();run(async()=>{
   const input=$('#pin'),pin=input.value;input.value='';
   await api('login',{role:$('input[name=role]:checked').value,pin});selected=null;page='work';tab='wages';await reload();
 })};
}
// 검산표를 기다리며 Tab으로 이동한 직후에만 회전으로 밀려난 버튼을 보이게 한다.
function watchReportKeys(){
 const controller=new AbortController();
 const options={signal:controller.signal,capture:true,passive:true};
 const stop=()=>controller.abort();
 let tabbed=false;
 for(const type of ['pointerdown','touchstart','wheel'])window.addEventListener(type,stop,options);
 window.addEventListener('keydown',event=>{
   if(event.key==='Tab')tabbed=true;
   else if(event.key!=='Shift')stop();
 },options);
 window.addEventListener('resize',()=>{
   const button=document.activeElement;
   if(!tabbed||!button?.matches('.report button:focus-visible'))return;
   const rect=button.getBoundingClientRect();
   if(rect.top<5||rect.bottom>document.documentElement.clientHeight-5)
     button.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
 },options);
 return stop;
}
async function run(fn,submission='',reportDownload=false){
 if(waiting||recoveryLocked)return;waiting=true;app.setAttribute('aria-busy','true');
 // 처리 중에 바뀐 직종이나 파일을 다음 읽기에 섞지 않는다.
 // 누락 파일은 기존 오류 처리에서 해당 입력에 초점을 줄 수 있도록 남긴다.
 const replacing=submission==='replace'||submission==='sample';
 const inputs=replacing?[...app.querySelectorAll('input[type=file],#reason')]:
   submission==='upload'?[$('#attendance'),$('#allowance')]:submission==='correct'?[$('#workbook'),$('#reason')]:[];
 const locked=submission?[$('#contract'),...inputs].filter(el=>el&&!el.disabled&&(replacing||el.type!=='file'||el.files.length)):[];
 let fileIssue=null;
 locked.forEach(el=>el.disabled=true);
 const source=reportDownload?panelKey():null;
 if(reportDownload)dismissReportFailure();
 const stopKeys=reportDownload?watchReportKeys():null;
 try{await fn()}catch(ex){if(recoveryLocked||ex.expired||ex.officeCancelled)return;const msg=ex instanceof TypeError?'실행 창과 서버 연결을 확인하세요.':ex.message;
 if($('#loginerr'))$('#loginerr').textContent=msg;
 else if(submission==='upload'&&ex.missingInput)fileIssue={el:ex.missingInput,text:msg};
 else if(submission==='upload'&&ex.op==='upload'&&ex.status===422&&$('#allowance')){
   const payAmount=msg==='지급항목의 가상 금액 범위를 확인하세요.';
   const guidance=payAmount
     ?' 명세서의 명세액·기지급액에 빈칸이나 잘못된 숫자가 있는지 확인하세요.'
     :' 두 파일을 ‘양식 받기’의 서식과 대조하세요.';
   fileIssue={el:$('#allowance'),text:msg+guidance,pair:!payAmount,payAmount};
 }
 else if($('#edit-feedback')&&['correct','edit'].includes(ex.op)){
   const panel=$('#edit-feedback');
   panel.querySelector('p').textContent=msg;
   panel.querySelector('button').hidden=![409,412].includes(ex.status);
   panel.hidden=false;
   panel.focus();
 }else{
   notice(msg,true);
   // 오류 문구와 유지 시간은 그대로 두고 검산표 실패 안내만 초점을 피한다.
   if(reportDownload){
     // 권한·업무 거절과 복구 경고에는 기존 표시 기준을 유지한다.
     if(ex instanceof TypeError||(ex.op==='report'&&ex.status>=500))reportFailure=source;
     $('#message').classList.add('report-error');
     placeDownloadNotice();
   }
   if(submission==='upload'&&ex.op==='upload'&&ex.status===409&&$('#reselect')){
     $('#message').classList.add('upload-conflict');
     checkConflictFocus();
   }
 }}
 finally{
   stopKeys?.();
   locked.forEach(el=>{if(el.isConnected)el.disabled=false});
   waiting=false;app.removeAttribute('aria-busy');
   if(fileIssue?.el.isConnected){
     fileHelp(fileIssue.el,fileIssue.text,true,fileIssue.pair);
     if(fileIssue.payAmount)($('#reselect-status')||$('#next-action')).textContent='수당명세서의 지급항목 금액을 확인하세요.';
   }
 }
}
async function reload(){state=await api('status');render()}
function render(){
 if(reportFailure&&(page!=='work'||panelKey()!==reportFailure))dismissReportFailure();
 cancelEvidence();
 const intakePage=page==='bulk'||page==='hwpx';
 document.body.classList.toggle('paper-view',page==='work');
 const section=intakePage?'work':page;
 app.innerHTML=`<header><div class="bar"><div class="identity">${logo}<strong>급여 검산</strong><span class="tag">오프라인 시범판</span></div>
 <nav aria-label="주요 메뉴">${[['work','월별 검산'],['school','학교 집계'],['history','처리 이력'],['leave','근태 사례'],['basis','산정 기준'],['security','보안 점검']].map(([k,l])=>btn('nav-'+k,l,k===section?'on':'',({work:'calc',school:'school',history:'clock',leave:'calendar',basis:'sheet',security:'shield'})[k])).join('')}</nav>
 <div class="staff">${ico('user')}<div class="session-owner">${isEditor()?'입력':'승인'} 담당자
 <span class="session-id">${esc(state.identity.org)} · ${esc(state.identity.userId)}</span></div>${btn('logout','로그아웃','link')}</div></div></header>
 <main class="desk"><div class="title"><h1>${{work:'2026년 12월 급여 검산표',bulk:'엑셀 일괄 접수',hwpx:'한글 명세서',school:'학교 집계',history:'처리 이력',leave:'근태 사례',basis:'산정 기준',security:'보안 점검'}[page]}</h1>

 <div class="tools">${!['security','work'].includes(page)?'<span class="period">'+ico('calendar')+'2026년 12월</span>':''}
 ${!intakePage&&!['school','security'].includes(page)?'<label class="job-label" for="contract">검산 대상</label><select id="contract" aria-label="검산 대상 직종">'+Object.entries(state.profiles).map(([c,j])=>'<option value="'+esc(c)+'" '+(c===contract?'selected':'')+'>'+esc(j.label)+' · '+esc(c)+'</option>').join('')+'</select>':''}
 ${intakePage?'<button type="button" id="'+page+'-back" data-do="'+page+'-back" class="quiet">월별 검산으로</button>':btn('refresh','새로고침','quiet','refresh')}</div></div>
 ${page==='work'?workContext():''}

 ${page==='work'?workspace():page==='bulk'?bulkView():page==='hwpx'?hwpxView():page==='school'?schoolView()+closingView():page==='history'?logbook():page==='basis'?basisView():page==='leave'?leaveView():security()}
 <footer><span>세종특별자치시교육청 · 교육공무직 급여 검산</span><span>S01 가상 학교 &nbsp; / &nbsp; 단일 PC 시범판 · UI P80</span></footer></main>`;
 $('nav button.on')?.setAttribute('aria-current','page');
 if($('#contract'))$('#contract').onchange=e=>{
   const next=e.target.value;
   e.target.value=contract;
   if(waiting||next===contract||!state.profiles[next])return;
   checkSelection(e.target,'직종 변경',state.profiles[next].label+'('+next+')로 바꿀까요?',()=>{
     contract=next;selected=null;tab=lastPanels.get(panelKey())||'wages';render();focusInView($('#contract'))
   });
 };
 // 바로가기는 기존 접수 화면이 제공될 때에만 추가한다.
 if($('.reload')&&$('.input-options')){
   $('.input-options').insertAdjacentHTML('afterbegin',btn('choose-files','자료 다시 선택','quiet'));
   $('[data-do=choose-files]').setAttribute('aria-controls','reselect');
   $('#reselect').addEventListener('focusin',checkConflictFocus);
   $('#reselect').addEventListener('change',checkConflictFocus);
 }
 if($('#reason'))$('#reason').onchange=()=>{$('#edit-feedback').hidden=true};
 if(page==='bulk')initBulk();
 if(page==='hwpx')initHwpx();
 else document.querySelectorAll('.pick input[type=file]:not([multiple])').forEach(el=>{
   const wrap=el.closest('.pick'),caption=wrap.querySelector('.pickname');
   el.onchange=()=>{
     if(el.id==='workbook')$('#edit-feedback').hidden=true;
     const file=el.files[0],source=el.closest('.source-line');
     let problem='';
     if(source)clearFileHelp();
     if(file&&(!/\.xlsx$/i.test(file.name)||file.size>2097152)){
       el.value='';
       if(source)problem=(!/\.xlsx$/i.test(file.name)?'확장자가 다릅니다.':'파일이 2MB를 넘습니다.')+' 2MB 이하의 .xlsx 파일을 선택하세요.';
       else notice('2MB 이하의 .xlsx 파일을 선택하세요.',true);
     }
     caption.textContent=el.files[0]?.name||(wrap.closest('.source-line')?'선택한 파일 없음':'클릭하거나 파일을 끌어 놓으세요');
     caption.title=el.files[0]?.name||'';
     wrap.querySelector('em').textContent=el.files[0]?'다시 선택':'파일 선택';
     if(wrap.closest('.source-line,.amend')){
       el.setAttribute('aria-label',wrap.querySelector('b').textContent+' '+wrap.querySelector('em').textContent);
     }
     wrap.classList.toggle('chosen',!!el.files[0]);
     const hint=$('#reselect-status')||$('#next-action');
     if(hint&&$('#attendance')&&$('#allowance')){
       const intake=el.closest('.intake');
       if(intake){
         if(el.files.length){
           intake.dataset.sequence=String(Number(intake.dataset.sequence||0)+1);
           el.dataset.pick=intake.dataset.sequence;
         }else delete el.dataset.pick;
         showPair();
       }
       const a=$('#attendance').files.length,b=$('#allowance').files.length;
       hint.textContent=a&&b?'두 파일을 선택했습니다. 검산 시작을 누르세요.':
         a?'수당명세서를 선택하세요.':b?'근태표를 선택하세요.':'같은 직종과 귀속월의 근태표와 수당명세서를 선택하세요.';
       if(problem)fileHelp(el,problem,true);
       else if(source&&a&&b&&el===document.activeElement){
         // 두 파일이 모두 채워진 뒤 긴 이름 때문에 가려진 조작부만 다시 보인다.
         const bounds=wrap.getBoundingClientRect();
         if(bounds.top<6||bounds.bottom>innerHeight-6){
           const target=bounds.height<=innerHeight-12?wrap:wrap.querySelector('em');
           target.scrollIntoView({block:'center',inline:'nearest'});
         }
       }
       else if(source&&a!==b)fileHelp(a?$('#allowance'):$('#attendance'),a?'수당명세서(.xlsx, 2MB 이하)를 선택하세요.':'근태표(.xlsx, 2MB 이하)를 선택하세요.');
     }
   };
   el.ondragover=()=>wrap.classList.add('dragging');
   el.ondragleave=el.ondrop=()=>wrap.classList.remove('dragging');
 });
 if($('#settlement-output'))void readSettlement('settlement');
 if($('#weekly-output'))void readWeekly('weekly');
 if($('#leave-output'))void readLeave('leave');
}
const picker=(key,title,extension='.xlsx')=>`<label class="pick"><span class="fileicon">${ico(key.endsWith('attendance')?'calendar':'sheet')}</span><span class="picktext"><b>${title}</b><span class="pickname">클릭하거나 파일을 끌어 놓으세요</span></span><em>파일 선택</em><input type="file" id="${key}" accept="${extension}" aria-label="${title} 파일 선택"></label>`;
function status(r){
 if(r.decision)return '<span class="flag decided">정정안 '+decisionName(r.decision.op)+'</span>';
 if(r.revision)return '<span class="flag ok">승인 '+r.revision+'판</span>';
 if(r.legacyPending)return '<span class="flag wait">재접수 필요</span>';
 if(!r.latest)return '<span class="flag">이전 검산</span>';
 if(!r.current)return '<span class="flag wait">규칙 변경</span>';
 if(!basisReady(job()))return '<span class="flag wait">산정 기준 확인 필요</span>';
 return r.result.issues.length?'<span class="flag wait">보류 '+r.result.issues.length+'건</span>':'<span class="flag ok">검토 대기</span>'
}
// 선택 순번은 현재 화면에만 둔다. 파일명·경로·내용이나 수정 시각으로 일치 여부를 판단하지 않는다.
function pickOrder(){
 const order=id=>$(id)?.files.length?$(id).dataset.pick:'';
 return {a:order('#attendance'),b:order('#allowance')};
}
function showPair(){
 const intake=$('#reselect .intake'),title=$('#result-title'),r=current();
 if(!intake||!title||!r?.latest||!isEditor())return;
 const {a,b}=pickOrder(),pending=!!(a||b),data=intake.dataset;
 const format=(x,y)=>'근태표 '+(x?x+'번':'미선택')+' · 명세서 '+(y?y+'번':'미선택');
 const applied=data.appliedA&&data.appliedB?format(data.appliedA,data.appliedB):'검산 #'+r.id+' · 선택 순번 없음';
 let panel=$('#pair-state');
 if(!panel){
   panel=document.createElement('div');panel.id='pair-state';
   panel.setAttribute('role','status');panel.setAttribute('aria-atomic','true');
   title.closest('.row').after(panel);
 }
 panel.hidden=!pending&&!data.rechecked;
 panel.replaceChildren();
 title.setAttribute('aria-describedby','result-id next-action'+(panel.hidden?'':' pair-state'));
 const row=(label,value)=>{
   const line=document.createElement('div'),name=document.createElement('b'),text=document.createElement('span');
   name.textContent=label;text.textContent=value;line.append(name,text);panel.append(line);
 };
 if(!panel.hidden)row('마지막 검산에 적용',applied);
 if(pending)row('현재 선택 · 미반영',format(a,b));
 const guide=$('#pair-guide');
 guide.hidden=!pending;
 guide.textContent=pending?(data.appliedA?'검산 #'+r.id+'에 적용한 자료 · ':'')+applied+'\n번호는 이 화면에서 선택을 바꾼 순서입니다. 파일 내용은 비교하지 않습니다.':'';
 for(const [id,number] of [['#attendance',a],['#allowance',b]]){
   const line=$(id).closest('.pick'),label=line.querySelector('b');
   label.querySelector('small')?.remove();
   $(id).setAttribute('aria-label',label.textContent+' '+line.querySelector('em').textContent);
   if(number){
     const mark=document.createElement('small');mark.textContent=' · 선택 '+number+'번';label.append(mark);
   }
   describeFile($(id));
 }
 const summary=$('#reselect summary');
 summary.textContent='검산 자료 다시 선택'+(pending?' · 현재 선택 미반영':'');
 showWeekSource();
}
function showWeekSource(){
 const pending=!!$('#reselect input[data-pick]');
 for(const week of app.querySelectorAll('.weekly-source')){
   week.hidden=!pending;
   week.textContent=pending?'검산 #'+current().id+' 기준 · 현재 선택 미반영':'';
 }
 const title=$('#week-caption'),record=$('#week-record');
 if(!title||!record)return;
 // 같은 주를 여러 검산에서 대조할 때만 구분한다. 미반영 안내가 우선한다.
 const r=current();
 const multiple=!!r&&historyFor().length>1;
 const label=multiple?(r.latest?'최신':'이전'):'';
 record.hidden=pending||!multiple;
 record.textContent=record.hidden?'':label+' 검산 #'+r.id;
 const source=pending?'week-applied':multiple?'week-record':'';
 const selected=$('.weekly-week[aria-pressed=true]');
 for(const item of [title,...app.querySelectorAll('.weekly-week')]){
   if(source&&(item===title||item===selected))item.setAttribute('aria-describedby',source);
   else item.removeAttribute('aria-describedby');
 }
 const marker=selected?.querySelector('.week-id');
 if(marker)marker.textContent=multiple?' · '+label+' #'+r.id:'';
}
function describeFile(el){
 const ids=[];
 if(el.dataset.pick&&$('#pair-guide'))ids.push('pair-guide');
 if(el.dataset.help)ids.push(el.dataset.help);
 if(ids.length)el.setAttribute('aria-describedby',ids.join(' '));
 else el.removeAttribute('aria-describedby');
}
function clearFileHelp(){
 app.querySelectorAll('.intake .file-help').forEach(note=>{note.hidden=true;note.textContent=''});
 app.querySelectorAll('.source-line input[data-help]').forEach(el=>{
   delete el.dataset.help;el.removeAttribute('aria-invalid');describeFile(el);
 });
}
function fileHelp(el,text,error=false,pair=false){
 clearFileHelp();
 const line=el.closest('.source-line'),note=line.querySelector('.file-help');
 note.classList.toggle('invalid',error);
 note.hidden=false;note.textContent=text;
 // 서식 판독 실패 응답은 어느 파일 때문인지 특정하지 않는다.
 for(const field of pair?[$('#attendance'),$('#allowance')]:[el]){
   field.dataset.help=note.id;
   if(error&&!pair)field.setAttribute('aria-invalid','true');
   describeFile(field);
 }
 if(pair)($('#reselect-status')||$('#next-action')).textContent='근태표와 수당명세서의 서식을 확인하세요.';
 if(error)(pair?note:el).focus({preventScroll:true});
 const bounds=line.getBoundingClientRect();
 if(bounds.top<6||bounds.bottom>innerHeight-6){
   if(bounds.height<=innerHeight-12)line.scrollIntoView({block:error?'center':'nearest',inline:'nearest'});
   else note.scrollIntoView({block:'end',inline:'nearest'});
 }
}
function intake(){
 const line=(id,label)=>`<div class="source-line">
  ${picker(id,label).replace('클릭하거나 파일을 끌어 놓으세요','선택한 파일 없음')}
  <button class="link form-copy" type="button" data-do="${id}" aria-label="${label} 양식 받기">양식 받기</button>
  <p class="file-help" id="${id}-help" role="status" tabindex="-1" hidden></p></div>`;
 return `<div class="intake">
  <div class="row"><h2>검산 자료</h2><span class="stamp">엑셀 .xlsx · 파일당 2MB</span></div>
  <div class="upload-list">${line('attendance','근태표')}${line('allowance','수당명세서')}</div>
  <div class="row upload-actions">${btn('sample','예제로 검산','link')}${btn('upload','검산 시작','solid')}</div>
 </div>`;
}
function hwpxView(){
 return `<section class="pane bulk hwpx" aria-label="한글 수당명세서 접수">
 <div class="bulk-choose">
   <h2><span>1</span> 근태표와 명세서 선택</h2>
   <p>처음 접수하는 계약의 엑셀 근태표와 한글 수당명세서를 함께 검산합니다.</p>
   <div class="hwpx-download">
     <b>양식 받기</b>
     <button type="button" id="hwpx-attendance-form" class="link">${ico('down')} 엑셀 근태표</button>
     <button type="button" id="hwpx-form" class="link">${ico('down')} 한글 수당명세서</button>
   </div>
   <div class="upload-list">${picker('hwpx-attendance','근태표 · XLSX')}${picker('hwpx-allowance','수당명세서 · HWPX','.hwpx')}</div>
   <p class="note">위에서 받은 양식을 사용하세요. 파일당 최대 2MiB입니다.</p>
   <button type="button" id="hwpx-preview" class="quiet" disabled>${ico('calc')} 검산 미리보기</button>
 </div>
 <div class="bulk-review">
   <h2><span>2</span> 검산 결과 확인</h2>
   <div class="hwpx-job"><strong>${esc(job().label)} <span class="flag">${esc(contract)}</span></strong> 2026년 12월</div>
   <div id="hwpx-result" aria-live="polite" tabindex="-1"></div>
   <p class="note">접수하면 검산 결과가 원장에 저장됩니다. 승인 담당자가 검토한 뒤 학교 집계에 반영합니다.</p>
   <button type="button" id="hwpx-submit" class="solid" disabled>${ico('check')} 한글 명세서 접수</button>
 </div></section>`;
}
function initHwpx(){
 const code=contract,label=job().label;
 const inputs=[$('#hwpx-attendance'),$('#hwpx-allowance')];
 const preview=$('#hwpx-preview'),submit=$('#hwpx-submit'),out=$('#hwpx-result');
 const currentScreen=()=>out.isConnected&&state?.role==='editor'&&contract===code;
 let draft=null,generation=0;
 function errors(issues){
   return '<div class="alert hwpx-errors"><b>확인할 항목 '+issues.length+'건</b><ul>'+
     issues.map(issue=>'<li>'+esc(issue)+'</li>').join('')+'</ul></div>';
 }
 function download(button,op,filename){
   $(button).onclick=()=>run(async()=>{
     const data=await api(op,{contract:code},true);
     if(!currentScreen())return;
     saveWorkbook(data,code+'_'+filename);
     notice(label+' 양식을 내려받았습니다.');
   });
 }
 download('#hwpx-form','hwpx-form','가상수당명세서_2026-12.hwpx');
 download('#hwpx-attendance-form','attendance','가상근태표_2026-12.xlsx');
 function choose(){
   ++generation;draft=null;submit.disabled=true;
   const issues=[];
   for(const el of inputs){
     const wrap=el.closest('.pick'),caption=wrap.querySelector('.pickname'),file=el.files[0];
     const valid=file&&file.name.toLowerCase().endsWith(el.accept)&&file.size>0&&file.size<=2097152;
     if(file&&!valid)issues.push(wrap.querySelector('b').textContent+'에 2MiB 이하의 내용이 있는 '+el.accept+' 파일을 선택하세요.');
     wrap.classList.toggle('chosen',!!valid);
     caption.textContent=file?.name||'클릭하거나 파일을 끌어 놓으세요';
     caption.title=file?.name||'';
     wrap.querySelector('em').textContent=file?'다시 선택':'파일 선택';
   }
   preview.disabled=!!issues.length||inputs.some(el=>!el.files[0]);
   out.innerHTML=issues.length?errors(issues):'<p class="bulk-guide">'+
     (preview.disabled?'두 파일을 선택하면 수당과 보험 고지 금액을 대조할 수 있습니다.':'검산 미리보기를 눌러 계약과 산정액을 확인하세요.')+'</p>';
 }
 for(const el of inputs){
   const wrap=el.closest('.pick');
   el.onchange=choose;
   el.ondragover=()=>wrap.classList.add('dragging');
   el.ondragleave=el.ondrop=()=>wrap.classList.remove('dragging');
 }
 choose();
 async function readPair(){
   const [attendance,allowance]=await Promise.all(inputs.map(el=>fileBase64(el.files[0])));
   return {contract:code,attendance,allowance};
 }
 function show(view){
   const issues=Array.isArray(view?.issues)?view.issues:[];
   if(view?.contract!==code||view.job!==label||view.month!=='2026-12'||
      ![view.items,view.notices,view.total,view.employee,view.employer].every(n=>Number.isSafeInteger(n)&&n>=0)||
      !view.items||!view.notices||!Array.isArray(view.issues)||
      (!issues.length&&(view.ok!==true||!/^[a-f0-9]{64}$/.test(view.snapshot)))){
     out.innerHTML=errors(issues.length?issues:['계약과 검산 결과를 확인할 수 없습니다. 양식을 다시 확인하세요.']);
     return;
   }
   out.innerHTML='<div class="hwpx-summary"><p>지급 명세 '+view.items+'행 · 보험 고지 '+view.notices+'행</p>'+
     '<dl>'+[['공제 전 합계',view.total],['본인 보험료 추정',view.employee],['기관 부담 추정',view.employer]].map(
       ([title,value])=>'<div><dt>'+title+'</dt><dd>'+won(value)+'원</dd></div>').join('')+'</dl></div>'+
     (issues.length?errors(issues):'<p class="bulk-count">명세와 보험 고지액이 검산 결과와 일치합니다.</p>');
   if(!issues.length){
     draft={snapshot:view.snapshot,total:view.total,request:crypto.randomUUID().replaceAll('-','')};
     submit.disabled=false;
   }
 }
 preview.onclick=()=>run(async()=>{
   if(preview.disabled)return;
   const seq=generation;
   draft=null;submit.disabled=true;
   out.textContent='두 양식의 계약과 금액을 대조하고 있습니다…';
   try{
     const pair=await readPair();
     if(seq!==generation||!currentScreen())return;
     const view=await api('hwpx-preview',pair);
     if(seq!==generation||!currentScreen())return;
     show(view);
   }catch(ex){
     if(seq!==generation||!currentScreen())return;
     if(ex.officeCancelled){out.textContent='미리보기를 취소했습니다.';preview.focus();return}
     out.innerHTML=errors([ex.status?ex.message:'파일과 실행 창을 확인한 뒤 다시 시도하세요.']);
   }
   out.focus();
 });
 submit.onclick=()=>run(async()=>{
   const ready=draft;
   if(!ready||submit.disabled)return;
   if(!await confirmTask('한글 명세서를 접수할까요?',label+' · '+code+' · 2026년 12월\n공제 전 합계 '+won(ready.total)+'원을 검토 대기로 저장합니다.'))return;
   if(ready!==draft||!currentScreen())return;
   for(const el of inputs)el.disabled=true;
   preview.disabled=submit.disabled=true;
   let receipt;
   try{
     const pair=await readPair();
     if(ready!==draft||!currentScreen())return;
     receipt=await api('hwpx-submit',{...pair,snapshot:ready.snapshot,request:ready.request});
   }catch(ex){
     if(!currentScreen())return;
     for(const el of inputs)el.disabled=false;
     preview.disabled=false;
     if(ex.officeCancelled){submit.disabled=false;submit.focus();return}
     if(ex.status){draft=null;out.innerHTML=errors([ex.message])}
     else{submit.disabled=false;out.innerHTML=errors(['접수 결과를 받지 못했습니다. 실행 창을 확인한 뒤 같은 파일로 다시 접수하세요.'])}
     out.focus();return;
   }
   if(!currentScreen())return;
   draft=null;
   out.textContent='접수했습니다. 처리 이력에서 결과를 확인할 수 있습니다.';
   const fresh=await api('status');
   if(!currentScreen())return;
   state=fresh;selected=receipt.id;page='work';tab='wages';render();window.scrollTo(0,0);
   notice(label+' 검산 결과를 저장했습니다. 승인 담당자의 검토를 기다립니다.');
 });
}
function bulkView(){
 return `<section class="pane bulk" aria-label="새 계약의 근태표와 수당명세서 접수">
 <div class="bulk-choose">
   <h2><span>1</span> 엑셀 선택</h2>
   <p>처음 접수하는 계약마다 근태표와 수당명세서를 한 장씩 선택하세요. 파일 순서는 상관없습니다.</p>
   <label class="pick"><span class="fileicon">${ico('up')}</span>
     <span class="picktext"><b>파일 2개 또는 4개</b><span class="pickname">한 번에 두 계약까지</span></span>
     <em>파일 선택</em><input type="file" id="bulk-files" multiple accept=".xlsx" aria-label="일괄 접수 파일 선택">
   </label>
   <p class="note">.xlsx · 파일당 2MiB, 합계 4MiB 이하</p>
   <ol id="bulk-list" aria-label="선택 파일"></ol>
   <label class="bulk-add" hidden>${ico('up')} 다른 폴더에서 추가<input type="file" id="bulk-add-files" multiple accept=".xlsx" aria-label="다른 폴더에서 파일 추가"></label>
   <button type="button" id="bulk-preview" class="quiet" disabled>${ico('sheet')} 계약별 짝 확인</button>
 </div>
 <div class="bulk-review">
   <h2><span>2</span> 계약별 미리보기</h2>
   <div id="bulk-result" aria-live="polite" tabindex="-1"></div>
   <p class="note">모든 파일의 짝이 맞아야 함께 저장됩니다. 접수 후 승인 담당자가 계약별로 검토합니다.</p>
   <button type="button" id="bulk-submit" class="solid" disabled>${ico('check')} 일괄 접수</button>
 </div></section>`;
}
function bulkComplete(view,count){
 if(view?.ok!==true||view.errors?.length!==0||!/^[a-f0-9]{64}$/.test(view.snapshot)||
    view.files?.length!==count||view.pairs?.length*2!==count)return false;
 const used=new Set(),codes=new Set();
 for(const pair of view.pairs){
   if(codes.has(pair.contract)||!basisReady(state.profiles[pair.contract]||{}))return false;
   codes.add(pair.contract);
   for(const [index,kind] of [[pair.attendance,'ATTENDANCE'],[pair.allowance,'ALLOWANCE']]){
     const f=view.files[index-1];
     if(!Number.isInteger(index)||used.has(index)||f?.index!==index||f.contract!==pair.contract||
       f.kind!==kind||f.org!=='S01'||f.month!=='2026-12')return false;
     used.add(index);
   }
 }
 return true;
}
function initBulk(){
 // 선택한 File과 확인값은 이 화면을 벗어나면 함께 폐기한다.
 const input=$('#bulk-files'),add=$('#bulk-add-files'),pick=input.closest('.pick');
 const preview=$('#bulk-preview'),submit=$('#bulk-submit'),out=$('#bulk-result');
 let files=[],draft=null;
 function errors(items){
   out.innerHTML='<div class="alert bulk-errors"><b>확인할 항목 '+items.length+'건</b><ul>'+
    items.map(e=>'<li>'+esc([e.index?e.index+'번':'',e.contract,e.message].filter(Boolean).join(' · '))+'</li>').join('')+'</ul></div>';
 }
 function choose(next){
   draft=null;submit.disabled=true;preview.disabled=true;
   const n=next.length,issues=[];
   files=n>4?[]:next;
   if(n>4||n%2)issues.push({message:'파일 '+n+'개를 선택했습니다. 한 계약은 2개, 두 계약은 4개로 맞춰 주세요.'});
   files.forEach((f,i)=>{
     if(!/\.xlsx$/i.test(f.name)||!f.size||f.size>2097152)issues.push({index:i+1,message:'내용이 있는 2MiB 이하의 .xlsx 파일을 선택하세요.'});
   });
   if(files.reduce((sum,f)=>sum+f.size,0)>4194304)issues.push({message:'선택 파일의 합계가 4MiB를 넘습니다. 계약별로 나누어 접수하세요.'});
   pick.classList.toggle('chosen',!!files.length&&!issues.length);
   pick.querySelector('em').textContent=files.length?'다시 선택':'파일 선택';
   pick.querySelector('.pickname').textContent=files.length?n+'개 선택됨':'한 번에 두 계약까지';
   add.parentElement.hidden=!files.length||n>=4;
   $('#bulk-list').innerHTML=files.map(f=>'<li><bdi>'+esc(f.name)+'</bdi></li>').join('');
   if(issues.length){errors(issues);return}
   preview.disabled=!n;
   out.innerHTML='<p class="bulk-guide">'+(n?'계약별 짝 확인을 누르면 파일 안의 계약 ID와 서식 종류를 대조합니다.':'파일을 선택하면 같은 계약의 근태표와 수당명세서를 찾아 줍니다.')+'</p>';
 }
 function showPairs(pairs){
   const line=(label,i)=>'<div><span>'+label+'</span><bdi>'+esc(i)+'번 · '+esc(files[i-1].name)+'</bdi></div>';
   out.innerHTML='<p class="bulk-count">'+pairs.length+'개 계약 · 파일 '+files.length+'개 확인</p>'+
    pairs.map(p=>'<div class="bulk-pair"><b>'+esc(p.job)+' <span class="flag ok">'+esc(p.contract)+'</span></b>'+
     line('근태표',p.attendance)+line('수당명세서',p.allowance)+'</div>').join('');
 }
 input.onchange=()=>{choose(Array.from(input.files));input.value=''};
 add.onchange=()=>{choose(files.concat(Array.from(add.files)));add.value=''};
 pick.ondragover=()=>pick.classList.add('dragging');
 pick.ondragleave=pick.ondrop=()=>pick.classList.remove('dragging');
 choose([]);
 preview.onclick=()=>run(async()=>{
   if(preview.disabled)return;
   const selectedFiles=files;
   draft=null;submit.disabled=true;
   out.textContent='서식과 계약별 원장을 대조하고 있습니다…';
   try{
     const data=await Promise.all(selectedFiles.map(fileBase64));
     if(files!==selectedFiles||!out.isConnected)return;
     const view=await api('bulk-preview',{files:data});
     if(files!==selectedFiles||!out.isConnected)return;
     if(view.errors?.length)errors(view.errors);
     else if(!bulkComplete(view,files.length))errors([{message:'모든 계약의 짝을 확인할 수 없습니다. 파일과 산정 기준을 확인하세요.'}]);
     else{
       showPairs(view.pairs);
       draft={pairs:view.pairs,snapshot:view.snapshot,request:crypto.randomUUID().replaceAll('-','')};
       submit.disabled=false;
     }
   }catch(ex){
     if(files!==selectedFiles||!out.isConnected)return;
     if(ex.officeCancelled){out.textContent='계약별 짝 확인을 취소했습니다.';preview.focus();return}
     errors([{message:ex.status?ex.message:'파일과 실행 창을 확인한 뒤 다시 시도하세요.'}]);
   }
   out.focus();
 });
 submit.onclick=()=>run(async()=>{
   const ready=draft;
   if(!ready||submit.disabled)return;
   const names=ready.pairs.map(p=>p.job+' · '+p.contract).join('\n');
   if(!await confirmTask(ready.pairs.length+'개 계약을 함께 접수할까요?',names+'\n\n검산 결과를 저장하고 학교 집계에서 미결 건으로 표시합니다.'))return;
   if(ready!==draft||!out.isConnected)return;
   input.disabled=add.disabled=submit.disabled=true;
   try{
     const data=await Promise.all(files.map(fileBase64));
     if(ready!==draft||!out.isConnected)return;
     await api('bulk-submit',{files:data,snapshot:ready.snapshot,request:ready.request});
   }catch(ex){
     if(!out.isConnected)return;
     input.disabled=add.disabled=false;
     if(ex.officeCancelled){submit.disabled=false;submit.focus();return}
     if(ex.status){draft=null;errors([{message:ex.message+' 파일과 원장을 다시 확인하세요.'}])}
     else{submit.disabled=false;errors([{message:'접수 결과를 받지 못했습니다. 실행 창과 파일을 확인한 뒤 일괄 접수를 다시 눌러 주세요.'}])}
     out.focus();return;
   }
   if(!out.isConnected)return;
   draft=null;preview.disabled=true;
   out.textContent='접수 완료 · 학교 집계에서 미결 건을 확인하세요.';
   const fresh=await api('status');
   if(!out.isConnected)return;
   state=fresh;page='school';selected=null;tab='wages';render();window.scrollTo(0,0);
   $('[data-do=nav-school]').focus({preventScroll:true});
   notice(ready.pairs.length+'개 계약을 접수했습니다. 계약별 승인을 기다립니다.');
 });
}
function preview(){
 const j=job(),p=j.preview;
 return `<details class="preview"><summary><span>월 고정액 내역</span><b>${won(p.monthly)}원</b></summary>
 <p>월급제 Ⅱ유형 · ${esc(j.label)} · 2025년 임금협약 및 세종 학교 기준</p>
 <div class="fixed">${p.fixed.map(it=>'<div><span>'+esc(it.label)+'</span><strong>'+won(it.amount)+'원</strong></div>').join('')}</div>
 </details><p class="fixed-note">상여금과 근무시간에 따른 수당은 검산할 때 별도로 더합니다.</p>`;
}
const editReasons=['시간 정정','명세 보완','시간과 명세 정정','보험 고지 정정','시간과 보험 정정','명세와 보험 정정','시간·명세·보험 정정'];
function noticeCell(line){
 if(line.group!=='보험'||!/^N0[1-5]$/.test(line.key))return '';
 const col=({'본인고지액':'E','기관고지액':'G'})[line.field];
 return col?col+(24+Number(line.key.slice(1))):'';
}
function recheckGuide(r){
 const inputs=r?.changes?.inputs;
 if(!r?.canResolve||!r.result.issues.length||!inputs?.length||!inputs.every(noticeCell))return '';
 return '<p class="notice-retry"><b>보험 고지 재확인</b> 고지액이 승인판과 같다면 새 정정본의 <b>'+
   inputs.map(noticeCell).join(', ')+'</b>에 승인 금액을 모두 다시 입력하고 ‘보험 고지 정정’을 선택하세요.</p>';
}
function inbox(){
 const j=job();
 if(j.closed)return '<section class="pane thin"><b>12월 마감 완료</b> · 승인 '+j.revision+'판과 이전 검산을 조회할 수 있습니다.</section>';
 if(!isEditor()||current()?.latest===false)return '';
 if(current()?.legacyPending&&j.revision)return '';
 if(j.revision)return `<section class="pane amend"><div class="row"><h2>승인 ${j.revision}판 정정</h2>${btn('edit','정정본 받기','link','down')}</div>
 <div class="files">${picker('workbook','정정본')}<select id="reason" aria-label="정정 사유">${editReasons.map(s=>'<option>'+s+'</option>').join('')}</select>${btn('correct','정정 검산','solid','calc')}</div>
 <div class="alert" id="edit-feedback" role="alert" tabindex="-1" hidden><p></p>${btn('review-latest','최신 변경 보기','quiet','refresh')}</div>
 ${recheckGuide(current())}
 <details><summary>정정본 작성 방법</summary>
 <p><b>시간과 명세</b>　종료 시각은 E10, 추가근로 대가와 가산액은 ${contract==='A01'?'E15와 E16':'E16과 E17'}에 입력하세요. 2026-12-07 19:00으로 정정하면 두 금액은 ${contract==='A01'?'26,609원과 13,305원':'27,087원과 13,544원'}입니다.</p>
 <p><b>보험 고지</b>　25~29행에서 D열과 F열의 기존 금액을 확인하고 본인은 E열, 기관은 G열에 입력하세요. 빈칸은 승인값을 유지합니다. 0원은 숫자 0, 고지 전이면 ‘미고지’를 입력하세요. 금액은 0~99,999,999원 사이의 정수입니다.</p>
 <p><b>접수</b>　승인판과 달라진 항목에 맞는 사유를 선택하세요. 새 파일은 승인판을 기준으로 하므로 유지할 미승인 변경도 함께 입력하세요. 발급 후 24시간 안에 한 번 접수할 수 있고, 그사이 새 검산이 들어오면 정정본을 다시 받으세요.</p></details></section>`;
 if(current())return '<details class="pane reload" id="reselect"><summary>검산 자료 다시 선택</summary>'+
   '<p id="pair-guide" hidden></p>'+
   '<p role="status" aria-atomic="true" id="reselect-status">같은 직종과 귀속월의 근태표와 수당명세서를 선택하세요.</p>'+
   intake()+btn('return-result','검산 결과로 돌아가기','link')+'</details>';
 return '<section class="pane getting-started">'+intake()+preview()+'</section>';
}
function table(headers,rows){
 return '<div class="scroll" tabindex="0" role="region" aria-label="'+esc(headers[0])+' 표"><table><thead><tr>'+headers.map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>'
}
const diffCell=v=>v==null?'<span class="amber">미대조</span>':v?'<strong class="amber">'+gap(v)+'</strong>':'0';
function needsNoticeReview(a){
 return a.insurance.some(i=>i.notice_employee!==i.employee||i.notice_employer!==i.employer);
}
function insuranceView(items){
 const headings=['보험','산정 기준','본인 추정','본인 고지','본인 차이','기관 추정','기관 고지','기관 차이'];
 const rows=items.map(item=>{
   const sides=['employee','employer'].map(side=>{
     const estimate=item[side],amount=item['notice_'+side];
     return {estimate,amount,delta:amount==null?null:estimate-amount};
   });
   const check=sides.some(s=>s.delta!==0);
   const cells=sides.flatMap(s=>[won(s.estimate),s.amount==null?'<strong class="amber">미고지</strong>':won(s.amount),diffCell(s.delta)]);
   return '<tr'+(check?' data-notice-check':'')+'><th scope="row">'+esc(item.label)+'<span class="notice-state'+(check?' amber':'')+'">'+(check?'확인 필요':'일치')+'</span></th>'+
     '<td><span class="basis">'+esc(item.basis)+'</span></td>'+
     cells.map((v,i)=>'<td data-caption="'+headings[i+2]+'">'+v+'</td>').join('')+'</tr>';
 });
 return '<div class="row policy-heading"><b>이 검산의 고지액</b>'+btn('show-notices','고지 이력 보기','link','arrow')+'</div>'+
   '<div class="scroll notice-scroll"><table class="notice-table" aria-label="보험별 본인과 기관의 고지 차이"><thead><tr>'+
   headings.map(s=>'<th scope="col">'+s+'</th>').join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>'+
   '<p class="note">차이는 추정액에서 고지액을 뺀 금액입니다. 미고지는 대조를 보류하고 0원은 그대로 비교합니다. 기관 부담은 본인 공제에 포함하지 않습니다.</p>'+
   '<p class="note">가상 기준액은 보험별 300만 원이며, 항목마다 10원 미만을 버린 추정액입니다.</p>';
}
function noticeMismatch(r,j){
 const names=j.noticeLedger?.mismatch;
 if(!r.latest||!names?.length)return '';
 if(!basisReady(j))return '<div class="alert notice-mismatch">'+names.map(esc).join(', ')+'의 12월 최신 고지액이 승인액과 다릅니다.</div>';
 const action=r.revision?'입력 담당자는 같은 보험의 12월 다음 고지를 등록하고 금액을 확인하세요.':
  '미승인 정정안을 철회하거나 반려하면 입력 담당자가 같은 보험의 12월 다음 고지를 등록할 수 있습니다.';
 return '<div class="alert notice-mismatch" role="status"><b>'+names.map(esc).join(', ')+
    '의 12월 최신 고지액이 승인액과 다릅니다.</b> 검산 승인과 월 마감 전에 금액을 대조하세요.'+
   '<p>'+action+'</p>'+(['notices','insurance'].includes(tab)?'':btn('show-notices','고지 이력 보기','link','arrow'))+'</div>';
}
function mayRegister(r,j){
 return basisReady(j)&&isEditor()&&!j.closed&&r?.latest&&r.revision&&r.id===j.batch&&
   j.noticeLedger?.canRegister&&j.noticeLedger.choices.length>0;
}
function noticeSelection(){
 const ref=$('#notice-ref')?.value;
 return job().noticeLedger.choices.find(n=>n.ref===ref);
}
function noticeDescription(n){
 return n.label+' '+n.seq+'차 · '+n.period+' 귀속 · '+n.applied+' 반영\n'+
  '본인 '+won(n.employee)+'원 · 기관 '+won(n.employer)+'원\n'+
  n.reason+' · 근거 '+n.proof+'\n통지 번호 '+n.ref+
  (n.previous?'\n원통지 '+n.root+' · 직전 통지 '+n.previous:'');
}
function noticeEntry(r,j){
 if(j.closed||!basisReady(j))return '';
 if(!r.latest)return '<p class="note">최신 검산에서 입력 담당자가 고지를 등록합니다.</p>';
 if(!r.revision)return j.noticeLedger.mismatch.length?'':'<p class="note">정정안 승인 또는 철회·반려 후 고지를 등록할 수 있습니다.</p>';
 if(!mayRegister(r,j))return '';
 const choices=j.noticeLedger.choices.map(n=>'<option value="'+esc(n.ref)+'">'+
   esc(n.label)+' · '+esc(n.period)+' 귀속 · '+esc(n.seq)+'차</option>').join('');
 return '<div class="notice-entry"><label for="notice-ref">다음 고지</label>'+
   '<select id="notice-ref" aria-describedby="notice-preview"><option value="">보험과 귀속월 선택</option>'+choices+'</select>'+
   btn('notice','고지 등록','solid','check',true)+
   '<p id="notice-preview" aria-live="polite" hidden></p></div>';
}
function noticeHistoryRow(n){
 const amount=(value,delta)=>'<strong>'+won(value)+'</strong><small>'+(n.previous?'증감 '+gap(delta):'원통지')+'</small>';
 const links=n.previous?'<span>원통지 '+esc(n.root)+'</span><span>직전 통지 '+esc(n.previous)+'</span>':'';
 return '<tr data-ref="'+esc(n.ref)+'"><th scope="row">'+esc(n.label)+' <span class="change-group">'+esc(n.seq)+'차</span>'+
   '<small>'+esc(n.ref)+'</small></th>'+
   '<td data-caption="귀속월">'+esc(n.period)+'</td><td data-caption="반영월">'+esc(n.applied)+'</td>'+
   '<td data-caption="본인 고지액">'+amount(n.employee,n.deltaEmployee)+'</td>'+
   '<td data-caption="기관 고지액">'+amount(n.employer,n.deltaEmployer)+'</td>'+
   '<td><details><summary>'+esc(n.reason)+'</summary><div class="notice-links">'+links+
   '<span>등록 <time datetime="'+esc(n.made)+'">'+esc(n.made.slice(0,19).replace('T',' '))+'</time></span>'+
   '<span>검산 #'+esc(n.batch)+'</span></div></details><small>근거 '+esc(n.proof)+'</small></td></tr>';
}
function noticesView(r,j){
 const ledger=j.noticeLedger;
 if(!ledger?.rows.length)return '<section class="change-empty">'+ico('clock')+
   '<h3>고지 이력이 없습니다</h3><p>첫 승인 후 이 계약의 보험별 원통지를 확인할 수 있습니다.</p></section>';
 return '<section class="notice-ledger" aria-labelledby="ledger-title"><div class="row">'+
   '<h3 id="ledger-title">'+esc(j.label)+' 고지 이력 <small>'+won(ledger.rows.length)+'건</small></h3>'+
   btn('notice-export','고지 이력 받기','quiet','down')+'</div>'+
   '<p class="note">계약 전체의 가상 고지입니다. 엑셀 정정 내역과 별도로 관리하며 소급분은 급여에 합산하지 않습니다.</p>'+
   noticeEntry(r,j)+
   '<div class="notice-retro"><b>11월 귀속분의 12월 증감</b><span>본인 <strong>'+gap(ledger.retroEmployee)+
   '원</strong></span><span>기관 <strong>'+gap(ledger.retroEmployer)+'원</strong></span></div>'+
   '<p class="note">금액은 직전 통지와 비교합니다. 사유를 열면 연결된 통지와 등록 시각이 표시됩니다.</p>'+
   '<div class="scroll ledger-scroll"><table class="notice-history" aria-label="보험별 고지 차수와 직전 통지 대비 증감액, 단위 원">'+
   '<thead><tr>'+['보험·통지 번호','귀속월','반영월','본인 고지액','기관 고지액','사유 및 근거'].map(h=>'<th scope="col">'+h+'</th>').join('')+
   '</tr></thead><tbody>'+ledger.rows.slice().reverse().map(noticeHistoryRow).join('')+'</tbody></table></div></section>';
}
app.addEventListener('change',e=>{
 if(e.target.id!=='notice-ref')return;
 const n=noticeSelection(),preview=$('#notice-preview');
 preview.hidden=!n;
 preview.textContent=n?noticeDescription(n):'';
 $('[data-do=notice]').disabled=!n;
});
const mins=n=>Math.floor(n/60)+'시간 '+(n%60?n%60+'분':'');
const dateText=s=>esc(s.slice(5,10).replace('-','.')+' '+s.slice(11,19));
function decisionInfo(d){
 const actor=d.actor==='editor'?'입력':'승인';
 return '<span class="decision-info"><b>'+decisionName(d.op)+' 사유 · '+esc(d.reason)+'</b>'+
   '<span>'+actor+' 담당자 · <time datetime="'+esc(d.made)+'">'+esc(d.made.slice(0,19).replace('T',' '))+'</time></span></span>';
}
function changeValue(value,unit,group){
 if(value==null)return '<span class="missing">'+(unit==='행'?'행 없음':group==='보험'?'미고지':'미입력')+'</span>';
 if(unit==='일시')return esc(String(value).replace(/^(\d{4}-\d{2}-\d{2})T/,'$1 '));
 return typeof value==='number'?won(value)+esc(unit):esc(value);
}
function changeDelta(line){
 const {before,after,unit}=line;
 if(before==null||after==null)return line.group==='보험'?'미대조':before===after?'—':before==null?'추가':'삭제';
 let value=line.delta,suffix=unit;
 if(unit==='일시'){
   // 한국 현지의 분 단위 일시 차이만 표시한다. 근로시간과 수당은 서버 판정값을 쓴다.
   const minute=s=>/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}$/.test(s)?Date.parse(s.replace(' ','T')+'+09:00')/60000:NaN;
   value=minute(after)-minute(before);suffix='분';
 }else if(value==null&&typeof after==='number'&&typeof before==='number')value=after-before;
 if(!Number.isFinite(value))return '변경';
 return '<strong class="'+(value>0?'gain':value<0?'loss':'steady')+'">'+gap(value)+esc(suffix)+'</strong>';
}
function comparisonTable(lines,heading,first,last,source){
 const headers=['항목',first,last,'증감'];
 return '<div class="scroll"><table class="compare" aria-label="'+esc(heading)+'"><thead><tr>'+
  headers.map(label=>'<th scope="col">'+esc(label)+'</th>').join('')+'</tr></thead><tbody>'+
  lines.map(line=>{
    const label=source?'<span class="change-group">'+esc(line.group)+'</span>'+esc(line.label)+
       '<span class="change-key">'+esc(line.key)+' · '+esc(line.field)+(noticeCell(line)?' · '+noticeCell(line):'')+'</span>':esc(line.label);
    const values=[changeValue(line.before,line.unit,line.group),changeValue(line.after,line.unit,line.group),changeDelta(line)];
    return '<tr><th scope="row">'+label+'</th>'+values.map((v,i)=>'<td data-caption="'+esc(headers[i+1])+'">'+v+'</td>').join('')+'</tr>';
  }).join('')+'</tbody></table></div>';
}
// 처리 이력의 현재 선택을 읽는다. 복귀한 승인판이나 마지막 접수 번호를 쓰지 않는다.
function revealDecision(r,shortcut){
 const info=$('#report-data .changes .decision-info');
 const active=$('.tabs .on[data-do=tab-changes]');
 const title=$('#report-data .comparison-title');
 if(!r?.decision||!info||!active||!title)return false;
 title.id='changes-action-heading';
 info.id='changes-action-info';
 active.setAttribute('aria-describedby','changes-action-heading changes-action-info');
 if(shortcut){
   const reason=info.querySelector('b'),when=info.querySelector('span');
   const stamp=$('#report-data .comparison-title .stamp');
   reason.id='changes-action-reason';
   when.id='changes-action-time';
   if(stamp)stamp.id='changes-action-status';
   info.tabIndex=-1;
   info.setAttribute('role','group');
   info.setAttribute('aria-label','검산 #'+r.id+' 정정안 '+decisionName(r.decision.op));
   info.setAttribute('aria-describedby','changes-action-reason changes-action-time'+(stamp?' changes-action-status':''));
   info.setAttribute('aria-keyshortcuts','Escape');
   info.addEventListener('keydown',event=>{
     if(event.key!=='Escape'||event.isComposing||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
     const source=$('.report [data-do=show-changes]');
     if(source){event.preventDefault();focusInView(source)}
   });
   info.focus({preventScroll:true});
   if(info.matches(':focus-visible')){
     const hint=document.createElement('small');
     hint.textContent='Esc를 누르면 이전 버튼으로 돌아갑니다.';
     info.append(hint);
   }
 }else active.focus({preventScroll:true});
 if(shortcut||matchMedia('(max-width:760px)').matches)$('.tabs').scrollIntoView({block:'start'});
 const target=shortcut?info:active;
 alignDecision(target);
 target.addEventListener('blur',()=>decisionViews.delete(target),{once:true});
 return true;
}
// 한 번 연 처리 사유에만 적용한다. 직접 스크롤하거나 초점을 옮긴 경우 따라가지 않는다.
const decisionViews=new WeakMap();
function alignDecision(target){
 const info=$('#changes-action-info'),active=$('.tabs .on[data-do=tab-changes]');
 if(!active||!info||document.activeElement!==target||(target!==info&&target!==active))return;
 const shortcut=target===info;
 // 들어온 탭에서 처리 시각까지 한 화면에 놓을 수 있을 때만 함께 보인다.
 const top=active.getBoundingClientRect().top,bottom=info.getBoundingClientRect().bottom;
 const height=document.documentElement.clientHeight;
 if(bottom-top>height-12){
   (shortcut?info:active).scrollIntoView({block:'center',inline:'nearest'});
 }else if(bottom>height-6||top<6){
   window.scrollBy({top:top<6?top-6:bottom-height+6,behavior:'instant'});
 }
 rememberDecisionView(target);
}
function rememberDecisionView(target){
 const view={width:innerWidth,height:innerHeight,y:scrollY};
 decisionViews.set(target,view);
 return view;
}
function stopIfScrolled(target,view){
 if(view.width===innerWidth&&view.height===innerHeight&&Math.abs(view.y-scrollY)>1){
   decisionViews.delete(target);
   return true;
 }
 return false;
}
document.addEventListener('scroll',()=>{
 const target=document.activeElement,view=decisionViews.get(target);
 if(view)stopIfScrolled(target,view);
},{passive:true});
window.addEventListener('resize',()=>{
 const target=document.activeElement;
 if(!decisionViews.has(target))return;
 // 새 크기에서의 위치를 먼저 기록한다. 이전 프레임과 직접 이동 후의 보정은 건너뛴다.
 const pending=rememberDecisionView(target);
 requestAnimationFrame(()=>{
   if(decisionViews.get(target)!==pending||stopIfScrolled(target,pending))return;
   alignDecision(target);
 });
});
function changesView(r){
 const c=r.changes;
 if(!c)return '<section class="change-empty">'+ico('sheet')+'<h3>비교할 이전 승인판이 없습니다</h3><p>최초 접수 후 승인판을 정정하면 입력값과 계산 결과를 비교할 수 있습니다.</p></section>';
 const first='승인 '+c.base+'판',last=r.revision?'승인 '+r.revision+'판':'검산 #'+r.id;
 const held=r.latest&&!r.revision&&(!basisReady(job())||r.result.issues.length>0);
 const stage=held?'승인 보류':r.revision?'승인 완료':r.latest&&r.current?'검토 대기':'미승인';
 const offsets=r.result.diff===0&&r.result.items.some(it=>it.diff!==0);
 const amounts=c.inputs.filter(it=>it.group==='수당'&&it.unit==='원'&&typeof it.before==='number'&&typeof it.after==='number');
 const balanced=amounts.some(it=>it.after>it.before)&&amounts.reduce((total,it)=>total+it.after-it.before,0)===0;
 const hint=offsets?'명세 차이 합계는 0원이지만 개별 항목에 차이가 남아 있습니다.':balanced?'증액과 감액이 상계되어 입력한 수당의 순증감은 0원입니다.':'';
 const section=(title,lines,source)=>'<section><h3>'+title+' <small>'+won(lines.length)+'건</small></h3>'+
   (lines.length?comparisonTable(lines,title,first,last,source):'<p>변경된 항목이 없습니다.</p>')+'</section>';
 return '<div class="changes"><div class="comparison-title"><b>'+esc(first)+'</b>'+ico('arrow')+'<b>'+esc(last)+'</b>'+
   (r.decision?status(r):'<span class="flag '+(held?'wait':r.revision?'ok':'')+'">'+stage+'</span>')+
   (!r.revision?'<span class="stamp">승인 원장에 반영되지 않은 값입니다.</span>':'')+'</div>'+
   (r.decision?decisionInfo(r.decision):'')+
   (hint?'<p class="change-hint">'+hint+'</p>':'')+
   (r.origin==='보험 고지 재확인'?'<p class="notice-retry">보류된 고지액을 다시 입력해 이전 승인판과 일치합니다. 보류 당시 금액은 처리 이력에서 확인할 수 있습니다.</p>':section('입력값 변경',c.inputs,true))+
   section('검산 결과에 미친 영향',c.effects,false)+
   '<p class="note">검산표를 받으면 엑셀의 ‘정정대조’ 시트에서 이전 승인판과 비교할 수 있습니다.</p></div>';
}
function changeSummary(r,prev){
 const c=r.changes;
 if(!c&&!prev)return '';
 const effect=c?.effects.find(line=>line.label==='지급 항목 합계');
 const delta=prev?r.result.total-prev.result.total:effect?.delta;
 return '<div class="delta"><span>승인 '+esc(c?.base??r.base)+'판 대비 산출 증감</span>'+
   (Number.isFinite(delta)?'<b>'+gap(delta)+'원</b>':'')+
   (c?'<span class="stamp">'+(r.origin==='보험 고지 재확인'?'고지액 재입력 후 일치':'입력 '+won(c.inputs.length)+'건 변경')+'</span>'+btn('show-changes',r.decision?'변경 내역과 처리 사유':'상세 보기','link','arrow'):'')+'</div>';
}
function returnedNotice(r,j){
 if(!r.latest||!r.revision||j.closed)return '';
 const last=historyFor().find(h=>h.id===j.cursor);
 if(!last?.decision||last.base!==r.revision)return '';
 return '<section class="return-note" role="status">'+ico('check')+'<div><b>검산 #'+esc(last.id)+
   ' 정정안 '+decisionName(last.decision.op)+' 후 승인 '+esc(r.revision)+'판으로 돌아왔습니다.</b>'+
   '<p>입력 담당자는 정정본을 새로 발급받을 수 있습니다.'+(closingRow(contract)?.canClose?' 승인 담당자는 월 마감을 진행할 수 있습니다.':'')+'</p></div>'+
   btn('decision-log','처리 이력에서 사유·시각 확인','link','arrow')+'</section>';
}
// 서버가 반환한 개별 차이가 서로 상쇄된 경우만 구분해 안내한다.
function offsettingItems(a){
 return a.diff===0&&a.items.every(i=>i.declared!=null&&i.diff!=null)&&a.items.some(i=>i.diff!==0);
}
function workContext(){
 const r=current(), j=job();
 const next=!basisReady(j)?'산정 기준에서 확인할 항목을 살펴보세요.'
   :!r?(isEditor()?'같은 직종과 귀속월의 근태표와 수당명세서를 선택하세요.':'검산 결과가 등록되면 여기에서 확인하세요.')
   :!r.latest?'이전 기록입니다. 최신 결과와 비교하세요.'
   :j.closed?'마감한 검산표를 내려받을 수 있습니다.'
   :r.legacyPending?'아래 재접수 안내를 확인하세요.'
   :r.revision?'승인판과 고지 이력을 확인하세요.'
   :r.result.issues.length?(offsettingItems(r.result)?'명세 합계는 같지만 항목별 차이가 있습니다. ':
      needsNoticeReview(r.result)&&r.result.items.every(i=>i.diff===0&&i.declared!=null)?'보험 고지 확인이 필요합니다. ':'')+'승인 보류 항목을 먼저 확인하세요.'
   :isEditor()?'지급액을 명세서와 대조하세요.':'명세와 보험 고지를 대조한 뒤 승인 여부를 검토하세요.';
 const label=!basisReady(j)?'기준 확인 필요':!r?(isEditor()?'':'접수 대기'):j.closed&&r.latest?'마감 완료 · '+status(r):status(r);
 return `<div class="work-context"><div role="status" aria-atomic="true">${label?'<b>'+label+'</b>':''}<span id="next-action">${next}</span></div>
 ${page==='work'&&isEditor()&&basisReady(job())?'<div class="input-options"><button type="button" id="bulk-open" data-do="bulk-open" class="quiet">'+ico('sheet')+'엑셀 일괄 접수</button><button type="button" id="hwpx-open" data-do="hwpx-open" class="quiet">'+ico('sheet')+'한글 명세서</button></div>':''}
 </div>`;
}
function workspace(){
 const r=current(),j=job();
 if(!basisReady(j))return basisHold(j)+(j.closed?inbox():'')+(r?reportView(r,j):'');
 if(!r)return isEditor()?inbox():'<section class="pane empty">'+ico('sheet')+'<h2>검토할 자료가 없습니다</h2><p>입력 담당자가 검산을 마친 뒤 새로고침을 눌러 결과를 확인하세요.</p></section>';
 const legacy=r.legacyPending?'<div role="status" class="alert legacy-pending"><b>이전 버전에서 접수해 입력 담당자의 사용자 번호가 없습니다.</b><p>'+
   (j.revision?'입력 담당자가 정정안을 철회하거나 승인 담당자가 반려한 뒤 새 정정본을 받아 다시 접수하세요.':
    '입력 담당자가 ‘검산 자료 다시 선택’에서 같은 두 파일을 다시 접수하세요. 예제로 검산했다면 같은 예제를 다시 선택하세요.')+'</p></div>':'';
 const chooseAgain=isEditor()&&!j.revision&&!j.closed&&r.latest&&!r.legacyPending;
 return returnedNotice(r,j)+legacy+(chooseAgain?'':inbox())+reportView(r,j)+(chooseAgain?inbox():'');
}
function canCompare(r,j){
 return !!(basisReady(j)&&r?.current&&r.revision&&j.scenarios?.length);
}
function trialView(r,j){
 if(!canCompare(r,j)){
   const approved=historyFor().find(item=>item.id===j.batch);
   const target=!r.revision&&canCompare(approved,j);
   const title=r.revision?'비교할 산정 기준을 확인하세요':target?'이 검산은 아직 승인되지 않았습니다':'비교할 승인판이 없습니다';
   const hint=r.revision?'기존 승인판과 일치하는 산정 기준과 시험 조건이 필요합니다.':
     target?'승인된 근태와 수당을 기준으로 시험 계산을 할 수 있습니다.':'첫 검산이 승인되면 가상 조건에 따른 금액 차이를 볼 수 있습니다.';
   return '<section class="trial-empty change-empty">'+ico('calc')+'<h3>'+title+'</h3><p>'+hint+'</p>'+
     (target?btn('trial-approved','승인 '+esc(approved.revision)+'판으로 비교하기','link','arrow'):
      r.revision?btn('show-basis','산정 기준 보기','link','arrow'):'')+'</section>';
 }
 return '<section class="trial-view" aria-label="산정 기준 비교">'+
   '<div class="trial-controls"><div><h3>승인 '+esc(r.revision)+'판으로 시험 계산</h3>'+
   '<p id="trial-guide">검산 #'+esc(r.id)+'의 근태를 그대로 사용합니다. 승인액은 유지됩니다.</p></div>'+
   '<label for="trial-scenario">가상 조건</label><select id="trial-scenario" aria-describedby="trial-guide">'+
   j.scenarios.map(s=>'<option value="'+esc(s.id)+'">'+esc(s.label)+'</option>').join('')+'</select>'+
   btn('compare','시험 계산','solid','calc')+'</div><div id="trial-output" aria-live="polite"></div></section>';
}
function trialResult(t){
 const unit=t.code==='SERVICE'?'급간 단가':'월 급식비';
 const levels=t.code==='SERVICE'?' × '+won(t.units)+'급간':'';
 const line=(field,first,last)=>'<div><span>'+field+'</span><b>'+first+'</b>'+ico('arrow')+'<b>'+last+'</b></div>';
 const items=t.items.map(item=>'<tr><th scope="row">'+esc(item.label)+
   (item.reason?'<small>'+esc(item.reason)+'</small>':'')+'</th>'+
   '<td data-caption="승인액">'+won(item.before)+'</td><td data-caption="시험액">'+won(item.after)+'</td>'+
   '<td data-caption="증감">'+changeDelta({...item,unit:''})+'</td></tr>').join('');
 return '<div class="trial-result" data-scenario="'+esc(t.scenario)+'">'+
   '<div class="row"><h3>'+esc(t.label)+' <span class="flag">가상 계산</span></h3>'+btn('compare-export','비교표 받기','quiet','down')+'</div>'+
   '<p>'+esc(t.reason)+'</p>'+
   '<div class="trial-summary">'+
   '<div><span>승인 '+esc(t.revision)+'판 합계</span><strong>'+won(t.before)+'원</strong><small>'+esc(t.version)+'</small></div>'+
   '<div><span>시험액 합계</span><strong>'+won(t.after)+'원</strong><small>'+esc(t.trialVersion)+'</small></div>'+
   '<div><span>승인액 대비 증감</span><strong>'+gap(t.delta)+'원</strong><small>공제 전 지급 항목 기준</small></div></div>'+
   '<div class="trial-factors">'+line(unit,won(t.beforeUnit)+'원'+levels,won(t.afterUnit)+'원'+levels)+
   line('월 고정액',won(t.beforeMonthly)+'원',won(t.afterMonthly)+'원')+
   line('통상시급',esc(t.beforeHourly)+'원',esc(t.afterHourly)+'원')+'</div>'+
   '<div class="row"><h3>지급 항목별 차이</h3><small>단위 원</small></div>'+
   '<table class="compare trial-table" aria-label="항목별 승인액과 시험액 비교"><thead><tr>'+
   '<th scope="col">지급 항목과 사유</th><th scope="col">승인액</th><th scope="col">시험액</th><th scope="col">증감</th>'+
   '</tr></thead><tbody>'+items+'</tbody></table>'+
   '<p class="trial-insurance">보험 추정액 유지 · 본인 '+won(t.employee)+'원 · 기관 '+won(t.employer)+'원</p>'+
   t.assumptions.map(note=>'<p class="note">'+esc(note)+'</p>').join('')+
   '<details class="trial-evidence"><summary>비교 기준과 지문 확인</summary>'+
   '<p>'+esc(t.month)+' · '+esc(t.job)+' · '+esc(t.contract)+' · 검산 #'+esc(t.id)+' · 승인 '+esc(t.revision)+'판</p>'+
   '<p>승인 기준 '+esc(t.version)+'<code>'+esc(t.approvedHash)+'</code></p>'+
   '<p>시험 기준 '+esc(t.trialVersion)+'<code>'+esc(t.trialHash)+'</code></p></details></div>';
}
app.addEventListener('change',e=>{
 if(e.target.id==='trial-scenario')$('#trial-output').replaceChildren();
 if(e.target.id==='round-method')$('#round-output').replaceChildren();
});
async function compareTrial(act){
 const r=current(),pick=$('#trial-scenario'),output=$('#trial-output');
 if(!pick||!output||!canCompare(r,job())||!job().scenarios.some(s=>s.id===pick.value))return;
 const file=act==='compare-export';
 if(file&&$('.trial-result')?.dataset.scenario!==pick.value)return;
 const request={contract,id:r.id,revision:r.revision,scenario:pick.value};
 // 새로고침·직종 변경 등으로 교체된 화면에는 이전 결과를 붙이지 않는다.
 const live=()=>pick===$('#trial-scenario')&&pick.value===request.scenario;
 pick.disabled=true;
 if(!file)output.textContent='시험 금액을 계산하고 있습니다.';
 try{
   const data=await api(act,request,file);
   if(!live())return;
   if(file){
     saveWorkbook(data,contract+'_승인'+r.revision+'판_기준비교_'+request.scenario+'_2026-12.xlsx');
     notice('기준 비교표를 만들었습니다. 다운로드 목록에서 확인하세요.');
     return;
   }
   if(data.simulation!==true||data.before!==r.result.total||Object.keys(request).some(key=>data[key]!==request[key]))
     throw Error('승인판과 시험 조건을 다시 확인하세요.');
   output.innerHTML=trialResult(data);
 }catch(ex){
   if(ex.officeCancelled)return;
   if(!state)throw ex;
   if(live()){
     const alert=document.createElement('div');alert.className='alert';
     alert.textContent=ex instanceof TypeError?'실행 창과 서버 연결을 확인하세요.':ex.message;
     output.replaceChildren(alert);
   }
 }finally{pick.disabled=false}
}
function canRound(r,j){
 return !!(r?.current&&basisReady(j)&&j.roundingMethods?.length);
}
function roundingView(r,j){
 if(!canRound(r,j))return '<section class="round-empty change-empty">'+ico('calc')+
   '<h3>시급과 가산 기준을 확인하세요</h3><p>현재 적용할 수 있는 산정 기준과 끝수 처리 방식이 필요합니다.</p>'+
   btn('show-basis','산정 기준 보기','link','arrow')+'</section>';
 return '<section class="round-view" aria-label="통상시급과 가산수당 비교">'+
   '<div class="trial-controls"><div><h3>통상시급과 가산수당</h3>'+
   '<p id="round-guide">검산 #'+esc(r.id)+' · '+(r.revision?'승인 '+esc(r.revision)+'판':'미승인')+
   ' · 끝수 처리 방식을 바꿔도 원장 금액은 유지됩니다.</p></div>'+
   '<label for="round-method">끝수 처리</label><select id="round-method" aria-describedby="round-guide">'+
   j.roundingMethods.map(m=>'<option value="'+esc(m.id)+'">'+esc(m.label)+'</option>').join('')+
   '</select>'+btn('rounding','비교하기','solid','calc')+'</div>'+
   '<div id="round-output" aria-live="polite"></div></section>';
}
function roundingResult(t){
 // 시급과 원 미만 값은 서버에서 받은 소수 자릿수를 그대로 표시한다.
 const amount=value=>esc(String(value).replace(/^(\d+)(\.\d+)?$/,(_,n,d)=>won(n)+(d||'')));
 const delta=value=>value==null?'—':changeDelta({before:0,after:value,delta:value,unit:''});
 const row=(name,value,detail)=>'<div><span>'+name+'</span><strong>'+value+'</strong><small>'+detail+'</small></div>';
 const methodRows=t.methods.map(m=>'<tr'+(m.id===t.method?' class="chosen"':'')+'><th scope="row">'+esc(m.label)+
   (m.id===t.method?' <span class="flag">선택</span>':'')+'</th><td data-caption="시간 수당">'+won(m.additional)+'</td>'+
   '<td data-caption="지급 합계">'+won(m.total)+'</td><td data-caption="증감">'+delta(m.delta)+'</td></tr>').join('');
 const lines=t.items.map(i=>'<tr><th scope="row">'+esc(i.label)+'<small>'+esc(i.basis)+'</small>'+
   '<small>처리 전 '+amount(i.raw)+'원</small></th><td data-caption="산정액">'+won(i.before)+'</td>'+
   '<td data-caption="비교액">'+(i.after==null?'—':won(i.after))+'</td><td data-caption="증감">'+delta(i.delta)+'</td></tr>').join('');
 return '<div class="round-result" data-method="'+esc(t.method)+'">'+
   '<div class="row"><h3>'+esc(t.label)+' <span class="flag">읽기 전용</span></h3>'+
   btn('rounding-export','비교표 받기','quiet','down')+'</div>'+
   '<div class="round-summary">'+row('기존 산정액',won(t.total)+'원','시간 수당 '+won(t.additional)+'원')+
   row('선택 방식으로 계산',won(t.alternative)+'원','시간 수당 '+won(t.alternativeAdditional)+'원')+
   row('산정액 대비 증감',gap(t.delta)+'원','공제 전 지급 항목 합계 기준')+'</div>'+
   '<h3>통상시급 산식</h3><div class="round-rate">'+
   row('연 통상임금',won(t.annual)+'원','월 고정액 '+won(t.monthly)+'원 × 12개월<br>+ 연 상여금 '+won(t.annualBonus)+'원 + 명절휴가비 '+won(t.annualHoliday)+'원')+
   '<b aria-label="나누기">÷</b>'+row('연 기준시간',won(t.hours)+'시간','월 209시간 × 12개월')+
   '<b aria-label="계산 결과">=</b>'+row('통상시급',amount(t.hourly)+'원','원 단위 반올림 시 '+won(t.roundedHourly)+'원')+'</div>'+
   '<h3>가산 근거와 적용 시간</h3><p class="note">원장 산식으로 대조한 금액입니다. 평일 연장 가산은 학교 가정만 합계에 반영합니다.</p><div class="round-premiums">'+
   row('평일 법정 가산',won(t.statutoryMinutes)+'분 · '+won(t.statutoryWon)+'원','일 8시간·주 40시간 초과분의 50%')+
   row('학교 가산 가정',won(t.schoolMinutes)+'분 · '+won(t.schoolWon)+'원','실근로 450분 이후 50% · 법정분 대비 '+gap(t.schoolDelta)+'원')+
   row('휴일·야간 가산','휴일 '+won(t.holidayFirst+t.holidayLater)+'분 · 야간 '+won(t.nightMinutes)+'분',
   '휴일 8시간 이내 '+won(t.holidayFirst)+'분 × 50%<br>8시간 초과 '+won(t.holidayLater)+'분 × 100% · 야간 '+won(t.nightMinutes)+'분 × 50%')+
   '</div><p class="round-overlap"><strong>휴일 중복 검토액 '+won(t.overlapWon)+'원 · 합계 제외</strong> '+
   '휴일 8시간 초과분에 50%를 추가로 인정할 때의 참고액입니다.</p>'+
   '<div class="row"><h3>끝수 처리 단계별 비교</h3><small>단위 원</small></div>'+
   '<table class="compare round-methods" aria-label="끝수 처리 단계별 비교"><thead><tr><th scope="col">처리 방식</th>'+
   '<th scope="col">시간 수당</th><th scope="col">지급 합계</th><th scope="col">증감</th></tr></thead><tbody>'+methodRows+'</tbody></table>'+
   '<div class="row"><h3>시간 수당별 차이</h3><small>단위 원</small></div>'+
   '<p class="note">처리 전 금액은 기존 통상시급으로 계산한 값입니다. 소수점 아래 여섯 자리까지 표시합니다.</p>'+
   (t.method==='TOTAL'?'<p class="note">다섯 항목을 더한 뒤 한 번만 반올림합니다. 항목별로 나눌 수 없는 비교액과 증감은 —로 표시합니다.</p>':'')+
   '<table class="compare round-table" aria-label="선택 방식의 시간 수당별 차이"><thead><tr><th scope="col">지급 항목과 계산 근거</th>'+
   '<th scope="col">기존 산정액</th><th scope="col">선택 방식</th><th scope="col">증감</th></tr></thead><tbody>'+lines+'</tbody></table>'+
   t.notes.map(n=>'<p class="note">'+esc(n)+'</p>').join('')+'</div>';
}
async function compareRounding(act){
 const r=current(),pick=$('#round-method'),output=$('#round-output');
 if(!pick||!output||!canRound(r,job())||!job().roundingMethods.some(m=>m.id===pick.value))return;
 const file=act==='rounding-export';
 if(file&&$('.round-result')?.dataset.method!==pick.value)return;
 const request={contract,id:r.id,revision:r.revision||0,method:pick.value};
 const live=()=>pick===$('#round-method')&&pick.value===request.method;
 pick.disabled=true;
 if(!file)output.textContent='끝수 처리 방식별 차이를 계산하고 있습니다.';
 try{
   const data=await api(act,request,file);
   if(!live())return;
   if(file){
     saveWorkbook(data,contract+'_검산'+r.id+'_시급가산_'+request.method+'_2026-12.xlsx');
     notice('시급·가산 비교표를 만들었습니다. 다운로드 목록에서 확인하세요.');
     return;
   }
   if(data.readOnly!==true||data.total!==r.result.total||Object.keys(request).some(key=>data[key]!==request[key]))
     throw Error('검산 번호와 끝수 처리 방식을 다시 확인하세요.');
   output.innerHTML=roundingResult(data);
 }catch(ex){
   if(ex.officeCancelled)return;
   if(!state)throw ex;
   if(live()){
     const alert=document.createElement('div');alert.className='alert';
     alert.textContent=ex instanceof TypeError?'실행 창과 서버 연결을 확인하세요.':ex.message;
     output.replaceChildren(alert);
   }
 }finally{pick.disabled=false}
}
function canSettle(r,j){
 return !!(r?.current&&basisReady(j)&&j.settlementReady);
}
function settlementView(r,j){
 if(!canSettle(r,j))return '<section class="change-empty">'+ico('calendar')+
   '<h3>지급일 기준을 확인하세요</h3><p>이 검산에 적용할 지급일과 정산 기준을 확인한 뒤 조회할 수 있습니다.</p>'+
   btn('show-basis','산정 기준 보기','link','arrow')+'</section>';
 return `<section class="settlement-view" aria-labelledby="settlement-title">
   <div class="row"><div><h3 id="settlement-title">근무일별 수당 정산</h3>
   <small>검산 #${esc(r.id)} · ${r.revision?'승인 '+esc(r.revision)+'판':'미승인'} · 조회 전용</small></div>
   <div class="actions">${btn('settlement','다시 조회','link','refresh')}${btn('settlement-export','정산표 받기','quiet','down',true)}</div></div>
   <div id="settlement-output" aria-live="polite"></div></section>`;
}
function settlementDay(d){
 return `<section class="settlement-day" data-date="${esc(d.date)}">
   <div><h4><time>${esc(d.date)}</time> <span class="flag">${esc(d.label)}</span></h4>
   <small>실근로 ${mins(d.minutes).trim()}${d.nightMinutes?' 중 야간 '+mins(d.nightMinutes).trim():''}</small>
   <small>근태 ${d.records.map(esc).join(' · ')}</small></div>
   <ul class="settlement-items">${d.items.map(i=>`<li><span>${esc(i.label)} <small>${esc(i.line)}</small></span>
     <b>${won(i.amount)}원</b></li>`).join('')}</ul>
   <div class="settlement-subtotal"><strong>소계 ${won(d.amount)}원</strong>
   ${d.category==='AFTER'?'<b class="amber">선지급 제외</b>':''}
   <small>${d.reviewDate?esc(d.reviewDate)+' 검토 대상':'지급일 전 근무분'}</small></div>
   </section>`;
}
function settlementResult(t){
 const amounts=[['월 고정분·상여',t.fixed],['지급일 전 수당',t.before],['당일 수당',t.onDate],['지급일 후 수당',t.after],['검산 합계',t.total]];
 return `<div class="settlement-result">
   <div class="settlement-dates">
     <div><span>정기 지급일</span><strong>${esc(t.payday)}</strong></div>
     <div><span>정산 대상일 <small>가상 검토일</small></span><strong>${esc(t.reviewDate)}</strong></div>
     <div><span>정산 검토액 <small>당일·이후 수당</small></span><strong>${won(t.review)}원</strong></div>
   </div>
   <p>검토액은 검산 합계에 포함됩니다. 실제 추가 지급일은 미정입니다.</p>
   ${t.reportedPaid>0?'<div class="alert">명세 기지급 입력액 <b>'+won(t.reportedPaid)+'원</b> · 증빙 확인 필요</div>':''}
   <div class="row"><h4>추가 수당 발생일 · ${t.days.length}일</h4>${btn('show-days','일별 근태 보기','link','arrow')}</div>
   ${t.days.map(settlementDay).join('')||'<p>추가 수당이 발생한 근무일이 없습니다.</p>'}
   <div class="settlement-sum">${amounts.map(([label,value])=>'<div>'+label+'<strong>'+won(value)+'원</strong></div>').join('')}</div>
   <details><summary>지급일과 정산 기준</summary>${t.notes.map(n=>'<p>'+esc(n)+'</p>').join('')}</details>
   </div>`;
}
async function readSettlement(act){
 const output=$('#settlement-output'),r=current();
 if(!output||!canSettle(r,job())||output.getAttribute('aria-busy')==='true')return;
 const file=act==='settlement-export',download=$('[data-do=settlement-export]');
 if(file&&download.disabled)return;
 const request={contract,id:r.id,revision:r.revision||0};
 // 탭을 다시 열거나 직종·검산판을 바꾸면 이전 요청의 결과와 다운로드를 모두 버린다.
 const live=()=>state&&output===$('#settlement-output')&&contract===request.contract&&current()===r;
 output.setAttribute('aria-busy','true');
 download.disabled=true;
 if(!file)output.innerHTML='<p>근무일별 수당을 확인하고 있습니다.</p>';
 try{
   const data=await api(act,request,file);
   if(!live())return;
   if(file){
     saveWorkbook(data,contract+'_검산'+r.id+'_정산표_2026-12.xlsx');
     notice('정산표를 만들었습니다. 다운로드 목록에서 확인하세요.');
     return;
   }
   if(data.readOnly!==true||data.paymentDate!==null||data.total!==r.result.total||
      data.total!==data.fixed+data.before+data.onDate+data.after||data.review!==data.onDate+data.after||
      Object.keys(request).some(k=>data[k]!==request[k]))throw Error('검산 번호와 정산 금액을 다시 확인하세요.');
   output.innerHTML=settlementResult(data);
 }catch(ex){
   if(ex.officeCancelled)return;
   if(live())output.innerHTML='<div class="alert" role="alert">'+
     (ex instanceof TypeError?'실행 창과 서버 연결을 확인하세요.':esc(ex.message))+' 위의 ‘다시 조회’를 눌러 주세요.</div>';
 }finally{
   output.removeAttribute('aria-busy');
   download.disabled=!output.querySelector('.settlement-result');
 }
}
function canReadWeekly(r,j){
 return !!(r?.current&&basisReady(j)&&j.weeklyReady);
}
function weeklyView(r,j){
 if(!canReadWeekly(r,j))return '<section class="change-empty">'+ico('calendar')+
   '<h3>주간 근태 기준을 확인하세요</h3><p>산정 기준에서 근무일과 주간 기준을 확인한 뒤 달력을 다시 열어 주세요.</p>'+
   btn('show-basis','산정 기준 보기','link','arrow')+'</section>';
 return `<section class="weekly-view" aria-labelledby="weekly-title">
   <div class="row"><div><h3 id="weekly-title">주간 근로시간</h3>
   <small>${r.revision?'':'미승인 · '}조회 전용</small></div>
   <div class="actions">${btn('weekly','다시 조회','link','refresh')}${btn('weekly-export','주간표 받기','quiet','down',true)}</div></div>
   <div id="week-voice" class="visually-hidden" role="status" aria-atomic="true"></div><div id="weekly-output"></div></section>`;
}
function validateWeekly(t,request,a){
 const ok=value=>Number.isSafeInteger(value)&&value>=0;
 const sum=(rows,key)=>rows.reduce((n,row)=>n+row[key],0);
 const check=valid=>{if(!valid)throw Error('검산판과 주간 근태가 일치하지 않습니다. 새로고침 후 확인하세요.')};
 check(t?.readOnly===true&&t.version==='S01-WEEK-01'&&t.month==='2026-12'&&
       Object.keys(request).every(k=>t[k]===request[k])&&t.threshold===2400&&t.limit===720&&
       t.minutes===a.minutes&&t.additional===a.additional&&
       t.holidayPremium===a.items.find(item=>item.code==='HOL_ADD')?.amount&&
       Array.isArray(t.weeks)&&t.weeks.length===5&&a.days.length===35);
 const totals=['minutes','paidBreak','unpaidBreak','holiday','night','additional','holidayPremium'];
 t.weeks.forEach((week,i)=>{
   const daily=week.days;
   check(Array.isArray(daily)&&daily.length===7&&week.start===daily[0].date&&week.end===daily[6].date&&
     ['ASSUMED','REVIEW'].includes(week.restStatus)&&ok(week.attended)&&ok(week.scheduled)&&
     week.excess===Math.max(0,week.minutes-t.threshold)&&week.limitOver===Math.max(0,week.excess-t.limit));
   daily.forEach((day,j)=>{
     const source=a.days[i*7+j];
     check([...totals,'extra'].every(key=>ok(day[key]))&&Array.isArray(day.flags)&&
       day.date===source.date&&day.inMonth===source.in_month&&day.kind===source.kind&&
       day.minutes===source.minutes&&day.paidBreak===source.paid_break&&day.unpaidBreak===source.unpaid_break&&
       day.holiday===source.holiday&&day.night===source.night&&day.extra===source.extra&&
       (day.inMonth||(day.additional===0&&day.holidayPremium===0)));
   });
   check(totals.every(key=>week[key]===sum(daily,key))&&week.monthMinutes===sum(daily.filter(d=>d.inMonth),'minutes'));
 });
 const month=t.weeks.flatMap(w=>w.days).filter(d=>d.inMonth);
 check(month.length===31&&totals.every(key=>t[key]===sum(month,key)));
}
const weeklyTime=n=>n<60?n+'분':mins(n).trim();
const weeklyHours=n=>Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
const weeklyDate=day=>Number(day.slice(5,7))+'/'+Number(day.slice(8));
function weeklyDay(d){
 const date=d.inMonth?Number(d.date.slice(8)):weeklyDate(d.date);
 const label=d.minutes?weeklyHours(d.minutes):({'주휴예정':'주휴','공휴일':'공휴','휴무일':'휴무'}[d.kind]||'—');
 const mark=d.holiday?'holiday':d.extra||d.night?'extra':d.kind==='주휴예정'?'rest':'';
 const hint=[d.date,d.kind,'실근로 '+weeklyTime(d.minutes),'유급휴게 '+weeklyTime(d.paidBreak),...d.flags].join(' · ');
 return `<span class="weekly-day ${mark}" data-date="${esc(d.date)}" data-scope="${d.inMonth?'month':'outside'}" title="${esc(hint)}">
   <time datetime="${esc(d.date)}">${date}${mark==='extra'?'<sup>추</sup>':mark==='holiday'?'<sup>휴</sup>':''}</time><span>${label}</span></span>`;
}
function weeklyDetail(w,t){
 const balance=weeklyTime(w.excess)+' / '+weeklyTime(t.limit);
 const metrics=[['12월 실근로',weeklyTime(w.monthMinutes)],['유급휴게',weeklyTime(w.paidBreak)],
   ['무급휴게',weeklyTime(w.unpaidBreak)],['휴일근로',weeklyTime(w.holiday)],
   ['야간근로',weeklyTime(w.night)],['12월 시간수당',won(w.additional)+'원'],
   ['그중 휴일 가산',won(w.holidayPremium)+'원']];
 const exceptions=w.days.filter(d=>d.flags.length||d.extra||d.holiday||d.night||!d.inMonth);
 const warnings=exceptions.map(d=>({date:d.date,items:d.flags.filter(f=>!['평일 추가','월외 참고','휴일근로','야간 포함'].includes(f))})).filter(d=>d.items.length);
 return `<article class="weekly-detail" data-start="${esc(w.start)}">
   <div class="row"><h4 id="week-caption" tabindex="-1">${weeklyDate(w.start)} ~ ${weeklyDate(w.end)} 주간 상세</h4>
   <span class="flag ${w.restStatus==='ASSUMED'?'ok':'wait'}">주휴 ${esc(w.restLabel)}</span></div>
   <p id="week-record" hidden></p>
   <p id="week-applied" class="weekly-source" hidden></p>
   ${w.restStatus==='REVIEW'?'<p class="amber"><strong>주휴 확인 필요</strong> · '+esc(w.restReason)+'</p>':''}
   <div class="row week-pay"><span>12월분 시간수당</span><b>${won(w.additional)}원</b></div>
   <div class="weekly-limit">
     <div class="row"><span>주간 실근로</span><b>${weeklyTime(w.minutes)}</b></div>

     <div class="row"><span>주 ${weeklyTime(t.threshold)} 초과분</span><b class="${w.limitOver?'amber':''}">${balance}</b></div>
     ${w.limitOver?'<strong class="amber">연장 한도 '+weeklyTime(w.limitOver)+' 초과</strong>':''}
   </div>
   ${warnings.map(d=>'<p class="week-warning"><strong>'+weeklyDate(d.date)+'</strong> '+d.items.map(esc).join(' · ')+'</p>').join('')}
   <details><summary>주휴 판단 근거</summary>
   <p class="weekly-rest">소정근로일 ${w.scheduled}일 · 출근 ${w.attended}일<br>${w.restStatus==='REVIEW'?'위의 주휴 확인 사유를 참고하세요.':esc(w.restReason)}</p>
   </details>
   <details><summary>시간·수당 상세</summary>
   <div class="weekly-metrics">${metrics.map(([name,value])=>'<div><span>'+name+'</span><b>'+value+'</b></div>').join('')}</div>
   <h5>일별 근로와 휴게</h5>
   <ul class="day-readout">${w.days.map((d,i)=>`<li>
    <b><time datetime="${esc(d.date)}">${weeklyDate(d.date)}(${'월화수목금토일'[i]})</time> · ${esc(d.kind)}</b>
    <span>실근로 ${weeklyTime(d.minutes)} · 유급휴게 ${weeklyTime(d.paidBreak)} · 무급휴게 ${weeklyTime(d.unpaidBreak)}</span>
    ${d.flags.length?'<span>'+d.flags.map(esc).join(' · ')+'</span>':''}</li>`).join('')}</ul>
   </details>
   <details><summary>근태 특이사항 · ${exceptions.length}일</summary>
   ${exceptions.length?'<ul class="weekly-flags">'+exceptions.map(d=>{
     const facts=d.flags.map(flag=>({
       '월외 참고':'12월 합계 제외','평일 추가':'평일 추가 '+weeklyTime(d.extra),
       '휴일근로':'휴일근로 '+weeklyTime(d.holiday),'야간 포함':'야간 '+weeklyTime(d.night)+' 포함'
     })[flag]||flag);
     return '<li><b>'+weeklyDate(d.date)+'</b><span>'+[...new Set(facts)].map(esc).join(' · ')+'</span></li>';
   }).join('')+'</ul>':'<p>별도 확인할 내역이 없습니다.</p>'}
   </details>
   <button type="button" class="link calendar-return">선택한 주로 돌아가기</button>
 </article>`;
}
function showWeekly(output,t){
 const totals=[['유급휴게',weeklyTime(t.paidBreak)],
   ['12월 시간수당',won(t.additional)+'원'],['그중 휴일 가산',won(t.holidayPremium)+'원']];
 output.innerHTML=`<div class="weekly-result">
   <div class="weekly-summary">${totals.map(([name,value])=>'<div>'+name+'<strong>'+value+'</strong></div>').join('')}</div>
   <div class="weekly-layout">
     <div class="weekly-calendar">
       <p class="weekly-source" hidden></p>
       <div class="row"><h4>12월 근무 달력</h4><small>실근로 · 시간과 분</small></div>
       <small class="week-pan">요일은 좌우로 밀어 확인하세요.</small>
       <div class="week-grid">
       <div class="weekly-heading" aria-hidden="true">${[...'월화수목금토일','주 합계'].map(label=>'<span>'+label+'</span>').join('')}</div>
       <div role="group" aria-label="상세 내역을 확인할 주 선택">
       ${t.weeks.map((w,i)=>`<button type="button" class="weekly-week" data-week="${i}" aria-controls="weekly-selection"
         aria-label="${weeklyDate(w.start)}부터 ${weeklyDate(w.end)}까지 실근로 ${weeklyTime(w.minutes)}, 주휴 ${esc(w.restLabel)}${w.limitOver?', 한도 초과':''}, 주휴 판단 근거 보기">
         ${w.days.map(weeklyDay).join('')}
         <span class="weekly-subtotal"><span class="chosen-week">선택<span class="week-id"></span></span><b>${weeklyHours(w.minutes)}</b><span class="${w.restStatus==='REVIEW'||w.limitOver?'amber':''}">${w.limitOver?'한도 초과':esc(w.restLabel)}</span></span>
       </button>`).join('')}</div></div>
       <div class="weekly-key"><span>추 · 추가 또는 야간</span><span>휴 · 휴일근로</span><span>월/일 · 다른 달</span></div>
       <p>11월 30일과 1월 1~3일은 주간 시간에만 포함됩니다.</p>
     </div>
     <div id="weekly-selection" role="region" aria-labelledby="week-caption"></div>
   </div>
   <details><summary>주휴와 주간 한도 기준</summary>${t.notes.map(note=>'<p>'+esc(note)+'</p>').join('')}</details>
 </div>`;
 const select=button=>{
   const week=t.weeks[Number(button.dataset.week)];
   lastWeeks.set(panelKey(),button.dataset.week);
   output.querySelectorAll('.weekly-week').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
   output.querySelector('#weekly-selection').innerHTML=weeklyDetail(week,t);
   showWeekSource();
   $('#week-voice').textContent=weeklyDate(week.start)+'부터 '+weeklyDate(week.end)+'까지 선택, 실근로 '+weeklyTime(week.minutes)+', 주휴 '+week.restLabel+(week.limitOver?', 한도 초과':'');
 };
 output.onclick=event=>{
   if(event.target.closest('.calendar-return'))output.querySelector('.weekly-week[aria-pressed=true]').focus();
   const button=event.target.closest('.weekly-week');
   if(button){
     select(button);
     output.querySelector('.weekly-rest').closest('details').open=true;
     if(matchMedia('(max-width:910px)').matches){
       const heading=output.querySelector('#week-caption');
       heading.focus({preventScroll:true});heading.scrollIntoView({block:'start'});
     }
   }
 };
 select(output.querySelector('[data-week="'+(lastWeeks.get(panelKey())||'3')+'"]'));
}
// 검산표의 완료·오류 안내와 주간표 완료 안내가 키보드 초점을 가리지 않도록 한다.
// 안내를 읽던 버튼에 계속 초점이 있을 때만 회전 뒤 위치를 유지한다.
const reportPositions=new WeakMap();
app.addEventListener('focusout',event=>reportPositions.delete(event.target));
function rememberReportButton(button){
 reportPositions.set(button,{notice:timer,width:innerWidth,height:innerHeight,y:scrollY});
}
document.addEventListener('scroll',()=>{
 const button=document.activeElement,view=reportPositions.get(button);
 if(view&&view.width===innerWidth&&view.height===innerHeight&&Math.abs(view.y-scrollY)>1)
   reportPositions.delete(button);
},{passive:true});
function placeDownloadNotice(event){
 const note=$('#message:is(.weekly-saved,.report-saved,.report-error)');
 if(!note)return;
 const resized=event?.type==='resize',button=document.activeElement;
 const report=!note.classList.contains('weekly-saved')&&
   button?.matches('.report .alert button:focus-visible,.report .tabs > button:focus-visible');
 const view=report&&reportPositions.get(button);
 if(resized&&view?.notice===timer){
   const box=button.getBoundingClientRect();
   if(box.top<5||box.bottom>document.documentElement.clientHeight-5)
     button.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
   rememberReportButton(button);
 }
 // 안내가 사라져도 읽던 버튼은 유지하되, 새 초점은 더 이상 기억하지 않는다.
 if(note.hidden)return;
 const shown=timer;
 requestAnimationFrame(()=>{
   if(timer!==shown)return;
   if(note.hidden||!note.matches('.weekly-saved,.report-saved,.report-error'))return;
   const el=document.activeElement;
   if(!el?.matches(':focus-visible'))return;
   if(note.classList.contains('weekly-saved')&&!el.closest('.weekly-view'))return;
   const rect=el.getBoundingClientRect(),height=note.offsetHeight;
   const space=document.documentElement.clientHeight-rect.bottom;
   // 키보드 이동으로 버튼이 드러난 뒤에만 기록한다. 직접 스크롤한 경우 회전으로 다시 켜지 않는다.
   if(!resized&&report&&el===button&&rect.top>=0&&space>=0)rememberReportButton(button);
   note.classList.toggle('above',space<height+10&&rect.top>space);
 });
}
app.addEventListener('focusin',placeDownloadNotice);
window.addEventListener('resize',placeDownloadNotice);
async function readWeekly(act,fromTab=false){
 const output=$('#weekly-output'),r=current();
 if(!output||!canReadWeekly(r,job())||output.hasAttribute('aria-busy'))return;
 const retry=$('[data-do=weekly]');
 const file=act==='weekly-export',download=$('[data-do=weekly-export]');
 if(file&&download.disabled)return;
 // 키보드로 누른 버튼은 비활성화되는 순간 초점을 잃는다.
 const returnFocus=file&&download.matches(':focus-visible');
 const request={contract,id:r.id,revision:r.revision||0};
 const live=()=>state&&output===$('#weekly-output')&&contract===request.contract&&current()===r;
 output.setAttribute('aria-busy','true');
 download.disabled=true;
 if(!file){
   retry.removeAttribute('aria-describedby');
   $('#week-voice').textContent='주간 근로시간 조회 중';
   output.innerHTML='<p>선택한 검산의 주간 근로시간을 불러오고 있습니다.</p>';
 }
 const position=window.scrollY,width=window.innerWidth,height=window.innerHeight;
 // 조회가 끝나기 전에 사용자가 화면을 옮겼다면 그 위치를 유지한다.
 // 이 신호는 입력 감시만 끝낸다. 서버 요청은 그대로 진행한다.
 // 응답을 기다리며 아래쪽 산정 기준으로 이동한 경우 화면 안의 읽던 위치를 기억한다.
 let anchor,top;
 const rememberFocus=()=>{
   const el=document.activeElement;
   if(!file&&el?.matches('.report > details > summary:focus-visible')){
     const rect=el.getBoundingClientRect();
     if(rect.top>=0&&rect.bottom<=window.innerHeight){anchor=el;top=rect.top}
   }
 };
 const watch=new AbortController();
 if(!file||returnFocus){
   const stop=()=>watch.abort();
   const options={signal:watch.signal,passive:true,capture:true};
   for(const type of ['wheel','touchmove','pointerdown'])window.addEventListener(type,stop,options);
   window.addEventListener('keydown',event=>{
     if(returnFocus&&event.key==='Tab')stop();
     if(['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '].includes(event.key))stop();
   },options);
 }
 try{
   const data=await api(act,request,file);
   if(!live())return;
   if(file){
     saveWorkbook(data,contract+'_검산'+r.id+'_주간표_2026-12.xlsx');
     notice('주간표를 만들었습니다. 다운로드 목록에서 확인하세요.');
     $('#message').classList.add('weekly-saved');
     placeDownloadNotice();
   }else{
     validateWeekly(data,request,r.result);
     rememberFocus();
     showWeekly(output,data);
     if(fromTab&&!watch.signal.aborted&&matchMedia('(max-width:760px)').matches&&document.activeElement===$('.tabs .on')){
       $('.tabs').scrollIntoView({block:'start',behavior:'instant'});
     }
   }
 }catch(ex){
   if(ex.officeCancelled)return;
   if(live()){
     rememberFocus();
     output.onclick=null;
     $('#week-voice').textContent='';
     output.innerHTML='<div class="alert" id="weekly-error" role="alert">'+
       (file?'주간표를 받지 못했습니다. ':'')+(ex instanceof TypeError?'실행 창과 서버 연결을 확인하세요.':esc(ex.message))+' 위의 ‘다시 조회’를 눌러 주세요.</div>';
     retry.setAttribute('aria-describedby','weekly-error');
   }
 }finally{
   const moved=watch.signal.aborted;
   watch.abort();
   if(anchor&&anchor===document.activeElement&&live()){
     const delta=anchor.getBoundingClientRect().top-top;
     if(Math.abs(delta)>1)window.scrollBy({top:delta,behavior:'instant'});
   }
   output.removeAttribute('aria-busy');
   download.disabled=!output.querySelector('.weekly-result');
   // 화면 회전으로 높이가 달라진 경우에도 다시 조회와 안내를 함께 보여 준다.
   const resized=window.innerWidth!==width||window.innerHeight!==height;
   const restore=returnFocus&&!moved&&live()&&document.activeElement===document.body&&
     document.hasFocus()&&!document.querySelector('dialog[open]');
   if(restore){
     const target=download.disabled?retry:download;
     target.focus({preventScroll:true});
     const rect=target.getBoundingClientRect();
     if(rect.top<4||rect.bottom>document.documentElement.clientHeight-4)
       target.scrollIntoView({block:'center',inline:'nearest'});
   }
   if((!file||restore)&&!moved&&live()&&document.activeElement===retry&&(window.scrollY===position||resized||restore)){
     const message=output.querySelector('#weekly-error,.weekly-summary');
     if(message&&message.getBoundingClientRect().bottom>document.documentElement.clientHeight-4)
       retry.closest('.weekly-view').scrollIntoView({block:'start',inline:'nearest'});
   }
 }
}
function reportView(r,j){
 const a=r.result,op=resolveOp(r,j);
 const incomplete=a.diff==null||a.items.some(i=>i.declared==null||i.diff==null);
 const different=a.diff!==0||a.items.some(i=>i.diff!==0);
 const blocked=!basisReady(j)||!!j.noticeLedger?.mismatch.length;
 const showClose=state.role==='approver'&&j.batch===r.id&&r.latest&&!j.closed;
 const closing=showClose?closingRow(contract):null;
 const reviewInsurance=needsNoticeReview(a);
 let rows;
 if(tab==='compare')rows=trialView(r,j);
 if(tab==='rounding')rows=roundingView(r,j);
 if(tab==='settlement')rows=settlementView(r,j);
 if(tab==='weekly')rows=weeklyView(r,j);
 if(tab==='changes')rows=changesView(r);
 const gapItem=it=>it.declared==null||it.diff!==0;
 const gapCount=a.items.filter(gapItem).length;
 const offsets=offsettingItems(a);
 if(tab==='wages')rows=table(['지급 항목','계산 근거','산출액','명세액','차이'],a.items.map(it=>[
   esc(it.label)+(gapItem(it)?'<span class="wage-marker">대조 필요</span>':''),
   '<span class="basis">'+esc(it.basis)+'</span>',won(it.amount),
   it.declared==null?'명세 누락':won(it.declared),diffCell(it.diff)
 ]).concat([['합계','선택 항목',won(a.total),won(a.declared),diffCell(a.diff)]]));
 if(tab==='insurance')rows=insuranceView(a.insurance);
 if(tab==='notices')rows=noticesView(r,j);
 if(tab==='days')rows=table(['일자','구분','실근로','유급','유급휴게','법정 초과','학교 가정','휴일','야간'],a.days.map(d=>[esc(d.date),esc(d.kind),d.minutes,d.paid,d.paid_break,d.overtime,d.school_ot,d.holiday,d.night]))+'<p class="note">단위는 분입니다. 11월 30일과 1월 1~3일은 주간 판단에만 씁니다.</p>';
 if(tab==='rules')rows='<div class="row policy-heading"><b>이 검산의 협약 적용 내역</b>'+btn('show-basis','현재 산정 기준과 근거 보기','link','arrow')+'</div>'+
 table(['적용 항목','계산과 확인 기준','적용값'],[
 ['2025년 임금협약','제2~6조 · 부칙 제1·4~6조 · 2026.2.11 체결','후속 미체결 가정'],
 ['월 고정분','기본급·인정 4급간·급식비·직종 수당',won(a.monthly_regular)+'원'],
 ['하반기 상여','세종 학교 7~12월 자격 전부 충족 가정','500,000원'],
 ['명절휴가비','설·추석 각 1,072,250원 · 12월 지급액에서 제외','연 2,144,500원'],
 ['통상시급',won(a.annual_ordinary)+'원 ÷ '+won(a.annual_hours)+'시간',esc(a.hourly)+'원'],
 ['평일 법정 가산','일 8시간·주 40시간 초과분의 50%',a.statutory_ot_min+'분 · '+won(a.statutory_ot_won)+'원'],
 ['학교 가정 가산','실근로 450분 이후 추가분의 50% · 비교차 +'+won(a.local_increment)+'원',a.school_ot_min+'분 · '+won(a.school_ot_won)+'원'],
 ['휴일 중복 검토','8시간 초과에 50% 추가 인정 시 참고액 · 합계에서 제외',won(a.holiday_overlap_review_won)+'원'],
 ['최저임금 비교','보수적 비교액 '+won(a.included)+'원 − '+won(a.minimum)+'원',gap(a.margin)+'원'],
 ['산정 기준','2026년 12월 산정 규칙',esc(a.agreement_ref)]
 ])+'<p class="note">연간 환산액에는 연 상여금 100만 원과 명절휴가비를 포함합니다. 통상시급은 중간 반올림 없이 계산하고 항목별 최종 금액의 원 미만을 올리는 시험 조건입니다.</p>';
 const primary=['wages','insurance','weekly','rules'];
 const makeTab=([k,v])=>'<button type="button" data-do="tab-'+k+'" class="'+(k===tab?'on':'')+'" aria-controls="report-data" aria-pressed="'+(k===tab)+'">'+v+'</button>';
 const tabs=[['wages','수당 대조'],['rounding','시급·가산'],['settlement','지급일·정산'],['insurance','4대보험'],['notices','고지 이력'],['days','일별 근태'],['weekly','주휴 달력'],['rules','협약 근거'],['compare','기준 비교'],['changes','변경 내역']];
 const prev=historyFor().find(h=>h.revision&&h.revision===(r.changes?.base??r.base));
 return `<section class="pane report"><div class="row"><div class="inline"><h2 id="result-title" tabindex="-1" aria-describedby="result-id next-action">검산 결과</h2><span id="result-id" class="stamp">검산 #${r.id} · ${esc(r.origin)}</span></div>
 <div class="actions">${btn('report','검산표 받기',r.revision&&(!isEditor()||j.closed||!r.latest)?'solid':'quiet','down')}${op?btn(op,'정정안 '+decisionName(op),'resolve'):''}${!isEditor()&&r.latest&&!r.revision&&!r.decision?btn('approve','검산 승인','solid','check',!r.eligible||blocked||r.legacyPending||r.submittedBy===state.identity.userId):''}
 ${showClose?btn('close','월 마감','quiet','lock',blocked||!closing?.canClose):''}</div></div>
 ${showClose?closingSummary(closing):''}
 ${!r.latest?'<div class="alert">'+(r.decision?'처리가 끝난 정정안입니다. 변경 내역에서 사유와 시각을 확인하세요.':'이전 검산 결과입니다.')+' '+btn('latest','최신 결과 보기','link')+'</div>':''}
 <dl class="pay-summary" aria-label="급여 대조 요약">
   <div><dt>지급 항목 합계</dt><dd>${won(a.total)}원</dd></div>
   <div><dt>명세서 합계</dt><dd>${a.declared==null?'미대조':won(a.declared)+'원'}</dd></div>
   <div><dt>${offsets?'명세 합계 차이':'명세와 차이'}</dt><dd class="${incomplete||different?'wage-gap':''}">${a.diff==null?'미대조':gap(a.diff)+'원'}<small>${incomplete?'명세 누락':offsets?'항목 차이 '+gapCount+'건':different?'항목 확인':reviewInsurance?'수당 일치':'일치'}</small></dd></div>
 </dl>
 <dl class="minor-pay" aria-label="실근로와 보험 추정액">
   <div><dt>실근로</dt><dd>${mins(a.minutes).trim()}</dd></div>
   <div><dt>보험 본인 추정</dt><dd>${won(a.employee)}원</dd></div>
   <div><dt>보험 기관 추정</dt><dd>${won(a.employer)}원</dd></div>
 </dl>
 <p class="terms">2025년 임금협약 기준 · 후속 협약 미체결과 학교 가산을 가정한 검산액</p>
 ${changeSummary(r,prev)}
 ${noticeMismatch(r,j)}
 ${a.issues.length?'<div class="alert"><b>'+(r.latest?'승인 보류':'검산 당시 확인 사항')+'</b><ul>'+a.issues.map(i=>'<li>'+esc(i.replace(/ 고지액이 비어 있습니다\.$/,' 미고지'))+'</li>').join('')+'</ul>'+(gapCount?btn('first-gap','명세 확인 '+gapCount+'건 · 첫 항목으로','link','arrow'):'')+(reviewInsurance&&tab!=='insurance'?btn('show-insurance','보험 고지 대조 보기','link','arrow'):'')+'</div>':''}
 <div class="tabs" role="group" aria-label="검산 결과 구분">
  ${primary.map(k=>makeTab(tabs.find(([key])=>key===k))).join('')}
  <details class="more-tabs"${primary.includes(tab)?'':' open'}><summary aria-label="더 보기 6개, 시급·가산과 정산 등 세부 메뉴">더 보기<span class="more-count"> 6</span></summary>
   <div>${tabs.filter(([k])=>!primary.includes(k)).map(makeTab).join('')}</div>
  </details>
 </div>
 <div id="report-data" data-panel="${tab}" role="region" aria-label="${tabs.find(([k])=>k===tab)[1]}">
 ${!primary.includes(tab)?'<p class="panel-name">'+tabs.find(([k])=>k===tab)[1]+'</p>':''}
 ${['wages','insurance','notices','days','settlement'].includes(tab)?'<small class="report-unit">단위 '+(tab==='days'?'분':'원')+'</small>':''}
 ${rows}</div>
 <details><summary>산정 기준과 가정</summary>${a.notes.map(n=>'<p>'+esc(n.startsWith('보험별 결정')?'보험별 기준액을 300만 원으로 두고 항목별로 10원 미만을 버렸습니다.':n)+'</p>').join('')}</details></section>`;
}
function basisHold(j){
 return '<div class="alert basis-hold" role="status"><div><b>산정 기준 확인 전까지 검산·승인·마감을 보류합니다.</b>'+
   '<p>'+esc(j.basis?.reason||'이 계약에 적용할 산정 기준이 확인되지 않았습니다.')+'</p></div>'+
   (page==='work'?btn('show-basis','산정 기준 보기','link','arrow'):'')+'</div>';
}
function basisView(){
 const j=job(),b=j.basis||{},a=b.agreement||{};
 const label=value=>esc(value||'미확인');
 const sources=(b.fingerprints||[]).map(row=>'<tr><th scope="row">'+label(row.label)+'</th>'+
   '<td>'+label(row.source)+'</td><td>'+label(row.kind)+'</td><td><code>'+label(row.sha256)+'</code></td></tr>').join('');
 const versions=[['산정 규칙',b.version],['보험 기준',b.insurance],['계약 설정',b.profile]];
 return `<div class="basis-view">
 <section class="pane basis-scope">
 <div class="row"><div class="inline"><h2>${label(b.target||j.label)}</h2>
 <span class="flag ${basisReady(j)?'ok':'wait'}">${basisReady(j)?label(b.review):'검산 보류'}</span></div>
 ${btn('return-work','월별 검산으로','link','arrow')}</div>
 ${basisReady(j)?`
 <div class="basis-periods">
 <div><span>가상 기준 적용 기간</span><strong>${label(b.period?.start)} ~ ${label(b.period?.end)}</strong><small>기준판 ${label(b.edition)}</small></div>
 <div><span>2025년 임금협약</span><strong>${label(a.signed)} 체결</strong><small>최초 만료일 ${label(a.end)}</small></div>
 <div><span>후속 협약</span><strong>${label(a.successor)}</strong><small>${label(a.review)}</small></div>
 </div>
 <div class="basis-versions">${versions.map(([k,v])=>'<div><span>'+k+'</span><b>'+label(v)+'</b></div>').join('')}</div>`:basisHold(j)}
 </section>
 ${b.assumptions?.length?'<section class="pane basis-assumptions"><h2>검산에 사용한 가정</h2><ul>'+b.assumptions.map(v=>'<li>'+esc(v)+'</li>').join('')+'</ul></section>':''}
 <section class="pane basis-fingerprints"><div class="row"><h2>산정 본체와 근거 자료</h2><span class="stamp">SHA-256</span></div>
 ${sources?'<p>내장 파일과 원장의 산정 기준은 이 PC에서 대조합니다. 원문 기록은 검토 당시 자료의 지문입니다.</p>'+
 '<table aria-label="산정 기준별 파일 지문"><thead><tr><th>대상</th><th>자료명</th><th>구분</th><th>지문</th></tr></thead><tbody>'+sources+'</tbody></table>':'<p>대조할 자료 지문이 없습니다.</p>'}
 </section></div>`;
}
const leaveLabels={ALL:'전체',PAID:'유급',UNPAID:'무급',REVIEW:'미정'};
function leaveView(){
 const j=job();
 if(!basisReady(j)||!j.leaveReady)return '<section class="pane"><h2>근태 판정 기준 확인 필요</h2><p>'+
   esc(j.basis?.reason||'근태 사례와 현재 산정 기준을 대조할 수 없습니다.')+'</p>'+btn('show-basis','산정 기준 보기','link','arrow')+'</section>';
 return `<section class="pane leave-view">
   <div class="row"><div><h2>방학·휴가·결근 판정</h2>
   <p>월별 검산과 별개인 가상 사례입니다. 급여와 승인 내역은 그대로 유지됩니다.</p></div>
   ${btn('leave-export','전체 사례 받기','quiet','down',true)}</div>
   <div id="leave-output"></div>
 </section>`;
}
function validateLeave(data,code){
 const rows=data.cases;
 if(data.contract!==code||data.month!=='2026-12'||data.version!=='S01-LEAVE-01'||
    data.readOnly!==true||data.autoPay!==false||!Array.isArray(rows)||rows.length!==8||
    new Set(rows.map(r=>r.id)).size!==rows.length||
    rows.some(r=>r.autoPay!==false||r.amount!==null||!['PAID','UNPAID','REVIEW'].includes(r.status)||
      r.label!==leaveLabels[r.status]||!r.basis?.length||!r.checks?.length||
      !Array.isArray(r.missing)||(r.status==='REVIEW')!==Boolean(r.missing.length))||
    ['PAID','UNPAID','REVIEW'].some(k=>data.counts[k]!==rows.filter(r=>r.status===k).length))
   throw Error('직종과 근태 판정 기준이 일치하지 않습니다. 새로고침 후 확인하세요.');
}
const leaveFlag=r=>'<span class="flag '+({PAID:'ok',UNPAID:'plain',REVIEW:'wait'})[r.status]+'">'+esc(r.label)+'</span>';
function leaveDetail(r){
 const section=(kind,title,lines)=>lines.length?`<div class="leave-${kind}"><h4>${title}</h4>
   <ul>${lines.map(line=>'<li>'+esc(line)+'</li>').join('')}</ul></div>`:'';
 return `<article class="leave-detail" id="leave-detail" data-case-id="${esc(r.id)}" aria-labelledby="leave-title" aria-live="polite">
   <div class="row"><h3 id="leave-title">${esc(r.title)}</h3>${leaveFlag(r)}</div>
   <p class="leave-reason">${esc(r.reason)}</p>
   ${section('missing','판정에 필요한 자료',r.missing)}
   ${section('facts','사례 조건',r.facts)}
   ${section('checks','대조한 기록',r.checks.filter(item=>!r.missing.includes(item)))}
   ${section('basis','판정 근거',r.basis)}
   <small><time>${esc(r.date)}</time> · ${esc(r.groupLabel)} · ${esc(r.id)}</small>
 </article>`;
}
function showLeave(output,data){
 const counts={...data.counts,ALL:data.cases.length};
 output.innerHTML=`<div class="leave-result">
   <div class="leave-toolbar">
     <div class="leave-filters" role="group" aria-label="판정별 사례">
     ${Object.entries(leaveLabels).map(([k,label])=>`<button type="button" data-leave-filter="${k}"
       aria-pressed="${k==='ALL'}" aria-controls="leave-split">${label} <span>${counts[k]}</span></button>`).join('')}</div>
     <p>${esc(data.calendar)}</p>
   </div>
   <div id="leave-split"></div>
   <details><summary>사례 적용 범위와 가정</summary>${data.notes.map(n=>'<p>'+esc(n)+'</p>').join('')}
     <p>${esc(data.job)} · ${esc(data.version)}</p></details>
 </div>`;
 const split=output.querySelector('#leave-split');
 function selectCase(button){
   const row=data.cases.find(r=>r.id===button.dataset.case);
   if(!row)return;
   split.querySelector('.leave-detail')?.remove();
   split.querySelectorAll('.leave-case').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
   button.insertAdjacentHTML('afterend',leaveDetail(row));
 }
 function filter(key){
   output.querySelectorAll('[data-leave-filter]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.leaveFilter===key)));
   const rows=data.cases.filter(r=>key==='ALL'||r.status===key);
   split.innerHTML=rows.map(r=>`<button type="button" class="leave-case" data-case="${esc(r.id)}"
     data-status="${esc(r.status)}" aria-controls="leave-detail">
     <span>${esc(r.groupLabel)}</span><b>${esc(r.title)}</b>${leaveFlag(r)}</button>`).join('');
   if(rows.length)selectCase(split.querySelector('.leave-case'));
   else split.innerHTML='<p role="status">해당 판정의 사례가 없습니다.</p>';
 }
 output.onclick=e=>{
   const choice=e.target.closest('[data-leave-filter]'),button=e.target.closest('.leave-case');
   if(choice)filter(choice.dataset.leaveFilter);
   if(button){
     selectCase(button);
     if(matchMedia('(max-width:760px)').matches)button.scrollIntoView({block:'start'});
   }
 };
 filter('ALL');
}
async function readLeave(act){
 const output=$('#leave-output'),download=$('[data-do=leave-export]'),file=act==='leave-export';
 if(!output||!download||output.hasAttribute('aria-busy')||(file&&download.disabled))return;
 const request={contract};
 const live=()=>state&&page==='leave'&&output===$('#leave-output')&&contract===request.contract;
 output.setAttribute('aria-busy','true');
 download.disabled=true;
 if(!file)output.innerHTML='<p role="status">근태 사례를 불러오고 있습니다.</p>';
 try{
   const data=await api(act,request,file);
   if(!live())return;
   if(file){
     saveWorkbook(data,contract+'_근태사례_2026-12.xlsx');
     notice('전체 근태 사례를 엑셀로 만들었습니다.');
   }else{
     validateLeave(data,request.contract);
     showLeave(output,data);
   }
 }catch(ex){
   if(ex.officeCancelled)return;
   if(!live())return;
   const message=ex instanceof TypeError?'근태 사례를 불러오지 못했습니다. 연결 상태를 확인하세요.':ex.message;
   if(file&&ex.status!==412){notice(message,true);return}
   output.onclick=null;
   output.innerHTML='<div class="alert" role="alert">'+esc(message)+' '+btn('leave','다시 조회','link','refresh')+'</div>';
 }finally{
   output.removeAttribute('aria-busy');
   download.disabled=!output.querySelector('.leave-result');
 }
}
const schoolAmounts=[['total','공제 전 승인액'],['employer','기관 부담 추정'],['cost','예상 총비용'],['employee','본인 부담 추정']];
function schoolValid(s){
 if(!s||s.org!=='S01'||s.month!=='2026-12'||!s.totals||!Array.isArray(s.notes)||
    !/^[0-9a-f]{64}$/.test(s.snapshot)||!Array.isArray(s.rows)||s.rows.length!==s.totals.contracts||
    new Set(s.rows.map(r=>r.contract)).size!==Object.keys(state.profiles).length)return false;
 return s.rows.every(r=>{
   const j=state.profiles[r.contract];
   return j&&j.batch===r.batch&&j.revision===r.revision&&r.included===Boolean(r.batch)&&
     (!r.pending||state.history.some(x=>x.contract===r.contract&&x.id===r.pendingId&&x.latest&&!x.revision));
 })&&schoolAmounts.every(([k])=>s.rows.every(r=>Number.isSafeInteger(r[k]))&&
   s.totals[k]===s.rows.reduce((sum,r)=>sum+(r.included?r[k]:0),0));
}
function schoolRow(r){
 const code=esc(r.contract),label=esc(r.job);
 const hold=r.pending||r.notice>0;
 const action=r.missing?(isEditor()?'자료 입력':'월별 검산'):r.pending?'미결 검산':r.notice?'고지 이력':'검산 보기';
 return `<tr data-contract="${code}">
   <th scope="row">${label}<small>${code}</small></th>
   <td class="school-rev">${r.included?
     '<button type="button" class="link" data-do="school-approved-'+code+'" aria-label="'+label+' 승인 '+r.revision+'판 열기">승인 '+r.revision+'판</button><small>검산 #'+esc(r.batch)+'</small>':
     '<span class="stamp">승인 전</span>'}</td>
   ${schoolAmounts.map(([k,title])=>'<td data-caption="'+title+'" class="school-money school-'+k+'">'+(r.included?won(r[k])+'원':'—')+'</td>').join('')}
   <td class="school-state"><span class="flag ${hold?'wait':r.closed||r.included?'ok':''}">${esc(r.state)}</span>
     ${r.pending?'<small>미결 #'+esc(r.pendingId)+'</small>':''}
     ${r.reason?'<small>'+esc(r.reason)+'</small>':''}
     <button type="button" class="link" data-do="school-open-${code}" aria-label="${label} ${action}">${action}${ico('arrow')}</button>
   </td></tr>`;
}
function schoolView(){
 const s=state.school;
 if(!schoolValid(s))return '<section class="pane school-view"><h2>학교 집계 보류</h2>'+
   '<p role="status">승인 내역과 산정 기준을 대조할 수 없습니다. 기준을 확인하고 새로고침하세요.</p>'+
   btn('show-basis','산정 기준 보기','link','arrow')+'</section>';
 const t=s.totals;
 return `<section class="pane school-view" aria-labelledby="school-title">
   <div class="row"><div><h2 id="school-title">${esc(s.org)} 가상 학교 · 12월 승인 현황</h2>
     <p>계약마다 최신 승인판 1건을 합산합니다. 정정안이 미결이어도 기존 승인액은 유지됩니다.</p></div>
     ${btn('school-export','집계표 받기','solid','down')}</div>
   <dl class="school-summary">${schoolAmounts.map(([k,title])=>'<div class="school-'+k+'"><dt>'+title+'</dt><dd>'+won(t[k])+'원</dd></div>').join('')}</dl>
   <p class="note">예상 총비용은 공제 전 승인액과 기관 부담 추정액을 더한 금액입니다. 본인 부담은 따로 더하지 않습니다.</p>
   <div class="school-counts">
     <span>승인 <b>${won(t.approved)} / ${won(t.contracts)}계약</b></span>
     <span class="${t.pending?'amber':''}">미결 <b>${won(t.pending)}건</b> (보류 ${won(t.held)}건 포함)</span>
     <span>미접수 <b>${won(t.missing)}건</b></span>
     <span class="${t.notice?'amber':''}">고지 차이 <b>${won(t.notice)}계약</b></span>
     <span>마감 <b>${won(t.closed)}계약</b></span>
   </div>
   <table class="school-table" aria-label="계약별 최신 승인액과 진행 상태">
    <thead><tr><th scope="col">직종 · 계약</th><th scope="col">최신 승인판</th>
      ${schoolAmounts.map(([,title])=>'<th scope="col">'+title+'</th>').join('')}<th scope="col">진행 상태</th></tr></thead>
    <tbody>${s.rows.map(schoolRow).join('')}</tbody>
   </table>
   <p class="note">승인판을 누르면 집계에 포함한 내역이 열립니다. 미결 검산은 진행 상태에서 확인하세요.</p>
   <details><summary>집계 기준과 가정</summary>${s.notes.map(line=>'<p>'+esc(line)+'</p>').join('')}</details>
 </section>`;
}
async function schoolExport(){
 const s=state.school;
 if(page!=='school'||!schoolValid(s))return;
 try{
   const file=await api('school-export',{snapshot:s.snapshot},true);
   if(state?.school!==s||page!=='school')return;
   saveWorkbook(file,s.org+'_학교집계_'+s.month+'.xlsx');
   notice('학교 집계표를 엑셀로 만들었습니다.');
 }catch(ex){
   if([409,412].includes(ex.status)&&state?.school===s){
     state.school=null;render();
     await reload();
   }
   throw ex;
 }
}
const checkLabels={ok:'확인',block:'해결 필요',wait:'대기',review:'검토'};
const closingStates={ready:'시범 마감 가능',blocked:'마감 보류',closed:'마감 완료'};
const closingCodes=['data','basis','approval','notice','correction','settlement'];
const validStamp=s=>typeof s==='string'&&/^[0-9a-f]{64}$/.test(s);
function validClosing(s){
 if(!s||s.org!=='S01'||s.month!=='2026-12'||s.realPay!==false||!s.totals||
   !Array.isArray(s.rows)||s.rows.length!==2||new Set(s.rows.map(r=>r?.contract)).size!==2)return false;
 const count=n=>Number.isSafeInteger(n)&&n>=0;
 for(const r of s.rows){
   const j=state.profiles[r?.contract];
   if(!j||!['A01','C01'].includes(r.contract)||j.label!==r.job||j.revision!==r.revision||
     j.batch!==r.batch||j.cursor!==r.cursor||j.closed!==r.closed||
     !Object.hasOwn(closingStates,r.state)||r.closed!==(r.state==='closed')||
     r.canClose!==(r.state==='ready')||!Array.isArray(r.checks)||r.checks.length!==closingCodes.length||
     !closingCodes.every(code=>r.checks.some(c=>c?.code===code&&Object.hasOwn(checkLabels,c.level)&&
       typeof c.label==='string'&&typeof c.detail==='string')))return false;
   const a=r.post;
   if(a&&(!r.batch||a.paymentDate!==null||a.payday!=='2026-12-17'||a.reviewDate!=='2026-12-31'||
     ![a.onDate,a.after,a.review,a.reportedPaid,a.days].every(count)||a.onDate+a.after!==a.review))return false;
   if(r.canClose&&(!a||!validStamp(r.snapshot)||!basisReady(j)||j.noticeLedger?.mismatch?.length||
       r.checks.some(c=>c.level==='block'||c.level==='wait')))return false;
 }
 const t=s.totals;
 return Object.keys(closingStates).every(k=>t[k]===s.rows.filter(r=>r.state===k).length)&&
   t.reviewContracts===s.rows.filter(r=>r.post?.review>0).length&&count(t.review)&&
   t.review===s.rows.reduce((sum,r)=>sum+(r.post?.review||0),0);
}
function closingRow(code){
 const s=state.closing;
 return validClosing(s)?s.rows.find(r=>r.contract===code):null;
}
function closingSummary(r){
 const reason=r?.checks.find(c=>c.level==='block');
 const label=r?closingStates[r.state]:'점검표 확인 필요';
 const info=r?.canClose?'정산 검토액 '+won(r.post.review)+'원 · 실제 지급은 별도 처리합니다.':
   reason?.detail||'산정 기준과 마감 점검표를 다시 확인하세요.';
 return '<div class="closing-summary"><span class="flag '+(r?.canClose?'ok':'wait')+'">'+label+
   '</span><span>'+esc(info)+'</span>'+btn('closing-show','점검표 보기','link','arrow')+'</div>';
}
function closingContract(r){
 const a=r.post,code=r.contract,label=esc(r.job);
 const note=a?`<div class="closing-settlement">
   <div>승인 ${r.revision}판 정산 검토액 <b class="closing-review">${won(a.review)}원</b></div>
   <span>12월 17일 당일 ${won(a.onDate)}원 · 이후 ${won(a.after)}원</span>
   <span>명세 기지급 입력액 ${won(a.reportedPaid)}원 · 별도 대조</span>
 </div>`:'<div class="closing-settlement empty-review">정산 검토액은 승인판을 대조한 뒤 표시합니다.</div>';
 const jump=r.checks.some(c=>c.code==='notice'&&c.level==='block')&&r.batch?'고지 이력 보기':'월별 검산 열기';
 return `<article class="closing-row" data-contract="${code}" data-state="${r.state}" aria-labelledby="closing-${code}">
   <div class="row"><h3 id="closing-${code}">${label} <small>${code}</small></h3>
    <span class="flag ${r.closed?'':r.canClose?'ok':'wait'}">${closingStates[r.state]}</span></div>
   <ul>${r.checks.map(c=>`<li class="closing-check" data-code="${c.code}" data-level="${c.level}">
    <b>${esc(c.label)}</b><span>${checkLabels[c.level]}</span><div>${esc(c.detail)}</div></li>`).join('')}</ul>
   ${note}
   <button class="link" type="button" data-do="closing-open-${code}" aria-label="${label} ${jump}">${jump}${ico('arrow')}</button>
 </article>`;
}
function closingView(){
 const s=state.closing,valid=validClosing(s);
 const title=`<div class="row"><h2 id="closing-title" tabindex="-1">마감 전 점검표</h2>
   ${btn('closing-export','점검표 받기','quiet','down',!valid||!validStamp(s.snapshot))}</div>`;
 const content=valid?`<div class="closing-counts">
    <span>시범 마감 가능 <b>${s.totals.ready}건</b></span>
    <span>마감 보류 <b>${s.totals.blocked}건</b></span>
    <span>마감 완료 <b>${s.totals.closed}건</b></span>
    <span class="closing-total">정산 검토 ${s.totals.reviewContracts}건 <b>${won(s.totals.review)}원</b></span>
   </div>
   <p class="closing-guide">12월 17일 당일과 이후 발생한 수당은 31일에 별도로 검토합니다. 시범 마감은 검산 기록을 잠그며 실제 지급을 실행하지 않습니다.</p>
   <div class="closing-grid">${s.rows.map(closingContract).join('')}</div>`:
  '<p role="status">마감 기준과 원장을 대조할 수 없습니다. 새로고침 후 다시 확인하세요.</p>';
 return '<section class="pane closing-view" aria-labelledby="closing-title">'+title+content+'</section>';
}
async function closingChanged(ex,from){
 if(![409,412].includes(ex.status)||!state||state.closing!==from)throw ex;
 // Retire both snapshots before requesting the new ledger, even if refresh fails.
 state.closing=null;state.school=null;selected=null;tab='wages';render();
 await reload();
 notice('마감 점검 내용이 바뀌었습니다. 최신 내역을 확인한 뒤 다시 진행하세요.',true);
}
async function closingExport(){
 const s=state.closing;
 if(page!=='school'||!validClosing(s)||!validStamp(s.snapshot))return;
 try{
   const file=await api('closing-export',{snapshot:s.snapshot},true);
   if(state?.closing!==s||page!=='school')return;
   saveWorkbook(file,s.org+'_마감점검표_'+s.month+'.xlsx');
   notice('마감 점검표를 엑셀로 만들었습니다.');
 }catch(ex){await closingChanged(ex,s)}
}
async function closeContract(p){
 const s=state.closing,r=closingRow(p.contract);
 if(state.role!=='approver'||!r?.canClose||p.id!==r.batch||!current()?.latest)return;
 const summary=r.job+' · 승인 '+r.revision+'판 · 검산 #'+r.batch+
   '\n마감 보류 항목 없음 · 정산 검토액 '+won(r.post.review)+'원'+
   '\n정산 검토와 실제 지급은 별도로 진행합니다.'+
   '\n\n시범 마감 후 정정과 추가 승인이 영구히 잠깁니다. 이 원장에서는 다시 열 수 없습니다.';
 if(!await confirmTask('12월 계약을 시범 마감할까요?',summary)||state?.closing!==s||contract!==p.contract)return;
 try{
   const result=await api('close',{...p,closingSnapshot:r.snapshot});
   if(state?.closing!==s)return;
   selected=result.id;tab='wages';
 }catch(ex){await closingChanged(ex,s);return}
 await reload();notice('계약을 마감했습니다.');
}
// 처리 사유 바로가기는 복귀 안내에 표시한 정정안만 찾는다.
// 접수 순서와 현재 승인판은 다를 수 있으므로 첫 행이나 승인판을 대신 선택하지 않는다.
function focusDecisionLog(){
 const id=job().cursor;
 if(!Number.isSafeInteger(id))return false;
 const record=historyFor().find(r=>r.id===id);
 if(!record?.decision)return false;
 const link=$('.history-log [data-do="view-'+id+'"]');
 const row=link?.closest('tr');
 const info=row?.querySelector('.decision-info');
 if(!info)return false;
 const reason=info.querySelector('b'),when=info.querySelector('span');
 if(!reason||!when)return false;
 info.tabIndex=-1;
 info.setAttribute('role','group');
 info.setAttribute('aria-label','검산 #'+id+' 정정안 '+decisionName(record.decision.op));
 reason.id='history-action-reason';
 when.id='history-action-time';
 info.setAttribute('aria-describedby','history-action-reason history-action-time');
 const rect=info.getBoundingClientRect(),number=link.getBoundingClientRect();
 const height=document.documentElement.clientHeight;
 if(rect.top<6||rect.bottom>height-6||number.top<6){
   // 행 바깥 여백을 제외하고 검산 번호부터 처리 시각까지 함께 보이는지 확인한다.
   const target=rect.bottom-number.top+12<=height?row:info;
   target.scrollIntoView({block:'center',inline:'nearest'});
 }
 info.scrollIntoView({block:'nearest',inline:'nearest'});
 info.focus({preventScroll:true});
 return true;
}
function logbook(){
 const users=r=>'<span class="record-users">접수 '+esc(r.submittedBy||'번호 미기록')+
   (r.revision?' · 승인 '+esc(r.approvedBy||'번호 미기록'):'')+'</span>';
 const actor=e=>{
   const role=({editor:'입력',approver:'승인',guest:'미인증'})[e.actor]||'시스템';
   if(!e.userId)return role+(['editor','approver'].includes(e.actor)?' · 이전 기록':'');
   return role+' '+esc(e.userId)+'<span class="audit-org">'+esc(e.org)+'</span>';
 };
 const rows=historyFor().map(r=>[btn('view-'+r.id,'#'+r.id+' 열기','link'),dateText(r.made),esc(r.origin)+users(r),won(r.result.total),diffCell(r.result.diff),
   status(r)+(r.decision?decisionInfo(r.decision):'')]);
 return '<section class="pane history-log"><h2>검산과 승인 내역</h2>'+(rows.length?table(['번호','접수 시각','구분·담당자','산출액','차이','판정·처리 내역'],rows):'<p>접수한 내역이 없습니다.</p>')+'</section><section class="pane audit-log"><h2>최근 활동</h2><p>두 직종의 최근 활동을 최대 80건까지 표시합니다.</p>'+table(['순번','기록 시각','담당자·학교','작업','대상 번호·상태'],state.events.map(e=>[e.id,dateText(e.made),actor(e),esc(e.action),esc(e.subject)||'–']))+'</section>';
}
function recoveryView(){
 const data=state.recovery;
 const codes=['A01','C01'];
 const match=data?.state==='match'&&data.org===state.identity.org&&
   Array.isArray(data.heads)&&data.heads.length===codes.length&&
   Number.isSafeInteger(data.eventCount)&&data.eventCount>=0&&data.eventCount===state.count&&
   codes.every(code=>{
     const row=data.heads.find(h=>h?.contract===code),p=state.profiles[code];
     return row&&p&&Number.isSafeInteger(row.revision)&&row.revision>=0&&
       (row.revision===0?row.batch===null:Number.isSafeInteger(row.batch)&&row.batch>0)&&
       row.revision===p.revision&&row.batch===p.batch;
   });
 const title='<h2 id="recovery-heading">복구 기준 대조</h2>';
 if(!match)return '<section class="pane recovery-check" aria-labelledby="recovery-heading"><div class="row">'+title+
   '<span class="flag wait recovery-status">확인 필요</span></div><p>승인판과 감사 기록을 확인하지 못했습니다. 새로고침한 뒤 다시 확인하세요.</p></section>';
 const rows=codes.map(code=>{
   const {revision,batch}=data.heads.find(h=>h.contract===code);
   return `<div class="recovery-head" data-contract="${code}">
     <span>${esc(state.profiles[code].label)} · ${code}</span>
     <strong class="recovery-revision">${revision?'승인 '+revision+'판':'승인 전'}</strong>
     <span class="recovery-batch">${revision?'검산 #'+batch:'승인 기록 없음'}</span>
   </div>`;
 }).join('');
 return `<section class="pane recovery-check" aria-labelledby="recovery-heading">
   <div class="row">${title}<span class="flag ok recovery-status">${ico('check')} 일치</span></div>
   <p>현재 원장의 최신 승인판과 마지막 감사 기록을 이 PC에 따로 보관한 기준과 대조했습니다.</p>
   <div class="recovery-grid">${rows}
     <div><span>감사 이력</span><strong class="recovery-events">${won(data.eventCount)}건</strong><span>마지막 기록 일치</span></div>
   </div>
   <p class="recovery-limit">이 PC의 원장과 복구 기준을 같은 시점의 과거 사본으로 함께 교체하면 변경을 감지할 수 없습니다.</p>
 </section>`;
}
function releaseVerified(){
 const r=state?.release;
 return r?.stage==='P40'&&r.status==='verified'&&r.pending===11&&
   [r.files,r.tests,r.linked].every(n=>Number.isSafeInteger(n)&&n>0)&&r.linked<=r.tests;
}
function releaseView(){
 const r=state.release;
 const title='<h2 id="release-title">배포본 확인</h2>';
 if(!releaseVerified()){
   const source=r?.stage==='P40'&&r.status==='source';
   const detail=source?'개발용 파일에서는 배포 시점의 증빙을 확인할 수 없습니다.':
     '내장 파일과 검토 증빙을 대조하지 못했습니다. 원본 배포본을 확인한 뒤 다시 실행하세요.';
   return `<section class="pane release-panel" aria-labelledby="release-title">
     <div class="row">${title}<span class="flag wait release-status">${source?'개발용':'확인 필요'}</span></div>
     <p class="release-note">${detail}</p></section>`;
 }
 return `<section class="pane release-panel" aria-labelledby="release-title">
   <div class="row">${title}<span class="flag ok release-status">${ico('check')} P40 대조 완료</span></div>
   <p>단일 PC에서 가상 자료로 시험한 배포판입니다. 현재 내장 파일의 지문이 배포 시점의 기록과 일치합니다.</p>
   <dl class="release-metrics">
     <div><dt>내장 파일 대조</dt><dd>${won(r.files)}개</dd></div>
     <div><dt>자동시험 통과</dt><dd>${won(r.tests)}건</dd></div>
     <div><dt>검증표 연결 시험</dt><dd>${won(r.linked)}건</dd></div>
     <div><dt>기관 심사 전</dt><dd>${won(r.pending)}개</dd></div>
   </dl>
   <details class="gate-list"><summary>기관 심사 전 11건 · 담당자와 할 일</summary><p>가상 자료 시험 결과와 별도로 기관의 검토가 필요합니다. 실제 업무망 전환은 보류 중입니다.</p><ol>
<li><strong>G01　사업 유형·보안성 검토</strong><span><b>사업 책임자</b> · 도입 범위와 보안 부서의 검토 경로를 문서로 정합니다.</span></li>
<li><strong>G02　업무정보와 환경 분류</strong><span><b>업무·보안 담당</b> · 입력 파일, 원장, 출력물과 처리하는 PC의 등급을 정합니다.</span></li>
<li><strong>G03　개인정보 처리 검토</strong><span><b>개인정보 담당</b> · 필수 항목, 처리 근거, 보관 기간과 파기 절차를 정합니다.</span></li>
<li><strong>G04　배치·연계·통신 경계</strong><span><b>네트워크 담당</b> · 실제 망 구성과 파일을 주고받을 수 있는 경로를 승인받습니다.</span></li>
<li><strong>G05　기관 계정과 직무 분리</strong><span><b>인증 담당</b> · 기관 계정, 다중 인증, 직무별 권한과 인사이동 시 회수를 확인합니다.</span></li>
<li><strong>G06　서버와 전송 보호</strong><span><b>서버 담당</b> · 운영 서버의 인증서, 업데이트와 접속 가능한 단말을 확인합니다.</span></li>
<li><strong>G07　암호화와 키 분리</strong><span><b>암호키 관리 담당</b> · Windows 사용자별 원장 보호와 키 보관을 확인하고 기관 키 관리·복구 기준을 검토합니다.</span></li>
<li><strong>G08　단말과 반입 파일 검사</strong><span><b>단말 보안 담당</b> · 승인된 단말과 매체에서 파일 검사, 격리 및 복구 절차를 확인합니다.</span></li>
<li><strong>G09　독립된 감사·사고 대응</strong><span><b>보안관제 담당</b> · Windows 응용 프로그램 로그 대조를 확인하고 별도 관제 서버 이관과 경보를 시험합니다.</span></li>
<li><strong>G10　거래·장애·재난 복구</strong><span><b>운영·DB 담당</b> · 기관의 허용 복구 시간과 손실 범위를 정하고 복원 후 원장을 대조합니다.</span></li>
<li><strong>G11　적용 판정과 잔여 위험</strong><span><b>기관 결정권자</b> · 미결 위험의 담당자와 기한을 정하고 기관의 사용 범위 결정을 받습니다.</span></li>
</ol></details>
 </section>`;
}
function evidenceView(){
 const action=!releaseVerified()?'<p class="evidence-role">'+ico('lock')+'배포본 확인 후 증빙을 받을 수 있습니다.</p>':state.role==='approver'
   ?btn('evidence-export','검토 증빙 받기 (ZIP)','solid','down')
   :'<p class="evidence-role">'+ico('lock')+'로그아웃 후 승인 담당자로 접속하면 증빙을 받을 수 있습니다.</p>';
 return `<section class="pane evidence-panel" aria-labelledby="evidence-title">
   <div class="row"><h2 id="evidence-title">N²SF 검토 증빙</h2><span class="flag">배포 시점 자료</span></div>
   <p>검증표의 각 항목에서 관련 자동시험, 근거 파일의 SHA-256 지문과 미검토 사항을 확인하세요.</p>
   <div class="evidence-scope">
     <div><strong>D01–D20</strong><span>자체 점검 <b>20개</b></span></div>
     <div><strong>G01–G11</strong><span>기관 검토 전 <b>11개</b></span></div>
   </div>
   <div class="evidence-action"><p>공식 판정은 기관에서 별도로 진행합니다. 증빙에는 원장과 개인정보가 포함되지 않습니다.</p>${action}</div>
 </section>`;
}
async function exportEvidence(){
 const button=$('.evidence-panel [data-do=evidence-export]');
 if(!button||button.disabled||page!=='security'||state?.role!=='approver'||!releaseVerified()||evidenceRequest)return;
 const request=new AbortController();
 evidenceRequest=request;
 const live=()=>evidenceRequest===request&&button.isConnected&&state?.role==='approver'&&releaseVerified()&&page==='security';
 button.disabled=true;button.setAttribute('aria-busy','true');
 try{
   const file=await api('evidence',{},true,request.signal);
   if(!live())return;
   if(file.type!=='application/zip'||!file.size)throw Error('증빙 파일을 확인할 수 없습니다. 배포본을 확인하세요.');
   saveWorkbook(file,'세종_보안검토_증빙.zip');
   notice('검토 증빙을 내려받습니다. 압축을 풀어 내용을 확인하세요.');
 }catch(ex){
   if(live()&&!ex.expired)notice(ex instanceof TypeError?'실행 창과 서버 연결을 확인하세요.':ex.message,true);
 }finally{
   if(evidenceRequest===request)evidenceRequest=null;
   button.removeAttribute('aria-busy');button.disabled=false;
 }
}
function storageView(){
 const ok=state.vault78?.checked===true&&Number.isSafeInteger(state.count)&&state.vault78.auditCount===state.count;
 return '<section class="pane vault78"><h2>원장 보호 확인</h2>'+
 (ok?'<p><b>G07　암호화 저장</b>　원장과 복구 사본을 Windows 사용자별로 암호화하고 키를 자격 증명 관리자에 따로 보관합니다.</p>'+
 '<p><b>G09　외부 기록 대조</b>　조회 시점의 원장 이력 '+won(state.count)+'건을 Windows 응용 프로그램 로그의 최신 기록과 대조했습니다.</p>'+
 '<p>이 PC의 프로그램 외부에 기록합니다. 다른 서버로 전송하지 않습니다. 내려받은 엑셀은 별도로 보관하세요.</p>':
 '<p>이 실행 환경에서는 P80 보호 상태를 확인할 수 없습니다. 설치판에서 다시 확인하세요.</p>')+'</section>';
}
function security(){
 return storageView()+recoveryView()+releaseView()+evidenceView()+'<section class="pane security-checks"><div class="row"><h2>원장 및 접속 상태</h2><span class="flag ok">단일 PC</span></div>'+
 '<div class="session-scope"><div><span>담당 학교</span><strong>'+esc(state.identity.org)+'</strong></div>'+
 '<div><span>가상 사용자</span><strong>'+esc(state.identity.userId)+'</strong></div>'+
 '<div><span>현재 역할</span><strong>'+(isEditor()?'입력':'승인')+' 담당자</strong></div></div>'+
 '<p>서버에서 담당 학교와 역할을 확인합니다. 본인이 접수한 검산은 다른 담당자가 승인합니다.</p>'+
 table(['대상','검사 기준','확인 결과'],[
 ['접속 범위','브라우저가 연결한 호스트',esc(location.hostname)],
 ['원장 서명','입력·승인·발행·마감·요청 HMAC','검증 통과'],
 ['감사 이력','연결 서명과 순번 검증',state.count+'건 확인'],
 ['저장소','quick_check',state.integrity?'정상':'점검 필요'],
 ['세션','역할 분리 · 위조 요청 방지','미사용 15분'],
 ['편집 서식','정정본 서명 · 승인판 일치','1회 / 24시간'],
 ['산정 규칙 지문','A01 · C01',state.profiles.A01.policy+' · '+state.profiles.C01.policy]])+
 '</section><section class="pane"><h2>기관 보안 검토</h2><p>이 PC에서는 가상 사용자와 접속 코드로 역할을 구분합니다. 한 사람이 두 코드를 모두 사용할 수 있어 실제 담당자의 신원은 확인할 수 없습니다. 기관 계정 연동, 저장 암호화, 중앙 감사와 복구는 별도 검토 항목입니다.</p></section>';
}
function saveWorkbook(data,name){
 const url=URL.createObjectURL(data),a=document.createElement('a');
 downloadUrls.add(url);
 a.href=url;a.download=name;a.click();setTimeout(()=>{if(downloadUrls.delete(url))URL.revokeObjectURL(url)},60000);
}
function selectedFile(k){
 const f=$('#'+k).files[0];
 if(!f){
   if(k==='attendance'||k==='allowance'){
     const name=k==='attendance'?'근태표':'수당명세서';
     throw Object.assign(Error(name+'가 없습니다. 2MB 이하의 .xlsx 파일을 선택하세요.'),{missingInput:$('#'+k)});
   }
   $('#'+k).focus();
   throw Error(({attendance:'근태표',allowance:'수당명세서',workbook:'정정본'}[k]||'엑셀')+' 파일을 선택한 뒤 다시 검산하세요.');
 }
 if(!f.name.toLowerCase().endsWith('.xlsx')||f.size>2097152)throw Error('파일을 선택하세요. .xlsx 형식으로 2MB까지 올릴 수 있습니다.');
 return f;
}
function fileBase64(f){
 return new Promise((resolve,reject)=>{let reader=new FileReader();reader.onerror=()=>reject(Error('파일을 읽지 못했습니다. 파일이 열리는지 확인한 뒤 다시 선택하세요.'));reader.onload=()=>resolve(reader.result.split(',')[1]);reader.readAsDataURL(f)});
}
function confirmTask(title,body,op=null){
 const box=$('#confirm'),input=$('#decision-reason');
 $('#q').textContent=title;$('#details').textContent=body;
 $('#decision-field').hidden=!op;input.disabled=!op;
 input.replaceChildren(new Option('사유를 선택하세요',''));
 if(op){
   $('#decision-field label').firstChild.textContent=decisionName(op)+' 사유 ';
   for(const reason of state.decisionReasons[op])input.add(new Option(reason,reason));
 }
 input.value='';box.returnValue='';box.showModal();
 if(op)input.focus();
 return new Promise(resolve=>box.onclose=()=>{
   const confirmed=box.returnValue==='ok';
   resolve(confirmed&&(op?input.value:true));
 });
}
app.addEventListener('keydown',e=>{
 // 초점이 돌아왔을 때 누르고 있던 Enter로 다시 요청하지 않는다.
 if(e.repeat&&e.key==='Enter'&&e.target.closest('[data-do=weekly-export],[data-do=weekly]')){
   e.preventDefault();
   return;
 }
 if(e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
 if(e.key==='Escape'&&e.target.matches('.notice-table tr[data-notice-check][tabindex="0"]')){
   const tabButton=$('.tabs .on[data-do="tab-insurance"]');
   if(tabButton){
     e.preventDefault();
     focusInView(tabButton);
   }
   return;
 }
 const item=e.target.closest('.tabs button,.weekly-week');
 if(!item)return;
 const calendar=item.matches('.weekly-week');
 const list=[...app.querySelectorAll(calendar?'.weekly-week':'.tabs button')]
   .filter(el=>!el.closest('details:not([open])')&&el.getClientRects().length);
 const step=calendar?['ArrowUp','ArrowDown']:['ArrowLeft','ArrowRight'];
 const i=list.indexOf(item);
 const index=({[step[0]]:(i+list.length-1)%list.length,[step[1]]:(i+1)%list.length,Home:0,End:list.length-1})[e.key];
 if(!Number.isInteger(index))return;
 e.preventDefault();
 list[index].focus();
});
function focusResult(){
 const heading=$('#result-title');
 if(!heading)return;
 heading.focus({preventScroll:true});
 ($('.work-context')||heading).scrollIntoView({block:'start'});
}
// 현재 화면의 개수만 확인한다. 파일과 파일명은 다른 화면이나 세션으로 옮기지 않는다.
function pendingFiles(){
 if(!state||state.role!=='editor')return 0;
 // 일괄 접수는 파일 선택기를 바로 비우므로 화면에 남긴 목록을 센다.
 if(page==='bulk')return app.querySelectorAll('#bulk-list > li').length;
 return [...app.querySelectorAll('input[type=file]')].reduce((n,el)=>n+el.files.length,0);
}
window.addEventListener('beforeunload',e=>{
 if(!pendingFiles())return;
 e.preventDefault();e.returnValue=true;
});
// 짧은 화면에서는 초점 테두리까지 보이도록 한다. 이미 보이는 칸은 움직이지 않는다.
function focusInView(el){
 const bounds=(el.closest('.pick')||el).getBoundingClientRect();
 if(bounds.top<6||bounds.bottom>document.documentElement.clientHeight-6){
   el.scrollIntoView({block:'center',inline:'nearest'});
 }
 el.focus({preventScroll:true});
}
function checkSelection(origin,action,question,proceed){
 if($('#discard-choice')||waiting||recoveryLocked||!state)return;
 const count=pendingFiles();
 if(!count){proceed();return}
 const epoch=sessionEpoch;
 // 업무 결재창과 분리한다. 세션 종료 시 app 내용과 함께 제거된다.
 const box=document.createElement('dialog');
 box.id='discard-choice';
 box.setAttribute('aria-labelledby','discard-title');box.setAttribute('aria-describedby','discard-text');
 box.innerHTML='<form method="dialog"><h2 id="discard-title"></h2><p id="discard-text"></p>'+
   '<div class="discard-actions"><button value="cancel" class="solid" autofocus>선택 유지</button>'+
   '<button value="ok" class="quiet"></button></div></form>';
 box.querySelector('h2').textContent=question;
 box.querySelector('p').textContent=action==='예제로 검산'?
   '선택한 파일 '+count+'개 대신 예제의 검산 결과를 저장합니다. 파일 선택은 해제됩니다.':
   '선택한 파일 '+count+'개는 목록에서 빠집니다.\n원본 파일은 그대로 남습니다.';
 box.querySelector('[value=ok]').textContent=action;
 // 확인창의 양 끝에서만 순환한다. Esc와 브라우저 단축키는 그대로 둔다.
 const keep=box.querySelector('[value=cancel]'),leave=box.querySelector('[value=ok]');
 box.onkeydown=e=>{
   if(e.key!=='Tab'||e.ctrlKey||e.altKey||e.metaKey||e.isComposing)return;
   if(e.target!==(e.shiftKey?keep:leave))return;
   e.preventDefault();
   (e.shiftKey?leave:keep).focus();
 };
 box.onclose=()=>{
   const live=box.isConnected&&origin.isConnected&&sessionEpoch===epoch&&state&&!recoveryLocked&&!waiting;
   box.remove();
   if(!live)return;
   if(box.returnValue==='ok'&&pendingFiles()===count)proceed();
   else focusInView(origin);
 };
 app.append(box);box.showModal();
}
const leaveActions={
 'bulk-open':'엑셀 일괄 접수로','hwpx-open':'한글 명세서로','bulk-back':'월별 검산으로','hwpx-back':'월별 검산으로',
 'trial-approved':'승인판으로','show-basis':'산정 기준으로','decision-log':'처리 이력으로','closing-show':'점검표로',
 'nav-work':'월별 검산으로','nav-history':'처리 이력으로','nav-school':'학교 집계로','nav-basis':'산정 기준으로',
 'nav-security':'보안 점검으로','nav-leave':'근태 사례로','review-latest':'최신 변경 내역으로','latest':'최신 결과로'
};
app.addEventListener('click',e=>{
 const origin=e.target.closest('[data-do]'),act=origin?.dataset.do;
 if(!act||waiting||$('#discard-choice'))return;
 // 같은 검산표를 다시 누르면 입력 칸과 펼친 내용도 그대로 둔다.
 if(act==='nav-work'&&page==='work'&&pendingFiles()){window.scrollTo(0,0);return}
 if(leaveActions[act])checkSelection(origin,'이동',leaveActions[act]+' 이동할까요?',()=>performAction(act));
 else if(act==='refresh')checkSelection(origin,'새로고침','검산표를 새로고침할까요?',()=>performAction(act));
 else if(act==='sample')checkSelection(origin,'예제로 검산','예제로 검산할까요?',()=>performAction(act));
 else performAction(act);
});
function performAction(act){
 if(act==='choose-files'){
   const box=$('#reselect');
   if(!box||!isEditor()||!basisReady(job()))return;
   box.open=true;
   const first=['#attendance','#allowance'].map($).find(el=>!el.files.length);
   box.scrollIntoView({block:'start'});
   focusInView(first||box.querySelector('[data-do=upload]'));return;
 }
 if(act==='return-result'){focusResult();return}
 if(act==='first-gap'){
   if(tab!=='wages')$('[data-do=tab-wages]').click();
   const row=$('.wage-marker')?.closest('tr');
   if(row){row.tabIndex=-1;row.focus({preventScroll:true});row.scrollIntoView({block:'center'})}
   return;
 }
 if(['bulk-open','bulk-back','hwpx-open','hwpx-back'].includes(act)){
   if(!isEditor()||!basisReady(job()))return;
   const mode=act.split('-')[0];
   page=act.endsWith('-open')?mode:'work';render();window.scrollTo(0,0);
   $(page==='bulk'?'#bulk-files':page==='hwpx'?'#hwpx-form':'#'+mode+'-open').focus({preventScroll:true});
   return;
 }
 if(act==='compare'||act==='compare-export'){run(()=>compareTrial(act));return}
 if(act==='rounding'||act==='rounding-export'){run(()=>compareRounding(act));return}
 if(act==='settlement'||act==='settlement-export'){void readSettlement(act);return}
 if(act==='weekly'||act==='weekly-export'){void readWeekly(act);return}
 if(act==='leave'||act==='leave-export'){void readLeave(act);return}
 if(act==='trial-approved'){
   const approved=historyFor().find(r=>r.id===job().batch);
   if(!canCompare(approved,job()))return;
   selected=approved.id;tab='compare';render();
   $('.tabs').scrollIntoView({block:'start'});$('#trial-scenario').focus({preventScroll:true});
   return;
 }
 if(act==='show-basis'||act==='return-work'){
   if(page==='school')contract=Object.keys(state.profiles).find(c=>!basisReady(state.profiles[c]))||contract;
   page=act==='show-basis'?'basis':'work';render();window.scrollTo(0,0);
   (page==='basis'?$('[data-do=return-work]'):$('[data-do=show-basis]'))?.focus({preventScroll:true});
   return;
 }
 if(act==='nav-school'||act==='closing-show'||act==='nav-security'){
   run(async()=>{
     const fresh=await api('status');
     if(!state)return;
     state=fresh;selected=null;page=act==='nav-security'?'security':'school';render();window.scrollTo(0,0);
     if(act==='closing-show'){
       const target=$('.closing-row[data-contract="'+contract+'"]')||$('#closing-title');
       target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:'start'});
     }else $('nav button.on').focus({preventScroll:true});
   },'replace');return;
 }
 if(act==='school-export'){run(schoolExport);return}
 if(act==='evidence-export'){void exportEvidence();return}
 if(act==='closing-export'){run(closingExport);return}
 if(act.startsWith('closing-open-')){
   const row=closingRow(act.slice('closing-open-'.length));
   if(!row||page!=='school')return;
   contract=row.contract;selected=null;page='work';
   tab=row.batch&&row.checks.some(c=>c.code==='notice'&&c.level==='block')?'notices':'wages';
   render();window.scrollTo(0,0);$('#contract').focus({preventScroll:true});return;
 }
 if(act.startsWith('school-open-')||act.startsWith('school-approved-')){
   if(page!=='school'||!schoolValid(state.school))return;
   const r=state.school.rows.find(item=>item.contract===act.split('-')[2]);
   if(!r)return;
   const approved=act.startsWith('school-approved-');
   contract=r.contract;selected=approved?r.batch:null;
   tab=!approved&&r.notice&&!r.pending?'notices':'wages';
   page='work';render();window.scrollTo(0,0);$('#contract').focus({preventScroll:true});
   return;
 }
 if(act.startsWith('nav-')||act==='decision-log'){
   page=act==='decision-log'?'history':act.slice(4);selected=null;render();
   if(act==='decision-log'){
     window.scrollTo(0,0);
     if(focusDecisionLog())return;
   }
   $('nav button.on')?.focus({preventScroll:true});
   return;
 }
 if(act.startsWith('tab-')||act==='show-changes'||act==='show-insurance'||act==='show-notices'||act==='show-days'){
   tab=act.startsWith('show-')?act.slice(5):act.slice(4);
   lastPanels.set(panelKey(),tab);
   // 결과만 교체해 선택한 정정 파일과 사유를 그대로 둔다.
   $('.report').outerHTML=reportView(current(),job());
   showPair();
   if($('#settlement-output'))void readSettlement('settlement');
   if($('#weekly-output'))void readWeekly('weekly',true);
   // 보류 안내에서 진입한 경우에만 첫 확인 행으로 바로 이동한다.
   if(act==='show-insurance'){
     const checks=app.querySelectorAll('#report-data .notice-table tr[data-notice-check]');
     const row=checks[0];
     if(row){
       // 바로가기를 사용한 표에서 여러 보험을 확인할 때만 Tab 순서에 포함한다.
       if(checks.length>1){
         for(const item of checks){
           item.tabIndex=0;
           item.setAttribute('aria-keyshortcuts','Escape');
           item.addEventListener('focus',()=>{
             const bounds=item.getBoundingClientRect();
             if(bounds.top<0||bounds.bottom>document.documentElement.clientHeight)
               item.scrollIntoView({block:'center',inline:'nearest'});
           });
         }
       }else row.tabIndex=-1;
       row.focus({preventScroll:true});
       row.scrollIntoView({block:'center',inline:'nearest'});
       return;
     }
   }
   if(tab==='changes'&&revealDecision(current(),act==='show-changes'))return;
   $('.tabs .on').focus({preventScroll:true});
   if(act.startsWith('show-')||matchMedia('(max-width:760px)').matches)$('.tabs').scrollIntoView({block:'start'});
   return;
 }
 if(act.startsWith('view-')||act==='latest'){
   selected=act==='latest'?null:Number(act.slice(5));
   page='work';tab='wages';render();window.scrollTo(0,0);
   // 이력을 열 때 새 결과 번호와 다음 행동을 읽고 검산표로 이어 간다.
   const heading=$('#result-title');
   if(heading){
     if(heading.getBoundingClientRect().bottom>document.documentElement.clientHeight-6)
       $('.work-context')?.scrollIntoView({block:'start'});
     focusInView(heading);
   }
   return;
 }
 if(['sample','upload','correct','notice','edit','approve','close'].includes(act)&&!basisReady(job()))return;
 run(async()=>{
  if(act==='logout'){cancelEvidence();await api('logout',{});clearSession();return}
  if(act==='refresh'||act==='review-latest'){
    const fresh=await api('status');
    state=fresh;selected=null;
    if(act==='review-latest')tab='changes';
    render();
    if(act==='review-latest')$('.tabs .on')?.focus();
    else{$('[data-do=refresh]')?.focus({preventScroll:true});notice('원장과 감사 기록을 다시 확인했습니다.')}
    return;
  }
  const p={contract,base:job().revision,id:current()?.id,request:crypto.randomUUID().replaceAll('-','')};
  if(act==='edit'||act==='close'||act==='notice')p.cursor=job().cursor;
  if(act==='notice'){
    if(!mayRegister(current(),job()))return;
    const n=noticeSelection();
    if(!n)return;
    const reminder=n.period==='2026-12'?'\n\n12월 고지를 등록하면 이 계약의 기존 엑셀 정정본은 만료됩니다. 정정할 때 새로 발급받으세요.':'';
    if(!await confirmTask('가상 고지를 등록할까요?',job().label+' · 승인 '+p.base+'판\n'+noticeDescription(n)+reminder))return;
    p.notice=n;
    selected=(await api(act,p)).id;tab='notices';await reload();
    $('.tabs .on')?.focus({preventScroll:true});
    notice(n.label+' '+n.seq+'차 고지를 등록했습니다.');
    return;
  }
  const titles={edit:'정정입력',report:'검산표',attendance:'가상근태표',allowance:'가상수당명세서','notice-export':'고지이력'};
  if(titles[act]){
    saveWorkbook(await api(act,p,true),p.contract+'_'+titles[act]+'_2026-12.xlsx');
    if(act==='report'){
      // 같은 달의 검산표는 파일명이 같다. 요청 시점의 번호를 안내한다.
      notice('검산 #'+p.id+' · 검산표를 만들었습니다.\n엑셀 ‘정정대조’에서 번호를 확인하세요.');
      $('#message').classList.add('report-saved');
      placeDownloadNotice();
      return;
    }
    notice(act==='edit'?'정정본을 발행했습니다. 다음 정정에는 새 파일을 받으세요.':'엑셀 파일을 만들었습니다. 다운로드 목록에서 확인하세요.');return;
  }
  // 첫 비동기 읽기 전에 전체 선택을 검증해 클릭 당시의 파일만 사용한다.
  if(act==='upload'){
    const attendance=selectedFile('attendance'),allowance=selectedFile('allowance');
    p.attendance=await fileBase64(attendance);p.allowance=await fileBase64(allowance);
  }
  if(act==='correct'){
    const book=selectedFile('workbook');
    p.reason=$('#reason').value;p.workbook=await fileBase64(book);
  }
  if(act==='withdraw'||act==='reject'){
    if(act!==resolveOp(current(),job()))return;
    const name=decisionName(act);
    p.reason=await confirmTask('검산 #'+p.id+' 정정안을 '+name+'할까요?',
      job().label+' · 승인 '+p.base+'판으로 돌아갑니다. 기존 정정본은 만료되고 이전 미승인 정정안은 이력에만 남습니다. 처리 사유와 시각을 함께 기록합니다.',act);
    if(!p.reason)return;
    selected=(await api(act,p)).id;tab='wages';await reload();
    window.scrollTo(0,0);
    notice('검산 #'+p.id+' 정정안을 '+name+'했습니다.');
    return;
  }
  if(act==='approve'&&!await confirmTask('검산 결과를 승인할까요?',job().label+' · '+won(current().result.total)+'원을 새 승인판으로 기록합니다. '+(current().origin==='보험 고지 재확인'?'다시 입력한 보험 고지액은 이전 승인판과 같습니다.':'이후 수정은 정정본으로 접수합니다.')))return;
  if(act==='close')return closeContract(p);
  const order=act==='upload'?{...pickOrder(),rechecked:!!$('#reselect')}:null;
  selected=(await api(act,p)).id;tab=act==='correct'&&p.reason==='보험 고지 정정'?'insurance':'wages';await reload();
  const intake=$('#reselect .intake');
  if(order?.a&&order.b&&intake&&current()?.id===selected&&p.contract===contract){
    Object.assign(intake.dataset,{appliedA:order.a,appliedB:order.b,sequence:String(Math.max(+order.a,+order.b))});
    if(order.rechecked)intake.dataset.rechecked='1';
    showPair();
  }
  if(['sample','upload','correct'].includes(act))focusResult();
  notice(act==='approve'?'승인판을 기록했습니다.':'검산 결과를 저장했습니다.');
  // 새 입력을 열 때 직전 검산의 저장 안내만 닫는다. 이후 경고와 승인 안내는 유지한다.
  const nextFiles=$('#reselect');
  if((act==='sample'||act==='upload')&&nextFiles&&!nextFiles.open){
    const savedTimer=timer;
    nextFiles.addEventListener('toggle',()=>{
      if(!nextFiles.open||savedTimer!==timer)return;
      clearTimeout(savedTimer);
      $('#message').hidden=true;
    },{once:true});
  }
 },['sample','upload','correct'].includes(act)?act:['refresh','review-latest'].includes(act)?'replace':'',act==='report');
}
async function startSession(){
 const ticket=location.hash.match(/^#launch=([0-9a-f]{64})$/);
 if(location.hash)history.replaceState(null,'',location.pathname);
 try{
  if(ticket)await api('launch',{ticket:ticket[1]});
  await reload();
 }catch(e){
  if(recoveryLocked||e.expired)return;
  login();
  if(ticket)$('#loginerr').textContent='실행 창의 8자리 코드로 다시 접속하세요.';
  else if(!e.message.includes('접속 코드'))notice(e.message,true);
 }
}
run(startSession);

