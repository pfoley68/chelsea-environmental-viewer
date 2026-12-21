#!/usr/bin/env python3
"""Refine hosted viewer graph resize behavior and lower-graph axes."""
from __future__ import annotations
import gzip
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app" / "viewer.html.gz"

DRAW_SCHEDULE = r'''function drawSchedule(w){
 const c=$('scheduleChart'),W=c.clientWidth,H=c.clientHeight,dpr=window.devicePixelRatio||1;
 c.width=Math.max(1,Math.round(W*dpr));c.height=Math.max(1,Math.round(H*dpr));
 const ctx=c.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,W,H);
 const pad={l:54,r:58,t:7,b:25},pw=W-pad.l-pad.r,ph=H-pad.t-pad.b;
 const {start:weekStart,end:weekEnd}=weekBounds(w);
 const start=zoomStart||weekStart,end=zoomEnd||weekEnd;
 const x=t=>pad.l+(t-start)/(end-start)*pw;
 // Off-hours gray, weekday office hours white.
 ctx.fillStyle='#e9edf0';ctx.fillRect(pad.l,pad.t,pw,ph);
 for(let day=0;day<5;day++){
  const a=new Date(weekStart);a.setDate(a.getDate()+day);a.setHours(7,0,0,0);
  const b=new Date(a);b.setHours(17,0,0,0);
  const aa=Math.max(a,start),bb=Math.min(b,end);
  if(bb>aa){ctx.fillStyle='#fff';ctx.fillRect(x(aa),pad.t,x(bb)-x(aa),ph)}
 }
 const selected=selectedSecondaryChannels();
 renderSecondaryLegend(selected);

 // Each selected channel keeps its own scale. The shared grid is only a visual
 // reference; color-coded tick labels identify the independent scales.
 const plots=selected.map(id=>{
  const data=weatherRows.filter(r=>r.time>=start&&r.time<=end&&Number.isFinite(r[id]));
  if(!data.length)return {id,data,lo:0,hi:1,color:secondaryFields[id].color||secondaryColors[id]||'#7356a5'};
  const vals=data.map(r=>r[id]),min=Math.min(...vals),max=Math.max(...vals);
  const range=max-min||Math.max(Math.abs(max)*.1,1);
  return {id,data,lo:min-range*.08,hi:max+range*.08,color:secondaryFields[id].color||secondaryColors[id]||'#7356a5'};
 });

 // Horizontal grid lines and daily vertical divisions, matching the upper graph.
 ctx.save();ctx.lineWidth=1;ctx.strokeStyle='#e7edf1';
 for(let i=0;i<=5;i++){
  const yy=pad.t+ph*i/5;ctx.beginPath();ctx.moveTo(pad.l,yy);ctx.lineTo(W-pad.r,yy);ctx.stroke();
 }
 ctx.setLineDash([3,4]);ctx.strokeStyle='#dfe6eb';
 for(let day=0;day<=7;day++){
  const d=new Date(weekStart);d.setDate(d.getDate()+day);
  if(d<start||d>end)continue;
  const xx=x(d);ctx.beginPath();ctx.moveTo(xx,pad.t);ctx.lineTo(xx,pad.t+ph);ctx.stroke();
 }
 ctx.setLineDash([]);ctx.restore();

 // Overlay compact, color-coded y-axis tick numbers inside the plot. Each
 // channel has an independent column; columns alternate left/right so even
 // many selected channels do not reduce the plotting width.
 const numberFormat=(value,unit)=>{
  if(unit==='inHg')return value.toFixed(2);
  if(unit==='%'||unit==='°')return value.toFixed(0);
  if(unit==='°F'||unit==='°C')return value.toFixed(1);
  return Math.abs(value)>=100?value.toFixed(0):(Math.abs(value)>=10?value.toFixed(1):value.toFixed(2));
 };
 const axisCols=Math.max(1,Math.ceil(plots.length/2));
 const axisColWidth=Math.max(34,Math.min(44,(pw*.42)/axisCols));
 plots.forEach((plot,idx)=>{
  if(!plot.data.length)return;
  const side=idx%2===0?'left':'right',col=Math.floor(idx/2);
  const labelX=side==='left'?pad.l+3+col*axisColWidth:W-pad.r-3-col*axisColWidth;
  ctx.save();ctx.font='8.5px Segoe UI,Arial';ctx.textBaseline='middle';ctx.textAlign=side==='left'?'left':'right';
  for(let i=0;i<=5;i++){
   const value=plot.hi-(plot.hi-plot.lo)*i/5;
   const label=numberFormat(value,secondaryFields[plot.id].unit||'');
   const yy=pad.t+ph*i/5;
   const tw=ctx.measureText(label).width;
   const bx=side==='left'?labelX-2:labelX-tw-2;
   ctx.fillStyle='rgba(255,255,255,.84)';ctx.fillRect(bx,yy-6,tw+4,12);
   ctx.fillStyle=plot.color;ctx.fillText(label,labelX,yy);
  }
  ctx.restore();
 });

 // Draw every channel against its own min/max while sharing the same plot area.
 plots.forEach(plot=>{
  if(!plot.data.length)return;
  const y=v=>pad.t+(plot.hi-v)/(plot.hi-plot.lo)*ph;
  ctx.beginPath();let active=false;
  plot.data.forEach(r=>{
   const px=x(r.time),py=y(r[plot.id]);
   if(!active){ctx.moveTo(px,py);active=true}else ctx.lineTo(px,py);
  });
  ctx.strokeStyle=plot.color;ctx.lineWidth=1.8;ctx.lineJoin='round';ctx.lineCap='round';ctx.stroke();
 });

 // Border and weekday labels remain in their original positions.
 ctx.strokeStyle='#9eabb5';ctx.lineWidth=1;ctx.strokeRect(pad.l,pad.t,pw,ph);
 for(let i=0;i<7;i++){
  let d=new Date(weekStart);d.setDate(d.getDate()+i);if(d<start||d>end)continue;
  let next=new Date(d);next.setDate(next.getDate()+1);
  let mid=new Date(Math.max(d,start)+(Math.min(next,end)-Math.max(d,start))/2);
  ctx.fillStyle='#667481';ctx.font='10px Segoe UI,Arial';ctx.textAlign='center';ctx.textBaseline='alphabetic';
  ctx.fillText(fmt(mid,{weekday:'short'}),x(mid),H-10);
 }
 if($('cursorEnabled').checked&&cursorTime){
  let xx=x(cursorTime);ctx.strokeStyle='#d71920';ctx.lineWidth=.9;ctx.beginPath();ctx.moveTo(xx,pad.t);ctx.lineTo(xx,pad.t+ph);ctx.stroke();
  plots.forEach(plot=>{
   if(!plot.data.length)return;
   const nearest=plot.data.reduce((best,r)=>!best||Math.abs(r.time-cursorTime)<Math.abs(best.time-cursorTime)?r:best,null);
   if(!nearest)return;
   const yy=pad.t+(plot.hi-nearest[plot.id])/(plot.hi-plot.lo)*ph;
   drawCursorValueTag(ctx,xx,yy,nearest[plot.id].toFixed(2)+(secondaryFields[plot.id].unit||''),plot.color,W,H);
  });
 }
}
'''

