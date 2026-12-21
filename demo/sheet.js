'use strict';
const el=id=>document.getElementById(id);
const money=n=>n.toLocaleString('ko-KR');
const rows=[
 ['기본급',2144500,2144500],['근속수당',164000,164000],['특수업무수당',50000,null],['위험수당',null,70000],['위생수당',null,30000],['정액급식비',160000,160000],
 ['평일 추가 기본분',19957,20315,26609,27087],['평일 연장 가산',9979,10158,13305,13544],
 ['휴일 근로대가',133041,135433],['휴일 가산',79825,81260],['야간 가산',13305,13544],['상여금',500000,500000]];
const fees=[['국민연금',142500,142500],['건강보험',107850,107850],['장기요양',14170,14170],['고용보험',27000,52500],['산재보험',0,28800]];
const modes=[...document.querySelectorAll('input[name=case]')];
const nav=[...document.querySelectorAll('.switch button')];let tab=0;
const sum=(r,i)=>r.reduce((s,a)=>s+a[i],0);
const printed=x=>typeof x==='number'?money(x):x;
function table(title,headers,body,total){
 const row=(r,i)=>'<tr'+(r[4]?' class="marked"':'')+'><th scope="row">'+r[0]+'</th>'+r.slice(1,headers.length).map(v=>'<td>'+printed(v)+'</td>').join('')+'</tr>';
 return '<table><caption>'+title+'</caption><thead><tr>'+headers.map(x=>'<th scope="col">'+x+'</th>').join('')+'</tr></thead><tbody>'+body.map(row).join('')+'</tbody><tfoot>'+row(total)+'</tfoot></table>';
}
function render(){
 const j=el('job').selectedIndex+1, state=modes.findIndex(r=>r.checked);
 const vals=rows.filter(r=>r[j]!==null).map(r=>{
  const calc=state&&r.length>3?r[j+2]:r[j], listed=state===2?calc:r[j];
  return [r[0],calc,listed,calc-listed,state>0&&r.length>3];
 });
 const total=sum(vals,1), billed=sum(vals,2), gap=total-billed, hours=state?'177시간':'176시간 30분';
 const dif=money(total-sum(rows.filter(r=>r[j]!==null),j));
 const notes=['두 자료의 금액이 같습니다. ②를 선택해 퇴근 기록만 바꿔 보세요.',
 '평일 추가 기본분과 연장 가산에서 차이가 납니다. ③을 선택해 두 금액을 맞춰 보세요.',
 '명세서 두 줄을 정정했습니다. 원본보다 지급 합계가 '+dif+'원 늘었고 차이는 0원입니다.'];
 el('summary').innerHTML='<dl>'+['공제 전 검산액','명세액','명세 차이'].map((n,i)=>'<div><dt>'+n+'</dt><dd'+(gap&&i===2?' class="warning"':'')+'>'+money([total,billed,gap][i])+'<small>원</small></dd></div>').join('')+'</dl><p><b>실근로 '+hours+'</b>　'+notes[state]+'</p>';
 nav.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===tab)));
 const days=[['12월 7일',state?'19:00':'18:30',state?'9시간 30분':'9시간',state?'추가 120분':'추가 90분'],['12월 25일','익일 00:00','10시간','야간 2시간']];
 el('sheet').innerHTML=tab===0?table('지급 항목별 비교 · 원',['항목','검산액','명세액','차이'],vals,['합계',total,billed,gap]):tab===1?table('주요 근태 2일과 월 전체 합계',['근무일','퇴근','실근로','비고'],days,['12월 전체','—',hours,'월 합계'])+'<p>7일에는 16:30부터 17:00까지 무급휴게 후 추가 근무합니다. 25일 야간 2시간은 휴일근로 10시간에 포함됩니다.</p>':table('가상 보험 고지액 · 원',['보험 항목','본인 부담','기관 부담'],fees,['합계',sum(fees,1),sum(fees,2)]);
}
modes.forEach(b=>b.onchange=()=>{tab=0;render()});
nav.forEach((b,i)=>b.onclick=()=>{tab=i;render()});
el('job').onchange=render;el('reset').onclick=()=>{el('job').selectedIndex=tab=0;modes[0].checked=true;render()};
render();