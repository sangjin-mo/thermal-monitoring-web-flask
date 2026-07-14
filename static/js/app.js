const state = { snapshot: null, filter: 'all' };
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const fmtTemp = value => Number(value).toFixed(1);
const fmtTime = value => new Date(value).toLocaleString('ko-KR', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'});
const statusText = {normal:'NORMAL', warning:'WARNING', critical:'CRITICAL'};

document.addEventListener('DOMContentLoaded', () => {
  updateClock();
  setInterval(updateClock, 1000);
  $$('.filter').forEach(button => button.addEventListener('click', () => {
    $$('.filter').forEach(item => item.classList.remove('active'));
    button.classList.add('active');
    state.filter = button.dataset.filter;
    renderCameraGrid();
  }));
  const page = document.body.dataset.page;
  if (['dashboard', 'cameras'].includes(page) || $('.detail-grid')) {
    loadSnapshot();
    setInterval(loadSnapshot, 10000);
  }
  if ($('.detail-grid')) {
    loadCameraHistory();
    setInterval(loadCameraHistory, 10000);
  }
});

async function loadSnapshot() {
  try {
    const response = await fetch('/api/snapshot', {headers:{Accept:'application/json'}});
    if (response.redirected) { location.href = '/login'; return; }
    if (!response.ok) throw new Error('Snapshot 요청 실패');
    state.snapshot = await response.json();
    renderCriticalBanner();
    if (document.body.dataset.page === 'dashboard') renderDashboard();
    if (document.body.dataset.page === 'cameras') renderCameraGrid();
    if ($('.detail-grid')) renderCameraDetail();
  } catch (error) {
    console.error(error);
  }
}

function renderCriticalBanner() {
  const banner = $('#dangerBanner');
  if (!banner || !state.snapshot) return;
  const critical = state.snapshot.cameras.filter(camera => camera.status === 'critical');
  banner.classList.toggle('hidden', critical.length === 0);
  if (critical.length) $('#dangerMessage').textContent = `${critical[0].location}의 P95 온도가 Critical 기준을 초과했습니다.`;
}

function renderDashboard() {
  const data = state.snapshot;
  $('#normalCount').textContent = data.counts.normal;
  $('#warningCount').textContent = data.counts.warning;
  $('#dangerCount').textContent = data.counts.critical;
  $('#maxTemperature').textContent = fmtTemp(data.max_temperature);
  $('#p95Temperature').textContent = fmtTemp(data.p95_temperature);
  $('#averageTemperature').textContent = fmtTemp(data.average_temperature);
  $('#cameraLinkCount').textContent = `01 / 01 ONLINE`;
  $('#eventCount').textContent = data.alerts.filter(item => !item.acknowledged).length;

  const alerts = $('#recentAlerts');
  alerts.innerHTML = data.alerts.length ? data.alerts.slice(0, 5).map(alert => `
    <a class="stream-event ${alert.level}" href="/alerts">
      <div><strong><i></i>${alert.level === 'critical' ? 'Critical 경보' : 'Warning 과열'}</strong><time>${new Date(alert.occurred_at).toLocaleTimeString('ko-KR',{hour12:false})}</time></div>
      <small>${escapeHtml(alert.location)} · TELEGRAM ${alert.telegram_sent ? 'SENT' : 'WAIT'}</small>
      <b>P95 ${fmtTemp(alert.p95_temperature)}°C</b>
    </a>`).join('') : '<p class="empty-state">최근 상태 변화 경고가 없습니다.</p>';

  const liveGrid = $('#liveCameraGrid');
  liveGrid.innerHTML = data.cameras.map(camera => `
    <a class="live-feed single-feed ${camera.status}" href="/cameras/${encodeURIComponent(camera.camera_id)}">
      <img class="robot-thermal-image" src="/static/images/robot-arm-thermal.png" alt="FLIR A50 로봇 열화상 Snapshot">
      <header><span class="rec">SNAP</span><strong>FLIR A50 · THERMAL 640 × 480</strong><time>${new Date(camera.captured_at).toLocaleTimeString('ko-KR',{hour12:false})}</time></header>
      <div class="robot-detection-box"><span>ROBOT_01 · ROI</span></div>
      <div class="hotspot-layer">${hotspotMarkup(camera.hotspots)}</div>
      <footer><span>RADIOMETRIC JPEG · 10 SEC</span><b class="feed-status">${statusText[camera.status]}</b></footer>
      <div class="feed-temp"><small>MAX / P95</small><strong>${fmtTemp(camera.max_temperature)}°C</strong><small>P95 ${fmtTemp(camera.p95_temperature)}°C</small></div>
    </a>`).join('');

  drawLineChart($('#trendChart'), data.trend, [
    {key:'max_temperature', color:'#ffab3d'},
    {key:'p95_temperature', color:'#ff4d8d'},
    {key:'average_temperature', color:'#2d8cff'}
  ], data.thresholds);
}

function renderCameraGrid() {
  const grid = $('#cameraGrid');
  if (!grid || !state.snapshot) return;
  grid.innerHTML = state.snapshot.cameras.map(camera => `
    <a class="camera-card single-camera-card ${state.filter !== 'all' && state.filter !== camera.status ? 'hidden-card' : ''}" href="/cameras/${encodeURIComponent(camera.camera_id)}">
      <div class="thermal-wrap"><img class="robot-thermal-image" src="/static/images/robot-arm-thermal.png" alt="FLIR A50 열화상"><div class="hotspot-layer">${hotspotMarkup(camera.hotspots)}</div><span class="thermal-label">FLIR A50 · ROBOT_01</span><span class="connection">● SNAPSHOT ONLINE</span></div>
      <div class="camera-body"><div class="camera-title"><div><h2>${escapeHtml(camera.name)}</h2><p>Thermal 640 × 480 · RGB 2592 × 1944 · 10초</p></div><span class="status-badge ${camera.status}">${statusText[camera.status]}</span></div>
      <div class="camera-temperatures four"><div><small>최저</small><strong>${fmtTemp(camera.min_temperature)}°C</strong></div><div><small>평균</small><strong>${fmtTemp(camera.average_temperature)}°C</strong></div><div><small>P95</small><strong>${fmtTemp(camera.p95_temperature)}°C</strong></div><div><small>최고</small><strong>${fmtTemp(camera.max_temperature)}°C</strong></div></div></div>
    </a>`).join('');
}

function renderCameraDetail() {
  const id = $('.detail-grid')?.dataset.cameraId;
  const camera = state.snapshot?.cameras.find(item => item.camera_id === id);
  if (!camera) return;
  $('#detailMax').textContent = fmtTemp(camera.max_temperature);
  $('#detailCurrent').textContent = fmtTemp(camera.current_temperature);
  $('#detailAverage').textContent = fmtTemp(camera.average_temperature);
  $('#detailP95').textContent = fmtTemp(camera.p95_temperature);
  $('#detailTime').textContent = fmtTime(camera.captured_at);
  $('#detailStatus').className = `status-badge ${camera.status}`;
  $('#detailStatus').textContent = statusText[camera.status];
  $('#detailHotspots').innerHTML = hotspotMarkup(camera.hotspots);
}

function hotspotMarkup(hotspots = []) {
  return hotspots.map(hotspot => `<span class="hotspot-marker ${hotspot.status}" style="left:${hotspot.x}%;top:${hotspot.y}%"><i></i><b>${escapeHtml(hotspot.name)}<strong>${fmtTemp(hotspot.temperature)}°C</strong></b></span>`).join('');
}

async function loadCameraHistory() {
  const id = $('.detail-grid')?.dataset.cameraId;
  if (!id) return;
  try {
    const response = await fetch(`/api/cameras/${encodeURIComponent(id)}/history`);
    const data = await response.json();
    drawLineChart($('#detailChart'), data.readings, [
      {key:'max_temperature',color:'#ffab3d'},
      {key:'p95_temperature',color:'#ff4d8d'},
      {key:'average_temperature',color:'#2d8cff'}
    ]);
  } catch (error) { console.error(error); }
}

function drawLineChart(canvas, rows, series, thresholds) {
  if (!canvas || !rows?.length) return;
  const rect = canvas.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  const width = Math.max(320, rect.width), height = Number(canvas.getAttribute('height')) || 250;
  canvas.width = width * dpr; canvas.height = height * dpr; canvas.style.height = `${height}px`;
  const ctx = canvas.getContext('2d'); ctx.scale(dpr, dpr);
  const pad = {l:42,r:15,t:18,b:28};
  const values = rows.flatMap(row => series.map(item => Number(row[item.key])));
  const thresholdMax = thresholds?.critical || 0;
  const min = Math.max(0, Math.floor(Math.min(...values) / 10) * 10 - 5);
  const max = Math.ceil(Math.max(...values, thresholdMax) / 10) * 10 + 5;
  ctx.clearRect(0, 0, width, height); ctx.font='10px Inter'; ctx.fillStyle='#718399'; ctx.strokeStyle='#1b3045'; ctx.lineWidth=1;
  for (let i=0;i<=4;i++) { const y=pad.t+(height-pad.t-pad.b)*i/4; ctx.beginPath();ctx.moveTo(pad.l,y);ctx.lineTo(width-pad.r,y);ctx.stroke();ctx.fillText(`${Math.round(max-(max-min)*i/4)}°`,5,y+3); }
  const xFor=i=>pad.l+(width-pad.l-pad.r)*(rows.length===1?0:i/(rows.length-1));
  const yFor=v=>pad.t+(max-v)/(max-min)*(height-pad.t-pad.b);
  if (thresholds) [['warning','#ffab3d'],['critical','#ff4d5e']].forEach(([key,color])=>{ctx.setLineDash([5,5]);ctx.strokeStyle=color+'99';ctx.beginPath();ctx.moveTo(pad.l,yFor(thresholds[key]));ctx.lineTo(width-pad.r,yFor(thresholds[key]));ctx.stroke();ctx.setLineDash([])});
  series.forEach(item=>{ctx.strokeStyle=item.color;ctx.lineWidth=2;ctx.beginPath();rows.forEach((row,i)=>{const x=xFor(i),y=yFor(Number(row[item.key]));i?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.stroke()});
  const step=Math.max(1,Math.floor(rows.length/5)); rows.forEach((row,i)=>{if(i%step===0||i===rows.length-1){ctx.fillStyle='#718399';ctx.fillText(new Date(row.captured_at).toLocaleTimeString('ko-KR',{hour:'2-digit',minute:'2-digit'}),Math.min(xFor(i)-15,width-45),height-7)}});
}

function updateClock() {
  const clock = $('#currentClock');
  if (clock) clock.textContent = new Date().toLocaleTimeString('ko-KR', {hour12:false});
}

function escapeHtml(value) {
  const div = document.createElement('div');
  div.textContent = String(value ?? '');
  return div.innerHTML;
}