RESIZE_FUNCTION = r'''function attachGraphResize(gripId,containerId,minHeight,maxHeight){
 const grip=$(gripId),container=$(containerId);let drag=null;
 const finish=e=>{
  if(!drag)return;
  if(e&&Number.isFinite(e.pointerId)&&drag.pointerId!==e.pointerId)return;
  const pointerId=drag.pointerId;drag=null;
  grip.classList.remove('dragging');document.body.classList.remove('graph-resizing');
  if(Number.isFinite(pointerId)){
   try{if(grip.hasPointerCapture(pointerId))grip.releasePointerCapture(pointerId)}catch(_err){}
  }
 };
 const move=e=>{
  if(!drag|| (Number.isFinite(e.pointerId)&&drag.pointerId!==e.pointerId))return;
  const h=Math.max(minHeight,Math.min(maxHeight,drag.height+(e.clientY-drag.y)));
  container.style.height=h+'px';
  if(weeks.length){drawChart(weeks[weekIndex]);drawSchedule(weeks[weekIndex]);updateCursorReadout(weeks[weekIndex])}
 };
 grip.addEventListener('pointerdown',e=>{
  if(e.pointerType==='mouse'&&e.button!==0)return;
  if(drag)finish();
  drag={pointerId:e.pointerId,y:e.clientY,height:container.getBoundingClientRect().height};
  grip.classList.add('dragging');document.body.classList.add('graph-resizing');
  try{grip.setPointerCapture(e.pointerId)}catch(_err){}
  e.preventDefault();e.stopPropagation();
 });
 grip.addEventListener('pointermove',move);
 grip.addEventListener('pointerup',finish);
 grip.addEventListener('pointercancel',finish);
 grip.addEventListener('lostpointercapture',finish);
 // Window/document fallbacks make release reliable if capture is interrupted,
 // the pointer leaves the handle, the tab loses focus, or the browser cancels it.
 window.addEventListener('pointerup',finish);
 window.addEventListener('pointercancel',finish);
 window.addEventListener('mouseup',finish);
 window.addEventListener('blur',finish);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)finish()});
 grip.addEventListener('keydown',e=>{
  if(e.key!=='ArrowUp'&&e.key!=='ArrowDown')return;
  e.preventDefault();const delta=e.key==='ArrowDown'?20:-20;
  const h=Math.max(minHeight,Math.min(maxHeight,container.getBoundingClientRect().height+delta));
  container.style.height=h+'px';
  if(weeks.length){drawChart(weeks[weekIndex]);drawSchedule(weeks[weekIndex]);updateCursorReadout(weeks[weekIndex])}
 });
 grip.tabIndex=0;
}
'''

CSS = r'''
/* Resize handles release cleanly and keep the pointer affordance consistent. */
.graph-resizing,.graph-resizing *{cursor:ns-resize!important;user-select:none!important;-webkit-user-select:none!important}
'''

def patch(html: str) -> str:
    pattern = re.compile(r"function drawSchedule\(w\)\{.*?\n\}\nfunction updateZoomControls\(w\)", re.S)
    match = pattern.search(html)
    if not match:
        raise RuntimeError("Could not locate drawSchedule() in hosted viewer")
    replacement = DRAW_SCHEDULE + "function updateZoomControls(w)"
    html, count = pattern.subn(lambda _: replacement, html, count=1)
    if count != 1:
        raise RuntimeError("Could not replace lower graph draw function")

    resize_pattern = re.compile(r"function attachGraphResize\(gripId,containerId,minHeight,maxHeight\)\{.*?\n\}\n(?=attachGraphResize\('mainResizeGrip')", re.S)
    match = resize_pattern.search(html)
    if not match:
        raise RuntimeError("Could not locate attachGraphResize() in hosted viewer")
    html, count = resize_pattern.subn(lambda _: RESIZE_FUNCTION, html, count=1)
    if count != 1:
        raise RuntimeError("Could not replace graph resize handler")

    if 'graph-resizing,.graph-resizing *' not in html:
        close = html.lower().rfind('</style>')
        if close < 0:
            raise RuntimeError("Could not locate closing style tag")
        html = html[:close] + CSS + html[close:]
    return html

def main() -> None:
    if not APP.exists():
        raise FileNotFoundError(APP)
    original = gzip.decompress(APP.read_bytes()).decode('utf-8')
    updated = patch(original)
    if updated == original:
        print("Viewer already contains the graph refinements; no changes made.")
        return
    APP.write_bytes(gzip.compress(updated.encode('utf-8'), compresslevel=9, mtime=0))
    print(f"Updated {APP}: resize release handlers and independent lower-graph axes.")

if __name__ == '__main__':
    main()